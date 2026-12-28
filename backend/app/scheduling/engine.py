import json
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import apply_row_lock
from app.core.security import WorkspaceActor
from app.models.calendar import MachineDowntime
from app.models.job import (
    DailyMachineAllocation,
    JobExecutionSession,
    JobInterruption,
    JobMachineCompatibility,
    JobOperation,
    JobProgressEntry,
    JobScheduleSegment,
    JobStatusHistory,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine
from app.models.sync import SyncConflict, SyncDeletedJob
from app.models.system import ApplicationSetting
from app.scheduling.calculations import (
    build_capacity_context,
    compute_overrun_minutes,
    compute_remaining_minutes,
    get_machine_current_day_remaining_minutes,
    get_machine_daily_capacity_breakdown,
    get_machine_daily_capacity_info,
    get_machine_daily_planned_minutes,
    hours_to_minutes,
    minutes_to_hours,
)
from app.services.audit_service import record_audit
from app.services.notification_service import create_notification
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration


_JOB_STATE_LOCK = Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _compute_elapsed_seconds(started_at: Optional[datetime], stopped_at: datetime) -> int:
    if not started_at:
        return 0
    st = started_at if started_at.tzinfo else started_at.replace(tzinfo=timezone.utc)
    en = stopped_at if stopped_at.tzinfo else stopped_at.replace(tzinfo=timezone.utc)
    return max(0, int((en - st).total_seconds()))


def _local_today(tz_name: str = "Asia/Kolkata") -> date:
    return datetime.now(ZoneInfo(tz_name)).date()


def _lock_machine(db: Session, machine_id: int) -> Machine:
    stmt = apply_row_lock(select(Machine).where(Machine.id == machine_id, Machine.deleted_at.is_(None)), db)
    machine = db.scalar(stmt)
    if not machine:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    if not machine.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Machine {machine.machine_code} is inactive")
    return machine


def _lock_job(db: Session, job_id: int) -> ToolJob:
    job = db.scalar(apply_row_lock(select(ToolJob).where(ToolJob.id == job_id, ToolJob.deleted_at.is_(None)), db))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    return job


def _validate_machine_compatibility(db: Session, job: ToolJob, machine: Machine) -> None:
    compat_ids = db.scalars(
        select(JobMachineCompatibility.machine_id).where(JobMachineCompatibility.job_id == job.id)
    ).all()
    if compat_ids and machine.id not in compat_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job {job.job_number} is not compatible with machine {machine.machine_code} ({machine.machine_name}).",
        )


def _active_session_for_machine(db: Session, machine_id: int) -> Optional[JobExecutionSession]:
    return db.scalar(
        select(JobExecutionSession).where(
            JobExecutionSession.machine_id == machine_id,
            JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
        )
    )


def _active_session_for_job(db: Session, job_id: int) -> Optional[JobExecutionSession]:
    return db.scalar(
        select(JobExecutionSession).where(
            JobExecutionSession.job_id == job_id,
            JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
        )
    )


def _blocking_urgent_job_on_machine(
    db: Session, machine_id: int, paused_job: ToolJob
) -> Optional[ToolJob]:
    """Return an active/pending URGENT job that prevents prematurely resuming a paused job (including nested urgent jobs)."""
    open_ints = db.scalars(
        select(JobInterruption)
        .where(
            JobInterruption.interrupted_job_id == paused_job.id,
            JobInterruption.resumed_at.is_(None),
            JobInterruption.interrupting_job_id.is_not(None),
        )
        .order_by(JobInterruption.id.desc())
    ).all()
    for intr in open_ints:
        ijob = db.get(ToolJob, intr.interrupting_job_id)
        if ijob and ijob.assigned_machine_id == machine_id and ijob.status not in ("COMPLETED", "CANCELLED"):
            return ijob
    if paused_job.priority == "URGENT" or paused_job.is_urgent:
        return None
    return db.scalar(
        select(ToolJob)
        .where(
            ToolJob.assigned_machine_id == machine_id,
            ToolJob.id != paused_job.id,
            ToolJob.deleted_at.is_(None),
            (ToolJob.priority == "URGENT") | (ToolJob.is_urgent.is_(True)),
            ToolJob.status.in_(["PENDING", "SCHEDULED", "RUNNING"]),
        )
        .order_by(ToolJob.id.asc())
        .limit(1)
    )


def _normalize_machine_queue_positions(db: Session, machine_id: int) -> None:
    """Keep active queue positions unique and ordered: RUNNING -> URGENT pending/scheduled -> PAUSED -> queued priority."""
    q_rows = db.scalars(
        select(MachineJobQueue)
        .join(ToolJob, ToolJob.id == MachineJobQueue.job_id)
        .where(MachineJobQueue.machine_id == machine_id)
        .order_by(MachineJobQueue.queue_position.asc(), MachineJobQueue.id.asc())
    ).all()
    prio_rank = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}

    valid_rows: List[MachineJobQueue] = []
    for q in q_rows:
        job = db.get(ToolJob, q.job_id)
        if not job or job.status in ("COMPLETED", "CANCELLED") or job.assigned_machine_id != machine_id:
            db.delete(q)
            continue
        valid_rows.append(q)

    def _sort_key(q: MachineJobQueue):
        j = db.get(ToolJob, q.job_id)
        if not j:
            return (9, 9, q.queue_position, q.id)
        is_urg = j.priority == "URGENT" or j.is_urgent
        if j.status == "RUNNING":
            tier = 0
        elif is_urg and j.status in ("PENDING", "SCHEDULED"):
            tier = 1
        elif is_urg and j.status == "PAUSED":
            tier = 2
        elif j.status == "PAUSED":
            tier = 3
        else:
            tier = 4
        return (tier, prio_rank.get(j.priority, 2), q.queue_position, j.id)

    valid_rows.sort(key=_sort_key)
    for idx, q in enumerate(valid_rows, start=1):
        q.queue_position = idx


def _ensure_in_queue(db: Session, machine_id: Optional[int], job_id: int, front: bool = False) -> None:
    """Ensure job_id belongs to AT MOST one queue (machine_id) and maintain priority ordering."""
    stale_stmt = select(MachineJobQueue).where(MachineJobQueue.job_id == job_id)
    if machine_id is not None:
        stale_stmt = stale_stmt.where(MachineJobQueue.machine_id != machine_id)
    for stale in db.scalars(stale_stmt).all():
        db.delete(stale)

    if machine_id is None:
        return

    existing = db.scalar(
        select(MachineJobQueue).where(
            MachineJobQueue.machine_id == machine_id,
            MachineJobQueue.job_id == job_id,
        )
    )
    if existing:
        if front and existing.queue_position != 1:
            others = db.scalars(
                select(MachineJobQueue)
                .where(MachineJobQueue.machine_id == machine_id, MachineJobQueue.id != existing.id)
                .order_by(MachineJobQueue.queue_position)
            ).all()
            existing.queue_position = 1
            for idx, item in enumerate(others, start=2):
                item.queue_position = idx
    elif front:
        others = db.scalars(
            select(MachineJobQueue)
            .where(MachineJobQueue.machine_id == machine_id)
            .order_by(MachineJobQueue.queue_position)
        ).all()
        for item in others:
            item.queue_position += 1
        db.add(MachineJobQueue(machine_id=machine_id, job_id=job_id, queue_position=1))
    else:
        max_pos = db.scalar(
            select(func.coalesce(func.max(MachineJobQueue.queue_position), 0)).where(
                MachineJobQueue.machine_id == machine_id
            )
        )
        db.add(MachineJobQueue(machine_id=machine_id, job_id=job_id, queue_position=(max_pos or 0) + 1))

    db.flush()
    _normalize_machine_queue_positions(db, machine_id)


def _record_status_change(
    db: Session, job: ToolJob, from_status: Optional[str], to_status: str, actor_id: Optional[int], reason: Optional[str]
) -> None:
    db.add(
        JobStatusHistory(
            job_id=job.id,
            from_status=from_status,
            to_status=to_status,
            changed_by_id=actor_id,
            reason=reason,
        )
    )


def _enqueue_for_date(db: Session, target_date: date, trigger_reason: str, actor_id: Optional[int]) -> None:
    enqueue_report_regeneration(
        db,
        planning_year=target_date.year,
        planning_month=target_date.month,
        trigger_reason=trigger_reason,
        triggered_by_id=actor_id,
    )


def _distribute_progress_over_dates(
    db: Session,
    *,
    job: ToolJob,
    minutes_delta: int,
    actor: WorkspaceActor,
    session: Optional[JobExecutionSession],
    work_date: Optional[date] = None,
    work_date_start: Optional[date] = None,
    work_date_end: Optional[date] = None,
    entry_type: str = "PROGRESS",
    reason: Optional[str] = None,
    approved_by_id: Optional[int] = None,
) -> List[date]:
    """Attribute progress minutes across explicit date range, single date, or multi-day session dates without double counting."""
    tz_name = get_settings().COMPANY_TIMEZONE
    tz = ZoneInfo(tz_name)
    today = _local_today(tz_name)

    if work_date_start and work_date_end:
        if work_date_end < work_date_start:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="End date cannot be earlier than start date.")
        total_days = (work_date_end - work_date_start).days + 1
        if total_days > 90:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Historical date range attribution is limited to 90 days.")
        dates_in_range = [work_date_start + timedelta(days=i) for i in range(total_days)]
        weights: List[int] = []
        machine = db.get(Machine, job.assigned_machine_id) if job.assigned_machine_id else None
        if machine:
            for d in dates_in_range:
                avail, _, _ = get_machine_daily_capacity_info(db, machine, d, tz_name)
                weights.append(max(0, avail))
        if sum(weights) <= 0:
            weights = [1 for _ in dates_in_range]
        total_w = sum(weights)
        sign = 1 if minutes_delta >= 0 else -1
        abs_total = abs(minutes_delta)
        allocs: List[Tuple[date, int]] = []
        allocated_sum = 0
        for d, w in zip(dates_in_range, weights):
            share = int((abs_total * w) // total_w) if w > 0 else 0
            allocs.append((d, share))
            allocated_sum += share
        rem = abs_total - allocated_sum
        for idx, (d, w) in enumerate(zip(dates_in_range, weights)):
            if rem <= 0:
                break
            if w > 0:
                allocs[idx] = (d, allocs[idx][1] + 1)
                rem -= 1
        touched: List[date] = []
        range_label = f"{reason + ' — ' if reason else ''}Attributed across {work_date_start.isoformat()}..{work_date_end.isoformat()}"
        for d, part in allocs:
            if part <= 0:
                continue
            _apply_progress_minutes(
                db,
                job=job,
                minutes_delta=sign * part,
                actor=actor,
                session=session,
                work_date=d,
                entry_type=entry_type,
                reason=range_label,
                approved_by_id=approved_by_id,
            )
            touched.append(d)
        return touched or [work_date_end]

    # Single explicit work_date or midnight-crossing session auto-split (when positive duration matches multi-day wall time)
    is_corr = entry_type == "CORRECTION"
    if work_date is not None:
        eff_reason = reason
        if minutes_delta > 1440 and not is_corr:
            eff_reason = f"{reason + ' — ' if reason else ''}Single-date entry >24h logged on {work_date.isoformat()} (split via Edit Date Attribution if multi-day)"
        _apply_progress_minutes(
            db,
            job=job,
            minutes_delta=minutes_delta,
            actor=actor,
            session=session,
            work_date=work_date,
            entry_type=entry_type,
            reason=eff_reason,
            approved_by_id=approved_by_id,
        )
        return [work_date]

    if session and minutes_delta > 0 and not is_corr:
        st = (session.started_at if session.started_at.tzinfo else session.started_at.replace(tzinfo=timezone.utc)).astimezone(tz)
        en = _now().astimezone(tz)
        if st.date() < en.date():
            # Split across local calendar days spanned by the active execution session
            day_secs: List[Tuple[date, float]] = []
            cursor = st
            while cursor.date() <= en.date():
                next_mid = datetime.combine(cursor.date() + timedelta(days=1), datetime.min.time(), tzinfo=tz)
                seg_end = min(en, next_mid)
                secs = max(0.0, (seg_end - cursor).total_seconds())
                if secs > 0:
                    day_secs.append((cursor.date(), secs))
                cursor = next_mid
            tot_secs = sum(s for _, s in day_secs)
            if tot_secs > 0 and len(day_secs) > 1:
                allocated_m = 0
                per_day: List[Tuple[date, int]] = []
                for idx, (d, secs) in enumerate(day_secs):
                    part = (minutes_delta - allocated_m) if idx == len(day_secs) - 1 else int(round(minutes_delta * (secs / tot_secs)))
                    allocated_m += part
                    if part > 0:
                        per_day.append((d, part))
                split_note = f"{reason + ' — ' if reason else ''}Split across overnight session dates ({st.date().isoformat()}..{en.date().isoformat()})"
                touched: List[date] = []
                for d, part in per_day:
                    _apply_progress_minutes(
                        db,
                        job=job,
                        minutes_delta=part,
                        actor=actor,
                        session=session,
                        work_date=d,
                        entry_type=entry_type,
                        reason=split_note,
                        approved_by_id=approved_by_id,
                    )
                    touched.append(d)
                return touched

    eff_date = today
    eff_reason = reason
    if minutes_delta > 1440 and not is_corr:
        eff_reason = (
            f"{reason + ' — ' if reason else ''}"
            f"Multi-day manual hours attributed to {eff_date.isoformat()} without date range (adjust in Execution History if worked across multiple days)"
        )
    _apply_progress_minutes(
        db,
        job=job,
        minutes_delta=minutes_delta,
        actor=actor,
        session=session,
        work_date=eff_date,
        entry_type=entry_type,
        reason=eff_reason,
        approved_by_id=approved_by_id,
    )
    return [eff_date]


def _apply_progress_minutes(
    db: Session,
    *,
    job: ToolJob,
    minutes_delta: int,
    actor: WorkspaceActor,
    session: Optional[JobExecutionSession],
    work_date: date,
    entry_type: str = "PROGRESS",
    reason: Optional[str] = None,
    approved_by_id: Optional[int] = None,
) -> JobProgressEntry:
    if minutes_delta == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Hours delta must be non-zero")
    if minutes_delta < 0 and entry_type != "CORRECTION":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Completed machining hours cannot be reduced outside an authorized correction.",
        )

    new_completed = job.completed_minutes + minutes_delta
    if new_completed < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Corrected completed hours cannot become negative.",
        )

    job.completed_minutes = new_completed
    job.remaining_minutes = compute_remaining_minutes(job.required_minutes, new_completed)
    overrun = compute_overrun_minutes(job.required_minutes, new_completed)
    was_overrun = job.is_overrun
    job.is_overrun = overrun > 0
    job.overrun_minutes = overrun

    if session is not None:
        session.actual_machining_minutes = max(0, session.actual_machining_minutes + minutes_delta)

    entry = JobProgressEntry(
        job_id=job.id,
        session_id=session.id if session else None,
        machine_id=job.assigned_machine_id,
        recorded_by_id=actor.id,
        approved_by_id=approved_by_id,
        entry_type=entry_type,
        minutes_delta=minutes_delta,
        cumulative_completed_minutes=new_completed,
        work_date=work_date,
        reason=reason,
    )
    db.add(entry)

    if job.is_overrun and not was_overrun:
        create_notification(
            db,
            category="JOB_OVERRUN",
            severity="WARNING",
            title=f"Hour Overrun on {job.job_number}",
            message=f"{job.tool_name} exceeded required {minutes_to_hours(job.required_minutes)}h (actual {minutes_to_hours(new_completed)}h).",
            target_role="PLANNER",
            entity_type="tool_job",
            entity_id=job.id,
        )
    return entry


