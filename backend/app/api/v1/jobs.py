from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.job import (
    DailyMachineAllocation,
    JobExecutionSession,
    JobInterruption,
    JobMachineCompatibility,
    JobProgressEntry,
    JobStatusHistory,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine
from app.scheduling.calculations import compute_remaining_minutes, hours_to_minutes, minutes_to_hours
from app.scheduling.engine import (
    _clear_future_job_allocations,
    _ensure_in_queue,
    _job_outstanding_setup_minutes,
    auto_schedule_job,
    complete_job,
    delete_job_safely,
    insert_urgent_job,
    pause_job,
    reattribute_progress_entry,
    rebalance_machine_schedule,
    report_breakdown,
    resume_job,
    revise_job_estimate,
    start_job,
    update_job_progress,
)
from app.schemas.job import (
    BreakdownReportRequest,
    JobCancelRequest,
    JobCompleteRequest,
    JobCreate,
    JobOut,
    JobPauseRequest,
    JobProgressReattributeRequest,
    JobProgressRequest,
    JobResumeRequest,
    JobReviseEstimateRequest,
    JobStartRequest,
    JobUpdate,
    UrgentJobInsertRequest,
)
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration
from app.services.tools_catalog_service import validate_tool_and_description

router = APIRouter(prefix="/jobs", tags=["Tool Jobs & Execution"])


def _format_hms(seconds: int) -> str:
    hrs = seconds // 3600
    mins = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def _job_allocation_totals(db: Session, job: ToolJob) -> tuple[int, int, int]:
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    total_alloc = int(
        db.scalar(
            select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
                DailyMachineAllocation.job_id == job.id
            )
        )
        or 0
    )
    future_alloc = int(
        db.scalar(
            select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
                DailyMachineAllocation.job_id == job.id,
                DailyMachineAllocation.allocation_date >= today,
            )
        )
        or 0
    )
    outstanding_setup = _job_outstanding_setup_minutes(db, job)
    return total_alloc, future_alloc, outstanding_setup


