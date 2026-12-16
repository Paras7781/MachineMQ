import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import apply_row_lock
from app.core.security import AuthenticatedUser
from app.models.calendar import MachineDowntime
from app.models.job import (
    DailyMachineAllocation,
    JobExecutionSession,
    JobInterruption,
    JobMachineCompatibility,
    JobProgressEntry,
    JobScheduleSegment,
    JobStatusHistory,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine
from app.scheduling.calculations import (
    compute_overrun_minutes,
    compute_remaining_minutes,
    get_machine_daily_capacity_info,
    get_machine_daily_planned_minutes,
    hours_to_minutes,
    minutes_to_hours,
)
from app.services.audit_service import record_audit
from app.services.notification_service import create_notification
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration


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
    stmt = apply_row_lock(select(Machine).where(Machine.id == machine_id), db)
    machine = db.scalar(stmt)
    if not machine:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    if not machine.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Machine {machine.machine_code} is inactive")
    return machine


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


def _ensure_in_queue(db: Session, machine_id: int, job_id: int, front: bool = False) -> None:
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
        return

    if front:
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


def _apply_progress_minutes(
    db: Session,
    *,
    job: ToolJob,
    minutes_delta: int,
    actor: AuthenticatedUser,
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
    actor: AuthenticatedUser,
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
    db.flush()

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
    db.commit()
    db.refresh(session)
    return session


def update_job_progress(
    db: Session,
    *,
    job_id: int,
    hours_delta: float,
    actor: AuthenticatedUser,
    work_date: Optional[date] = None,
    is_correction: bool = False,
    reason: Optional[str] = None,
) -> ToolJob:
    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")

    if is_correction:
        if not actor.has_permission("execution:correct_history"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to correct historical progress")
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
    eff_date = work_date or _local_today(get_settings().COMPANY_TIMEZONE)

    _apply_progress_minutes(
        db,
        job=job,
        minutes_delta=minutes_delta,
        actor=actor,
        session=active_session,
        work_date=eff_date,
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
        updated_values={"completed_minutes": job.completed_minutes, "remaining_minutes": job.remaining_minutes},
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
    _enqueue_for_date(db, eff_date, "job_progress_updated", actor.id)
    db.commit()
    db.refresh(job)
    return job


def pause_job(
    db: Session,
    *,
    job_id: int,
    actor: AuthenticatedUser,
    pause_reason: str,
    safe_stop_confirmed: bool,
    hours_completed_delta: float = 0.0,
    interruption_type: str = "MANUAL_PAUSE",
) -> JobInterruption:
    if not safe_stop_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Operator safe-stop confirmation is required before pausing a machining job.",
        )
    if not pause_reason or not pause_reason.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pause reason is required.")

    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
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

    if hours_completed_delta > 0:
        _apply_progress_minutes(
            db,
            job=job,
            minutes_delta=hours_to_minutes(hours_completed_delta),
            actor=actor,
            session=active_session,
            work_date=eff_date,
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
    _enqueue_for_date(db, eff_date, "job_paused", actor.id)
    db.commit()
    db.refresh(interruption)
    return interruption


def resume_job(
    db: Session,
    *,
    job_id: int,
    actor: AuthenticatedUser,
    operator_confirmed: bool,
    notes: Optional[str] = None,
) -> JobExecutionSession:
    if not operator_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit operator confirmation is required before resuming a paused job.",
        )

    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if job.status != "PAUSED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Only a PAUSED job can be resumed (current: {job.status})")
    if not job.assigned_machine_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Job has no assigned machine")

    machine = _lock_machine(db, job.assigned_machine_id)
    if machine.operational_status in ("MAINTENANCE", "BREAKDOWN", "OFFLINE"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Machine {machine.machine_code} is {machine.operational_status} and cannot resume work.",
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
    db.flush()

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
    _enqueue_for_date(db, _local_today(get_settings().COMPANY_TIMEZONE), "job_resumed", actor.id)
    db.commit()
    db.refresh(session)
    return session


def complete_job(
    db: Session,
    *,
    job_id: int,
    actor: AuthenticatedUser,
    final_hours_delta: float = 0.0,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if job.status not in ("RUNNING", "PAUSED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only RUNNING or PAUSED jobs can be completed (current: {job.status})",
        )

    machine = _lock_machine(db, job.assigned_machine_id) if job.assigned_machine_id else None
    now = _now()
    eff_date = _local_today(get_settings().COMPANY_TIMEZONE)

    active_session = db.scalar(
        select(JobExecutionSession).where(
            JobExecutionSession.job_id == job.id,
            JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
        )
    )
    if final_hours_delta > 0:
        _apply_progress_minutes(
            db,
            job=job,
            minutes_delta=hours_to_minutes(final_hours_delta),
            actor=actor,
            session=active_session,
            work_date=eff_date,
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
        # Remove from active queue
        q_item = db.scalar(
            select(MachineJobQueue).where(MachineJobQueue.machine_id == machine.id, MachineJobQueue.job_id == job.id)
        )
        if q_item:
            db.delete(q_item)
        if not _active_session_for_machine(db, machine.id):
            machine.operational_status = "IDLE"

    # Check if completing this job frees up an interrupted paused job to resume next
    offered_resume_job: Optional[ToolJob] = None
    interruption = db.scalar(
        select(JobInterruption)
        .where(
            JobInterruption.interrupting_job_id == job.id,
            JobInterruption.resumed_at.is_(None),
        )
        .order_by(JobInterruption.id.desc())
    )
    if interruption:
        interrupted_job = db.get(ToolJob, interruption.interrupted_job_id)
        if interrupted_job and interrupted_job.status == "PAUSED":
            interrupted_job.awaiting_resume = True
            offered_resume_job = interrupted_job
            create_notification(
                db,
                category="AWAITING_RESUME",
                severity="INFO",
                title=f"Ready to Resume {interrupted_job.job_number}",
                message=f"Urgent job {job.job_number} completed. {interrupted_job.tool_name} ({minutes_to_hours(interrupted_job.remaining_minutes)}h remaining) is ready to resume.",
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
        },
    )
    _enqueue_for_date(db, eff_date, "job_completed", actor.id)
    db.commit()
    db.refresh(job)
    return {
        "completed_job": job,
        "offered_resume_job": offered_resume_job,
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
    actor: AuthenticatedUser,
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
        if not urgent_job:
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
        gen_num = job_number or f"URG-{now.strftime('%Y%m%d%H%M%S')}"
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

        # Add visual split planned continuation segment for the interrupted job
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
    _enqueue_for_date(db, eff_date, "urgent_job_inserted", actor.id)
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
    actor: AuthenticatedUser,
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
    db.commit()
    db.refresh(downtime)
    return downtime


def resolve_downtime(db: Session, *, downtime_id: int, actor: AuthenticatedUser) -> MachineDowntime:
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
    db.commit()
    db.refresh(downtime)
    return downtime


def upsert_daily_allocation(
    db: Session,
    *,
    machine_id: int,
    job_id: int,
    allocation_date: date,
    planned_hours: float,
    actor: AuthenticatedUser,
    allow_overload: bool = False,
    overload_reason: Optional[str] = None,
) -> Optional[DailyMachineAllocation]:
    machine = _lock_machine(db, machine_id)
    job = db.get(ToolJob, job_id)
    if not job:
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

    # Validate remaining job hours against total future/current planned allocations if increasing
    if planned_mins > prev_mins:
        total_job_planned = int(
            db.scalar(
                select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
                    DailyMachineAllocation.job_id == job.id,
                    DailyMachineAllocation.allocation_date >= _local_today(get_settings().COMPANY_TIMEZONE),
                )
            )
            or 0
        )
        projected_job_planned = total_job_planned - prev_mins + planned_mins
        if projected_job_planned > job.remaining_minutes and job.remaining_minutes > 0:
            # Allow within reason if explicitly overload-approved, otherwise warn/reject
            if not allow_overload:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Planned allocations ({minutes_to_hours(projected_job_planned)}h) exceed remaining hours ({minutes_to_hours(job.remaining_minutes)}h) for {job.job_number}.",
                )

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
        if not actor.has_permission("planning:approve_overload"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to authorize machine overload.",
            )
        if not overload_reason or not overload_reason.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Overload reason is required when authorizing overload planning.",
            )

    if planned_mins == 0:
        if existing:
            db.delete(existing)
        result = None
    else:
        if existing:
            existing.planned_minutes = planned_mins
            existing.overload_approved = allow_overload
            existing.overload_reason = overload_reason
            result = existing
        else:
            result = DailyMachineAllocation(
                machine_id=machine.id,
                job_id=job.id,
                allocation_date=allocation_date,
                planned_minutes=planned_mins,
                overload_approved=allow_overload,
                overload_reason=overload_reason,
                created_by_id=actor.id,
            )
            db.add(result)

        if job.status == "PENDING":
            job.status = "SCHEDULED"
            job.assigned_machine_id = job.assigned_machine_id or machine.id
            _ensure_in_queue(db, machine.id, job.id, front=False)
            _record_status_change(db, job, "PENDING", "SCHEDULED", actor.id, "Scheduled daily allocation")

        # Sync or upsert PLANNED segment for this allocation_date
        tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
        seg_start = datetime.combine(allocation_date, datetime.min.time(), tzinfo=tz) + timedelta(hours=6)
        seg_end = seg_start + timedelta(minutes=planned_mins)
        seg = db.scalar(
            select(JobScheduleSegment).where(
                JobScheduleSegment.job_id == job.id,
                JobScheduleSegment.machine_id == machine.id,
                JobScheduleSegment.segment_type == "PLANNED",
                JobScheduleSegment.start_at >= datetime.combine(allocation_date, datetime.min.time(), tzinfo=tz),
                JobScheduleSegment.start_at < datetime.combine(allocation_date + timedelta(days=1), datetime.min.time(), tzinfo=tz),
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
                    notes="Monthly plan allocation",
                )
            )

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
        updated_values={"planned_minutes": planned_mins, "overload_approved": allow_overload},
        reason=overload_reason,
    )
    emit_realtime_event(
        db,
        event_type="schedule.allocation_updated",
        entity_type="machine",
        entity_id=machine.id,
        payload={"machine_id": machine.id, "job_id": job.id, "date": allocation_date.isoformat()},
    )
    _enqueue_for_date(db, allocation_date, "allocation_updated", actor.id)
    db.commit()
    if result:
        db.refresh(result)
    return result