def start_job(
    db: Session,
    *,
    job_id: int,
    machine_id: Optional[int],
    actor: WorkspaceActor,
    setup_hours: float = 0.0,
    notes: Optional[str] = None,
) -> JobExecutionSession:
    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")

    if job.status == "PAUSED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Paused job must be resumed with explicit operator confirmation via the resume endpoint.",
        )
    if job.status not in ("PENDING", "SCHEDULED"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot start job in status {job.status}")
    if job.required_minutes <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job {job.job_number} is incomplete. Enter Required Hours (> 0) before starting.",
        )

    target_machine_id = machine_id or job.assigned_machine_id
    if not target_machine_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A machine must be assigned before starting")

    machine = _lock_machine(db, target_machine_id)
    if machine.operational_status in ("MAINTENANCE", "BREAKDOWN", "OFFLINE"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Machine {machine.machine_code} is currently {machine.operational_status} and cannot start work.",
        )
    _validate_machine_compatibility(db, job, machine)

    existing_job_session = _active_session_for_job(db, job.id)
    if existing_job_session:
        other_m = db.get(Machine, existing_job_session.machine_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Job {job.job_number} already has an active running session on {other_m.machine_code if other_m else existing_job_session.machine_id}.",
        )

    existing_session = _active_session_for_machine(db, machine.id)
    if existing_session:
        active_job = db.get(ToolJob, existing_session.job_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Machine {machine.machine_code} already has running job {active_job.job_number if active_job else existing_session.job_id}. Pause or complete it first.",
        )

    now = _now()
    prev_status = job.status
    setup_mins = hours_to_minutes(setup_hours) if setup_hours > 0 else job.setup_minutes

    job.assigned_machine_id = machine.id
    job.assigned_operator_id = actor.id
    job.status = "RUNNING"
    job.actual_start_at = job.actual_start_at or now
    job.awaiting_resume = False
    machine.operational_status = "RUNNING"

    session = JobExecutionSession(
        job_id=job.id,
        machine_id=machine.id,
        operator_id=actor.id,
        started_at=now,
        setup_minutes=setup_mins,
        session_status="ACTIVE",
        notes=notes,
    )
    db.add(session)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Machine {machine.machine_code} already has an active running session. Pause or complete it first.",
        )

    _ensure_in_queue(db, machine.id, job.id, front=True)
    _record_status_change(db, job, prev_status, "RUNNING", actor.id, notes or "Job started")

    est_end = now + timedelta(minutes=max(1, job.remaining_minutes + setup_mins))
    seg_order = (
        db.scalar(
            select(func.coalesce(func.max(JobScheduleSegment.segment_order), 0)).where(
                JobScheduleSegment.job_id == job.id
            )
        )
        or 0
    ) + 1
    db.add(
        JobScheduleSegment(
            job_id=job.id,
            machine_id=machine.id,
            segment_type="EXECUTION",
            segment_order=seg_order,
            start_at=now,
            end_at=est_end,
            planned_minutes=job.remaining_minutes,
            is_actual=True,
            notes="Active execution session",
        )
    )

    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_START",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"status": prev_status, "machine_id": job.assigned_machine_id},
        updated_values={"status": "RUNNING", "machine_id": machine.id, "session_id": session.id},
    )
    emit_realtime_event(
        db,
        event_type="job.started",
        entity_type="tool_job",
        entity_id=job.id,
        payload={"job_id": job.id, "machine_id": machine.id, "status": "RUNNING"},
    )
    _enqueue_for_date(db, _local_today(get_settings().COMPANY_TIMEZONE), "job_started", actor.id)
    rebalance_machine_schedule(db, machine_id=machine.id, actor=actor, trigger_reason="job_started", commit=False)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Machine {machine.machine_code} already has an active running session. Pause or complete it first.",
        )
    db.refresh(session)
    return session


def update_job_progress(
    db: Session,
    *,
    job_id: int,
    hours_delta: float,
    actor: WorkspaceActor,
    work_date: Optional[date] = None,
    work_date_start: Optional[date] = None,
    work_date_end: Optional[date] = None,
    is_correction: bool = False,
    reason: Optional[str] = None,
) -> ToolJob:
    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")

    if is_correction:
        if not reason or not reason.strip():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Correction reason is required")
    else:
        if job.status != "RUNNING":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Progress can only be entered for a RUNNING job (current status: {job.status})",
            )

    if job.assigned_machine_id:
        _lock_machine(db, job.assigned_machine_id)

    active_session = db.scalar(
        select(JobExecutionSession).where(
            JobExecutionSession.job_id == job.id,
            JobExecutionSession.session_status == "ACTIVE",
        )
    )
    prev_completed = job.completed_minutes
    prev_remaining = job.remaining_minutes
    minutes_delta = hours_to_minutes(hours_delta)
    eff_date = _local_today(get_settings().COMPANY_TIMEZONE)

    touched_work_dates = _distribute_progress_over_dates(
        db,
        job=job,
        minutes_delta=minutes_delta,
        actor=actor,
        session=active_session,
        work_date=work_date,
        work_date_start=work_date_start,
        work_date_end=work_date_end,
        entry_type="CORRECTION" if is_correction else "PROGRESS",
        reason=reason,
        approved_by_id=actor.id if is_correction else None,
    )

    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_PROGRESS_CORRECTION" if is_correction else "JOB_PROGRESS_UPDATE",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"completed_minutes": prev_completed, "remaining_minutes": prev_remaining},
        updated_values={
            "completed_minutes": job.completed_minutes,
            "remaining_minutes": job.remaining_minutes,
            "work_dates": [d.isoformat() for d in touched_work_dates],
        },
        reason=reason,
    )
    emit_realtime_event(
        db,
        event_type="job.progress_updated",
        entity_type="tool_job",
        entity_id=job.id,
        payload={
            "job_id": job.id,
            "machine_id": job.assigned_machine_id,
            "completed_hours": minutes_to_hours(job.completed_minutes),
            "remaining_hours": minutes_to_hours(job.remaining_minutes),
        },
    )
    for wd in sorted(set(touched_work_dates)):
        _enqueue_for_date(db, wd, "job_progress_updated", actor.id)
    if job.assigned_machine_id:
        rebalance_machine_schedule(
            db,
            machine_id=job.assigned_machine_id,
            actor=actor,
            anchor_date=eff_date,
            trigger_reason="job_progress_updated",
            commit=False,
        )
    db.commit()
    db.refresh(job)
    return job


def reattribute_progress_entry(
    db: Session,
    *,
    job_id: int,
    entry_id: int,
    actor: WorkspaceActor,
    work_date: Optional[date] = None,
    work_date_start: Optional[date] = None,
    work_date_end: Optional[date] = None,
    reason: Optional[str] = None,
) -> ToolJob:
    """Re-attribute an existing progress entry's work_date or split it across historical dates without altering total hours."""
    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    entry = db.get(JobProgressEntry, entry_id)
    if not entry or entry.job_id != job.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Progress entry not found")
    if entry.minutes_delta == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot reattribute a zero-minute entry")

    tz_name = get_settings().COMPANY_TIMEZONE
    old_date = entry.work_date
    total_mins = entry.minutes_delta
    if work_date_start and work_date_end:
        if work_date_end < work_date_start:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="End date cannot be earlier than start date.")
        total_days = (work_date_end - work_date_start).days + 1
        if total_days > 90:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Date range limited to 90 days.")
        dates_in_range = [work_date_start + timedelta(days=i) for i in range(total_days)]
        weights: List[int] = []
        machine = db.get(Machine, entry.machine_id or job.assigned_machine_id)
        if machine:
            for d in dates_in_range:
                avail, _, _ = get_machine_daily_capacity_info(db, machine, d, tz_name)
                weights.append(max(0, avail))
        if sum(weights) <= 0:
            weights = [1 for _ in dates_in_range]
        total_w = sum(weights)
        sign = 1 if total_mins >= 0 else -1
        abs_total = abs(total_mins)
        splits: List[Tuple[date, int]] = []
        acc = 0
        for d, w in zip(dates_in_range, weights):
            part = int((abs_total * w) // total_w) if w > 0 else 0
            splits.append((d, part))
            acc += part
        rem = abs_total - acc
        for idx, (d, w) in enumerate(zip(dates_in_range, weights)):
            if rem <= 0:
                break
            if w > 0:
                splits[idx] = (d, splits[idx][1] + 1)
                rem -= 1
        splits = [(d, sign * p) for d, p in splits if p > 0]
    elif work_date is not None:
        splits = [(work_date, total_mins)]
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide work_date or work_date_start and work_date_end.")

    if not splits:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No valid dates found to attribute hours.")

    base_cumul = entry.cumulative_completed_minutes - entry.minutes_delta
    first_d, first_m = splits[0]
    note_txt = reason.strip() if reason and reason.strip() else f"Date attribution updated from {old_date.isoformat()}"
    entry.work_date = first_d
    entry.minutes_delta = first_m
    entry.cumulative_completed_minutes = base_cumul + first_m
    entry.reason = f"{note_txt} ({first_d.isoformat()})"
    cur_cumul = entry.cumulative_completed_minutes

    for extra_d, extra_m in splits[1:]:
        cur_cumul += extra_m
        db.add(
            JobProgressEntry(
                job_id=entry.job_id,
                session_id=entry.session_id,
                machine_id=entry.machine_id,
                recorded_by_id=actor.id,
                approved_by_id=actor.id,
                entry_type=entry.entry_type,
                minutes_delta=extra_m,
                cumulative_completed_minutes=cur_cumul,
                work_date=extra_d,
                reason=f"{note_txt} ({work_date_start.isoformat() if work_date_start else extra_d.isoformat()}..{work_date_end.isoformat() if work_date_end else extra_d.isoformat()})",
            )
        )

    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_PROGRESS_REATTRIBUTE",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"entry_id": entry_id, "work_date": old_date.isoformat()},
        updated_values={"splits": [{"date": d.isoformat(), "minutes": m} for d, m in splits]},
        reason=note_txt,
    )
    emit_realtime_event(db, event_type="job.progress_updated", entity_type="tool_job", entity_id=job.id, payload={"job_id": job.id})
    for d, _ in [(old_date, 0)] + splits:
        _enqueue_for_date(db, d, "progress_date_reattributed", actor.id)
    db.commit()
    db.refresh(job)
    return job


def revise_job_estimate(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    additional_remaining_hours: Optional[float] = None,
    revised_required_hours: Optional[float] = None,
    reason: str,
) -> ToolJob:
    """Revise estimated work on a job without erasing completed actual hours or losing audit trail of original estimate."""
    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if job.status in ("COMPLETED", "CANCELLED"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot revise estimate for {job.status} job.")

    prev_req = job.required_minutes
    prev_rem = job.remaining_minutes
    if additional_remaining_hours is not None:
        add_mins = hours_to_minutes(additional_remaining_hours)
        new_req = max(prev_req, job.completed_minutes) + add_mins
    elif revised_required_hours is not None:
        new_req = hours_to_minutes(revised_required_hours)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide additional_remaining_hours or revised_required_hours.")

    if new_req <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Revised estimate must be positive.")

    job.required_minutes = new_req
    job.remaining_minutes = compute_remaining_minutes(new_req, job.completed_minutes)
    overrun = compute_overrun_minutes(new_req, job.completed_minutes)
    job.overrun_minutes = overrun
    job.is_overrun = overrun > 0

    _record_status_change(
        db,
        job,
        job.status,
        job.status,
        actor.id,
        f"Estimate revised: {minutes_to_hours(prev_req)}h -> {minutes_to_hours(new_req)}h ({reason.strip()})",
    )
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_ESTIMATE_REVISE",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"required_minutes": prev_req, "remaining_minutes": prev_rem},
        updated_values={"required_minutes": job.required_minutes, "remaining_minutes": job.remaining_minutes},
        reason=reason.strip(),
    )
    today = _local_today(get_settings().COMPANY_TIMEZONE)
    _enqueue_for_date(db, today, "job_estimate_revised", actor.id)
    emit_realtime_event(db, event_type="job.updated", entity_type="tool_job", entity_id=job.id, payload={"job_id": job.id})
    if job.assigned_machine_id:
        rebalance_machine_schedule(
            db,
            machine_id=job.assigned_machine_id,
            actor=actor,
            anchor_date=today,
            trigger_reason="job_estimate_revised",
            commit=False,
        )
    db.commit()
    db.refresh(job)
    return job