def _serialize_job(
    job: ToolJob,
    allocated_mins: int = 0,
    future_planned_mins: int = 0,
    outstanding_setup_mins: int = 0,
) -> JobOut:
    pct = round((job.completed_minutes / job.required_minutes) * 100, 1) if job.required_minutes > 0 else 0.0
    required_future_mins = (
        max(0, job.remaining_minutes) + outstanding_setup_mins
        if job.status not in ("COMPLETED", "CANCELLED")
        else 0
    )
    unalloc_mins = max(0, required_future_mins - future_planned_mins)
    is_under_scheduled = required_future_mins > 0 and future_planned_mins < required_future_mins
    return JobOut(
        id=job.id,
        job_number=job.job_number,
        serial_number=job.serial_number,
        job_order_no=job.job_order_no or job.job_number,
        item_no=job.item_no or job.serial_number,
        sync_revision=int(getattr(job, "sync_revision", 1) or 1),
        tool_name=job.tool_name,
        tool_number=job.tool_number,
        description=job.description,
        customer_name=job.customer_name,
        project_name=job.project_name,
        operation_type=job.operation_type,
        catalog_tool_id=job.catalog_tool_id,
        catalog_tool_name=job.catalog_tool.name if job.catalog_tool else None,
        catalog_item_description_id=job.catalog_item_description_id,
        catalog_item_description_name=(
            job.catalog_item_description.name if job.catalog_item_description else None
        ),
        required_hours=minutes_to_hours(job.required_minutes),
        completed_hours=minutes_to_hours(job.completed_minutes),
        remaining_hours=minutes_to_hours(job.remaining_minutes),
        allocated_hours=minutes_to_hours(allocated_mins),
        future_planned_hours=minutes_to_hours(future_planned_mins),
        setup_hours=minutes_to_hours(job.setup_minutes),
        outstanding_setup_hours=minutes_to_hours(outstanding_setup_mins),
        unallocated_hours=minutes_to_hours(unalloc_mins),
        is_under_scheduled=is_under_scheduled,
        progress_pct=pct,
        is_overrun=job.is_overrun,
        overrun_hours=minutes_to_hours(job.overrun_minutes),
        assigned_machine_id=job.assigned_machine_id,
        assigned_machine_code=job.assigned_machine.machine_code if job.assigned_machine else None,
        assigned_machine_name=job.assigned_machine.machine_name if job.assigned_machine else None,
        compatible_machine_ids=[c.machine_id for c in job.compatible_machines],
        assigned_operator_id=job.assigned_operator_id,
        assigned_operator_name=job.assigned_operator.full_name if job.assigned_operator else None,
        priority=job.priority,
        status=job.status,
        awaiting_resume=job.awaiting_resume,
        is_urgent=job.is_urgent,
        planned_start_at=job.planned_start_at,
        planned_completion_at=job.planned_completion_at,
        actual_start_at=job.actual_start_at,
        actual_completion_at=job.actual_completion_at,
        delivery_deadline=job.delivery_deadline,
        notes=job.notes,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


@router.get("")
def list_jobs(
    search: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    priority: Optional[str] = Query(None),
    machine_id: Optional[int] = Query(None),
    urgent_only: Optional[bool] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    stmt = select(ToolJob).options(
        joinedload(ToolJob.assigned_machine),
        joinedload(ToolJob.assigned_operator),
        joinedload(ToolJob.compatible_machines),
        joinedload(ToolJob.catalog_tool),
        joinedload(ToolJob.catalog_item_description),
    ).where(ToolJob.company_id == current_user.company_id, ToolJob.deleted_at.is_(None))
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                ToolJob.job_number.ilike(pattern),
                ToolJob.serial_number.ilike(pattern),
                ToolJob.tool_name.ilike(pattern),
                ToolJob.customer_name.ilike(pattern),
            )
        )
    if status_filter:
        stmt = stmt.where(ToolJob.status == status_filter)
    if priority:
        stmt = stmt.where(ToolJob.priority == priority)
    if machine_id is not None:
        stmt = stmt.where(ToolJob.assigned_machine_id == machine_id)
    if urgent_only:
        stmt = stmt.where(ToolJob.is_urgent.is_(True))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int(db.scalar(count_stmt) or 0)

    items = (
        db.scalars(
            stmt.order_by(ToolJob.is_urgent.desc(), ToolJob.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    job_ids = [j.id for j in items]
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    alloc_map: dict[int, int] = {}
    future_map: dict[int, int] = {}
    if job_ids:
        alloc_rows = db.execute(
            select(DailyMachineAllocation.job_id, func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0))
            .where(DailyMachineAllocation.job_id.in_(job_ids))
            .group_by(DailyMachineAllocation.job_id)
        ).all()
        alloc_map = {int(jid): int(mins or 0) for jid, mins in alloc_rows}

        future_rows = db.execute(
            select(DailyMachineAllocation.job_id, func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0))
            .where(DailyMachineAllocation.job_id.in_(job_ids), DailyMachineAllocation.allocation_date >= today)
            .group_by(DailyMachineAllocation.job_id)
        ).all()
        future_map = {int(jid): int(mins or 0) for jid, mins in future_rows}

    return {
        "items": [
            _serialize_job(
                j,
                alloc_map.get(j.id, 0),
                future_map.get(j.id, 0),
                _job_outstanding_setup_minutes(db, j),
            )
            for j in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def create_job(
    payload: JobCreate,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    existing_same_num = db.scalar(
        select(ToolJob).where(
            ToolJob.company_id == current_user.company_id,
            ToolJob.job_number == payload.job_number,
        )
    )
    if existing_same_num:
        if existing_same_num.deleted_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Job number belongs to an archived historical job. Use a new job number to preserve history.",
            )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job number already exists")

    req_mins = hours_to_minutes(payload.required_hours)
    setup_mins = hours_to_minutes(payload.setup_hours)
    # Never mark a job SCHEDULED solely from machine assignment; require actual date-wise allocations
    initial_status = "PENDING"

    if payload.assigned_machine_id:
        machine = db.scalar(
            select(Machine).where(
                Machine.id == payload.assigned_machine_id,
                Machine.company_id == current_user.company_id,
            )
        )
        if not machine or not machine.is_active or machine.deleted_at is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or inactive assigned machine")
        if payload.compatible_machine_ids and payload.assigned_machine_id not in payload.compatible_machine_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Assigned machine is not in the compatible machine list.",
            )

    cat_tool_id, cat_desc_id = validate_tool_and_description(
        db,
        company_id=current_user.company_id,
        catalog_tool_id=payload.catalog_tool_id,
        catalog_item_description_id=payload.catalog_item_description_id,
    )

    job = ToolJob(
        company_id=current_user.company_id,
        job_number=payload.job_number,
        serial_number=payload.serial_number,
        job_order_no=payload.job_order_no or payload.job_number,
        item_no=payload.item_no or payload.serial_number,
        tool_name=payload.tool_name,
        tool_number=payload.tool_number,
        description=payload.description,
        customer_name=payload.customer_name,
        project_name=payload.project_name,
        operation_type=payload.operation_type,
        catalog_tool_id=cat_tool_id,
        catalog_item_description_id=cat_desc_id,
        required_minutes=req_mins,
        completed_minutes=0,
        remaining_minutes=req_mins,
        setup_minutes=setup_mins,
        assigned_machine_id=payload.assigned_machine_id,
        assigned_operator_id=payload.assigned_operator_id,
        priority=payload.priority,
        status=initial_status,
        is_urgent=payload.priority == "URGENT",
        planned_start_at=payload.planned_start_at,
        planned_completion_at=payload.planned_completion_at,
        delivery_deadline=payload.delivery_deadline,
        notes=payload.notes,
        created_by_id=current_user.id,
    )
    db.add(job)
    db.flush()

    for m_id in set(payload.compatible_machine_ids):
        db.add(JobMachineCompatibility(job_id=job.id, machine_id=m_id))

    if payload.assigned_machine_id:
        _ensure_in_queue(db, payload.assigned_machine_id, job.id, front=(job.priority == "URGENT" or job.is_urgent))

    db.add(JobStatusHistory(job_id=job.id, from_status=None, to_status=initial_status, changed_by_id=current_user.id, reason="Job created"))
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="JOB_CREATE",
        entity_type="tool_job",
        entity_id=job.id,
        updated_values={"job_number": job.job_number, "required_minutes": req_mins, "machine_id": job.assigned_machine_id},
    )
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    enqueue_report_regeneration(db, company_id=current_user.company_id, planning_year=today.year, planning_month=today.month, trigger_reason="job_created", triggered_by_id=current_user.id)
    emit_realtime_event(db, company_id=current_user.company_id, event_type="job.created", entity_type="tool_job", entity_id=job.id, payload={"job_id": job.id})
    db.commit()

    if payload.auto_schedule and payload.assigned_machine_id:
        rebalance_machine_schedule(
            db,
            machine_id=payload.assigned_machine_id,
            actor=current_user,
            job_start_overrides=({job.id: payload.schedule_start_date} if payload.schedule_start_date else None),
            trigger_reason="job_created",
            commit=True,
        )

    loaded = db.scalar(
        select(ToolJob)
        .options(
            joinedload(ToolJob.assigned_machine),
            joinedload(ToolJob.assigned_operator),
            joinedload(ToolJob.compatible_machines),
            joinedload(ToolJob.catalog_tool),
            joinedload(ToolJob.catalog_item_description),
        )
        .where(ToolJob.id == job.id)
    )
    a_tot, a_fut, o_setup = _job_allocation_totals(db, loaded)
    return _serialize_job(loaded, a_tot, a_fut, o_setup)


@router.get("/{job_id}", response_model=JobOut)
def get_job(
    job_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ToolJob)
        .options(
            joinedload(ToolJob.assigned_machine),
            joinedload(ToolJob.assigned_operator),
            joinedload(ToolJob.compatible_machines),
            joinedload(ToolJob.catalog_tool),
            joinedload(ToolJob.catalog_item_description),
        )
        .where(
            ToolJob.id == job_id,
            ToolJob.company_id == current_user.company_id,
            ToolJob.deleted_at.is_(None),
        )
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    a_tot, a_fut, o_setup = _job_allocation_totals(db, job)
    return _serialize_job(job, a_tot, a_fut, o_setup)


@router.patch("/{job_id}", response_model=JobOut)
def update_job(
    job_id: int,
    payload: JobUpdate,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ToolJob)
        .options(joinedload(ToolJob.compatible_machines))
        .where(
            ToolJob.id == job_id,
            ToolJob.company_id == current_user.company_id,
            ToolJob.deleted_at.is_(None),
        )
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")

    prev = {"required_minutes": job.required_minutes, "assigned_machine_id": job.assigned_machine_id, "priority": job.priority}
    prev_machine_id = job.assigned_machine_id
    needs_rebalance = False

    if payload.tool_name is not None:
        job.tool_name = payload.tool_name
    if payload.tool_number is not None:
        job.tool_number = payload.tool_number
    if payload.description is not None:
        job.description = payload.description
    if payload.customer_name is not None:
        job.customer_name = payload.customer_name
    if payload.project_name is not None:
        job.project_name = payload.project_name
    if payload.operation_type is not None:
        job.operation_type = payload.operation_type
    if any(k in payload.model_fields_set for k in ("catalog_tool_id", "catalog_item_description_id")):
        new_t = payload.catalog_tool_id if "catalog_tool_id" in payload.model_fields_set else job.catalog_tool_id
        new_d = (
            payload.catalog_item_description_id
            if "catalog_item_description_id" in payload.model_fields_set
            else job.catalog_item_description_id
        )
        t_id, d_id = validate_tool_and_description(
            db,
            company_id=current_user.company_id,
            catalog_tool_id=new_t,
            catalog_item_description_id=new_d,
        )
        job.catalog_tool_id = t_id
        job.catalog_item_description_id = d_id
    if payload.required_hours is not None:
        new_req = hours_to_minutes(payload.required_hours)
        if new_req != job.required_minutes:
            needs_rebalance = True
        job.required_minutes = new_req
        job.remaining_minutes = compute_remaining_minutes(job.required_minutes, job.completed_minutes)
        job.overrun_minutes = max(0, job.completed_minutes - job.required_minutes)
        job.is_overrun = job.overrun_minutes > 0
    if payload.setup_hours is not None:
        new_setup = hours_to_minutes(payload.setup_hours)
        if new_setup != job.setup_minutes:
            needs_rebalance = True
        job.setup_minutes = new_setup
    if payload.priority is not None:
        if payload.priority != job.priority:
            needs_rebalance = True
        job.priority = payload.priority
        job.is_urgent = payload.priority == "URGENT"
        if job.assigned_machine_id:
            _ensure_in_queue(db, job.assigned_machine_id, job.id, front=job.is_urgent)
    if payload.planned_start_at is not None:
        job.planned_start_at = payload.planned_start_at
    if payload.planned_completion_at is not None:
        job.planned_completion_at = payload.planned_completion_at
    if payload.delivery_deadline is not None:
        job.delivery_deadline = payload.delivery_deadline
    if payload.assigned_operator_id is not None:
        job.assigned_operator_id = payload.assigned_operator_id
    if payload.notes is not None:
        job.notes = payload.notes
    if payload.compatible_machine_ids is not None:
        for c in list(job.compatible_machines):
            db.delete(c)
        db.flush()
        for m_id in set(payload.compatible_machine_ids):
            db.add(JobMachineCompatibility(job_id=job.id, machine_id=m_id))
    if "assigned_machine_id" in payload.model_fields_set and payload.assigned_machine_id != job.assigned_machine_id:
        needs_rebalance = True
        if payload.assigned_machine_id is None:
            job.assigned_machine_id = None
            _ensure_in_queue(db, None, job.id)
            has_allocs = db.scalar(
                select(func.count(DailyMachineAllocation.id)).where(
                    DailyMachineAllocation.job_id == job.id, DailyMachineAllocation.planned_minutes > 0
                )
            )
            if job.status == "SCHEDULED" and not has_allocs:
                job.status = "PENDING"
        else:
            machine = db.scalar(
                select(Machine).where(
                    Machine.id == payload.assigned_machine_id,
                    Machine.company_id == current_user.company_id,
                )
            )
            if not machine or not machine.is_active:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or inactive assigned machine")
            compat_ids = [c.machine_id for c in job.compatible_machines] if payload.compatible_machine_ids is None else payload.compatible_machine_ids
            if compat_ids and payload.assigned_machine_id not in compat_ids:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Assigned machine is not compatible with job")
            job.assigned_machine_id = payload.assigned_machine_id
            _ensure_in_queue(db, payload.assigned_machine_id, job.id, front=(job.priority == "URGENT" or job.is_urgent))

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="JOB_UPDATE",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values=prev,
        updated_values={"required_minutes": job.required_minutes, "assigned_machine_id": job.assigned_machine_id, "priority": job.priority},
    )
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    enqueue_report_regeneration(db, company_id=current_user.company_id, planning_year=today.year, planning_month=today.month, trigger_reason="job_updated", triggered_by_id=current_user.id)
    emit_realtime_event(db, company_id=current_user.company_id, event_type="job.updated", entity_type="tool_job", entity_id=job.id, payload={"job_id": job.id})
    db.commit()

    if payload.auto_schedule and (needs_rebalance or payload.schedule_start_date):
        if job.assigned_machine_id is None or (prev_machine_id and prev_machine_id != job.assigned_machine_id):
            _clear_future_job_allocations(db, job=job, from_date=today, include_locked=False)
            if prev_machine_id:
                rebalance_machine_schedule(
                    db,
                    machine_id=prev_machine_id,
                    actor=current_user,
                    trigger_reason="job_reassigned",
                    commit=True,
                )
        if job.assigned_machine_id and job.status not in ("COMPLETED", "CANCELLED"):
            rebalance_machine_schedule(
                db,
                machine_id=job.assigned_machine_id,
                actor=current_user,
                job_start_overrides=({job.id: payload.schedule_start_date} if payload.schedule_start_date else None),
                trigger_reason="job_updated",
                commit=True,
            )

    loaded = db.scalar(
        select(ToolJob)
        .options(
            joinedload(ToolJob.assigned_machine),
            joinedload(ToolJob.assigned_operator),
            joinedload(ToolJob.compatible_machines),
            joinedload(ToolJob.catalog_tool),
            joinedload(ToolJob.catalog_item_description),
        )
        .where(ToolJob.id == job.id)
    )
    a_tot, a_fut, o_setup = _job_allocation_totals(db, loaded)
    return _serialize_job(loaded, a_tot, a_fut, o_setup)


