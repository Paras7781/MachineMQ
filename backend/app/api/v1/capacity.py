import calendar
from datetime import date, datetime, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import apply_row_lock, get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.job import (
    DailyMachineAllocation,
    JobMachineCompatibility,
    JobStatusHistory,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine, MachineCategory
from app.models.tools_catalog import JobItemGroupMember
from app.scheduling.calculations import (
    build_capacity_context,
    compute_balance_minutes,
    compute_utilization_pct,
    get_machine_day_summary,
    get_machine_period_summary,
    hours_to_minutes,
    minutes_to_hours,
)
from app.scheduling.capacity_checker import evaluate_new_job_capacity
from app.scheduling.engine import _ensure_in_queue, rebalance_machine_schedule, upsert_daily_allocation
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration
from app.services.tools_catalog_service import validate_existing_group_for_company, validate_tool_and_description

router = APIRouter(prefix="/capacity", tags=["Capacity Planning First"])


class CapacityCheckRequest(BaseModel):
    job_order: Optional[str] = Field(None, max_length=200)
    tool_name: Optional[str] = Field(None, max_length=200)
    required_hours: float = Field(..., gt=0)
    setup_hours: float = Field(0.0, ge=0)
    required_specifications: Optional[str] = None
    category_id: Optional[int] = None
    selected_machine_id: Optional[int] = None
    compatible_machine_ids: List[int] = Field(default_factory=list)
    earliest_start_date: date
    delivery_deadline: date
    priority: str = "NORMAL"

    @model_validator(mode="after")
    def sync_job_order_and_tool_name(self) -> "CapacityCheckRequest":
        val = (self.job_order or self.tool_name or "").strip()
        if not val:
            raise ValueError("Job Order is required")
        self.job_order = val
        self.tool_name = val
        return self


class ProposedAllocationItem(BaseModel):
    allocation_date: date
    hours: float = Field(..., gt=0)


class AcceptCheckedJobRequest(BaseModel):
    job_number: Optional[str] = None
    job_order: Optional[str] = Field(None, max_length=200)
    serial_number: Optional[str] = None
    tool_name: Optional[str] = Field(None, max_length=200)
    operation_type: str = "General machining"
    catalog_tool_id: Optional[int] = None
    catalog_item_description_id: Optional[int] = None
    group_id: Optional[int] = None
    required_hours: float = Field(..., gt=0)
    setup_hours: float = Field(0.0, ge=0)
    machine_id: int
    compatible_machine_ids: List[int] = Field(default_factory=list)
    delivery_deadline: date
    priority: str = "NORMAL"
    allocations: List[ProposedAllocationItem] = Field(default_factory=list)
    allow_overload: bool = False
    overload_reason: Optional[str] = None
    confirm_late_delivery: bool = False

    @model_validator(mode="after")
    def sync_accept_job_order(self) -> "AcceptCheckedJobRequest":
        val = (self.job_order or self.tool_name or "").strip()
        if not val:
            raise ValueError("Job Order is required")
        self.job_order = val
        self.tool_name = val
        return self


def _resolve_period_dates(
    period: str,
    today: date,
    year: Optional[int],
    month: Optional[int],
    start_date: Optional[date],
    end_date: Optional[date],
) -> tuple[date, date]:
    p = period.lower()
    if p == "daily":
        d = start_date or today
        return d, d
    if p == "weekly":
        s = start_date or (today - timedelta(days=today.weekday()))
        return s, s + timedelta(days=6)
    if p == "custom" and start_date and end_date:
        if end_date < start_date:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="end_date must be >= start_date")
        if (end_date - start_date).days > 180:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Custom range limited to 180 days")
        return start_date, end_date
    # Default monthly
    yr = year or today.year
    mo = month or today.month
    days_in_mo = calendar.monthrange(yr, mo)[1]
    return date(yr, mo, 1), date(yr, mo, days_in_mo)