def pause_job(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    pause_reason: str,
    safe_stop_confirmed: bool,
    hours_completed_delta: float = 0.0,
    work_date: Optional[date] = None,
    work_date_start: Optional[date] = None,
    work_date_end: Optional[date] = None,
    interruption_type: str = "MANUAL_PAUSE",
) -> JobInterruption:
    if not safe_stop_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Operator safe-stop confirmation is required before pausing a machining job.",
        )
    if not pause_reason or not pause_reason.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pause reason is required.")

    job = _lock_job(db, job_id)
    if job.status != "RUNNING":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Only a RUNNING job can be paused (current: {job.status})")
    if not job.assigned_machine_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Job has no assigned machine")

    machine = _lock_machine(db, job.assigned_machine_id)
    active_session = db.scalar(
        select(JobExecutionSession).where(
            JobExecutionSession.job_id == job.id,
            JobExecutionSession.machine_id == machine.id,
            JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
        )
    )
    now = _now()
    eff_date = _local_today(get_settings().COMPANY_TIMEZONE)
    touched_dates = [eff_date]

    if hours_completed_delta > 0:
        touched_dates = _distribute_progress_over_dates(
            db,
            job=job,
            minutes_delta=hours_to_minutes(hours_completed_delta),
            actor=actor,
            session=active_session,
            work_date=work_date,
            work_date_start=work_date_start,
            work_date_end=work_date_end,
            reason=f"Progress recorded on pause: {pause_reason}",
        )

    if active_session:
        active_session.session_status = "PAUSED"
        active_session.stopped_at = now
        active_session.elapsed_seconds = _compute_elapsed_seconds(active_session.started_at, now)
        active_session.pause_reason = pause_reason
        active_session.safe_stop_confirmed = True

    job.status = "PAUSED"
    job.awaiting_resume = True
    machine.operational_status = "IDLE"

    interruption = JobInterruption(
        machine_id=machine.id,
        interrupted_job_id=job.id,
        interrupted_session_id=active_session.id if active_session else None,
        interruption_type=interruption_type,
        reason=pause_reason,
        pre_pause_completed_minutes=job.completed_minutes,
        pre_pause_remaining_minutes=job.remaining_minutes,
        safe_stop_confirmed=True,
        interrupted_at=now,
        initiated_by_id=actor.id,
    )
    db.add(interruption)
    db.flush()

    # Close or trim active EXECUTION segment at pause time
    active_seg = db.scalar(
        select(JobScheduleSegment)
        .where(
            JobScheduleSegment.job_id == job.id,
            JobScheduleSegment.machine_id == machine.id,
            JobScheduleSegment.is_actual.is_(True),
        )
        .order_by(JobScheduleSegment.id.desc())
    )
    if active_seg:
        active_seg.end_at = now
        active_seg.actual_minutes = active_session.actual_machining_minutes if active_session else active_seg.actual_minutes
        active_seg.segment_type = "PAUSED"
        active_seg.notes = f"Paused: {pause_reason}"

    _record_status_change(db, job, "RUNNING", "PAUSED", actor.id, pause_reason)
    create_notification(
        db,
        category="JOB_PAUSED",
        severity="WARNING",
        title=f"Job {job.job_number} Paused on {machine.machine_code}",
        message=f"{job.tool_name} paused ({minutes_to_hours(job.completed_minutes)}h done, {minutes_to_hours(job.remaining_minutes)}h remaining). Reason: {pause_reason}",
        target_role="SUPERVISOR",
        entity_type="tool_job",
        entity_id=job.id,
    )
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_PAUSE",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"status": "RUNNING"},
        updated_values={
            "status": "PAUSED",
            "completed_minutes": job.completed_minutes,
            "remaining_minutes": job.remaining_minutes,
        },
        reason=pause_reason,
    )
    emit_realtime_event(
        db,
        event_type="job.paused",
        entity_type="tool_job",
        entity_id=job.id,
        payload={"job_id": job.id, "machine_id": machine.id, "status": "PAUSED"},
    )
    _normalize_machine_queue_positions(db, machine.id)
    for wd in sorted(set(touched_dates) | {eff_date}):
        _enqueue_for_date(db, wd, "job_paused", actor.id)
    rebalance_machine_schedule(
        db,
        machine_id=machine.id,
        actor=actor,
        anchor_date=eff_date,
        trigger_reason="job_paused",
        commit=False,
    )
    db.commit()
    db.refresh(interruption)
    return interruption


def resume_job(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    operator_confirmed: bool,
    notes: Optional[str] = None,
) -> JobExecutionSession:
    with _JOB_STATE_LOCK:
        return _resume_job_impl(
            db,
            job_id=job_id,
            actor=actor,
            operator_confirmed=operator_confirmed,
            notes=notes,
        )


def _resume_job_impl(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    operator_confirmed: bool,
    notes: Optional[str] = None,
) -> JobExecutionSession:
    if not operator_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit operator confirmation is required before resuming a paused job.",
        )

    job = _lock_job(db, job_id)
    if job.status != "PAUSED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Only a PAUSED job can be resumed (current: {job.status})")
    if job.required_minutes <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job {job.job_number} is incomplete. Enter Required Hours (> 0) before resuming.",
        )
    if not job.assigned_machine_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Job has no assigned machine")

    machine = _lock_machine(db, job.assigned_machine_id)
    db.refresh(job)
    if job.status != "PAUSED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Only a PAUSED job can be resumed (current: {job.status})")
    if machine.operational_status in ("MAINTENANCE", "BREAKDOWN", "OFFLINE"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Machine {machine.machine_code} is {machine.operational_status} and cannot resume work.",
        )

    existing_job_session = _active_session_for_job(db, job.id)
    if existing_job_session:
        other_m = db.get(Machine, existing_job_session.machine_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Job {job.job_number} already has an active session on {other_m.machine_code if other_m else existing_job_session.machine_id}.",
        )

    blocking_urgent = _blocking_urgent_job_on_machine(db, machine.id, job)
    if blocking_urgent:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot resume paused job {job.job_number} while urgent job {blocking_urgent.job_number} "
                f"({blocking_urgent.tool_name}) is {blocking_urgent.status} on {machine.machine_code}. "
                "Complete or cancel the urgent job first."
            ),
        )

    existing_session = _active_session_for_machine(db, machine.id)
    if existing_session:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Machine {machine.machine_code} already has an active session (job ID {existing_session.job_id}).",
        )

    now = _now()
    # Preserve completed_minutes and remaining_minutes strictly!
    job.status = "RUNNING"
    job.awaiting_resume = False
    job.assigned_operator_id = actor.id
    machine.operational_status = "RUNNING"

    session = JobExecutionSession(
        job_id=job.id,
        machine_id=machine.id,
        operator_id=actor.id,
        started_at=now,
        session_status="ACTIVE",
        notes=notes or "Resumed paused job",
    )
    db.add(session)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Machine {machine.machine_code} already has an active session.",
        )

    open_interruption = db.scalar(
        select(JobInterruption)
        .where(
            JobInterruption.interrupted_job_id == job.id,
            JobInterruption.resumed_at.is_(None),
        )
        .order_by(JobInterruption.id.desc())
    )
    if open_interruption:
        open_interruption.resumed_at = now

    seg_order = (
        db.scalar(
            select(func.coalesce(func.max(JobScheduleSegment.segment_order), 0)).where(
                JobScheduleSegment.job_id == job.id
            )
        )
        or 0
    ) + 1
    db.add(
        JobScheduleSegment(
            job_id=job.id,
            machine_id=machine.id,
            segment_type="EXECUTION",
            segment_order=seg_order,
            start_at=now,
            end_at=now + timedelta(minutes=max(1, job.remaining_minutes)),
            planned_minutes=job.remaining_minutes,
            is_actual=True,
            notes="Resumed work segment",
        )
    )

    _record_status_change(db, job, "PAUSED", "RUNNING", actor.id, notes or "Resumed with preserved progress")
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_RESUME",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"status": "PAUSED"},
        updated_values={
            "status": "RUNNING",
            "preserved_completed_minutes": job.completed_minutes,
            "remaining_minutes": job.remaining_minutes,
            "session_id": session.id,
        },
        reason=notes,
    )
    emit_realtime_event(
        db,
        event_type="job.resumed",
        entity_type="tool_job",
        entity_id=job.id,
        payload={"job_id": job.id, "machine_id": machine.id, "status": "RUNNING"},
    )
    _ensure_in_queue(db, machine.id, job.id, front=True)
    _enqueue_for_date(db, _local_today(get_settings().COMPANY_TIMEZONE), "job_resumed", actor.id)
    rebalance_machine_schedule(db, machine_id=machine.id, actor=actor, trigger_reason="job_resumed", commit=False)
    db.commit()
    db.refresh(session)
    return session


