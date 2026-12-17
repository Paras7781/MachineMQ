from datetime import date, datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.calendar import CapacityException, Holiday, MachineDowntime, MachineShiftAssignment, Shift
from app.models.machine import Machine
from app.scheduling.calculations import get_machine_day_summary, minutes_to_hours
from app.scheduling.engine import rebalance_machine_schedule, resolve_downtime
from app.schemas.planning import (
    CapacityExceptionCreateRequest,
    HolidayCreateRequest,
    MachineShiftAssignRequest,
    ShiftCreateRequest,
)
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration

router = APIRouter(prefix="/calendar", tags=["Capacity Calendar & Shifts"])


class DowntimeScheduleCreateRequest(BaseModel):
    machine_id: int
    downtime_type: str = Field(..., pattern="^(PLANNED_MAINTENANCE|BREAKDOWN)$")
    start_at: datetime
    end_at: datetime
    reason: str = Field(..., min_length=2, max_length=500)
    is_resolved: bool = False


@router.get("/shifts")
def list_shifts(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    shifts = db.scalars(select(Shift).order_by(Shift.code)).all()
    return [
        {
            "id": s.id,
            "code": s.code,
            "name": s.name,
            "start_time": s.start_time.strftime("%H:%M"),
            "end_time": s.end_time.strftime("%H:%M"),
            "is_overnight": s.is_overnight,
            "break_minutes": s.break_minutes,
            "net_capacity_hours": minutes_to_hours(s.net_capacity_minutes),
            "is_active": s.is_active,
        }
        for s in shifts
    ]


@router.post("/shifts", status_code=status.HTTP_201_CREATED)
def create_shift(
    payload: ShiftCreateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    if db.scalar(select(Shift).where(Shift.company_id == current_user.company_id, Shift.code == payload.code)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Shift code already exists")
    shift = Shift(
        company_id=current_user.company_id,
        code=payload.code,
        name=payload.name,
        start_time=payload.start_time,
        end_time=payload.end_time,
        is_overnight=payload.is_overnight,
        break_minutes=payload.break_minutes,
        net_capacity_minutes=payload.net_capacity_minutes,
    )
    db.add(shift)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="SHIFT_CREATE",
        entity_type="shift",
        updated_values={"code": payload.code, "net_capacity_minutes": payload.net_capacity_minutes},
    )
    db.commit()
    db.refresh(shift)
    return {"id": shift.id, "code": shift.code}


@router.post("/machine-shifts")
def assign_machine_shift(
    payload: MachineShiftAssignRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    existing = db.scalar(
        select(MachineShiftAssignment).where(
            MachineShiftAssignment.machine_id == payload.machine_id,
            MachineShiftAssignment.shift_id == payload.shift_id,
            MachineShiftAssignment.day_of_week == payload.day_of_week,
        )
    )
    if existing:
        existing.is_working = payload.is_working
    else:
        db.add(
            MachineShiftAssignment(
                machine_id=payload.machine_id,
                shift_id=payload.shift_id,
                day_of_week=payload.day_of_week,
                is_working=payload.is_working,
            )
        )
    db.commit()
    rebalance_machine_schedule(
        db,
        machine_id=payload.machine_id,
        actor=current_user,
        trigger_reason="machine_shift_updated",
        commit=True,
    )
    return {"status": "saved"}


@router.get("/holidays")
def list_holidays(
    year: int | None = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    stmt = select(Holiday).order_by(Holiday.holiday_date)
    if year:
        stmt = stmt.where(Holiday.holiday_date >= date(year, 1, 1), Holiday.holiday_date <= date(year, 12, 31))
    rows = db.scalars(stmt).all()
    return [
        {
            "id": h.id,
            "holiday_date": h.holiday_date.isoformat(),
            "name": h.name,
            "holiday_type": h.holiday_type,
            "is_working_day": h.is_working_day,
            "machine_id": h.machine_id,
            "notes": h.notes,
        }
        for h in rows
    ]


@router.post("/holidays", status_code=status.HTTP_201_CREATED)
def create_holiday(
    payload: HolidayCreateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    h = Holiday(
        company_id=current_user.company_id,
        holiday_date=payload.holiday_date,
        name=payload.name,
        holiday_type=payload.holiday_type,
        is_working_day=payload.is_working_day,
        machine_id=payload.machine_id,
        notes=payload.notes,
    )
    db.add(h)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="HOLIDAY_CREATE",
        entity_type="holiday",
        updated_values={"date": payload.holiday_date.isoformat(), "name": payload.name},
    )
    enqueue_report_regeneration(
        db,
        planning_year=payload.holiday_date.year,
        planning_month=payload.holiday_date.month,
        trigger_reason="holiday_added",
        triggered_by_id=current_user.id,
    )
    db.commit()
    db.refresh(h)
    if h.machine_id:
        rebalance_machine_schedule(
            db,
            machine_id=h.machine_id,
            actor=current_user,
            trigger_reason="holiday_added",
            commit=True,
        )
    else:
        for mid in db.scalars(select(Machine.id).where(Machine.company_id == current_user.company_id, Machine.is_active.is_(True))).all():
            rebalance_machine_schedule(
                db,
                machine_id=mid,
                actor=current_user,
                trigger_reason="holiday_added",
                commit=True,
            )
    return {"id": h.id, "holiday_date": h.holiday_date.isoformat(), "name": h.name}


@router.delete("/holidays/{holiday_id}")
def delete_holiday(
    holiday_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    h = db.get(Holiday, holiday_id)
    if not h:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Holiday not found")
    d = h.holiday_date
    target_mid = h.machine_id
    db.delete(h)
    enqueue_report_regeneration(db, planning_year=d.year, planning_month=d.month, trigger_reason="holiday_removed", triggered_by_id=current_user.id)
    db.commit()
    if target_mid:
        rebalance_machine_schedule(
            db,
            machine_id=target_mid,
            actor=current_user,
            trigger_reason="holiday_removed",
            commit=True,
        )
    else:
        for mid in db.scalars(select(Machine.id).where(Machine.company_id == current_user.company_id, Machine.is_active.is_(True))).all():
            rebalance_machine_schedule(
                db,
                machine_id=mid,
                actor=current_user,
                trigger_reason="holiday_removed",
                commit=True,
            )
    return {"deleted": True}


@router.get("/exceptions")
def list_capacity_exceptions(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(CapacityException).order_by(CapacityException.exception_date.desc())).all()
    return [
        {
            "id": e.id,
            "machine_id": e.machine_id,
            "exception_date": e.exception_date.isoformat(),
            "exception_type": e.exception_type,
            "override_hours": minutes_to_hours(e.override_minutes) if e.override_minutes is not None else None,
            "delta_hours": minutes_to_hours(e.delta_minutes),
            "reason": e.reason,
        }
        for e in rows
    ]


@router.post("/exceptions", status_code=status.HTTP_201_CREATED)
def create_capacity_exception(
    payload: CapacityExceptionCreateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    if not db.get(Machine, payload.machine_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    exc = CapacityException(
        machine_id=payload.machine_id,
        exception_date=payload.exception_date,
        exception_type=payload.exception_type,
        override_minutes=payload.override_minutes,
        delta_minutes=payload.delta_minutes,
        reason=payload.reason,
        created_by_id=current_user.id,
    )
    db.add(exc)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="CAPACITY_EXCEPTION_CREATE",
        entity_type="capacity_exception",
        updated_values={"machine_id": payload.machine_id, "date": payload.exception_date.isoformat(), "type": payload.exception_type},
        reason=payload.reason,
    )
    enqueue_report_regeneration(
        db,
        planning_year=payload.exception_date.year,
        planning_month=payload.exception_date.month,
        trigger_reason="capacity_exception_added",
        triggered_by_id=current_user.id,
    )
    db.commit()
    db.refresh(exc)
    rebalance_machine_schedule(
        db,
        machine_id=payload.machine_id,
        actor=current_user,
        trigger_reason="capacity_exception_added",
        commit=True,
    )
    return {"id": exc.id}


@router.get("/downtime")
def list_downtime(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(MachineDowntime).order_by(MachineDowntime.start_at.desc()).limit(100)).all()
    return [
        {
            "id": d.id,
            "machine_id": d.machine_id,
            "downtime_type": d.downtime_type,
            "start_at": d.start_at,
            "end_at": d.end_at,
            "duration_hours": minutes_to_hours(d.duration_minutes),
            "reason": d.reason,
            "is_resolved": d.is_resolved,
        }
        for d in rows
    ]


@router.post("/downtime", status_code=status.HTTP_201_CREATED)
def schedule_machine_downtime(
    payload: DowntimeScheduleCreateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m = db.get(Machine, payload.machine_id)
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    s_at = payload.start_at if payload.start_at.tzinfo else payload.start_at.replace(tzinfo=tz)
    e_at = payload.end_at if payload.end_at.tzinfo else payload.end_at.replace(tzinfo=tz)
    if e_at <= s_at:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="End time must be after start time")
    dur_mins = max(1, int((e_at - s_at).total_seconds() // 60))
    dt = MachineDowntime(
        machine_id=m.id,
        downtime_type=payload.downtime_type,
        start_at=s_at,
        end_at=e_at,
        duration_minutes=dur_mins,
        reason=payload.reason,
        reported_by_id=current_user.id,
        is_resolved=payload.is_resolved,
    )
    db.add(dt)
    now_utc = datetime.now(timezone.utc)
    if not payload.is_resolved and s_at.astimezone(timezone.utc) <= now_utc <= e_at.astimezone(timezone.utc):
        m.operational_status = "MAINTENANCE" if payload.downtime_type == "PLANNED_MAINTENANCE" else "BREAKDOWN"
    db.flush()
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_DOWNTIME_SCHEDULED",
        entity_type="machine",
        entity_id=m.id,
        updated_values={"downtime_type": payload.downtime_type, "duration_minutes": dur_mins},
        reason=payload.reason,
    )
    enqueue_report_regeneration(
        db,
        planning_year=s_at.astimezone(tz).year,
        planning_month=s_at.astimezone(tz).month,
        trigger_reason="downtime_scheduled",
        triggered_by_id=current_user.id,
    )
    emit_realtime_event(
        db,
        event_type="machine.status_changed",
        entity_type="machine",
        entity_id=m.id,
        payload={"machine_id": m.id, "operational_status": m.operational_status},
    )
    db.commit()
    db.refresh(dt)
    rebalance_machine_schedule(
        db,
        machine_id=m.id,
        actor=current_user,
        trigger_reason="downtime_scheduled",
        commit=True,
    )
    return {
        "id": dt.id,
        "machine_id": dt.machine_id,
        "downtime_type": dt.downtime_type,
        "duration_hours": minutes_to_hours(dt.duration_minutes),
        "is_resolved": dt.is_resolved,
    }


@router.post("/downtime/{downtime_id}/resolve")
def resolve_machine_downtime(
    downtime_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    dt = resolve_downtime(db, downtime_id=downtime_id, actor=current_user)
    return {"id": dt.id, "is_resolved": dt.is_resolved}


@router.get("/capacity-preview")
def capacity_preview(
    start_date: date = Query(...),
    end_date: date = Query(...),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    tz_name = get_settings().COMPANY_TIMEZONE
    machines = db.scalars(select(Machine).where(Machine.is_active.is_(True)).order_by(Machine.sort_order)).all()
    days = (end_date - start_date).days + 1
    if days > 62:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Preview range limited to 62 days")
    result = []
    from datetime import timedelta
    for offset in range(max(0, days)):
        d = start_date + timedelta(days=offset)
        for m in machines:
            s = get_machine_day_summary(db, m, d, tz_name)
            result.append(
                {
                    "date": d.isoformat(),
                    "machine_id": m.id,
                    "machine_code": m.machine_code,
                    "available_hours": minutes_to_hours(s.available_minutes),
                    "planned_hours": minutes_to_hours(s.planned_minutes),
                    "balance_hours": minutes_to_hours(s.balance_minutes),
                    "capacity_status": s.capacity_status,
                    "is_holiday": s.is_holiday,
                    "holiday_name": s.holiday_name,
                }
            )
    return result

