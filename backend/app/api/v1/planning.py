import calendar
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.calendar import Holiday, MachineDowntime
from app.models.job import (
    DailyMachineAllocation,
    JobScheduleSegment,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine
from app.models.system import ApplicationSetting
from app.scheduling.calculations import (
    build_capacity_context,
    get_machine_current_day_remaining_minutes,
    get_machine_monthly_summary,
    minutes_to_hours,
)
from app.scheduling.engine import (
    _job_outstanding_setup_minutes,
    _normalize_machine_queue_positions,
    auto_schedule_batch,
    auto_schedule_job,
    rebalance_machine_schedule,
    reconcile_overdue_schedules,
    upsert_daily_allocation,
)
from app.schemas.planning import (
    AutoScheduleRequest,
    BatchAutoScheduleRequest,
    BulkAllocationRequest,
    DailyAllocationUpsertRequest,
    QueueReorderRequest,
    RebalanceScheduleRequest,
    ReconcileScheduleRequest,
    SegmentRescheduleRequest,
)
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration

router = APIRouter(prefix="/planning", tags=["Production Planning & Gantt"])


@router.get("/monthly")
def get_monthly_planning_matrix(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    machine_id: Optional[int] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    priority: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    tz = ZoneInfo(settings.COMPANY_TIMEZONE)
    now_local = datetime.now(tz)
    today_dt = now_local.date()

    # Lazily reconcile if local calendar rolled past last_reconciled_local_date (e.g. Render wake)
    rec_setting = db.scalar(
        select(ApplicationSetting).where(
            ApplicationSetting.company_id == current_user.company_id,
            ApplicationSetting.key == "last_reconciled_local_date",
        )
    )
    if not rec_setting or rec_setting.value != today_dt.isoformat():
        reconcile_overdue_schedules(
            db,
            actor=current_user,
            company_id=current_user.company_id,
            now_local=now_local,
            account_elapsed_today=False,
            trigger_reason="rollover_on_planning_view",
            commit=True,
        )

    num_days = calendar.monthrange(year, month)[1]
    dates = [date(year, month, d) for d in range(1, num_days + 1)]

    m_stmt = (
        select(Machine)
        .options(joinedload(Machine.category))
        .where(
            Machine.company_id == current_user.company_id,
            Machine.is_active.is_(True),
            Machine.deleted_at.is_(None),
        )
        .order_by(Machine.sort_order, Machine.machine_code)
    )
    if machine_id is not None:
        m_stmt = m_stmt.where(Machine.id == machine_id)
    machines = db.scalars(m_stmt).unique().all()

    j_stmt = (
        select(ToolJob)
        .options(joinedload(ToolJob.assigned_machine))
        .where(
            ToolJob.company_id == current_user.company_id,
            ToolJob.status != "CANCELLED",
            ToolJob.deleted_at.is_(None),
        )
    )
    if status_filter:
        j_stmt = j_stmt.where(ToolJob.status == status_filter)
    if priority:
        j_stmt = j_stmt.where(ToolJob.priority == priority)
    if machine_id is not None:
        j_stmt = j_stmt.where(ToolJob.assigned_machine_id == machine_id)
    if search:
        pat = f"%{search.strip()}%"
        j_stmt = j_stmt.where(
            ToolJob.tool_name.ilike(pat) | ToolJob.job_number.ilike(pat) | ToolJob.serial_number.ilike(pat)
        )
    jobs = db.scalars(j_stmt.order_by(ToolJob.is_urgent.desc(), ToolJob.serial_number, ToolJob.id)).unique().all()

    company_machine_ids = [m.id for m in machines]
    allocations = (
        db.scalars(
            select(DailyMachineAllocation).where(
                DailyMachineAllocation.machine_id.in_(company_machine_ids),
                DailyMachineAllocation.allocation_date >= dates[0],
                DailyMachineAllocation.allocation_date <= dates[-1],
            )
        ).all()
        if company_machine_ids
        else []
    )
    alloc_lookup: Dict[str, float] = {}
    locked_cells: List[str] = []
    for a in allocations:
        k = f"{a.job_id}:{a.machine_id}:{a.allocation_date.isoformat()}"
        alloc_lookup[k] = minutes_to_hours(a.planned_minutes)
        if a.is_locked:
            locked_cells.append(k)

    from sqlalchemy import func as sa_func
    job_ids = [j.id for j in jobs]
    future_alloc_map: Dict[int, int] = {}
    if job_ids:
        for jid, f_mins in db.execute(
            select(DailyMachineAllocation.job_id, sa_func.coalesce(sa_func.sum(DailyMachineAllocation.planned_minutes), 0))
            .where(DailyMachineAllocation.job_id.in_(job_ids), DailyMachineAllocation.allocation_date >= today_dt)
            .group_by(DailyMachineAllocation.job_id)
        ).all():
            future_alloc_map[int(jid)] = int(f_mins or 0)

    daily_machine_totals: List[Dict] = []
    cap_ctx = build_capacity_context(db, machines[0].company_id, dates[0], dates[-1], settings.COMPANY_TIMEZONE) if machines else None
    for m in machines:
        m_sum = get_machine_monthly_summary(db, m, year, month, settings.COMPANY_TIMEZONE, ctx=cap_ctx)
        today_rem_mins = (
            get_machine_current_day_remaining_minutes(db, m, now_local, settings.COMPANY_TIMEZONE, ctx=cap_ctx)
            if dates[0] <= today_dt <= dates[-1]
            else None
        )
        for d_res in m_sum["daily"]:
            daily_machine_totals.append(
                {
                    "date": d_res.target_date.isoformat(),
                    "machine_id": m.id,
                    "machine_code": m.machine_code,
                    "available_hours": minutes_to_hours(d_res.available_minutes),
                    "current_day_remaining_hours": (
                        minutes_to_hours(today_rem_mins)
                        if (d_res.target_date == today_dt and today_rem_mins is not None)
                        else None
                    ),
                    "planned_hours": minutes_to_hours(d_res.planned_minutes),
                    "actual_hours": minutes_to_hours(d_res.actual_minutes),
                    "balance_hours": minutes_to_hours(d_res.balance_minutes),
                    "planned_utilization_pct": d_res.planned_utilization_pct,
                    "capacity_status": d_res.capacity_status,
                    "is_holiday": d_res.is_holiday,
                    "holiday_name": d_res.holiday_name,
                }
            )

    return {
        "year": year,
        "month": month,
        "days_in_month": num_days,
        "dates": [d.isoformat() for d in dates],
        "machines": [
            {
                "id": m.id,
                "machine_code": m.machine_code,
                "machine_name": m.machine_name,
                "category_name": m.category.name if m.category else "",
            }
            for m in machines
        ],
        "jobs": [
            {
                "id": j.id,
                "serial_number": j.serial_number,
                "job_number": j.job_number,
                "tool_name": j.tool_name,
                "required_hours": minutes_to_hours(j.required_minutes),
                "completed_hours": minutes_to_hours(j.completed_minutes),
                "remaining_hours": minutes_to_hours(j.remaining_minutes),
                "overrun_hours": minutes_to_hours(j.overrun_minutes),
                "is_overrun": j.is_overrun,
                "setup_hours": minutes_to_hours(j.setup_minutes),
                "outstanding_setup_hours": minutes_to_hours(out_setup := _job_outstanding_setup_minutes(db, j)),
                "required_future_hours": minutes_to_hours(req_fut := (max(0, j.remaining_minutes) + out_setup if j.status not in ("COMPLETED", "CANCELLED") else 0)),
                "future_planned_hours": minutes_to_hours(fut_mins := future_alloc_map.get(j.id, 0)),
                "unallocated_hours": minutes_to_hours(unalloc := max(0, req_fut - fut_mins)),
                "is_under_scheduled": req_fut > 0 and fut_mins < req_fut,
                "status": j.status,
                "priority": j.priority,
                "is_urgent": j.is_urgent,
                "assigned_machine_id": j.assigned_machine_id,
                "assigned_machine_code": j.assigned_machine.machine_code if j.assigned_machine else None,
            }
            for j in jobs
        ],
        "allocations": alloc_lookup,
        "locked_cells": locked_cells,
        "daily_summaries": daily_machine_totals,
    }


@router.put("/allocations")
def upsert_allocation_endpoint(
    payload: DailyAllocationUpsertRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m_chk = db.scalar(select(Machine).where(Machine.id == payload.machine_id, Machine.company_id == current_user.company_id))
    j_chk = db.scalar(select(ToolJob).where(ToolJob.id == payload.job_id, ToolJob.company_id == current_user.company_id))
    if not m_chk or not j_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine or job not found")
    alloc = upsert_daily_allocation(
        db,
        machine_id=payload.machine_id,
        job_id=payload.job_id,
        allocation_date=payload.allocation_date,
        planned_hours=payload.planned_hours,
        actor=current_user,
        is_locked=payload.is_locked,
        auto_rebalance=payload.auto_rebalance,
        allow_overload=payload.allow_overload,
        overload_reason=payload.overload_reason,
    )
    return {
        "status": "updated",
        "allocation_id": alloc.id if alloc else None,
        "planned_hours": minutes_to_hours(alloc.planned_minutes) if alloc else 0.0,
        "is_locked": alloc.is_locked if alloc else False,
    }


@router.post("/allocations/bulk")
def bulk_allocations(
    payload: BulkAllocationRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    updated = 0
    for item in payload.items:
        m_chk = db.scalar(select(Machine).where(Machine.id == item.machine_id, Machine.company_id == current_user.company_id))
        j_chk = db.scalar(select(ToolJob).where(ToolJob.id == item.job_id, ToolJob.company_id == current_user.company_id))
        if not m_chk or not j_chk:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine or job not found")
        upsert_daily_allocation(
            db,
            machine_id=item.machine_id,
            job_id=item.job_id,
            allocation_date=item.allocation_date,
            planned_hours=item.planned_hours,
            actor=current_user,
            is_locked=item.is_locked,
            auto_rebalance=False,
            allow_overload=payload.allow_overload,
            overload_reason=payload.overload_reason,
        )
        updated += 1
    return {"updated_count": updated}


@router.post("/queue/reorder")
def reorder_machine_queue(
    payload: QueueReorderRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    machine = db.scalar(
        select(Machine).where(
            Machine.id == payload.machine_id,
            Machine.company_id == current_user.company_id,
        )
    )
    if not machine or machine.deleted_at is not None or not machine.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found or inactive")

    existing = db.scalars(
        select(MachineJobQueue).where(MachineJobQueue.machine_id == payload.machine_id)
    ).all()
    by_job = {q.job_id: q for q in existing}

    pos = 1
    for jid in payload.ordered_job_ids:
        if jid in by_job:
            by_job[jid].queue_position = pos
            pos += 1
        else:
            j_chk = db.scalar(
                select(ToolJob.id).where(
                    ToolJob.id == jid,
                    ToolJob.company_id == current_user.company_id,
                    ToolJob.deleted_at.is_(None),
                )
            )
            if not j_chk:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
            db.add(MachineJobQueue(machine_id=payload.machine_id, job_id=jid, queue_position=pos))
            pos += 1

    for jid, q in by_job.items():
        if jid not in payload.ordered_job_ids:
            q.queue_position = pos
            pos += 1

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="QUEUE_REORDER",
        entity_type="machine",
        entity_id=payload.machine_id,
        updated_values={"ordered_job_ids": payload.ordered_job_ids},
        reason=payload.reason,
    )
    emit_realtime_event(
        db,
        company_id=current_user.company_id,
        event_type="schedule.queue_reordered",
        entity_type="machine",
        entity_id=payload.machine_id,
        payload={"machine_id": payload.machine_id, "ordered_job_ids": payload.ordered_job_ids},
    )
    _normalize_machine_queue_positions(db, payload.machine_id)
    db.commit()
    if payload.approve_reschedule:
        rebalance_machine_schedule(
            db,
            machine_id=payload.machine_id,
            actor=current_user,
            trigger_reason="queue_reordered",
            commit=True,
        )
    return {"machine_id": payload.machine_id, "ordered_job_ids": payload.ordered_job_ids}


@router.get("/gantt")
def get_gantt_schedule(
    start_date: date = Query(...),
    end_date: date = Query(...),
    machine_id: Optional[int] = Query(None),
    job_id: Optional[int] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    tz = ZoneInfo(settings.COMPANY_TIMEZONE)
    win_start = datetime.combine(start_date, datetime.min.time(), tzinfo=tz)
    win_end = datetime.combine(end_date + timedelta(days=1), datetime.min.time(), tzinfo=tz)

    m_stmt = (
        select(Machine)
        .options(joinedload(Machine.category))
        .where(
            Machine.company_id == current_user.company_id,
            Machine.is_active.is_(True),
            Machine.deleted_at.is_(None),
        )
        .order_by(Machine.sort_order, Machine.machine_code)
    )
    if machine_id is not None:
        m_stmt = m_stmt.where(Machine.id == machine_id)
    machines = db.scalars(m_stmt).unique().all()
    m_ids = [m.id for m in machines]

    seg_stmt = (
        select(JobScheduleSegment)
        .options(joinedload(JobScheduleSegment.job))
        .where(
            JobScheduleSegment.machine_id.in_(m_ids) if m_ids else JobScheduleSegment.id == -1,
            JobScheduleSegment.end_at >= win_start,
            JobScheduleSegment.start_at <= win_end,
        )
        .order_by(JobScheduleSegment.start_at)
    )
    if machine_id is not None:
        seg_stmt = seg_stmt.where(JobScheduleSegment.machine_id == machine_id)
    if job_id is not None:
        seg_stmt = seg_stmt.where(JobScheduleSegment.job_id == job_id)
    segments = db.scalars(seg_stmt).unique().all()

    downtime_rows = (
        db.scalars(
            select(MachineDowntime).where(
                MachineDowntime.machine_id.in_(m_ids),
                MachineDowntime.start_at <= win_end,
                (MachineDowntime.end_at.is_(None)) | (MachineDowntime.end_at >= win_start),
            )
        ).all()
        if m_ids
        else []
    )

    holiday_rows = db.scalars(
        select(Holiday).where(
            Holiday.company_id == current_user.company_id,
            Holiday.holiday_date >= start_date,
            Holiday.holiday_date <= end_date,
        )
    ).all()

    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "machines": [
            {
                "id": m.id,
                "machine_code": m.machine_code,
                "machine_name": m.machine_name,
                "operational_status": m.operational_status,
            }
            for m in machines
        ],
        "segments": [
            {
                "id": s.id,
                "job_id": s.job_id,
                "job_number": s.job.job_number if s.job else "",
                "tool_name": s.job.tool_name if s.job else "",
                "job_status": s.job.status if s.job else "",
                "priority": s.job.priority if s.job else "NORMAL",
                "is_urgent": s.job.is_urgent if s.job else False,
                "machine_id": s.machine_id,
                "segment_type": s.segment_type,
                "segment_order": s.segment_order,
                "start_at": s.start_at.isoformat(),
                "end_at": s.end_at.isoformat(),
                "planned_hours": minutes_to_hours(s.planned_minutes),
                "actual_hours": minutes_to_hours(s.actual_minutes),
                "is_actual": s.is_actual,
                "notes": s.notes,
            }
            for s in segments
        ],
        "downtimes": [
            {
                "id": dt.id,
                "machine_id": dt.machine_id,
                "downtime_type": dt.downtime_type,
                "start_at": dt.start_at.isoformat(),
                "end_at": dt.end_at.isoformat() if dt.end_at else win_end.isoformat(),
                "reason": dt.reason,
                "is_resolved": dt.is_resolved,
            }
            for dt in downtime_rows
        ],
        "holidays": [
            {
                "date": h.holiday_date.isoformat(),
                "name": h.name,
                "is_working_day": h.is_working_day,
                "machine_id": h.machine_id,
            }
            for h in holiday_rows
        ],
    }


@router.post("/segments/reschedule")
def reschedule_segment(
    payload: SegmentRescheduleRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    seg = db.get(JobScheduleSegment, payload.segment_id)
    if not seg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Schedule segment not found")
    seg_machine = db.get(Machine, seg.machine_id)
    if not seg_machine or seg_machine.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Schedule segment not found")
    if seg.is_actual:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Completed or active execution segments cannot be dragged.")

    duration = seg.end_at - seg.start_at
    new_end = payload.new_start_at + duration
    target_machine_id = payload.new_machine_id or seg.machine_id
    target_machine = db.scalar(
        select(Machine).where(
            Machine.id == target_machine_id,
            Machine.company_id == current_user.company_id,
        )
    )
    if not target_machine or target_machine.deleted_at is not None or not target_machine.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target machine not found or inactive")

    # Check overlap conflicts
    conflicts = db.scalars(
        select(JobScheduleSegment).where(
            JobScheduleSegment.machine_id == target_machine_id,
            JobScheduleSegment.id != seg.id,
            JobScheduleSegment.start_at < new_end,
            JobScheduleSegment.end_at > payload.new_start_at,
        )
    ).all()

    if not payload.confirm_changes:
        return {
            "preview": True,
            "segment_id": seg.id,
            "proposed_start": payload.new_start_at.isoformat(),
            "proposed_end": new_end.isoformat(),
            "conflicts": [
                {"segment_id": c.id, "job_id": c.job_id, "start_at": c.start_at.isoformat(), "end_at": c.end_at.isoformat()}
                for c in conflicts
            ],
        }

    if conflicts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Proposed drag-and-drop position overlaps another scheduled segment on this machine.",
        )

    prev = {"machine_id": seg.machine_id, "start_at": seg.start_at.isoformat(), "end_at": seg.end_at.isoformat()}
    seg.machine_id = target_machine_id
    seg.start_at = payload.new_start_at
    seg.end_at = new_end

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="SEGMENT_RESCHEDULE",
        entity_type="job_schedule_segment",
        entity_id=seg.id,
        previous_values=prev,
        updated_values={"machine_id": target_machine_id, "start_at": seg.start_at.isoformat(), "end_at": seg.end_at.isoformat()},
    )
    emit_realtime_event(db, event_type="schedule.segment_moved", entity_type="job_schedule_segment", entity_id=seg.id, payload={"segment_id": seg.id})
    enqueue_report_regeneration(db, planning_year=payload.new_start_at.year, planning_month=payload.new_start_at.month, trigger_reason="segment_rescheduled", triggered_by_id=current_user.id)
    db.commit()
    return {"preview": False, "segment_id": seg.id, "start_at": seg.start_at.isoformat(), "end_at": seg.end_at.isoformat()}


@router.post("/auto-schedule")
def api_auto_schedule_job(
    payload: AutoScheduleRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    return auto_schedule_job(
        db,
        job_id=payload.job_id,
        actor=current_user,
        machine_id=payload.machine_id,
        start_date=payload.start_date,
        preview_only=payload.preview_only,
        replace_existing=payload.replace_existing,
        allow_overload=payload.allow_overload,
        overload_reason=payload.overload_reason,
    )


@router.post("/auto-schedule-batch")
def api_auto_schedule_batch(
    payload: BatchAutoScheduleRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    return auto_schedule_batch(
        db,
        actor=current_user,
        job_ids=payload.job_ids,
        start_date=payload.start_date,
        preview_only=payload.preview_only,
        replace_existing=payload.replace_existing,
    )


@router.post("/rebalance")
def api_rebalance_schedule(
    payload: RebalanceScheduleRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    """Recalculate remaining-hours-based future allocations across active machines (respecting locked manual cells unless include_locked=True)."""
    if payload.machine_id is not None:
        m_chk = db.scalar(
            select(Machine.id).where(
                Machine.id == payload.machine_id,
                Machine.company_id == current_user.company_id,
                Machine.deleted_at.is_(None),
            )
        )
        if not m_chk:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
        return {
            "machines": [
                rebalance_machine_schedule(
                    db,
                    machine_id=payload.machine_id,
                    actor=current_user,
                    anchor_date=payload.start_date,
                    include_locked=payload.include_locked,
                    account_elapsed_today=payload.account_elapsed_today,
                    trigger_reason="manual_rebalance",
                    commit=True,
                )
            ]
        }

    machine_ids = db.scalars(
        select(Machine.id)
        .where(
            Machine.company_id == current_user.company_id,
            Machine.is_active.is_(True),
            Machine.deleted_at.is_(None),
        )
        .order_by(Machine.sort_order)
    ).all()
    results = [
        rebalance_machine_schedule(
            db,
            machine_id=mid,
            actor=current_user,
            anchor_date=payload.start_date,
            include_locked=payload.include_locked,
            account_elapsed_today=payload.account_elapsed_today,
            trigger_reason="manual_rebalance",
            commit=True,
        )
        for mid in machine_ids
    ]
    return {"machines": results}


@router.post("/reconcile")
def api_reconcile_schedule(
    payload: ReconcileScheduleRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    """Automatically carry forward unfinished work from prior dates while respecting shifts, capacity, and priority."""
    if payload.machine_id is not None:
        m_chk = db.scalar(
            select(Machine.id).where(
                Machine.id == payload.machine_id,
                Machine.company_id == current_user.company_id,
                Machine.deleted_at.is_(None),
            )
        )
        if not m_chk:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    return reconcile_overdue_schedules(
        db,
        actor=current_user,
        company_id=current_user.company_id,
        machine_id=payload.machine_id,
        account_elapsed_today=payload.account_elapsed_today,
        trigger_reason="manual_reconciliation",
        commit=True,
    )