def complete_job(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    final_hours_delta: float = 0.0,
    work_date: Optional[date] = None,
    work_date_start: Optional[date] = None,
    work_date_end: Optional[date] = None,
    physical_readiness_confirmed: bool = False,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    with _JOB_STATE_LOCK:
        return _complete_job_impl(
            db,
            job_id=job_id,
            actor=actor,
            final_hours_delta=final_hours_delta,
            work_date=work_date,
            work_date_start=work_date_start,
            work_date_end=work_date_end,
            physical_readiness_confirmed=physical_readiness_confirmed,
            notes=notes,
        )


def _complete_job_impl(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    final_hours_delta: float = 0.0,
    work_date: Optional[date] = None,
    work_date_start: Optional[date] = None,
    work_date_end: Optional[date] = None,
    physical_readiness_confirmed: bool = False,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    job = _lock_job(db, job_id)
    if job.status not in ("RUNNING", "PAUSED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only RUNNING or PAUSED jobs can be completed (current: {job.status})",
        )

    machine = _lock_machine(db, job.assigned_machine_id) if job.assigned_machine_id else None
    db.refresh(job)
    if job.status not in ("RUNNING", "PAUSED"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Job {job.job_number} is already {job.status}. Duplicate completion ignored.",
        )

    now = _now()
    eff_date = _local_today(get_settings().COMPANY_TIMEZONE)
    touched_dates = [eff_date]

    active_session = db.scalar(
        select(JobExecutionSession).where(
            JobExecutionSession.job_id == job.id,
            JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
        )
    )
    if final_hours_delta > 0:
        touched_dates = _distribute_progress_over_dates(
            db,
            job=job,
            minutes_delta=hours_to_minutes(final_hours_delta),
            actor=actor,
            session=active_session,
            work_date=work_date,
            work_date_start=work_date_start,
            work_date_end=work_date_end,
            reason=notes or "Completion progress",
        )

    if active_session:
        active_session.session_status = "COMPLETED"
        active_session.stopped_at = now
        active_session.elapsed_seconds = _compute_elapsed_seconds(active_session.started_at, now)

    prev_status = job.status
    job.status = "COMPLETED"
    job.actual_completion_at = now
    job.awaiting_resume = False

    if machine:
        # Remove completed job from ALL machine queues and renormalize
        for q_item in db.scalars(select(MachineJobQueue).where(MachineJobQueue.job_id == job.id)).all():
            db.delete(q_item)
        db.flush()
        _normalize_machine_queue_positions(db, machine.id)
        if not _active_session_for_machine(db, machine.id):
            machine.operational_status = "IDLE"

    # Check if completing this job frees up an interrupted paused job to resume next
    offered_resume_job: Optional[ToolJob] = None
    auto_resumed_job: Optional[ToolJob] = None
    resumed_session: Optional[JobExecutionSession] = None
    interruption = db.scalar(
        select(JobInterruption)
        .where(
            JobInterruption.interrupting_job_id == job.id,
            JobInterruption.resumed_at.is_(None),
        )
        .order_by(JobInterruption.id.desc())
    )
    if interruption and machine:
        interrupted_job = _lock_job(db, interruption.interrupted_job_id)
        blocking_other = _blocking_urgent_job_on_machine(db, machine.id, interrupted_job)
        eligible_for_resume = (
            interrupted_job.status == "PAUSED"
            and interrupted_job.assigned_machine_id == machine.id
            and blocking_other is None
            and machine.operational_status not in ("MAINTENANCE", "BREAKDOWN", "OFFLINE")
            and _active_session_for_machine(db, machine.id) is None
            and _active_session_for_job(db, interrupted_job.id) is None
        )
        if eligible_for_resume:
            interrupted_job.awaiting_resume = True
            _ensure_in_queue(db, machine.id, interrupted_job.id, front=True)
            offered_resume_job = interrupted_job

            if physical_readiness_confirmed:
                interrupted_job.status = "RUNNING"
                interrupted_job.awaiting_resume = False
                interrupted_job.assigned_operator_id = actor.id
                machine.operational_status = "RUNNING"
                interruption.resumed_at = now
                resumed_session = JobExecutionSession(
                    job_id=interrupted_job.id,
                    machine_id=machine.id,
                    operator_id=actor.id,
                    started_at=now,
                    session_status="ACTIVE",
                    notes=f"Auto-resumed after urgent job {job.job_number} completion",
                )
                db.add(resumed_session)
                db.flush()
                seg_order = (
                    db.scalar(
                        select(func.coalesce(func.max(JobScheduleSegment.segment_order), 0)).where(
                            JobScheduleSegment.job_id == interrupted_job.id
                        )
                    )
                    or 0
                ) + 1
                db.add(
                    JobScheduleSegment(
                        job_id=interrupted_job.id,
                        machine_id=machine.id,
                        segment_type="EXECUTION",
                        segment_order=seg_order,
                        start_at=now,
                        end_at=now + timedelta(minutes=max(1, interrupted_job.remaining_minutes)),
                        planned_minutes=interrupted_job.remaining_minutes,
                        is_actual=True,
                        notes=f"Auto-resumed after urgent {job.job_number}",
                    )
                )
                _record_status_change(
                    db,
                    interrupted_job,
                    "PAUSED",
                    "RUNNING",
                    actor.id,
                    f"Auto-resumed after urgent job {job.job_number} completed",
                )
                record_audit(
                    db,
                    actor_user_id=actor.id,
                    actor_username=actor.username,
                    action="JOB_AUTO_RESUME",
                    entity_type="tool_job",
                    entity_id=interrupted_job.id,
                    previous_values={"status": "PAUSED"},
                    updated_values={
                        "status": "RUNNING",
                        "preserved_completed_minutes": interrupted_job.completed_minutes,
                        "remaining_minutes": interrupted_job.remaining_minutes,
                        "session_id": resumed_session.id,
                        "after_urgent_job_id": job.id,
                    },
                    reason=f"Urgent job {job.job_number} completed with physical readiness confirmed",
                )
                create_notification(
                    db,
                    category="JOB_AUTO_RESUMED",
                    severity="INFO",
                    title=f"Auto-Resumed {interrupted_job.job_number}",
                    message=(
                        f"Urgent job {job.job_number} completed. Interrupted job {interrupted_job.tool_name} "
                        f"({minutes_to_hours(interrupted_job.remaining_minutes)}h remaining) automatically resumed."
                    ),
                    target_role="OPERATOR",
                    entity_type="tool_job",
                    entity_id=interrupted_job.id,
                )
                emit_realtime_event(
                    db,
                    event_type="job.resumed",
                    entity_type="tool_job",
                    entity_id=interrupted_job.id,
                    payload={"job_id": interrupted_job.id, "machine_id": machine.id, "status": "RUNNING", "auto_resumed": True},
                )
                _ensure_in_queue(db, machine.id, interrupted_job.id, front=True)
                auto_resumed_job = interrupted_job
            else:
                create_notification(
                    db,
                    category="AWAITING_RESUME",
                    severity="INFO",
                    title=f"Ready to Resume {interrupted_job.job_number}",
                    message=f"Urgent job {job.job_number} completed. {interrupted_job.tool_name} ({minutes_to_hours(interrupted_job.remaining_minutes)}h remaining) is next in queue awaiting readiness confirmation.",
                    target_role="OPERATOR",
                    entity_type="tool_job",
                    entity_id=interrupted_job.id,
                )

    _record_status_change(db, job, prev_status, "COMPLETED", actor.id, notes or "Job completed")
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_COMPLETE",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"status": prev_status},
        updated_values={
            "status": "COMPLETED",
            "completed_minutes": job.completed_minutes,
            "remaining_minutes": job.remaining_minutes,
            "auto_resumed_job_id": auto_resumed_job.id if auto_resumed_job else None,
        },
        reason=notes,
    )
    emit_realtime_event(
        db,
        event_type="job.completed",
        entity_type="tool_job",
        entity_id=job.id,
        payload={
            "job_id": job.id,
            "machine_id": job.assigned_machine_id,
            "offered_resume_job_id": offered_resume_job.id if offered_resume_job else None,
            "auto_resumed_job_id": auto_resumed_job.id if auto_resumed_job else None,
        },
    )
    for wd in sorted(set(touched_dates) | {eff_date}):
        _enqueue_for_date(db, wd, "job_completed", actor.id)
    if machine:
        rebalance_machine_schedule(
            db,
            machine_id=machine.id,
            actor=actor,
            anchor_date=eff_date,
            trigger_reason="job_completed",
            commit=False,
        )
    else:
        _clear_future_job_allocations(db, job=job, from_date=eff_date, include_locked=True)
    db.commit()
    db.refresh(job)
    return {
        "completed_job": job,
        "offered_resume_job": offered_resume_job,
        "auto_resumed_job": auto_resumed_job,
        "resumed_session_id": resumed_session.id if resumed_session else None,
    }


def _build_reschedule_preview(
    db: Session,
    *,
    machine: Machine,
    urgent_duration_minutes: int,
    setup_minutes: int,
    running_job: Optional[ToolJob],
    running_job_remaining_after_delta: Optional[int],
) -> Dict[str, Any]:
    total_shift_minutes = urgent_duration_minutes + setup_minutes
    now = _now()
    urgent_start = now
    urgent_end = now + timedelta(minutes=total_shift_minutes)

    impacted_jobs: List[Dict[str, Any]] = []
    warnings: List[str] = []

    if running_job and running_job_remaining_after_delta is not None:
        new_est_completion = urgent_end + timedelta(minutes=running_job_remaining_after_delta)
        dl = (
            running_job.delivery_deadline
            if (running_job.delivery_deadline and running_job.delivery_deadline.tzinfo)
            else (running_job.delivery_deadline.replace(tzinfo=timezone.utc) if running_job.delivery_deadline else None)
        )
        if dl and new_est_completion > dl:
            warnings.append(
                f"Interrupted job {running_job.job_number} estimated completion ({new_est_completion.isoformat()}) exceeds deadline ({dl.isoformat()})."
            )
        impacted_jobs.append(
            {
                "job_id": running_job.id,
                "job_number": running_job.job_number,
                "tool_name": running_job.tool_name,
                "action": "PAUSE_AND_RESUME_AFTER_URGENT",
                "remaining_hours": minutes_to_hours(running_job_remaining_after_delta),
                "previous_estimated_completion": running_job.planned_completion_at.isoformat()
                if running_job.planned_completion_at
                else None,
                "new_estimated_completion": new_est_completion.isoformat(),
            }
        )

    queued = db.scalars(
        select(MachineJobQueue)
        .where(MachineJobQueue.machine_id == machine.id)
        .order_by(MachineJobQueue.queue_position)
    ).all()

    cursor = urgent_end + timedelta(minutes=running_job_remaining_after_delta or 0)
    for q in queued:
        if running_job and q.job_id == running_job.id:
            continue
        qjob = db.get(ToolJob, q.job_id)
        if not qjob or qjob.status in ("COMPLETED", "CANCELLED"):
            continue
        new_start = cursor
        new_end = cursor + timedelta(minutes=qjob.remaining_minutes + qjob.setup_minutes)
        cursor = new_end
        q_dl = (
            qjob.delivery_deadline
            if (qjob.delivery_deadline and qjob.delivery_deadline.tzinfo)
            else (qjob.delivery_deadline.replace(tzinfo=timezone.utc) if qjob.delivery_deadline else None)
        )
        if q_dl and new_end > q_dl:
            warnings.append(
                f"Queued job {qjob.job_number} estimated completion ({new_end.isoformat()}) exceeds deadline ({q_dl.isoformat()})."
            )
        impacted_jobs.append(
            {
                "job_id": qjob.id,
                "job_number": qjob.job_number,
                "tool_name": qjob.tool_name,
                "action": "SHIFT_QUEUE",
                "remaining_hours": minutes_to_hours(qjob.remaining_minutes),
                "previous_estimated_completion": qjob.planned_completion_at.isoformat()
                if qjob.planned_completion_at
                else None,
                "new_estimated_completion": new_end.isoformat(),
            }
        )

    eff_date = _local_today(get_settings().COMPANY_TIMEZONE)
    avail, _, _ = get_machine_daily_capacity_info(db, machine, eff_date)
    planned = get_machine_daily_planned_minutes(db, machine.id, eff_date)
    if planned + total_shift_minutes > avail:
        warnings.append(
            f"Today's load on {machine.machine_code} with urgent job ({minutes_to_hours(planned + total_shift_minutes)}h) exceeds daily available capacity ({minutes_to_hours(avail)}h)."
        )

    # Recalculated date-wise capacity impact for next 7 days on target machine
    date_wise_impact: List[Dict[str, Any]] = []
    remaining_to_absorb = total_shift_minutes
    for offset in range(7):
        d = eff_date + timedelta(days=offset)
        d_avail, _, _ = get_machine_daily_capacity_info(db, machine, d)
        d_planned = get_machine_daily_planned_minutes(db, machine.id, d)
        d_free = max(0, d_avail - d_planned)
        added = min(remaining_to_absorb, d_free) if d_free > 0 else 0
        if offset == 0 and remaining_to_absorb > d_free and d_avail > 0:
            # Show day-0 overload if remaining exceeds today's free capacity
            added = remaining_to_absorb
        remaining_to_absorb = max(0, remaining_to_absorb - added)
        after_planned = d_planned + added
        date_wise_impact.append(
            {
                "date": d.isoformat(),
                "net_capacity_hours": minutes_to_hours(d_avail),
                "before_allocated_hours": minutes_to_hours(d_planned),
                "after_allocated_hours": minutes_to_hours(after_planned),
                "after_unallocated_hours": minutes_to_hours(d_avail - after_planned),
                "is_overload": after_planned > d_avail,
            }
        )

    # Suggest alternative compatible machines (same category, active, not under breakdown/maintenance)
    alt_machines = db.scalars(
        select(Machine).where(
            Machine.company_id == machine.company_id,
            Machine.id != machine.id,
            Machine.is_active.is_(True),
            Machine.category_id == machine.category_id,
            Machine.operational_status.notin_(["MAINTENANCE", "BREAKDOWN", "OFFLINE"]),
        )
    ).all()
    alternatives: List[Dict[str, Any]] = []
    for alt in alt_machines:
        alt_avail, _, _ = get_machine_daily_capacity_info(db, alt, eff_date)
        alt_planned = get_machine_daily_planned_minutes(db, alt.id, eff_date)
        alt_free = alt_avail - alt_planned
        alt_active = _active_session_for_machine(db, alt.id) is not None
        alternatives.append(
            {
                "machine_id": alt.id,
                "machine_code": alt.machine_code,
                "machine_name": alt.machine_name,
                "operational_status": alt.operational_status,
                "has_active_job": alt_active,
                "today_unallocated_hours": minutes_to_hours(alt_free),
                "can_fit_today_without_overload": alt_free >= total_shift_minutes,
            }
        )
    alternatives.sort(key=lambda a: (1 if a["has_active_job"] else 0, -a["today_unallocated_hours"]))

    affected_delivery_dates = [
        {
            "job_id": item["job_id"],
            "job_number": item["job_number"],
            "tool_name": item["tool_name"],
            "previous_estimated_completion": item["previous_estimated_completion"],
            "new_estimated_completion": item["new_estimated_completion"],
        }
        for item in impacted_jobs
    ]

    return {
        "machine_id": machine.id,
        "machine_code": machine.machine_code,
        "machine_name": machine.machine_name,
        "additional_capacity_required_hours": minutes_to_hours(total_shift_minutes),
        "urgent_setup_hours": minutes_to_hours(setup_minutes),
        "urgent_duration_hours": minutes_to_hours(urgent_duration_minutes),
        "urgent_estimated_start": urgent_start.isoformat(),
        "urgent_estimated_completion": urgent_end.isoformat(),
        "impacted_jobs": impacted_jobs,
        "affected_delivery_dates": affected_delivery_dates,
        "date_wise_impact": date_wise_impact,
        "alternative_compatible_machines": alternatives,
        "warnings": warnings,
    }


def insert_urgent_job(
    db: Session,
    *,
    machine_id: int,
    actor: WorkspaceActor,
    existing_job_id: Optional[int],
    job_number: Optional[str],
    serial_number: Optional[str],
    tool_name: Optional[str],
    tool_number: Optional[str],
    operation_type: str,
    required_hours: Optional[float],
    setup_hours: float,
    reason: str,
    safe_stop_confirmed: bool,
    running_job_completed_delta_hours: float,
    delivery_deadline: Optional[datetime],
    preview_only: bool,
    auto_start_urgent: bool = False,
) -> Dict[str, Any]:
    machine = _lock_machine(db, machine_id)
    if machine.operational_status in ("MAINTENANCE", "BREAKDOWN", "OFFLINE"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot insert urgent job on machine {machine.machine_code} while status is {machine.operational_status}.",
        )

    # Identify urgent job duration & setup
    if existing_job_id:
        urgent_job = db.get(ToolJob, existing_job_id)
        if not urgent_job or urgent_job.deleted_at is not None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected urgent job not found")
        _validate_machine_compatibility(db, urgent_job, machine)
        urgent_duration_mins = urgent_job.remaining_minutes
        setup_mins = hours_to_minutes(setup_hours) if setup_hours > 0 else urgent_job.setup_minutes
    else:
        if not tool_name or not required_hours or required_hours <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="New urgent job requires tool_name and positive required_hours.",
            )
        urgent_duration_mins = hours_to_minutes(required_hours)
        setup_mins = hours_to_minutes(setup_hours)
        urgent_job = None

    active_session = _active_session_for_machine(db, machine.id)
    running_job = db.get(ToolJob, active_session.job_id) if active_session else None
    delta_mins = hours_to_minutes(running_job_completed_delta_hours)
    running_remaining_after = (
        compute_remaining_minutes(running_job.required_minutes, running_job.completed_minutes + delta_mins)
        if running_job
        else None
    )

    preview = _build_reschedule_preview(
        db,
        machine=machine,
        urgent_duration_minutes=urgent_duration_mins,
        setup_minutes=setup_mins,
        running_job=running_job,
        running_job_remaining_after_delta=running_remaining_after,
    )

    if preview_only:
        return {"preview": True, "reschedule_preview": preview, "urgent_job": None, "interruption": None}

    if running_job and not safe_stop_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Safe-stop confirmation from operator is required before pausing the running job for an urgent insertion.",
        )

    now = _now()
    eff_date = _local_today(get_settings().COMPANY_TIMEZONE)
    interruption: Optional[JobInterruption] = None
    parent_interruption_id: Optional[int] = None

    if running_job and active_session:
        # Check if running_job itself was an interrupting job (nested interruption support!)
        parent_int = db.scalar(
            select(JobInterruption)
            .where(JobInterruption.interrupting_job_id == running_job.id)
            .order_by(JobInterruption.id.desc())
        )
        parent_interruption_id = parent_int.id if parent_int else None

        if delta_mins > 0:
            _apply_progress_minutes(
                db,
                job=running_job,
                minutes_delta=delta_mins,
                actor=actor,
                session=active_session,
                work_date=eff_date,
                reason=f"Progress before urgent interruption: {reason}",
            )

        active_session.session_status = "PAUSED"
        active_session.stopped_at = now
        active_session.elapsed_seconds = _compute_elapsed_seconds(active_session.started_at, now)
        active_session.pause_reason = f"Urgent job interruption: {reason}"
        active_session.safe_stop_confirmed = True

        running_job.status = "PAUSED"
        running_job.awaiting_resume = True
        machine.operational_status = "IDLE"
        _record_status_change(db, running_job, "RUNNING", "PAUSED", actor.id, f"Urgent interruption: {reason}")

    # Create or configure urgent job
    if urgent_job is None:
        if job_number:
            gen_num = job_number.strip()
            if db.scalar(select(ToolJob.id).where(ToolJob.company_id == machine.company_id, ToolJob.job_number == gen_num)):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Job number {gen_num} already exists")
        else:
            base_num = f"URG-{now.strftime('%Y%m%d%H%M%S')}"
            gen_num = base_num
            suffix = 1
            while db.scalar(select(ToolJob.id).where(ToolJob.company_id == machine.company_id, ToolJob.job_number == gen_num)):
                suffix += 1
                gen_num = f"{base_num}-{suffix}"
        urgent_job = ToolJob(
            company_id=machine.company_id,
            job_number=gen_num,
            serial_number=serial_number or gen_num,
            tool_name=tool_name or "Urgent Tool Job",
            tool_number=tool_number,
            operation_type=operation_type,
            required_minutes=urgent_duration_mins,
            completed_minutes=0,
            remaining_minutes=urgent_duration_mins,
            setup_minutes=setup_mins,
            assigned_machine_id=machine.id,
            priority="URGENT",
            status="SCHEDULED",
            planned_start_at=now,
            planned_completion_at=now + timedelta(minutes=urgent_duration_mins + setup_mins),
            delivery_deadline=delivery_deadline,
            is_urgent=True,
            notes=f"Urgent insertion reason: {reason}",
            created_by_id=actor.id,
        )
        db.add(urgent_job)
        db.flush()
    else:
        urgent_job.assigned_machine_id = machine.id
        urgent_job.priority = "URGENT"
        urgent_job.is_urgent = True
        urgent_job.setup_minutes = setup_mins
        urgent_job.planned_start_at = now
        urgent_job.planned_completion_at = now + timedelta(minutes=urgent_duration_mins + setup_mins)
        if urgent_job.status == "PENDING":
            urgent_job.status = "SCHEDULED"

    _ensure_in_queue(db, machine.id, urgent_job.id, front=True)

    # Record Gantt segments for Setup + Urgent Execution + Split continuation of paused job
    cursor = now
    if setup_mins > 0:
        db.add(
            JobScheduleSegment(
                job_id=urgent_job.id,
                machine_id=machine.id,
                segment_type="SETUP",
                segment_order=1,
                start_at=cursor,
                end_at=cursor + timedelta(minutes=setup_mins),
                planned_minutes=setup_mins,
                is_actual=False,
                notes="Urgent changeover/setup",
            )
        )
        cursor += timedelta(minutes=setup_mins)

    db.add(
        JobScheduleSegment(
            job_id=urgent_job.id,
            machine_id=machine.id,
            segment_type="URGENT",
            segment_order=2,
            start_at=cursor,
            end_at=cursor + timedelta(minutes=urgent_duration_mins),
            planned_minutes=urgent_duration_mins,
            is_actual=False,
            notes=reason,
        )
    )
    cursor += timedelta(minutes=urgent_duration_mins)

    # Schedule urgent job at queue front and rebalance remaining-hours allocations across machine working days
    tz_zone = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    urgent_touched_dates: set[date] = {eff_date}

    if running_job:
        interruption = JobInterruption(
            machine_id=machine.id,
            interrupted_job_id=running_job.id,
            interrupted_session_id=active_session.id if active_session else None,
            interrupting_job_id=urgent_job.id,
            parent_interruption_id=parent_interruption_id,
            interruption_type="URGENT_JOB",
            reason=reason,
            pre_pause_completed_minutes=running_job.completed_minutes,
            pre_pause_remaining_minutes=running_job.remaining_minutes,
            safe_stop_confirmed=True,
            interrupted_at=now,
            initiated_by_id=actor.id,
            approved_by_id=actor.id,
            reschedule_summary_json=json.dumps(preview),
        )
        db.add(interruption)
        db.flush()

    if auto_start_urgent:
        urgent_job.status = "RUNNING"
        urgent_job.actual_start_at = urgent_job.actual_start_at or now
        urgent_job.assigned_operator_id = actor.id
        machine.operational_status = "RUNNING"
        db.add(
            JobExecutionSession(
                job_id=urgent_job.id,
                machine_id=machine.id,
                operator_id=actor.id,
                started_at=now,
                setup_minutes=setup_mins,
                session_status="ACTIVE",
                notes=f"Auto-started urgent job: {reason}",
            )
        )
        _record_status_change(db, urgent_job, "SCHEDULED", "RUNNING", actor.id, reason)

    rebal = rebalance_machine_schedule(
        db,
        machine_id=machine.id,
        actor=actor,
        anchor_date=eff_date,
        trigger_reason="urgent_job_inserted",
        commit=False,
    )
    for d_str in rebal.get("touched_dates", []):
        urgent_touched_dates.add(date.fromisoformat(d_str))

    if running_job and running_job.remaining_minutes > 0:
        has_future_seg = db.scalar(
            select(JobScheduleSegment.id).where(
                JobScheduleSegment.job_id == running_job.id,
                JobScheduleSegment.machine_id == machine.id,
                JobScheduleSegment.segment_type == "PLANNED",
                JobScheduleSegment.is_actual.is_(False),
            ).limit(1)
        )
        if not has_future_seg:
            running_job.planned_completion_at = cursor + timedelta(minutes=running_job.remaining_minutes)
            next_order = (
                db.scalar(
                    select(func.coalesce(func.max(JobScheduleSegment.segment_order), 0)).where(
                        JobScheduleSegment.job_id == running_job.id
                    )
                )
                or 0
            ) + 1
            db.add(
                JobScheduleSegment(
                    job_id=running_job.id,
                    machine_id=machine.id,
                    segment_type="PLANNED",
                    segment_order=next_order,
                    start_at=cursor,
                    end_at=running_job.planned_completion_at,
                    planned_minutes=running_job.remaining_minutes,
                    is_actual=False,
                    notes=f"Rescheduled continuation after urgent job {urgent_job.job_number}",
                )
            )

    create_notification(
        db,
        category="URGENT_JOB",
        severity="CRITICAL",
        title=f"Urgent Job {urgent_job.job_number} Inserted on {machine.machine_code}",
        message=f"Urgent tool {urgent_job.tool_name} ({minutes_to_hours(urgent_duration_mins)}h) assigned to {machine.machine_name}.",
        target_role="OPERATOR",
        entity_type="tool_job",
        entity_id=urgent_job.id,
    )
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="URGENT_JOB_INSERT",
        entity_type="machine",
        entity_id=machine.id,
        previous_values={"interrupted_job_id": running_job.id if running_job else None},
        updated_values={"urgent_job_id": urgent_job.id, "urgent_job_number": urgent_job.job_number},
        reason=reason,
        approved_by_username=actor.username,
    )
    emit_realtime_event(
        db,
        event_type="job.urgent_inserted",
        entity_type="machine",
        entity_id=machine.id,
        payload={"machine_id": machine.id, "urgent_job_id": urgent_job.id},
    )
    for dt_item in urgent_touched_dates:
        _enqueue_for_date(db, dt_item, "urgent_job_inserted", actor.id)
    db.commit()
    db.refresh(urgent_job)
    if interruption:
        db.refresh(interruption)

    return {
        "preview": False,
        "reschedule_preview": preview,
        "urgent_job": urgent_job,
        "interruption": interruption,
    }


