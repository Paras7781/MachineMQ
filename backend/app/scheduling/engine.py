import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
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
    actor: WorkspaceActor,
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
    actor: WorkspaceActor,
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
    _enqueue_for_date(db, _local_today(get_settings().COMPANY_TIMEZONE), "job_resumed", actor.id)
    db.commit()
    db.refresh(session)
    return session


def complete_job(
    db: Session,
    *,
    job_id: int,
    actor: WorkspaceActor,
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

    # Rebalance DailyMachineAllocation rows for the urgent job and any displaced allocated jobs on this machine
    tz_zone = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    urgent_total_mins = urgent_duration_mins + setup_mins
    urgent_touched_dates: set[date] = {eff_date}

    # Find jobs on this machine that already had allocations on or after eff_date
    future_allocs = db.scalars(
        select(DailyMachineAllocation)
        .where(
            DailyMachineAllocation.machine_id == machine.id,
            DailyMachineAllocation.allocation_date >= eff_date,
        )
        .order_by(DailyMachineAllocation.allocation_date.asc())
    ).all()
    queue_order_rows = db.scalars(
        select(MachineJobQueue)
        .where(MachineJobQueue.machine_id == machine.id)
        .order_by(MachineJobQueue.queue_position.asc())
    ).all()
    queue_pos_map = {q.job_id: q.queue_position for q in queue_order_rows}

    displaced_totals: Dict[int, int] = {}
    for row in future_allocs:
        if row.job_id == urgent_job.id:
            urgent_touched_dates.add(row.allocation_date)
            db.delete(row)
            continue
        # Interrupted job or queued jobs with future allocations get rebalanced around the urgent job
        if running_job and row.job_id == running_job.id:
            displaced_totals[row.job_id] = running_job.remaining_minutes
        else:
            displaced_totals[row.job_id] = displaced_totals.get(row.job_id, 0) + row.planned_minutes
        urgent_touched_dates.add(row.allocation_date)
        db.delete(row)

    # Also clear non-actual future PLANNED segments for displaced jobs on this machine before rebuilding them
    displaced_job_ids = list(displaced_totals.keys())
    eff_day_start = datetime.combine(eff_date, datetime.min.time(), tzinfo=tz_zone)
    if displaced_job_ids:
        old_future_segs = db.scalars(
            select(JobScheduleSegment).where(
                JobScheduleSegment.machine_id == machine.id,
                JobScheduleSegment.job_id.in_(displaced_job_ids),
                JobScheduleSegment.segment_type == "PLANNED",
                JobScheduleSegment.is_actual.is_(False),
                JobScheduleSegment.start_at >= eff_day_start,
            )
        ).all()
        for seg in old_future_segs:
            db.delete(seg)
    db.flush()

    urgent_plan = _plan_allocation_distribution(
        db,
        machine=machine,
        total_minutes_needed=urgent_total_mins,
        start_date=eff_date,
    )
    for entry in urgent_plan["daily_allocations"]:
        add_mins = int(entry["allocated_minutes"])
        if add_mins <= 0:
            continue
        alloc_d = date.fromisoformat(entry["date"])
        urgent_touched_dates.add(alloc_d)
        db.add(
            DailyMachineAllocation(
                machine_id=machine.id,
                job_id=urgent_job.id,
                allocation_date=alloc_d,
                planned_minutes=add_mins,
                overload_approved=False,
                created_by_id=actor.id,
            )
        )
    db.flush()

    # Rebalance interrupted running job first, then remaining displaced jobs in queue order
    ordered_displaced = sorted(
        displaced_job_ids,
        key=lambda jid: (0 if (running_job and jid == running_job.id) else 1, queue_pos_map.get(jid, 999999), jid),
    )
    for d_job_id in ordered_displaced:
        d_job = db.get(ToolJob, d_job_id)
        if not d_job or d_job.status in ("COMPLETED", "CANCELLED"):
            continue
        needed = min(d_job.remaining_minutes, displaced_totals.get(d_job_id, 0)) if running_job is None or d_job_id != running_job.id else d_job.remaining_minutes
        if needed <= 0:
            continue
        d_plan = _plan_allocation_distribution(
            db,
            machine=machine,
            total_minutes_needed=needed,
            start_date=eff_date,
        )
        d_seg_order = (
            db.scalar(
                select(func.coalesce(func.max(JobScheduleSegment.segment_order), 0)).where(
                    JobScheduleSegment.job_id == d_job.id
                )
            )
            or 0
        ) + 1
        for entry in d_plan["daily_allocations"]:
            add_mins = int(entry["allocated_minutes"])
            if add_mins <= 0:
                continue
            alloc_d = date.fromisoformat(entry["date"])
            urgent_touched_dates.add(alloc_d)
            db.add(
                DailyMachineAllocation(
                    machine_id=machine.id,
                    job_id=d_job.id,
                    allocation_date=alloc_d,
                    planned_minutes=add_mins,
                    overload_approved=False,
                    created_by_id=actor.id,
                )
            )
            seg_start = datetime.combine(alloc_d, datetime.min.time(), tzinfo=tz_zone) + timedelta(hours=6)
            db.add(
                JobScheduleSegment(
                    job_id=d_job.id,
                    machine_id=machine.id,
                    segment_type="PLANNED",
                    segment_order=d_seg_order,
                    start_at=seg_start,
                    end_at=seg_start + timedelta(minutes=add_mins),
                    planned_minutes=add_mins,
                    is_actual=False,
                    notes=f"Rescheduled after urgent job {urgent_job.job_number}",
                )
            )
            d_seg_order += 1
        db.flush()
        if d_plan["estimated_completion_date"] is not None:
            d_job.planned_completion_at = datetime.combine(
                d_plan["estimated_completion_date"], datetime.min.time(), tzinfo=tz_zone
            ) + timedelta(hours=6)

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

        # Ensure interrupted job still has a continuation Gantt segment if it had no daily allocations
        if running_job.id not in displaced_totals:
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
    actor: WorkspaceActor,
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
    touched_dates = {allocation_date}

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

    # Validate remaining job hours (+ setup if work not started yet) against planned allocations if increasing
    if planned_mins > prev_mins and not allow_overload:
        alloc_sum_stmt = select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
            DailyMachineAllocation.job_id == job.id
        )
        if job.completed_minutes > 0:
            cutoff = min(_local_today(get_settings().COMPANY_TIMEZONE), allocation_date)
            alloc_sum_stmt = alloc_sum_stmt.where(DailyMachineAllocation.allocation_date >= cutoff)
        total_job_planned = int(db.scalar(alloc_sum_stmt) or 0)
        projected_job_planned = total_job_planned - prev_mins + planned_mins
        max_allocatable_mins = job.remaining_minutes + (job.setup_minutes if job.completed_minutes == 0 else 0)
        if projected_job_planned > max_allocatable_mins and max_allocatable_mins > 0:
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
                    notes="Monthly plan allocation",
                )
            )
        db.flush()
        _sync_job_schedule_metadata(db, job=job, actor=actor, tz=tz, reason="Scheduled daily allocation")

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
    for dt_item in touched_dates:
        _enqueue_for_date(db, dt_item, "allocation_updated", actor.id)
    db.commit()
    if result:
        db.refresh(result)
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
) -> Dict[str, Any]:
    """Compute a day-by-day capacity-aware allocation plan without mutating the database."""
    remaining = max(0, int(total_minutes_needed))
    day_entries: List[Dict[str, Any]] = []
    first_alloc_date: Optional[date] = None
    last_alloc_date: Optional[date] = None
    working_days_used = 0
    extra = virtual_extra_load or {}
    excluded = excluded_job_allocs_by_date or {}

    for offset in range(max_horizon_days):
        if remaining <= 0:
            break
        d = start_date + timedelta(days=offset)
        avail_mins, is_holiday, holiday_name = get_machine_daily_capacity_info(db, machine, d)
        db_planned = get_machine_daily_planned_minutes(db, machine.id, d)
        existing_without_replaced = max(0, db_planned - excluded.get(d, 0) + extra.get((machine.id, d), 0))
        free_mins = max(0, avail_mins - existing_without_replaced)
        add_mins = min(remaining, free_mins) if (avail_mins > 0 and free_mins > 0) else 0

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
    """Automatically distribute a job's schedulable hours across available working days of a machine."""
    job = db.get(ToolJob, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if job.status in ("COMPLETED", "CANCELLED"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot auto-schedule a {job.status} job.")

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
    eff_start = start_date or _local_today(tz_name)

    existing_allocs = db.scalars(
        select(DailyMachineAllocation).where(DailyMachineAllocation.job_id == job.id)
    ).all()
    excluded_by_date: Dict[date, int] = {}
    if replace_existing:
        for row in existing_allocs:
            if row.machine_id == machine.id:
                excluded_by_date[row.allocation_date] = excluded_by_date.get(row.allocation_date, 0) + row.planned_minutes
        needed_mins = job.remaining_minutes + (job.setup_minutes if job.completed_minutes == 0 else 0)
    else:
        already_allocated = sum(r.planned_minutes for r in existing_allocs)
        total_req = job.remaining_minutes + (job.setup_minutes if job.completed_minutes == 0 else 0)
        needed_mins = max(0, total_req - already_allocated)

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
            touched_dates.add(row.allocation_date)
            db.delete(row)
        old_segs = db.scalars(
            select(JobScheduleSegment).where(
                JobScheduleSegment.job_id == job.id,
                JobScheduleSegment.segment_type == "PLANNED",
                JobScheduleSegment.is_actual.is_(False),
            )
        ).all()
        for seg in old_segs:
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
        db.add(
            DailyMachineAllocation(
                machine_id=machine.id,
                job_id=job.id,
                allocation_date=alloc_d,
                planned_minutes=add_mins,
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
        ToolJob.status.in_(["PENDING", "SCHEDULED", "PAUSED"]),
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
                    if row.machine_id == machine.id:
                        excluded[row.allocation_date] = excluded.get(row.allocation_date, 0) + row.planned_minutes
                needed = job.remaining_minutes + (job.setup_minutes if job.completed_minutes == 0 else 0)
            else:
                needed = max(
                    0,
                    job.remaining_minutes
                    + (job.setup_minutes if job.completed_minutes == 0 else 0)
                    - sum(r.planned_minutes for r in existing_allocs),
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