@router.get("/dashboard")
def get_capacity_dashboard(
    period: str = Query("monthly"),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    tz = ZoneInfo(settings.COMPANY_TIMEZONE)
    today = datetime.now(tz).date()

    s_date, e_date = _resolve_period_dates(period, today, year, month, start_date, end_date)
    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)
    mo_yr = year or s_date.year
    mo_mo = month or s_date.month
    mo_start = date(mo_yr, mo_mo, 1)
    mo_end = date(mo_yr, mo_mo, calendar.monthrange(mo_yr, mo_mo)[1])

    machines = (
        db.scalars(
            select(Machine)
            .options(joinedload(Machine.category), joinedload(Machine.capabilities))
            .where(
                Machine.company_id == current_user.company_id,
                Machine.is_active.is_(True),
                Machine.deleted_at.is_(None),
            )
            .order_by(Machine.sort_order, Machine.machine_code)
        )
        .unique()
        .all()
    )

    jobs = (
        db.scalars(
            select(ToolJob)
            .options(joinedload(ToolJob.assigned_machine))
            .where(
                ToolJob.company_id == current_user.company_id,
                ToolJob.status != "CANCELLED",
                ToolJob.deleted_at.is_(None),
            )
        )
        .unique()
        .all()
    )

    ctx = build_capacity_context(
        db,
        current_user.company_id,
        min(s_date, today, week_start, mo_start),
        max(e_date, today, week_end, mo_end),
        settings.COMPANY_TIMEZONE,
    )
    period_summaries = [get_machine_period_summary(db, m, s_date, e_date, settings.COMPANY_TIMEZONE, ctx=ctx) for m in machines]
    daily_summaries = (
        period_summaries
        if s_date == today and e_date == today
        else [get_machine_period_summary(db, m, today, today, settings.COMPANY_TIMEZONE, ctx=ctx) for m in machines]
    )
    weekly_summaries = (
        period_summaries
        if s_date == week_start and e_date == week_end
        else [get_machine_period_summary(db, m, week_start, week_end, settings.COMPANY_TIMEZONE, ctx=ctx) for m in machines]
    )
    monthly_summaries = (
        period_summaries
        if s_date == mo_start and e_date == mo_end
        else [get_machine_period_summary(db, m, mo_start, mo_end, settings.COMPANY_TIMEZONE, ctx=ctx) for m in machines]
    )

    total_daily_net_m = sum(s["available_minutes"] for s in daily_summaries)
    total_weekly_net_m = sum(s["available_minutes"] for s in weekly_summaries)
    total_monthly_net_m = sum(s["available_minutes"] for s in monthly_summaries)

    gross_m = sum(s["gross_minutes"] for s in period_summaries)
    unavail_m = sum(s["unavailable_minutes"] for s in period_summaries)
    net_m = sum(s["available_minutes"] for s in period_summaries)
    alloc_m = sum(s["planned_minutes"] for s in period_summaries)
    prod_m = sum(s["actual_minutes"] for s in period_summaries)
    unalloc_m = compute_balance_minutes(net_m, alloc_m)

    # Remaining job workload (strictly separate from unallocated machine capacity!)
    remaining_workload_m = sum(j.remaining_minutes for j in jobs if j.status != "COMPLETED")

    planned_util = compute_utilization_pct(alloc_m, net_m)
    actual_util = compute_utilization_pct(prod_m, net_m)

    # Upcoming queued job per machine (strictly scoped to current company)
    company_machine_ids = [m.id for m in machines]
    q_rows = (
        db.scalars(
            select(MachineJobQueue)
            .options(joinedload(MachineJobQueue.job))
            .where(MachineJobQueue.machine_id.in_(company_machine_ids))
            .order_by(MachineJobQueue.queue_position)
        )
        .unique()
        .all()
        if company_machine_ids
        else []
    )
    next_job_by_machine: dict[int, ToolJob] = {}
    for q in q_rows:
        if (
            q.machine_id not in next_job_by_machine
            and q.job
            and q.job.company_id == current_user.company_id
            and q.job.status not in ("COMPLETED", "CANCELLED")
        ):
            next_job_by_machine[q.machine_id] = q.job

    machine_rows = []
    overloaded_machines = []
    underutilized_machines = []
    for s in period_summaries:
        nxt = next_job_by_machine.get(s["machine_id"])
        row = {
            "machine_id": s["machine_id"],
            "machine_code": s["machine_code"],
            "machine_name": s["machine_name"],
            "category_name": s["category_name"],
            "operational_status": s["operational_status"],
            "daily_configured_hours": s["daily_configured_hours"],
            "working_days": s["working_days"],
            "gross_hours": s["gross_hours"],
            "downtime_hours": s["downtime_hours"],
            "maintenance_hours": s["maintenance_hours"],
            "breakdown_hours": s["breakdown_hours"],
            "unavailable_hours": s["unavailable_hours"],
            "net_capacity_hours": s["net_capacity_hours"],
            "allocated_hours": s["planned_hours"],
            "confirmed_productive_hours": s["actual_hours"],
            "unallocated_hours": s["unallocated_hours"],
            "planned_utilization_pct": s["planned_utilization_pct"],
            "actual_utilization_pct": s["actual_utilization_pct"],
            "capacity_status": s["capacity_status"],
            "upcoming_job": (
                {
                    "id": nxt.id,
                    "job_number": nxt.job_number,
                    "tool_name": nxt.tool_name,
                    "remaining_hours": minutes_to_hours(nxt.remaining_minutes),
                }
                if nxt
                else None
            ),
        }
        machine_rows.append(row)
        if s["balance_minutes"] < 0:
            overloaded_machines.append(row)
        elif s["available_minutes"] > 0 and (s["planned_utilization_pct"] or 0.0) < 50.0:
            underutilized_machines.append(row)

    # Day-by-day series across selected period
    daily_series = []
    if period_summaries:
        num_d = len(period_summaries[0]["daily"])
        for i in range(num_d):
            d_obj = period_summaries[0]["daily"][i].target_date
            daily_series.append(
                {
                    "date": d_obj.isoformat(),
                    "gross_hours": round(sum(minutes_to_hours(ms["daily"][i].gross_minutes) for ms in period_summaries), 2),
                    "net_capacity_hours": round(sum(minutes_to_hours(ms["daily"][i].available_minutes) for ms in period_summaries), 2),
                    "allocated_hours": round(sum(minutes_to_hours(ms["daily"][i].planned_minutes) for ms in period_summaries), 2),
                    "confirmed_productive_hours": round(sum(minutes_to_hours(ms["daily"][i].actual_minutes) for ms in period_summaries), 2),
                }
            )

    # Estimated completion dates for active/scheduled/paused jobs
    est_completions = []
    for j in sorted([x for x in jobs if x.status != "COMPLETED"], key=lambda x: (not x.is_urgent, x.id))[:15]:
        est_dt = j.planned_completion_at
        if not est_dt and j.assigned_machine:
            cap_per_day = max(60, j.assigned_machine.daily_available_minutes)
            est_days = max(1, (j.remaining_minutes + cap_per_day - 1) // cap_per_day)
            est_dt = datetime.combine(today + timedelta(days=est_days), datetime.min.time(), tzinfo=tz)
        est_completions.append(
            {
                "job_id": j.id,
                "job_number": j.job_number,
                "tool_name": j.tool_name,
                "machine_code": j.assigned_machine.machine_code if j.assigned_machine else None,
                "status": j.status,
                "priority": j.priority,
                "remaining_workload_hours": minutes_to_hours(j.remaining_minutes),
                "estimated_completion_date": est_dt.date().isoformat() if est_dt else None,
                "delivery_deadline": j.delivery_deadline.date().isoformat() if j.delivery_deadline else None,
            }
        )

    return {
        "period": period,
        "start_date": s_date.isoformat(),
        "end_date": e_date.isoformat(),
        "summary": {
            "total_daily_capacity_hours": minutes_to_hours(total_daily_net_m),
            "total_weekly_capacity_hours": minutes_to_hours(total_weekly_net_m),
            "total_monthly_capacity_hours": minutes_to_hours(total_monthly_net_m),
            "gross_capacity_hours": minutes_to_hours(gross_m),
            "unavailable_hours": minutes_to_hours(unavail_m),
            "net_available_capacity_hours": minutes_to_hours(net_m),
            "allocated_machining_hours": minutes_to_hours(alloc_m),
            "confirmed_productive_hours": minutes_to_hours(prod_m),
            "remaining_job_workload_hours": minutes_to_hours(remaining_workload_m),
            "unallocated_capacity_hours": minutes_to_hours(unalloc_m),
            "planned_utilization_pct": planned_util,
            "actual_utilization_pct": actual_util,
            "overall_utilization_pct": planned_util,
            "overloaded_machines_count": len(overloaded_machines),
            "underutilized_machines_count": len(underutilized_machines),
        },
        "machine_capacity_rows": machine_rows,
        "overloaded_machines": overloaded_machines,
        "underutilized_machines": underutilized_machines,
        "estimated_job_completions": est_completions,
        "daily_capacity_series": daily_series,
    }


@router.get("/machines")
def get_machine_wise_capacity(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    machine_id: Optional[int] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    tz = ZoneInfo(settings.COMPANY_TIMEZONE)
    today = datetime.now(tz).date()
    s_date, e_date = _resolve_period_dates(
        "custom" if start_date and end_date else "monthly",
        today,
        year,
        month,
        start_date,
        end_date,
    )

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

    cap_ctx = build_capacity_context(db, current_user.company_id, s_date, e_date, settings.COMPANY_TIMEZONE)
    out = []
    for m in machines:
        s = get_machine_period_summary(db, m, s_date, e_date, settings.COMPANY_TIMEZONE, ctx=cap_ctx)
        q_rows = (
            db.scalars(
                select(MachineJobQueue)
                .options(joinedload(MachineJobQueue.job))
                .where(MachineJobQueue.machine_id == m.id)
                .order_by(MachineJobQueue.queue_position)
            )
            .unique()
            .all()
        )
        upcoming = [
            {
                "job_id": q.job.id,
                "job_number": q.job.job_number,
                "tool_name": q.job.tool_name,
                "status": q.job.status,
                "priority": q.job.priority,
                "remaining_hours": minutes_to_hours(q.job.remaining_minutes),
            }
            for q in q_rows
            if q.job and q.job.company_id == current_user.company_id and q.job.status not in ("COMPLETED", "CANCELLED")
        ]
        out.append(
            {
                **{k: v for k, v in s.items() if k != "daily"},
                "upcoming_jobs": upcoming,
                "date_calendar": [
                    {
                        "date": d.target_date.isoformat(),
                        "gross_hours": minutes_to_hours(d.gross_minutes),
                        "downtime_hours": minutes_to_hours(d.downtime_minutes),
                        "maintenance_hours": minutes_to_hours(d.maintenance_minutes),
                        "breakdown_hours": minutes_to_hours(d.breakdown_minutes),
                        "net_capacity_hours": minutes_to_hours(d.available_minutes),
                        "allocated_hours": minutes_to_hours(d.planned_minutes),
                        "confirmed_productive_hours": minutes_to_hours(d.actual_minutes),
                        "unallocated_hours": minutes_to_hours(d.balance_minutes),
                        "planned_utilization_pct": d.planned_utilization_pct,
                        "actual_utilization_pct": d.actual_utilization_pct,
                        "capacity_status": d.capacity_status,
                        "is_holiday": d.is_holiday,
                        "holiday_name": d.holiday_name,
                    }
                    for d in s["daily"]
                ],
            }
        )
    return {"start_date": s_date.isoformat(), "end_date": e_date.isoformat(), "machines": out}


@router.post("/checker/evaluate")
def evaluate_capacity_for_new_job(
    payload: CapacityCheckRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    if payload.delivery_deadline < payload.earliest_start_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Delivery deadline cannot be earlier than earliest start date.",
        )
    if payload.category_id is not None:
        cat_chk = db.scalar(
            select(MachineCategory.id).where(
                MachineCategory.id == payload.category_id,
                MachineCategory.company_id == current_user.company_id,
                MachineCategory.deleted_at.is_(None),
            )
        )
        if not cat_chk:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")
    if payload.selected_machine_id is not None:
        m_chk = db.scalar(
            select(Machine.id).where(
                Machine.id == payload.selected_machine_id,
                Machine.company_id == current_user.company_id,
                Machine.deleted_at.is_(None),
            )
        )
        if not m_chk:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected machine not found")
    if payload.compatible_machine_ids:
        found_ids = set(
            db.scalars(
                select(Machine.id).where(
                    Machine.id.in_(payload.compatible_machine_ids),
                    Machine.company_id == current_user.company_id,
                    Machine.deleted_at.is_(None),
                )
            ).all()
        )
        if len(found_ids) != len(set(payload.compatible_machine_ids)):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or more compatible machines not found")

    return evaluate_new_job_capacity(
        db,
        company_id=current_user.company_id,
        job_order=payload.job_order,
        tool_name=payload.tool_name,
        required_hours=payload.required_hours,
        setup_hours=payload.setup_hours,
        required_specifications=payload.required_specifications,
        category_id=payload.category_id,
        selected_machine_id=payload.selected_machine_id,
        compatible_machine_ids=payload.compatible_machine_ids or None,
        earliest_start_date=payload.earliest_start_date,
        delivery_deadline=payload.delivery_deadline,
        priority=payload.priority,
    )


@router.post("/checker/accept", status_code=status.HTTP_201_CREATED)
def accept_and_schedule_checked_job(
    payload: AcceptCheckedJobRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    machine = db.scalar(
        apply_row_lock(
            select(Machine).where(
                Machine.id == payload.machine_id,
                Machine.company_id == current_user.company_id,
                Machine.deleted_at.is_(None),
            ),
            db,
        )
    )
    if not machine or not machine.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected machine not found or inactive")

    if payload.compatible_machine_ids:
        valid_compat = set(
            db.scalars(
                select(Machine.id).where(
                    Machine.id.in_(payload.compatible_machine_ids),
                    Machine.company_id == current_user.company_id,
                    Machine.deleted_at.is_(None),
                )
            ).all()
        )
        if len(valid_compat) != len(set(payload.compatible_machine_ids)):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or more compatible machines not found")

    tz_name = get_settings().COMPANY_TIMEZONE
    tz = ZoneInfo(tz_name)
    now_dt = datetime.now(tz)
    order_label = (payload.job_order or payload.tool_name or "").strip()
    gen_num = (payload.job_number or "").strip()
    if not gen_num:
        base_num = f"JOB-{now_dt.strftime('%Y%m%d%H%M%S')}"
        gen_num = base_num
        suffix = 1
        while db.scalar(select(ToolJob.id).where(ToolJob.company_id == current_user.company_id, ToolJob.job_number == gen_num)):
            suffix += 1
            gen_num = f"{base_num}-{suffix}"
    elif db.scalar(select(ToolJob.id).where(ToolJob.company_id == current_user.company_id, ToolJob.job_number == gen_num)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Job number {gen_num} already exists")

    # Revalidate real-time capacity and deadline conformance BEFORE creating any job record
    if payload.allocations:
        max_alloc_date = max(a.allocation_date for a in payload.allocations)
        if max_alloc_date > payload.delivery_deadline and not payload.confirm_late_delivery and not payload.allow_overload:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Proposed finish date ({max_alloc_date.isoformat()}) exceeds delivery deadline "
                    f"({payload.delivery_deadline.isoformat()}). Explicit late-delivery confirmation is required."
                ),
            )
        per_day_req: dict[date, int] = {}
        for alloc in payload.allocations:
            per_day_req[alloc.allocation_date] = per_day_req.get(alloc.allocation_date, 0) + hours_to_minutes(alloc.hours)
        for alloc_day, day_mins in per_day_req.items():
            day_res = get_machine_day_summary(db, machine, alloc_day, tz_name)
            free_mins = max(0, day_res.available_minutes - day_res.planned_minutes)
            if day_mins > free_mins and not payload.allow_overload:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Capacity changed on {machine.machine_code} for {alloc_day.isoformat()}: "
                        f"requested {minutes_to_hours(day_mins)}h exceeds remaining free {minutes_to_hours(free_mins)}h. "
                        "Re-run Capacity Checker to refresh available slots."
                    ),
                )

    req_mins = hours_to_minutes(payload.required_hours)
    setup_mins = hours_to_minutes(payload.setup_hours)
    deadline_dt = datetime.combine(payload.delivery_deadline, datetime.max.time().replace(microsecond=0), tzinfo=tz)
    cat_tool_id, cat_desc_id = validate_tool_and_description(
        db,
        company_id=current_user.company_id,
        catalog_tool_id=payload.catalog_tool_id,
        catalog_item_description_id=payload.catalog_item_description_id,
    )
    target_group = (
        validate_existing_group_for_company(
            db,
            company_id=current_user.company_id,
            group_id=payload.group_id,
            job_order_no=order_label,
            catalog_tool_id=cat_tool_id,
            catalog_item_description_id=cat_desc_id,
        )
        if payload.group_id is not None
        else None
    )

    job = ToolJob(
        company_id=current_user.company_id,
        job_number=gen_num,
        serial_number=payload.serial_number or gen_num,
        job_order_no=order_label,
        tool_name=order_label,
        operation_type=payload.operation_type,
        catalog_tool_id=cat_tool_id,
        catalog_item_description_id=cat_desc_id,
        required_minutes=req_mins,
        completed_minutes=0,
        remaining_minutes=req_mins,
        setup_minutes=setup_mins,
        assigned_machine_id=machine.id,
        priority=payload.priority,
        status="SCHEDULED",
        is_urgent=payload.priority == "URGENT",
        delivery_deadline=deadline_dt,
        created_by_id=current_user.id,
        notes="Created and confirmed via New Job Capacity Checker",
    )
    db.add(job)
    db.flush()

    compat_ids = set(payload.compatible_machine_ids) | {machine.id}
    for mid in compat_ids:
        db.add(JobMachineCompatibility(job_id=job.id, machine_id=mid))

    if target_group is not None:
        exists_mem = db.scalar(
            select(JobItemGroupMember.id).where(
                JobItemGroupMember.group_id == target_group.id,
                JobItemGroupMember.job_id == job.id,
            )
        )
        if not exists_mem:
            db.add(JobItemGroupMember(company_id=current_user.company_id, group_id=target_group.id, job_id=job.id))

    _ensure_in_queue(db, machine.id, job.id, front=(payload.priority == "URGENT"))
    db.add(JobStatusHistory(job_id=job.id, from_status=None, to_status="SCHEDULED", changed_by_id=current_user.id, reason="Accepted via Capacity Checker"))
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="CAPACITY_CHECKER_ACCEPT_JOB",
        entity_type="tool_job",
        entity_id=job.id,
        updated_values={
            "job_number": job.job_number,
            "machine_code": machine.machine_code,
            "required_hours": payload.required_hours,
            "confirm_late_delivery": payload.confirm_late_delivery,
        },
    )
    emit_realtime_event(db, company_id=current_user.company_id, event_type="job.created", entity_type="tool_job", entity_id=job.id, payload={"job_id": job.id})
    enqueue_report_regeneration(db, company_id=current_user.company_id, planning_year=now_dt.year, planning_month=now_dt.month, trigger_reason="capacity_checker_accept", triggered_by_id=current_user.id)
    db.flush()

    # Commit confirmed daily allocations atomically in the same transaction
    if payload.allocations:
        for alloc in payload.allocations:
            upsert_daily_allocation(
                db,
                machine_id=machine.id,
                job_id=job.id,
                allocation_date=alloc.allocation_date,
                planned_hours=alloc.hours,
                actor=current_user,
                allow_overload=payload.allow_overload,
                overload_reason=payload.overload_reason,
                is_locked=False,
                auto_rebalance=False,
                commit=False,
            )
    else:
        rebalance_machine_schedule(
            db,
            machine_id=machine.id,
            actor=current_user,
            anchor_date=now_dt.date(),
            trigger_reason="capacity_checker_accept",
            commit=False,
        )

    db.commit()
    return {
        "job_id": job.id,
        "job_number": job.job_number,
        "machine_code": machine.machine_code,
        "allocations_created": len(payload.allocations),
        "catalog_tool_id": job.catalog_tool_id,
        "catalog_item_description_id": job.catalog_item_description_id,
        "group_id": target_group.id if target_group else None,
    }