def report_breakdown(
    db: Session,
    *,
    machine_id: int,
    actor: WorkspaceActor,
    reason: str,
    downtime_type: str = "BREAKDOWN",
    estimated_duration_minutes: int = 0,
) -> MachineDowntime:
    machine = _lock_machine(db, machine_id)
    now = _now()
    eff_date = _local_today(get_settings().COMPANY_TIMEZONE)

    active_session = _active_session_for_machine(db, machine.id)
    if active_session:
        running_job = db.get(ToolJob, active_session.job_id)
        if running_job and running_job.status == "RUNNING":
            active_session.session_status = "PAUSED"
            active_session.stopped_at = now
            active_session.elapsed_seconds = _compute_elapsed_seconds(active_session.started_at, now)
            active_session.pause_reason = f"{downtime_type}: {reason}"
            active_session.safe_stop_confirmed = True
            running_job.status = "PAUSED"
            running_job.awaiting_resume = True
            db.add(
                JobInterruption(
                    machine_id=machine.id,
                    interrupted_job_id=running_job.id,
                    interrupted_session_id=active_session.id,
                    interruption_type="BREAKDOWN",
                    reason=reason,
                    pre_pause_completed_minutes=running_job.completed_minutes,
                    pre_pause_remaining_minutes=running_job.remaining_minutes,
                    safe_stop_confirmed=True,
                    interrupted_at=now,
                    initiated_by_id=actor.id,
                )
            )
            _record_status_change(db, running_job, "RUNNING", "PAUSED", actor.id, f"{downtime_type}: {reason}")

    machine.operational_status = downtime_type
    end_at = now + timedelta(minutes=estimated_duration_minutes) if estimated_duration_minutes > 0 else None
    downtime = MachineDowntime(
        machine_id=machine.id,
        downtime_type=downtime_type,
        start_at=now,
        end_at=end_at,
        duration_minutes=estimated_duration_minutes,
        reason=reason,
        reported_by_id=actor.id,
        is_resolved=False,
    )
    db.add(downtime)
    db.flush()

    create_notification(
        db,
        category="MACHINE_BREAKDOWN",
        severity="CRITICAL",
        title=f"{machine.machine_code} {downtime_type}",
        message=f"{machine.machine_name} reported {downtime_type}: {reason}",
        target_role="SUPERVISOR",
        entity_type="machine",
        entity_id=machine.id,
    )
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="MACHINE_DOWNTIME_REPORT",
        entity_type="machine",
        entity_id=machine.id,
        updated_values={"operational_status": downtime_type, "downtime_id": downtime.id},
        reason=reason,
    )
    emit_realtime_event(
        db,
        event_type="machine.status_changed",
        entity_type="machine",
        entity_id=machine.id,
        payload={"machine_id": machine.id, "operational_status": downtime_type},
    )
    _enqueue_for_date(db, eff_date, "machine_downtime_reported", actor.id)
    rebalance_machine_schedule(
        db,
        machine_id=machine.id,
        actor=actor,
        anchor_date=eff_date,
        trigger_reason="machine_downtime_reported",
        commit=False,
    )
    db.commit()
    db.refresh(downtime)
    return downtime


def resolve_downtime(db: Session, *, downtime_id: int, actor: WorkspaceActor) -> MachineDowntime:
    downtime = db.get(MachineDowntime, downtime_id)
    if not downtime:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downtime record not found")
    machine = _lock_machine(db, downtime.machine_id)
    now = _now()
    start_utc = (
        downtime.start_at.replace(tzinfo=timezone.utc)
        if downtime.start_at and downtime.start_at.tzinfo is None
        else downtime.start_at
    )
    end_utc = (
        downtime.end_at.replace(tzinfo=timezone.utc)
        if downtime.end_at and downtime.end_at.tzinfo is None
        else downtime.end_at
    )
    downtime.is_resolved = True
    if end_utc is None or end_utc > now:
        downtime.end_at = now
        end_utc = now
    downtime.resolved_by_id = actor.id
    if start_utc and end_utc:
        downtime.duration_minutes = max(1, int((end_utc - start_utc).total_seconds() // 60))

    if not _active_session_for_machine(db, machine.id):
        machine.operational_status = "IDLE"

    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="MACHINE_DOWNTIME_RESOLVED",
        entity_type="machine",
        entity_id=machine.id,
        updated_values={"operational_status": machine.operational_status, "downtime_id": downtime.id},
    )
    emit_realtime_event(
        db,
        event_type="machine.status_changed",
        entity_type="machine",
        entity_id=machine.id,
        payload={"machine_id": machine.id, "operational_status": machine.operational_status},
    )
    _enqueue_for_date(db, _local_today(get_settings().COMPANY_TIMEZONE), "machine_downtime_resolved", actor.id)
    rebalance_machine_schedule(
        db,
        machine_id=machine.id,
        actor=actor,
        trigger_reason="machine_downtime_resolved",
        commit=False,
    )
    db.commit()
    db.refresh(downtime)
    return downtime


def _job_outstanding_setup_minutes(db: Session, job: ToolJob) -> int:
    """Return remaining setup minutes only if execution/progress on the job has not yet started."""
    if job.setup_minutes <= 0:
        return 0
    if job.completed_minutes > 0 or job.actual_start_at is not None:
        return 0
    has_session = db.scalar(
        select(JobExecutionSession.id).where(JobExecutionSession.job_id == job.id).limit(1)
    )
    if has_session is not None:
        return 0
    return job.setup_minutes


def _clear_future_job_allocations(
    db: Session,
    *,
    job: ToolJob,
    from_date: date,
    include_locked: bool = False,
) -> set[date]:
    """Delete future planned allocations and non-actual PLANNED segments for a job without touching historical dates."""
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    from_dt = datetime.combine(from_date, datetime.min.time(), tzinfo=tz)
    touched: set[date] = set()

    alloc_stmt = select(DailyMachineAllocation).where(
        DailyMachineAllocation.job_id == job.id,
        DailyMachineAllocation.allocation_date >= from_date,
    )
    if not include_locked:
        alloc_stmt = alloc_stmt.where(DailyMachineAllocation.is_locked.is_(False))
    rows = db.scalars(alloc_stmt).all()
    for row in rows:
        touched.add(row.allocation_date)
        db.delete(row)

    seg_stmt = select(JobScheduleSegment).where(
        JobScheduleSegment.job_id == job.id,
        JobScheduleSegment.segment_type == "PLANNED",
        JobScheduleSegment.is_actual.is_(False),
        JobScheduleSegment.start_at >= from_dt,
    )
    segs = db.scalars(seg_stmt).all()
    locked_dates = set()
    if not include_locked:
        locked_dates = set(
            db.scalars(
                select(DailyMachineAllocation.allocation_date).where(
                    DailyMachineAllocation.job_id == job.id,
                    DailyMachineAllocation.allocation_date >= from_date,
                    DailyMachineAllocation.is_locked.is_(True),
                    DailyMachineAllocation.planned_minutes > 0,
                )
            ).all()
        )
    for seg in segs:
        seg_d = seg.start_at.astimezone(tz).date() if seg.start_at.tzinfo else seg.start_at.date()
        if seg_d not in locked_dates:
            db.delete(seg)
    db.flush()
    return touched


def rebalance_machine_schedule(
    db: Session,
    *,
    machine_id: int,
    actor: Optional[WorkspaceActor] = None,
    anchor_date: Optional[date] = None,
    include_locked: bool = False,
    job_start_overrides: Optional[Dict[int, date]] = None,
    trigger_reason: str = "rebalance",
    account_elapsed_today: bool = False,
    now_local: Optional[datetime] = None,
    commit: bool = True,
) -> Dict[str, Any]:
    """Recalculate unlocked future allocations on a machine from MAX(0, required - completed) + outstanding setup."""
    machine = db.get(Machine, machine_id)
    if not machine:
        return {"machine_id": machine_id, "jobs_updated": 0, "touched_dates": []}

    tz_name = get_settings().COMPANY_TIMEZONE
    tz = ZoneInfo(tz_name)
    today = _local_today(tz_name)
    eff_anchor = max(today, anchor_date) if anchor_date else today
    eff_anchor_dt = datetime.combine(eff_anchor, datetime.min.time(), tzinfo=tz)
    touched_dates: set[date] = set()

    # 1. Remove ALL future allocations for COMPLETED / CANCELLED jobs on this machine (even locked)
    inactive_job_ids = list(
        db.scalars(
            select(ToolJob.id).where(ToolJob.status.in_(["COMPLETED", "CANCELLED"]))
        ).all()
    )
    if inactive_job_ids:
        dead_allocs = db.scalars(
            select(DailyMachineAllocation).where(
                DailyMachineAllocation.machine_id == machine.id,
                DailyMachineAllocation.allocation_date >= eff_anchor,
                DailyMachineAllocation.job_id.in_(inactive_job_ids),
            )
        ).all()
        for row in dead_allocs:
            touched_dates.add(row.allocation_date)
            db.delete(row)

    # 2. Clear unlocked future allocations on this machine (or all future if include_locked or machine inactive)
    clear_stmt = select(DailyMachineAllocation).where(
        DailyMachineAllocation.machine_id == machine.id,
        DailyMachineAllocation.allocation_date >= eff_anchor,
    )
    if not include_locked and machine.is_active:
        clear_stmt = clear_stmt.where(DailyMachineAllocation.is_locked.is_(False))
    for row in db.scalars(clear_stmt).all():
        touched_dates.add(row.allocation_date)
        db.delete(row)
    db.flush()

    # 3. Inspect remaining preserved future/locked allocations on this machine (>= today)
    preserved_locked = db.scalars(
        select(DailyMachineAllocation).where(
            DailyMachineAllocation.machine_id == machine.id,
            DailyMachineAllocation.allocation_date >= today,
            DailyMachineAllocation.planned_minutes > 0,
        )
    ).all()
    virtual_load: Dict[tuple[int, date], int] = {}
    locked_by_job: Dict[int, int] = {}
    locked_job_dates: set[tuple[int, date]] = set()
    for row in preserved_locked:
        virtual_load[(machine.id, row.allocation_date)] = virtual_load.get((machine.id, row.allocation_date), 0) + row.planned_minutes
        locked_by_job[row.job_id] = locked_by_job.get(row.job_id, 0) + row.planned_minutes
        locked_job_dates.add((row.job_id, row.allocation_date))

    # Clear non-actual future PLANNED segments on this machine except preserved locked cells
    old_segs = db.scalars(
        select(JobScheduleSegment).where(
            JobScheduleSegment.machine_id == machine.id,
            JobScheduleSegment.segment_type == "PLANNED",
            JobScheduleSegment.is_actual.is_(False),
            JobScheduleSegment.start_at >= eff_anchor_dt,
        )
    ).all()
    for seg in old_segs:
        seg_d = seg.start_at.astimezone(tz).date() if seg.start_at.tzinfo else seg.start_at.date()
        if (seg.job_id, seg_d) not in locked_job_dates:
            db.delete(seg)
    db.flush()

    # 4. Fetch active schedulable jobs assigned to this machine in deterministic priority/execution/queue order
    active_jobs = db.scalars(
        select(ToolJob).where(
            ToolJob.assigned_machine_id == machine.id,
            ToolJob.deleted_at.is_(None),
            ToolJob.status.in_(["PENDING", "SCHEDULED", "RUNNING", "PAUSED"]),
            ToolJob.required_minutes > 0,
        )
    ).all()

    if not machine.is_active:
        for job in active_jobs:
            _sync_job_schedule_metadata(db, job=job, actor=actor, tz=tz, reason=f"Machine {machine.machine_code} deactivated")
        for dt_item in touched_dates:
            _enqueue_for_date(db, dt_item, trigger_reason, actor.id if actor else None)
        if commit:
            db.commit()
        return {"machine_id": machine.id, "jobs_updated": len(active_jobs), "touched_dates": sorted(d.isoformat() for d in touched_dates)}

    queue_rows = db.scalars(
        select(MachineJobQueue)
        .where(MachineJobQueue.machine_id == machine.id)
        .order_by(MachineJobQueue.queue_position.asc())
    ).all()
    queue_pos_map = {q.job_id: q.queue_position for q in queue_rows}
    priority_rank = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}

    sorted_jobs = sorted(
        active_jobs,
        key=lambda j: (
            0 if (j.priority == "URGENT" or j.is_urgent) else 1,
            0 if j.status == "RUNNING" else 1,
            0 if j.status == "PAUSED" else 1,
            priority_rank.get(j.priority, 2),
            queue_pos_map.get(j.id, 999999),
            j.delivery_deadline.isoformat() if j.delivery_deadline else "9999-12-31",
            j.id,
        ),
    )

    overrides = job_start_overrides or {}
    max_start = max([eff_anchor] + [max(eff_anchor, d) for d in overrides.values()])
    cap_ctx = build_capacity_context(
        db,
        machine.company_id,
        eff_anchor,
        max_start + timedelta(days=365),
        tz_name,
    )

    jobs_updated = 0
    for job in sorted_jobs:
        outstanding_setup = _job_outstanding_setup_minutes(db, job)
        target_future = max(0, job.remaining_minutes) + outstanding_setup
        already_locked = locked_by_job.get(job.id, 0)
        unlocked_needed = max(0, target_future - already_locked)
        job_start = max(eff_anchor, overrides.get(job.id, eff_anchor))

        if unlocked_needed > 0:
            job_locked_dates = {d for (jid, d) in locked_job_dates if jid == job.id}
            plan = _plan_allocation_distribution(
                db,
                machine=machine,
                total_minutes_needed=unlocked_needed,
                start_date=job_start,
                virtual_extra_load=virtual_load,
                ctx=cap_ctx,
                use_db_planned=False,
                skip_dates=job_locked_dates,
                account_elapsed_today=account_elapsed_today,
                now_local=now_local,
            )
            seg_order = (
                db.scalar(
                    select(func.coalesce(func.max(JobScheduleSegment.segment_order), 0)).where(
                        JobScheduleSegment.job_id == job.id
                    )
                )
                or 0
            ) + 1
            for entry in plan["daily_allocations"]:
                add_mins = int(entry["allocated_minutes"])
                if add_mins <= 0:
                    continue
                alloc_d = date.fromisoformat(entry["date"])
                touched_dates.add(alloc_d)
                virtual_load[(machine.id, alloc_d)] = virtual_load.get((machine.id, alloc_d), 0) + add_mins

                existing_locked_same_day = db.scalar(
                    select(DailyMachineAllocation).where(
                        DailyMachineAllocation.machine_id == machine.id,
                        DailyMachineAllocation.job_id == job.id,
                        DailyMachineAllocation.allocation_date == alloc_d,
                    )
                )
                if existing_locked_same_day:
                    existing_locked_same_day.planned_minutes += add_mins
                else:
                    db.add(
                        DailyMachineAllocation(
                            machine_id=machine.id,
                            job_id=job.id,
                            allocation_date=alloc_d,
                            planned_minutes=add_mins,
                            is_locked=False,
                            overload_approved=False,
                            created_by_id=actor.id if actor else None,
                        )
                    )
                seg_start = datetime.combine(alloc_d, datetime.min.time(), tzinfo=tz) + timedelta(hours=6)
                db.add(
                    JobScheduleSegment(
                        job_id=job.id,
                        machine_id=machine.id,
                        segment_type="PLANNED",
                        segment_order=seg_order,
                        start_at=seg_start,
                        end_at=seg_start + timedelta(minutes=add_mins),
                        planned_minutes=add_mins,
                        is_actual=False,
                        notes=f"Auto-scheduled remaining hours ({trigger_reason})",
                    )
                )
                seg_order += 1

        db.flush()
        _ensure_in_queue(db, machine.id, job.id, front=False)
        _sync_job_schedule_metadata(
            db,
            job=job,
            actor=actor,
            tz=tz,
            reason=f"Remaining-hours schedule ({trigger_reason})",
        )
        jobs_updated += 1

    emit_realtime_event(
        db,
        event_type="schedule.allocation_updated",
        entity_type="machine",
        entity_id=machine.id,
        payload={"machine_id": machine.id, "trigger": trigger_reason},
    )
    enqueued_months: set[tuple[int, int]] = set()
    for dt_item in touched_dates:
        ym = (dt_item.year, dt_item.month)
        if ym not in enqueued_months:
            enqueued_months.add(ym)
            _enqueue_for_date(db, dt_item, trigger_reason, actor.id if actor else None)

    if commit:
        db.commit()
    return {
        "machine_id": machine.id,
        "machine_code": machine.machine_code,
        "jobs_updated": jobs_updated,
        "touched_dates": sorted(d.isoformat() for d in touched_dates),
    }