@router.post("/{job_id}/start")
def api_start_job(
    job_id: int,
    payload: JobStartRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job_chk = db.scalar(select(ToolJob).where(ToolJob.id == job_id, ToolJob.company_id == current_user.company_id, ToolJob.deleted_at.is_(None)))
    if not job_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if payload.machine_id is not None:
        m_chk = db.scalar(select(Machine).where(Machine.id == payload.machine_id, Machine.company_id == current_user.company_id))
        if not m_chk:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    session = start_job(
        db,
        job_id=job_id,
        machine_id=payload.machine_id,
        actor=current_user,
        setup_hours=payload.setup_hours,
        notes=payload.notes,
    )
    started_utc = session.started_at if session.started_at.tzinfo else session.started_at.replace(tzinfo=timezone.utc)
    return {
        "session_id": session.id,
        "job_id": session.job_id,
        "machine_id": session.machine_id,
        "status": "RUNNING",
        "started_at": started_utc.isoformat(),
    }


@router.post("/{job_id}/progress")
def api_update_progress(
    job_id: int,
    payload: JobProgressRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job = update_job_progress(
        db,
        job_id=job_id,
        hours_delta=payload.hours_delta,
        actor=current_user,
        work_date=payload.work_date,
        work_date_start=payload.work_date_start,
        work_date_end=payload.work_date_end,
        is_correction=payload.is_correction,
        reason=payload.reason,
    )
    return {
        "job_id": job.id,
        "completed_hours": minutes_to_hours(job.completed_minutes),
        "remaining_hours": minutes_to_hours(job.remaining_minutes),
        "is_overrun": job.is_overrun,
        "overrun_hours": minutes_to_hours(job.overrun_minutes),
    }


@router.patch("/{job_id}/progress/{entry_id}/reattribute")
def api_reattribute_progress_entry(
    job_id: int,
    entry_id: int,
    payload: JobProgressReattributeRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job = reattribute_progress_entry(
        db,
        job_id=job_id,
        entry_id=entry_id,
        actor=current_user,
        work_date=payload.work_date,
        work_date_start=payload.work_date_start,
        work_date_end=payload.work_date_end,
        reason=payload.reason,
    )
    return {
        "job_id": job.id,
        "completed_hours": minutes_to_hours(job.completed_minutes),
        "remaining_hours": minutes_to_hours(job.remaining_minutes),
    }


@router.post("/{job_id}/revise-estimate")
def api_revise_job_estimate(
    job_id: int,
    payload: JobReviseEstimateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job = revise_job_estimate(
        db,
        job_id=job_id,
        actor=current_user,
        additional_remaining_hours=payload.additional_remaining_hours,
        revised_required_hours=payload.revised_required_hours,
        reason=payload.reason,
    )
    return {
        "job_id": job.id,
        "required_hours": minutes_to_hours(job.required_minutes),
        "completed_hours": minutes_to_hours(job.completed_minutes),
        "remaining_hours": minutes_to_hours(job.remaining_minutes),
        "is_overrun": job.is_overrun,
        "overrun_hours": minutes_to_hours(job.overrun_minutes),
    }


@router.post("/{job_id}/pause")
def api_pause_job(
    job_id: int,
    payload: JobPauseRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job_chk = db.scalar(select(ToolJob).where(ToolJob.id == job_id, ToolJob.company_id == current_user.company_id, ToolJob.deleted_at.is_(None)))
    if not job_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    interruption = pause_job(
        db,
        job_id=job_id,
        actor=current_user,
        pause_reason=payload.pause_reason,
        safe_stop_confirmed=payload.safe_stop_confirmed,
        hours_completed_delta=payload.hours_completed_delta,
        work_date=payload.work_date,
        work_date_start=payload.work_date_start,
        work_date_end=payload.work_date_end,
    )
    return {
        "interruption_id": interruption.id,
        "job_id": job_id,
        "status": "PAUSED",
        "preserved_completed_hours": minutes_to_hours(interruption.pre_pause_completed_minutes),
        "preserved_remaining_hours": minutes_to_hours(interruption.pre_pause_remaining_minutes),
    }


@router.post("/{job_id}/resume")
def api_resume_job(
    job_id: int,
    payload: JobResumeRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job_chk = db.scalar(select(ToolJob).where(ToolJob.id == job_id, ToolJob.company_id == current_user.company_id, ToolJob.deleted_at.is_(None)))
    if not job_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    session = resume_job(
        db,
        job_id=job_id,
        actor=current_user,
        operator_confirmed=payload.operator_confirmed,
        notes=payload.notes,
    )
    job = db.get(ToolJob, job_id)
    return {
        "session_id": session.id,
        "job_id": job_id,
        "status": "RUNNING",
        "started_at": (session.started_at if session.started_at.tzinfo else session.started_at.replace(tzinfo=timezone.utc)).isoformat(),
        "completed_hours": minutes_to_hours(job.completed_minutes) if job else 0.0,
        "remaining_hours": minutes_to_hours(job.remaining_minutes) if job else 0.0,
    }


@router.post("/{job_id}/complete")
def api_complete_job(
    job_id: int,
    payload: JobCompleteRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job_chk = db.scalar(select(ToolJob).where(ToolJob.id == job_id, ToolJob.company_id == current_user.company_id, ToolJob.deleted_at.is_(None)))
    if not job_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    res = complete_job(
        db,
        job_id=job_id,
        actor=current_user,
        final_hours_delta=payload.final_hours_delta,
        work_date=payload.work_date,
        work_date_start=payload.work_date_start,
        work_date_end=payload.work_date_end,
        physical_readiness_confirmed=payload.physical_readiness_confirmed,
        notes=payload.notes,
    )
    offered = res["offered_resume_job"]
    auto_resumed = res.get("auto_resumed_job")
    return {
        "job_id": res["completed_job"].id,
        "status": "COMPLETED",
        "auto_resumed": bool(auto_resumed),
        "resumed_session_id": res.get("resumed_session_id"),
        "offered_resume_job": (
            {
                "id": offered.id,
                "job_number": offered.job_number,
                "tool_name": offered.tool_name,
                "status": offered.status,
                "remaining_hours": minutes_to_hours(offered.remaining_minutes),
            }
            if offered
            else None
        ),
    }


@router.post("/{job_id}/cancel")
def api_cancel_job(
    job_id: int,
    payload: JobCancelRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ToolJob).where(
            ToolJob.id == job_id,
            ToolJob.company_id == current_user.company_id,
            ToolJob.deleted_at.is_(None),
        )
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    if job.status == "RUNNING":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pause or stop running job before cancelling")
    prev = job.status
    job.status = "CANCELLED"
    job.awaiting_resume = False
    for q in db.scalars(select(MachineJobQueue).where(MachineJobQueue.job_id == job.id)).all():
        db.delete(q)
    db.add(JobStatusHistory(job_id=job.id, from_status=prev, to_status="CANCELLED", changed_by_id=current_user.id, reason=payload.reason))
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="JOB_CANCEL",
        entity_type="tool_job",
        entity_id=job.id,
        previous_values={"status": prev},
        updated_values={"status": "CANCELLED"},
        reason=payload.reason,
    )
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    enqueue_report_regeneration(db, company_id=current_user.company_id, planning_year=today.year, planning_month=today.month, trigger_reason="job_cancelled", triggered_by_id=current_user.id)
    emit_realtime_event(db, company_id=current_user.company_id, event_type="job.cancelled", entity_type="tool_job", entity_id=job.id, payload={"job_id": job.id})
    if job.assigned_machine_id:
        rebalance_machine_schedule(
            db,
            machine_id=job.assigned_machine_id,
            actor=current_user,
            anchor_date=today,
            trigger_reason="job_cancelled",
            commit=False,
        )
    else:
        _clear_future_job_allocations(db, job=job, from_date=today, include_locked=True)
    db.commit()
    return {"job_id": job.id, "status": "CANCELLED"}


@router.delete("/{job_id}")
def api_delete_job(
    job_id: int,
    reason: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job_chk = db.scalar(select(ToolJob).where(ToolJob.id == job_id, ToolJob.company_id == current_user.company_id, ToolJob.deleted_at.is_(None)))
    if not job_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    return delete_job_safely(db, job_id=job_id, actor=current_user, reason=reason, source="WEBSITE")


@router.post("/urgent/insert")
def api_insert_urgent_job(
    payload: UrgentJobInsertRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m_chk = db.scalar(select(Machine).where(Machine.id == payload.machine_id, Machine.company_id == current_user.company_id))
    if not m_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    if payload.existing_job_id is not None:
        j_chk = db.scalar(select(ToolJob).where(ToolJob.id == payload.existing_job_id, ToolJob.company_id == current_user.company_id))
        if not j_chk:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
    res = insert_urgent_job(
        db,
        machine_id=payload.machine_id,
        actor=current_user,
        existing_job_id=payload.existing_job_id,
        job_number=payload.job_number,
        serial_number=payload.serial_number,
        tool_name=payload.tool_name,
        tool_number=payload.tool_number,
        operation_type=payload.operation_type,
        required_hours=payload.required_hours,
        setup_hours=payload.setup_hours,
        reason=payload.reason,
        safe_stop_confirmed=payload.safe_stop_confirmed,
        running_job_completed_delta_hours=payload.running_job_completed_delta_hours,
        delivery_deadline=payload.delivery_deadline,
        preview_only=payload.preview_only,
        auto_start_urgent=payload.auto_start_urgent,
    )
    u_job = res["urgent_job"]
    interruption = res["interruption"]
    return {
        "preview": res["preview"],
        "reschedule_preview": res["reschedule_preview"],
        "urgent_job": (
            {
                "id": u_job.id,
                "job_number": u_job.job_number,
                "tool_name": u_job.tool_name,
                "required_hours": minutes_to_hours(u_job.required_minutes),
                "setup_hours": minutes_to_hours(u_job.setup_minutes),
                "status": u_job.status,
            }
            if u_job
            else None
        ),
        "interruption_id": interruption.id if interruption else None,
    }


@router.post("/breakdown")
def api_report_breakdown(
    payload: BreakdownReportRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m_chk = db.scalar(select(Machine).where(Machine.id == payload.machine_id, Machine.company_id == current_user.company_id))
    if not m_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    dt = report_breakdown(
        db,
        machine_id=payload.machine_id,
        actor=current_user,
        reason=payload.reason,
        downtime_type=payload.downtime_type,
        estimated_duration_minutes=payload.estimated_duration_minutes,
    )
    return {"downtime_id": dt.id, "machine_id": dt.machine_id, "downtime_type": dt.downtime_type}


@router.get("/{job_id}/history")
def get_job_history(
    job_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(ToolJob).where(
            ToolJob.id == job_id,
            ToolJob.company_id == current_user.company_id,
        )
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")

    sessions = db.scalars(
        select(JobExecutionSession)
        .options(joinedload(JobExecutionSession.machine), joinedload(JobExecutionSession.operator))
        .where(JobExecutionSession.job_id == job_id)
        .order_by(JobExecutionSession.started_at.desc())
    ).unique().all()

    interruptions = db.scalars(
        select(JobInterruption)
        .where((JobInterruption.interrupted_job_id == job_id) | (JobInterruption.interrupting_job_id == job_id))
        .order_by(JobInterruption.interrupted_at.desc())
    ).all()

    progress = db.scalars(
        select(JobProgressEntry)
        .where(JobProgressEntry.job_id == job_id)
        .order_by(JobProgressEntry.recorded_at.desc())
    ).all()

    statuses = db.scalars(
        select(JobStatusHistory)
        .where(JobStatusHistory.job_id == job_id)
        .order_by(JobStatusHistory.changed_at.desc())
    ).all()

    now_utc = datetime.now(timezone.utc)
    session_items = []
    total_elapsed_secs = 0
    for s in sessions:
        if s.session_status in ("ACTIVE", "SETUP"):
            st = s.started_at if s.started_at.tzinfo else s.started_at.replace(tzinfo=timezone.utc)
            el_secs = max(0, int((now_utc - st).total_seconds()))
        else:
            el_secs = s.elapsed_seconds
        total_elapsed_secs += el_secs
        session_items.append(
            {
                "id": s.id,
                "machine_code": s.machine.machine_code if s.machine else None,
                "operator_name": s.operator.full_name if s.operator else None,
                "started_at": s.started_at,
                "stopped_at": s.stopped_at,
                "actual_machining_hours": minutes_to_hours(s.actual_machining_minutes),
                "elapsed_seconds": el_secs,
                "elapsed_hms": _format_hms(el_secs),
                "setup_hours": minutes_to_hours(s.setup_minutes),
                "session_status": s.session_status,
                "pause_reason": s.pause_reason,
            }
        )

    return {
        "job_id": job.id,
        "job_number": job.job_number,
        "total_elapsed_seconds": total_elapsed_secs,
        "total_elapsed_hms": _format_hms(total_elapsed_secs),
        "sessions": session_items,
        "interruptions": [
            {
                "id": i.id,
                "interruption_type": i.interruption_type,
                "reason": i.reason,
                "pre_pause_completed_hours": minutes_to_hours(i.pre_pause_completed_minutes),
                "pre_pause_remaining_hours": minutes_to_hours(i.pre_pause_remaining_minutes),
                "interrupted_at": i.interrupted_at,
                "resumed_at": i.resumed_at,
                "interrupting_job_id": i.interrupting_job_id,
            }
            for i in interruptions
        ],
        "progress_entries": [
            {
                "id": p.id,
                "entry_type": p.entry_type,
                "hours_delta": minutes_to_hours(p.minutes_delta),
                "cumulative_completed_hours": minutes_to_hours(p.cumulative_completed_minutes),
                "work_date": p.work_date,
                "reason": p.reason,
                "recorded_at": p.recorded_at,
            }
            for p in progress
        ],
        "status_history": [
            {
                "id": st.id,
                "from_status": st.from_status,
                "to_status": st.to_status,
                "reason": st.reason,
                "changed_at": st.changed_at,
            }
            for st in statuses
        ],
    }