def reconcile_overdue_schedules(
    db: Session,
    *,
    actor: Optional[WorkspaceActor] = None,
    company_id: Optional[int] = None,
    machine_id: Optional[int] = None,
    now_local: Optional[datetime] = None,
    account_elapsed_today: bool = False,
    trigger_reason: str = "schedule_reconciliation",
    commit: bool = True,
) -> Dict[str, Any]:
    """
    Idempotently detect & carry forward unfinished work from past dates (< today) or under-planned schedules,
    recovering missed rollovers after midnight or Render sleep/restart while preserving historical records.
    """
    eff_company_id = company_id if company_id is not None else (actor.company_id if actor is not None else None)
    tz_name = get_settings().COMPANY_TIMEZONE
    tz = ZoneInfo(tz_name)
    cur_local = (now_local.astimezone(tz) if now_local and now_local.tzinfo else (now_local.replace(tzinfo=tz) if now_local else datetime.now(tz)))
    today = cur_local.date()

    m_stmt = select(Machine).where(Machine.is_active.is_(True), Machine.deleted_at.is_(None)).order_by(Machine.sort_order)
    if eff_company_id is not None:
        m_stmt = m_stmt.where(Machine.company_id == eff_company_id)
    if machine_id is not None:
        m_stmt = m_stmt.where(Machine.id == machine_id)
    machines = db.scalars(m_stmt).all()

    reconciled_machines: List[Dict[str, Any]] = []
    for m in machines:
        active_jobs = db.scalars(
            select(ToolJob).where(
                ToolJob.assigned_machine_id == m.id,
                ToolJob.deleted_at.is_(None),
                ToolJob.status.in_(["PENDING", "SCHEDULED", "RUNNING", "PAUSED"]),
            )
        ).all()
        needs_rebalance = False
        for job in active_jobs:
            outstanding = max(0, job.remaining_minutes) + _job_outstanding_setup_minutes(db, job)
            future_mins = int(
                db.scalar(
                    select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
                        DailyMachineAllocation.job_id == job.id,
                        DailyMachineAllocation.allocation_date >= today,
                    )
                )
                or 0
            )
            past_mins = int(
                db.scalar(
                    select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
                        DailyMachineAllocation.job_id == job.id,
                        DailyMachineAllocation.allocation_date < today,
                    )
                )
                or 0
            )
            # Reconcile if:
            # 1) job had planned work on past dates (< today) and unfinished work wasn't carried forward yet
            # 2) active SCHEDULED/RUNNING/PAUSED job's future allocations do not cover its remaining + setup need
            if (past_mins > 0 and future_mins < outstanding) or (
                job.status in ("SCHEDULED", "RUNNING", "PAUSED") and future_mins != outstanding
            ):
                needs_rebalance = True
                break

        if needs_rebalance or account_elapsed_today:
            # Also check if today's already-allocated load exceeds remaining usable shift/day capacity when accounting elapsed
            should_run = needs_rebalance
            if not should_run and account_elapsed_today and active_jobs:
                rem_today = get_machine_current_day_remaining_minutes(db, m, cur_local, tz_name)
                planned_today = get_machine_daily_planned_minutes(db, m.id, today)
                if planned_today > rem_today:
                    should_run = True
            if should_run:
                res = rebalance_machine_schedule(
                    db,
                    machine_id=m.id,
                    actor=actor,
                    anchor_date=today,
                    trigger_reason=trigger_reason,
                    account_elapsed_today=account_elapsed_today,
                    now_local=cur_local,
                    commit=False,
                )
                reconciled_machines.append(res)

    if eff_company_id is not None:
        setting = db.scalar(
            select(ApplicationSetting).where(
                ApplicationSetting.company_id == eff_company_id,
                ApplicationSetting.key == "last_reconciled_local_date",
            )
        )
        if setting:
            setting.value = today.isoformat()
        else:
            db.add(
                ApplicationSetting(
                    company_id=eff_company_id,
                    key="last_reconciled_local_date",
                    value=today.isoformat(),
                    value_type="STRING",
                    description="Last local business date automatically reconciled for unfinished allocations",
                )
            )
    else:
        setting = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == "last_reconciled_local_date"))
        if setting:
            setting.value = today.isoformat()
        else:
            db.add(
                ApplicationSetting(
                    key="last_reconciled_local_date",
                    value=today.isoformat(),
                    value_type="STRING",
                    description="Last local business date automatically reconciled for unfinished allocations",
                )
            )
    if commit:
        db.commit()
    return {
        "reconciled_date": today.isoformat(),
        "machines_reconciled": len(reconciled_machines),
        "details": reconciled_machines,
    }


def upsert_daily_allocation(
    db: Session,
    *,
    machine_id: int,
    job_id: int,
    allocation_date: date,
    planned_hours: float,
    actor: WorkspaceActor,
    is_locked: bool = True,
    auto_rebalance: bool = True,
    allow_overload: bool = False,
    overload_reason: Optional[str] = None,
    commit: bool = True,
) -> Optional[DailyMachineAllocation]:
    machine = _lock_machine(db, machine_id)
    job = db.get(ToolJob, job_id)
    if not job or job.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if job.status in ("COMPLETED", "CANCELLED"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot schedule {job.status} job")
    _validate_machine_compatibility(db, job, machine)

    planned_mins = hours_to_minutes(planned_hours)
    if planned_mins < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Planned hours cannot be negative")

    existing = db.scalar(
        select(DailyMachineAllocation).where(
            DailyMachineAllocation.machine_id == machine.id,
            DailyMachineAllocation.job_id == job.id,
            DailyMachineAllocation.allocation_date == allocation_date,
        )
    )
    prev_mins = existing.planned_minutes if existing else 0
    touched_dates = {allocation_date}
    today = _local_today(get_settings().COMPANY_TIMEZONE)

    avail_mins, is_holiday, holiday_name = get_machine_daily_capacity_info(db, machine, allocation_date)
    current_machine_day = get_machine_daily_planned_minutes(db, machine.id, allocation_date)
    new_machine_day = current_machine_day - prev_mins + planned_mins

    if planned_mins > 0 and avail_mins == 0 and not allow_overload:
        label = holiday_name or "Zero capacity day"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{machine.machine_code} has 0 available hours on {allocation_date} ({label}). Enable authorized overload to schedule.",
        )

    if new_machine_day > avail_mins:
        if not allow_overload:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Allocation causes overload on {machine.machine_code} ({minutes_to_hours(new_machine_day)}h planned > {minutes_to_hours(avail_mins)}h available). Explicit authorization required.",
            )
        if not overload_reason or not overload_reason.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Overload reason is required when authorizing overload planning.",
            )

    # Validate against remaining schedulable hours (never allocate already-completed / 0-balance jobs)
    max_allocatable_mins = max(0, job.remaining_minutes) + _job_outstanding_setup_minutes(db, job)
    if planned_mins > prev_mins and not allow_overload:
        if max_allocatable_mins <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Job {job.job_number} has 0 remaining hours left to schedule.",
            )
        alloc_sum_stmt = select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
            DailyMachineAllocation.job_id == job.id
        )
        if auto_rebalance and allocation_date >= today:
            # Count only fixed (locked or past-window) allocations; unlocked future slots will automatically shrink/shift
            alloc_sum_stmt = alloc_sum_stmt.where(
                DailyMachineAllocation.allocation_date >= min(today, allocation_date),
                (DailyMachineAllocation.is_locked.is_(True)) | (DailyMachineAllocation.allocation_date < today),
            )
        elif job.completed_minutes > 0 or allocation_date >= today:
            cutoff = min(today, allocation_date)
            alloc_sum_stmt = alloc_sum_stmt.where(DailyMachineAllocation.allocation_date >= cutoff)
        fixed_job_planned = int(db.scalar(alloc_sum_stmt) or 0)
        prev_counted = prev_mins if (not auto_rebalance or (existing and existing.is_locked) or allocation_date < today) else 0
        projected_job_planned = fixed_job_planned - prev_counted + planned_mins
        if projected_job_planned > max_allocatable_mins:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Planned allocations ({minutes_to_hours(projected_job_planned)}h) exceed remaining schedulable hours ({minutes_to_hours(max_allocatable_mins)}h) for {job.job_number}.",
            )

    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    day_start_dt = datetime.combine(allocation_date, datetime.min.time(), tzinfo=tz)
    day_end_dt = datetime.combine(allocation_date + timedelta(days=1), datetime.min.time(), tzinfo=tz)

    if planned_mins == 0:
        if existing:
            db.delete(existing)
        seg = db.scalar(
            select(JobScheduleSegment).where(
                JobScheduleSegment.job_id == job.id,
                JobScheduleSegment.machine_id == machine.id,
                JobScheduleSegment.segment_type == "PLANNED",
                JobScheduleSegment.start_at >= day_start_dt,
                JobScheduleSegment.start_at < day_end_dt,
            )
        )
        if seg:
            db.delete(seg)
        db.flush()
        _sync_job_schedule_metadata(db, job=job, actor=actor, tz=tz, reason="Updated daily allocation")
        result = None
        if auto_rebalance and not is_locked and allocation_date >= today:
            rebalance_machine_schedule(
                db,
                machine_id=machine.id,
                actor=actor,
                anchor_date=today,
                trigger_reason="manual_allocation_unlocked",
                commit=False,
            )
    else:
        if existing:
            existing.planned_minutes = planned_mins
            existing.is_locked = is_locked
            existing.overload_approved = allow_overload
            existing.overload_reason = overload_reason
            result = existing
        else:
            result = DailyMachineAllocation(
                machine_id=machine.id,
                job_id=job.id,
                allocation_date=allocation_date,
                planned_minutes=planned_mins,
                is_locked=is_locked,
                overload_approved=allow_overload,
                overload_reason=overload_reason,
                created_by_id=actor.id,
            )
            db.add(result)

        job.assigned_machine_id = job.assigned_machine_id or machine.id
        _ensure_in_queue(db, machine.id, job.id, front=False)

        # Sync or upsert PLANNED segment for this allocation_date
        seg_start = day_start_dt + timedelta(hours=6)
        seg_end = seg_start + timedelta(minutes=planned_mins)
        seg = db.scalar(
            select(JobScheduleSegment).where(
                JobScheduleSegment.job_id == job.id,
                JobScheduleSegment.machine_id == machine.id,
                JobScheduleSegment.segment_type == "PLANNED",
                JobScheduleSegment.start_at >= day_start_dt,
                JobScheduleSegment.start_at < day_end_dt,
            )
        )
        if seg:
            seg.end_at = seg_end
            seg.planned_minutes = planned_mins
        else:
            db.add(
                JobScheduleSegment(
                    job_id=job.id,
                    machine_id=machine.id,
                    segment_type="PLANNED",
                    segment_order=1,
                    start_at=seg_start,
                    end_at=seg_end,
                    planned_minutes=planned_mins,
                    is_actual=False,
                    notes="Manual plan allocation" if is_locked else "Monthly plan allocation",
                )
            )
        db.flush()
        _sync_job_schedule_metadata(db, job=job, actor=actor, tz=tz, reason="Scheduled daily allocation")
        if auto_rebalance and allocation_date >= today:
            rebal = rebalance_machine_schedule(
                db,
                machine_id=machine.id,
                actor=actor,
                anchor_date=today,
                trigger_reason="manual_allocation_rebalance",
                commit=False,
            )
            for d_str in rebal.get("touched_dates", []):
                touched_dates.add(date.fromisoformat(d_str))

    if new_machine_day > avail_mins:
        create_notification(
            db,
            category="MACHINE_OVERLOAD",
            severity="WARNING",
            title=f"Overload Authorized on {machine.machine_code}",
            message=f"{allocation_date}: {minutes_to_hours(new_machine_day)}h planned vs {minutes_to_hours(avail_mins)}h available. Reason: {overload_reason}",
            target_role="SUPERVISOR",
            entity_type="machine",
            entity_id=machine.id,
        )

    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="ALLOCATION_UPDATE",
        entity_type="daily_machine_allocation",
        entity_id=f"{machine.id}:{job.id}:{allocation_date}",
        previous_values={"planned_minutes": prev_mins},
        updated_values={"planned_minutes": planned_mins, "is_locked": is_locked, "overload_approved": allow_overload},
        reason=overload_reason,
    )
    emit_realtime_event(
        db,
        event_type="schedule.allocation_updated",
        entity_type="machine",
        entity_id=machine.id,
        payload={"machine_id": machine.id, "job_id": job.id, "date": allocation_date.isoformat()},
    )
    for dt_item in touched_dates:
        _enqueue_for_date(db, dt_item, "allocation_updated", actor.id)
    if commit:
        db.commit()
    else:
        db.flush()
    result = db.scalar(
        select(DailyMachineAllocation).where(
            DailyMachineAllocation.machine_id == machine.id,
            DailyMachineAllocation.job_id == job.id,
            DailyMachineAllocation.allocation_date == allocation_date,
        )
    )
    return result


def _sync_job_schedule_metadata(
    db: Session,
    *,
    job: ToolJob,
    actor: Optional[WorkspaceActor],
    tz: ZoneInfo,
    reason: str,
) -> None:
    """Keep job.status (PENDING vs SCHEDULED) and planned start/completion aligned with real daily allocations."""
    allocs = db.scalars(
        select(DailyMachineAllocation)
        .where(DailyMachineAllocation.job_id == job.id, DailyMachineAllocation.planned_minutes > 0)
        .order_by(DailyMachineAllocation.allocation_date.asc())
    ).all()
    actor_id = actor.id if actor else None
    if allocs:
        first_d = allocs[0].allocation_date
        last_d = allocs[-1].allocation_date
        job.planned_start_at = datetime.combine(first_d, datetime.min.time(), tzinfo=tz) + timedelta(hours=6)
        job.planned_completion_at = datetime.combine(last_d, datetime.min.time(), tzinfo=tz) + timedelta(
            hours=6, minutes=allocs[-1].planned_minutes
        )
        if job.status == "PENDING":
            job.status = "SCHEDULED"
            _record_status_change(db, job, "PENDING", "SCHEDULED", actor_id, reason)
    else:
        job.planned_start_at = None
        job.planned_completion_at = None
        if job.status == "SCHEDULED":
            job.status = "PENDING"
            _record_status_change(db, job, "SCHEDULED", "PENDING", actor_id, "No remaining daily allocations")


def _plan_allocation_distribution(
    db: Session,
    *,
    machine: Machine,
    total_minutes_needed: int,
    start_date: date,
    virtual_extra_load: Optional[Dict[tuple[int, date], int]] = None,
    excluded_job_allocs_by_date: Optional[Dict[date, int]] = None,
    max_horizon_days: int = 365,
    ctx=None,
    use_db_planned: bool = True,
    skip_dates: Optional[set[date]] = None,
    account_elapsed_today: bool = False,
    now_local: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compute a day-by-day capacity-aware allocation plan without mutating the database."""
    remaining = max(0, int(total_minutes_needed))
    day_entries: List[Dict[str, Any]] = []
    first_alloc_date: Optional[date] = None
    last_alloc_date: Optional[date] = None
    working_days_used = 0
    extra = virtual_extra_load or {}
    excluded = excluded_job_allocs_by_date or {}
    skipped = skip_dates or set()
    tz_name = get_settings().COMPANY_TIMEZONE
    tz = ZoneInfo(tz_name)
    cur_local = (
        now_local.astimezone(tz)
        if now_local and now_local.tzinfo
        else (now_local.replace(tzinfo=tz) if now_local else datetime.now(tz))
    )
    today_local = cur_local.date()
    if ctx is None:
        ctx = build_capacity_context(
            db,
            machine.company_id,
            start_date,
            start_date + timedelta(days=max_horizon_days),
            tz_name,
        )

    for offset in range(max_horizon_days):
        if remaining <= 0:
            break
        d = start_date + timedelta(days=offset)
        day_bk = get_machine_daily_capacity_breakdown(db, machine, d, tz_name, ctx=ctx)
        avail_mins = day_bk["net_minutes"]
        if account_elapsed_today and d == today_local and avail_mins > 0:
            avail_mins = min(
                avail_mins,
                get_machine_current_day_remaining_minutes(db, machine, cur_local, tz_name, ctx=ctx),
            )
        is_holiday = day_bk["is_holiday"]
        holiday_name = day_bk["holiday_name"]
        db_planned = ctx.planned_by_machine_date.get((machine.id, d), 0) if use_db_planned else 0
        existing_without_replaced = max(0, db_planned - excluded.get(d, 0) + extra.get((machine.id, d), 0))
        free_mins = max(0, avail_mins - existing_without_replaced)
        add_mins = min(remaining, free_mins) if (avail_mins > 0 and free_mins > 0 and d not in skipped) else 0

        if add_mins > 0:
            if first_alloc_date is None:
                first_alloc_date = d
            last_alloc_date = d
            working_days_used += 1
            remaining -= add_mins

        if first_alloc_date is not None or offset == 0 or is_holiday or avail_mins == 0:
            day_entries.append(
                {
                    "date": d.isoformat(),
                    "net_capacity_hours": minutes_to_hours(avail_mins),
                    "existing_allocated_hours": minutes_to_hours(existing_without_replaced),
                    "allocated_hours": minutes_to_hours(add_mins),
                    "allocated_minutes": add_mins,
                    "total_after_hours": minutes_to_hours(existing_without_replaced + add_mins),
                    "unallocated_after_hours": minutes_to_hours(max(0, avail_mins - (existing_without_replaced + add_mins))),
                    "is_holiday": is_holiday,
                    "holiday_name": holiday_name,
                }
            )

    # Trim trailing zero-capacity days after last_alloc_date (unless nothing could be scheduled)
    if last_alloc_date is not None:
        cutoff_iso = last_alloc_date.isoformat()
        day_entries = [row for row in day_entries if row["date"] <= cutoff_iso]

    return {
        "total_needed_minutes": total_minutes_needed,
        "scheduled_minutes": total_minutes_needed - remaining,
        "unscheduled_minutes": remaining,
        "working_days_used": working_days_used,
        "estimated_start_date": first_alloc_date,
        "estimated_completion_date": last_alloc_date,
        "daily_allocations": day_entries,
    }


def auto_schedule_job(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    machine_id: Optional[int] = None,
    start_date: Optional[date] = None,
    preview_only: bool = True,
    replace_existing: bool = True,
    allow_overload: bool = False,
    overload_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Automatically distribute a job's remaining schedulable hours across available working days of a machine."""
    job = db.get(ToolJob, job_id)
    if not job or job.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if job.status in ("COMPLETED", "CANCELLED"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot auto-schedule a {job.status} job.")
    if job.required_minutes <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job {job.job_number} is incomplete. Enter Required Hours (> 0) before scheduling.",
        )

    target_machine_id = machine_id or job.assigned_machine_id
    if not target_machine_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Select or assign a machine before auto-scheduling this job.",
        )
    machine = _lock_machine(db, target_machine_id)
    _validate_machine_compatibility(db, job, machine)

    tz_name = get_settings().COMPANY_TIMEZONE
    tz = ZoneInfo(tz_name)
    today = _local_today(tz_name)
    eff_start = start_date or today
    outstanding_setup = _job_outstanding_setup_minutes(db, job)

    existing_allocs = db.scalars(
        select(DailyMachineAllocation).where(DailyMachineAllocation.job_id == job.id)
    ).all()
    excluded_by_date: Dict[date, int] = {}
    locked_future_sum = 0
    if replace_existing:
        for row in existing_allocs:
            if row.allocation_date >= eff_start and not row.is_locked and row.machine_id == machine.id:
                excluded_by_date[row.allocation_date] = excluded_by_date.get(row.allocation_date, 0) + row.planned_minutes
            elif row.allocation_date >= eff_start and row.is_locked:
                locked_future_sum += row.planned_minutes
        needed_mins = max(0, job.remaining_minutes + outstanding_setup - locked_future_sum)
    else:
        future_alloc = sum(r.planned_minutes for r in existing_allocs if r.allocation_date >= eff_start)
        total_req = job.remaining_minutes + outstanding_setup
        needed_mins = max(0, total_req - future_alloc)

    if needed_mins <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job {job.job_number} has 0 remaining hours left to schedule.",
        )

    plan = _plan_allocation_distribution(
        db,
        machine=machine,
        total_minutes_needed=needed_mins,
        start_date=eff_start,
        excluded_job_allocs_by_date=excluded_by_date,
    )

    warnings: List[str] = []
    exceeds_deadline = False
    est_start = plan["estimated_start_date"]
    est_end = plan["estimated_completion_date"]
    if plan["unscheduled_minutes"] > 0:
        warnings.append(
            f"Insufficient capacity on {machine.machine_code}: {minutes_to_hours(plan['unscheduled_minutes'])}h could not be scheduled within 365 days from {eff_start.isoformat()}."
        )
    dl_dt = job.delivery_deadline
    dl_date = dl_dt.astimezone(tz).date() if (dl_dt and dl_dt.tzinfo) else (dl_dt.date() if dl_dt else None)
    if est_end and dl_date and est_end > dl_date:
        exceeds_deadline = True
        warnings.append(
            f"Estimated completion ({est_end.isoformat()}) exceeds delivery deadline ({dl_date.isoformat()})."
        )

    result_payload: Dict[str, Any] = {
        "preview": preview_only,
        "job_id": job.id,
        "job_number": job.job_number,
        "tool_name": job.tool_name,
        "machine_id": machine.id,
        "machine_code": machine.machine_code,
        "machine_name": machine.machine_name,
        "start_date": eff_start.isoformat(),
        "total_hours_to_schedule": minutes_to_hours(needed_mins),
        "scheduled_hours": minutes_to_hours(plan["scheduled_minutes"]),
        "unscheduled_hours": minutes_to_hours(plan["unscheduled_minutes"]),
        "working_days_used": plan["working_days_used"],
        "estimated_start_date": est_start.isoformat() if est_start else None,
        "estimated_completion_date": est_end.isoformat() if est_end else None,
        "delivery_deadline": job.delivery_deadline.isoformat() if job.delivery_deadline else None,
        "exceeds_deadline": exceeds_deadline,
        "warnings": warnings,
        "daily_allocations": plan["daily_allocations"],
    }

    if preview_only:
        return result_payload

    if plan["unscheduled_minutes"] > 0 and not allow_overload:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=warnings[0] if warnings else "Insufficient machine capacity to schedule job.",
        )

    touched_dates: set[date] = set()
    if replace_existing:
        for row in existing_allocs:
            if row.allocation_date >= eff_start and not row.is_locked:
                touched_dates.add(row.allocation_date)
                db.delete(row)
        old_segs = db.scalars(
            select(JobScheduleSegment).where(
                JobScheduleSegment.job_id == job.id,
                JobScheduleSegment.segment_type == "PLANNED",
                JobScheduleSegment.is_actual.is_(False),
                JobScheduleSegment.start_at >= datetime.combine(eff_start, datetime.min.time(), tzinfo=tz),
            )
        ).all()
        locked_dates_left = {
            r.allocation_date for r in existing_allocs if r.allocation_date >= eff_start and r.is_locked
        }
        for seg in old_segs:
            seg_d = seg.start_at.astimezone(tz).date() if seg.start_at.tzinfo else seg.start_at.date()
            if seg_d not in locked_dates_left:
                db.delete(seg)
        db.flush()

    seg_order = (
        db.scalar(
            select(func.coalesce(func.max(JobScheduleSegment.segment_order), 0)).where(
                JobScheduleSegment.job_id == job.id
            )
        )
        or 0
    ) + 1

    for entry in plan["daily_allocations"]:
        add_mins = int(entry["allocated_minutes"])
        if add_mins <= 0:
            continue
        alloc_d = date.fromisoformat(entry["date"])
        touched_dates.add(alloc_d)
        existing_same_day = db.scalar(
            select(DailyMachineAllocation).where(
                DailyMachineAllocation.machine_id == machine.id,
                DailyMachineAllocation.job_id == job.id,
                DailyMachineAllocation.allocation_date == alloc_d,
            )
        )
        if existing_same_day:
            existing_same_day.planned_minutes += add_mins
        else:
            db.add(
                DailyMachineAllocation(
                    machine_id=machine.id,
                    job_id=job.id,
                    allocation_date=alloc_d,
                    planned_minutes=add_mins,
                    is_locked=False,
                    overload_approved=False,
                    created_by_id=actor.id,
                )
            )
        seg_start = datetime.combine(alloc_d, datetime.min.time(), tzinfo=tz) + timedelta(hours=6)
        db.add(
            JobScheduleSegment(
                job_id=job.id,
                machine_id=machine.id,
                segment_type="PLANNED",
                segment_order=seg_order,
                start_at=seg_start,
                end_at=seg_start + timedelta(minutes=add_mins),
                planned_minutes=add_mins,
                is_actual=False,
                notes=f"Auto-scheduled starting {eff_start.isoformat()}",
            )
        )
        seg_order += 1

    job.assigned_machine_id = machine.id
    _ensure_in_queue(db, machine.id, job.id, front=False)
    db.flush()
    _sync_job_schedule_metadata(
        db,
        job=job,
        actor=actor,
        tz=tz,
        reason=f"Auto-scheduled {minutes_to_hours(plan['scheduled_minutes'])}h on {machine.machine_code}",
    )

    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_AUTO_SCHEDULE",
        entity_type="tool_job",
        entity_id=job.id,
        updated_values={
            "machine_id": machine.id,
            "start_date": eff_start.isoformat(),
            "scheduled_hours": result_payload["scheduled_hours"],
            "estimated_completion_date": result_payload["estimated_completion_date"],
        },
        reason=overload_reason or "Auto-scheduled machining hours",
    )
    emit_realtime_event(
        db,
        event_type="schedule.allocation_updated",
        entity_type="tool_job",
        entity_id=job.id,
        payload={"machine_id": machine.id, "job_id": job.id, "start_date": eff_start.isoformat()},
    )
    for dt_item in touched_dates:
        _enqueue_for_date(db, dt_item, "auto_scheduled", actor.id)
    db.commit()
    db.refresh(job)
    return result_payload


def auto_schedule_batch(
    db: Session,
    *,
    actor: WorkspaceActor,
    job_ids: Optional[List[int]] = None,
    start_date: Optional[date] = None,
    preview_only: bool = True,
    replace_existing: bool = True,
) -> Dict[str, Any]:
    """Auto-schedule multiple jobs respecting priority order and cumulative machine load."""
    priority_rank = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
    stmt = select(ToolJob).where(
        ToolJob.assigned_machine_id.is_not(None),
        ToolJob.deleted_at.is_(None),
        ToolJob.status.in_(["PENDING", "SCHEDULED", "PAUSED"]),
        ToolJob.required_minutes > 0,
        ToolJob.remaining_minutes > 0,
    )
    if job_ids:
        stmt = stmt.where(ToolJob.id.in_(job_ids))
    jobs = sorted(
        db.scalars(stmt).all(),
        key=lambda j: (
            priority_rank.get(j.priority, 2),
            j.delivery_deadline.isoformat() if j.delivery_deadline else "9999-12-31",
            j.id,
        ),
    )

    if preview_only:
        tz_name = get_settings().COMPANY_TIMEZONE
        tz = ZoneInfo(tz_name)
        eff_start = start_date or _local_today(tz_name)
        virtual_load: Dict[tuple[int, date], int] = {}
        previews: List[Dict[str, Any]] = []
        for job in jobs:
            machine = db.get(Machine, job.assigned_machine_id)
            if not machine or not machine.is_active:
                continue
            existing_allocs = db.scalars(
                select(DailyMachineAllocation).where(DailyMachineAllocation.job_id == job.id)
            ).all()
            excluded: Dict[date, int] = {}
            if replace_existing:
                for row in existing_allocs:
                    if row.allocation_date >= eff_start and not row.is_locked and row.machine_id == machine.id:
                        excluded[row.allocation_date] = excluded.get(row.allocation_date, 0) + row.planned_minutes
                locked_f = sum(r.planned_minutes for r in existing_allocs if r.allocation_date >= eff_start and r.is_locked)
                needed = max(0, job.remaining_minutes + _job_outstanding_setup_minutes(db, job) - locked_f)
            else:
                needed = max(
                    0,
                    job.remaining_minutes
                    + _job_outstanding_setup_minutes(db, job)
                    - sum(r.planned_minutes for r in existing_allocs if r.allocation_date >= eff_start),
                )
            if needed <= 0:
                continue
            plan = _plan_allocation_distribution(
                db,
                machine=machine,
                total_minutes_needed=needed,
                start_date=eff_start,
                virtual_extra_load=virtual_load,
                excluded_job_allocs_by_date=excluded,
            )
            for row in plan["daily_allocations"]:
                if row["allocated_minutes"] > 0:
                    d_obj = date.fromisoformat(row["date"])
                    key = (machine.id, d_obj)
                    virtual_load[key] = virtual_load.get(key, 0) + int(row["allocated_minutes"]) - excluded.get(d_obj, 0)
            est_end = plan["estimated_completion_date"]
            dl_date = (
                job.delivery_deadline.astimezone(tz).date()
                if (job.delivery_deadline and job.delivery_deadline.tzinfo)
                else (job.delivery_deadline.date() if job.delivery_deadline else None)
            )
            previews.append(
                {
                    "preview": True,
                    "job_id": job.id,
                    "job_number": job.job_number,
                    "tool_name": job.tool_name,
                    "machine_id": machine.id,
                    "machine_code": machine.machine_code,
                    "machine_name": machine.machine_name,
                    "start_date": eff_start.isoformat(),
                    "total_hours_to_schedule": minutes_to_hours(needed),
                    "scheduled_hours": minutes_to_hours(plan["scheduled_minutes"]),
                    "unscheduled_hours": minutes_to_hours(plan["unscheduled_minutes"]),
                    "working_days_used": plan["working_days_used"],
                    "estimated_start_date": plan["estimated_start_date"].isoformat() if plan["estimated_start_date"] else None,
                    "estimated_completion_date": est_end.isoformat() if est_end else None,
                    "delivery_deadline": job.delivery_deadline.isoformat() if job.delivery_deadline else None,
                    "exceeds_deadline": bool(est_end and dl_date and est_end > dl_date),
                    "warnings": (
                        [f"Unscheduled hours remaining: {minutes_to_hours(plan['unscheduled_minutes'])}h"]
                        if plan["unscheduled_minutes"] > 0
                        else []
                    ),
                    "daily_allocations": plan["daily_allocations"],
                }
            )
        return {"preview": True, "count": len(previews), "jobs": previews}

    applied: List[Dict[str, Any]] = []
    for job in jobs:
        applied.append(
            auto_schedule_job(
                db,
                job_id=job.id,
                actor=actor,
                machine_id=job.assigned_machine_id,
                start_date=start_date,
                preview_only=False,
                replace_existing=replace_existing,
            )
        )
    return {"preview": False, "count": len(applied), "jobs": applied}


def delete_job_safely(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
    reason: Optional[str] = None,
    source: str = "WEBSITE",
) -> Dict[str, Any]:
    """
    Safely delete or archive a job (normal or urgent), protecting running execution sessions,
    preserving historical machining hours, unblocking interrupted jobs if an urgent job is deleted,
    recording SyncDeletedJob tombstones, rebalancing capacity, and logging audits/SSE/reports.
    """
    with _JOB_STATE_LOCK:
        job = _lock_job(db, job_id)
        if job.deleted_at is not None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")

        running_sess = _active_session_for_job(db, job.id)
        if job.status == "RUNNING" or running_sess is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot delete running job {job.job_number}. Pause or stop its active execution session first.",
            )

        tz_name = get_settings().COMPANY_TIMEZONE
        tz = ZoneInfo(tz_name)
        now_utc = _now()
        today = _local_today(tz_name)
        today_dt = datetime.combine(today, datetime.min.time(), tzinfo=tz)

        job_number = job.job_number
        tool_name = job.tool_name
        order_no = (job.job_order_no or job.job_number or "").strip()
        item_no = (job.item_no or job.serial_number or "1").strip() or "1"
        assigned_machine_id = job.assigned_machine_id
        prev_status = job.status
        is_urgent_job = bool(job.is_urgent or job.priority == "URGENT")

        snapshot_dict = {
            "job_id": job.id,
            "job_number": job.job_number,
            "job_order_no": order_no,
            "item_no": item_no,
            "tool_name": job.tool_name,
            "required_hours": minutes_to_hours(job.required_minutes),
            "completed_hours": minutes_to_hours(job.completed_minutes),
            "work_status": job.status,
            "machine_id": job.assigned_machine_id,
            "priority": job.priority,
            "sync_revision": int(job.sync_revision or 1),
        }

        # Record/update sync tombstone so stale offline Excel files cannot resurrect this job
        existing_tombstone = db.scalar(
            select(SyncDeletedJob).where(
                SyncDeletedJob.company_id == job.company_id,
                func.lower(SyncDeletedJob.job_order_no) == order_no.lower(),
                func.lower(SyncDeletedJob.item_no) == item_no.lower(),
            )
        )
        if existing_tombstone:
            existing_tombstone.job_number = job_number
            existing_tombstone.deleted_revision = int(job.sync_revision or 1) + 1
            existing_tombstone.deleted_source = source
            existing_tombstone.reason = reason or existing_tombstone.reason
            existing_tombstone.server_snapshot_json = json.dumps(snapshot_dict)
            existing_tombstone.deleted_at = now_utc
        else:
            db.add(
                SyncDeletedJob(
                    company_id=job.company_id,
                    job_order_no=order_no,
                    item_no=item_no,
                    job_number=job_number,
                    deleted_revision=int(job.sync_revision or 1) + 1,
                    deleted_source=source,
                    reason=reason,
                    server_snapshot_json=json.dumps(snapshot_dict),
                    deleted_at=now_utc,
                )
            )

        # Unblock any paused job that was waiting specifically on this interrupting urgent job
        open_as_interrupter = db.scalars(
            select(JobInterruption).where(
                JobInterruption.interrupting_job_id == job.id,
                JobInterruption.resumed_at.is_(None),
            )
        ).all()
        unblocked_job_ids: List[int] = []
        for intr in open_as_interrupter:
            intr.resumed_at = now_utc
            intr.resume_notes = f"Interrupting urgent job {job_number} deleted ({reason or 'user action'})"
            paused_target = db.get(ToolJob, intr.interrupted_job_id)
            if paused_target and paused_target.deleted_at is None and paused_target.status == "PAUSED":
                other_blocker = _blocking_urgent_job_on_machine(db, paused_target.assigned_machine_id, paused_target) if paused_target.assigned_machine_id else None
                if not other_blocker or other_blocker.id == job.id:
                    paused_target.awaiting_resume = True
                    unblocked_job_ids.append(paused_target.id)

        # Close any open interruptions where this job itself was the interrupted job
        for intr in db.scalars(
            select(JobInterruption).where(
                JobInterruption.interrupted_job_id == job.id,
                JobInterruption.resumed_at.is_(None),
            )
        ).all():
            intr.resumed_at = now_utc
            intr.resume_notes = f"Interrupted job {job_number} deleted"

        # Resolve any open pending sync conflicts tied to this deleted job cleanly
        for conflict in db.scalars(
            select(SyncConflict).where(SyncConflict.job_id == job.id, SyncConflict.status == "PENDING")
        ).all():
            conflict.status = "RESOLVED_KEEP_SERVER"
            conflict.resolution_note = f"Job deleted ({reason or source})"
            conflict.resolved_at = now_utc

        # Remove queue entries
        for q in db.scalars(select(MachineJobQueue).where(MachineJobQueue.job_id == job.id)).all():
            db.delete(q)

        # Determine if historical machining records exist
        has_history = any(
            [
                job.completed_minutes > 0,
                db.scalar(select(func.count(JobExecutionSession.id)).where(JobExecutionSession.job_id == job.id)) or 0,
                db.scalar(select(func.count(JobProgressEntry.id)).where(JobProgressEntry.job_id == job.id)) or 0,
                db.scalar(
                    select(func.count(DailyMachineAllocation.id)).where(
                        DailyMachineAllocation.job_id == job.id,
                        DailyMachineAllocation.allocation_date < today,
                    )
                )
                or 0,
                db.scalar(
                    select(func.count(JobScheduleSegment.id)).where(
                        JobScheduleSegment.job_id == job.id,
                        JobScheduleSegment.is_actual.is_(True),
                    )
                )
                or 0,
            ]
        )

        if has_history:
            mode = "archived"
            job.status = "CANCELLED"
            job.awaiting_resume = False
            job.deleted_at = now_utc
            job.sync_revision = int(job.sync_revision or 1) + 1
            _clear_future_job_allocations(db, job=job, from_date=today, include_locked=True)
            for seg in db.scalars(
                select(JobScheduleSegment).where(
                    JobScheduleSegment.job_id == job.id,
                    JobScheduleSegment.is_actual.is_(False),
                    JobScheduleSegment.start_at >= today_dt,
                )
            ).all():
                db.delete(seg)
            _record_status_change(db, job, prev_status, "CANCELLED", actor.id, reason or f"Archived/deleted ({source})")
        else:
            mode = "deleted"
            for alloc in db.scalars(select(DailyMachineAllocation).where(DailyMachineAllocation.job_id == job.id)).all():
                db.delete(alloc)
            for seg in db.scalars(select(JobScheduleSegment).where(JobScheduleSegment.job_id == job.id)).all():
                db.delete(seg)
            for comp in db.scalars(select(JobMachineCompatibility).where(JobMachineCompatibility.job_id == job.id)).all():
                db.delete(comp)
            for op in db.scalars(select(JobOperation).where(JobOperation.job_id == job.id)).all():
                db.delete(op)
            for hist in db.scalars(select(JobStatusHistory).where(JobStatusHistory.job_id == job.id)).all():
                db.delete(hist)
            for intr in db.scalars(
                select(JobInterruption).where(
                    (JobInterruption.interrupted_job_id == job.id) | (JobInterruption.interrupting_job_id == job.id)
                )
            ).all():
                db.delete(intr)
            db.flush()
            db.delete(job)

        record_audit(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="URGENT_JOB_DELETE" if is_urgent_job else "JOB_DELETE",
            entity_type="tool_job",
            entity_id=job_id,
            previous_values=snapshot_dict,
            updated_values={"mode": mode, "deleted_source": source, "unblocked_job_ids": unblocked_job_ids},
            reason=reason,
        )
        _enqueue_for_date(db, today, "job_deleted", actor.id)
        emit_realtime_event(
            db,
            event_type="job.deleted",
            entity_type="tool_job",
            entity_id=job_id,
            payload={
                "job_id": job_id,
                "job_number": job_number,
                "mode": mode,
                "unblocked_job_ids": unblocked_job_ids,
            },
        )
        if assigned_machine_id:
            rebalance_machine_schedule(
                db,
                machine_id=assigned_machine_id,
                actor=actor,
                anchor_date=today,
                trigger_reason="job_deleted",
                commit=False,
            )
            _normalize_machine_queue_positions(db, assigned_machine_id)
        db.commit()
        return {
            "id": job_id,
            "job_number": job_number,
            "tool_name": tool_name,
            "deleted": True,
            "mode": mode,
            "unblocked_job_ids": unblocked_job_ids,
        }



