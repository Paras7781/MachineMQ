from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.calendar import CapacityException, Holiday, MachineDowntime, MachineShiftAssignment, Shift
from app.models.job import JobExecutionSession
from app.models.machine import Machine
from app.scheduling.calculations import get_machine_day_summary, minutes_to_hours
from app.scheduling.engine import rebalance_machine_schedule, resolve_downtime
from app.schemas.planning import (
    CapacityExceptionCreateRequest,
    CapacityExceptionUpdateRequest,
    HolidayCreateRequest,
    HolidayUpdateRequest,
    MachineShiftAssignRequest,
    MachineShiftUpdateRequest,
    ShiftCreateRequest,
    ShiftUpdateRequest,
)
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration

router = APIRouter(prefix="/calendar", tags=["Capacity Calendar & Shifts"])

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _compute_and_validate_shift_minutes(
    *,
    start_time: time,
    end_time: time,
    is_overnight: bool,
    break_minutes: int,
) -> Tuple[int, int]:
    """Validate shift timing, AM/PM / overnight consistency, and break duration; return (gross_minutes, net_minutes)."""
    start_mins = start_time.hour * 60 + start_time.minute
    end_mins = end_time.hour * 60 + end_time.minute

    if start_mins == end_mins:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Shift start time and end time cannot be identical (0-minute duration).",
        )
    if not is_overnight and end_mins < start_mins:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="End time is earlier than start time. Check AM/PM or enable 'Shift ends the following day' for overnight shifts.",
        )
    if is_overnight and end_mins > start_mins:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Overnight shift end time must be earlier than start time (crossing midnight). Uncheck 'Shift ends the following day' for same-day shifts.",
        )

    gross_mins = (end_mins - start_mins) if not is_overnight else ((1440 - start_mins) + end_mins)
    if gross_mins <= 0 or gross_mins > 1440:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Total shift duration must be between 1 minute and 24 hours.",
        )
    if break_minutes < 0 or break_minutes >= gross_mins:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Break duration ({break_minutes}m) must be less than total shift duration ({gross_mins}m).",
        )
    return gross_mins, gross_mins - break_minutes


def _shift_day_segments(shift: Shift, assigned_day: int) -> List[Tuple[int, int, int]]:
    """Return list of (weekday, start_min, end_min) segments occupied by a shift assigned on assigned_day."""
    s_min = shift.start_time.hour * 60 + shift.start_time.minute
    e_min = shift.end_time.hour * 60 + shift.end_time.minute
    if not shift.is_overnight:
        return [(assigned_day, s_min, e_min)]
    return [
        (assigned_day, s_min, 1440),
        ((assigned_day + 1) % 7, 0, e_min),
    ]


def _validate_machine_shift_schedule_no_overlaps(
    db: Session,
    *,
    machine_id: int,
    override_shifts: Optional[Dict[int, Shift]] = None,
    candidate: Optional[Tuple[Optional[int], int, Shift, bool]] = None,
) -> None:
    """Validate no overlapping working shift intervals or >24h/day exist on the given machine.

    candidate tuple: (existing_assignment_id_or_None, day_of_week, shift_obj, is_working)
    """
    rows = db.scalars(
        select(MachineShiftAssignment)
        .options(joinedload(MachineShiftAssignment.shift))
        .where(MachineShiftAssignment.machine_id == machine_id)
    ).unique().all()

    effective_entries: List[Tuple[int, Shift]] = []
    candidate_aid = candidate[0] if candidate else None
    replaced = False
    for row in rows:
        if candidate is not None and candidate_aid is not None and row.id == candidate_aid:
            replaced = True
            _, c_day, c_shift, c_working = candidate
            if c_working and c_shift.is_active:
                effective_entries.append((c_day, c_shift))
            continue
        if candidate is not None and candidate_aid is None and row.day_of_week == candidate[1] and row.shift_id == candidate[2].id:
            replaced = True
            _, c_day, c_shift, c_working = candidate
            if c_working and c_shift.is_active:
                effective_entries.append((c_day, c_shift))
            continue
        sh = (override_shifts or {}).get(row.shift_id, row.shift)
        if row.is_working and sh and sh.is_active:
            effective_entries.append((row.day_of_week, sh))

    if candidate is not None and not replaced:
        _, c_day, c_shift, c_working = candidate
        if c_working and c_shift.is_active:
            effective_entries.append((c_day, c_shift))

    # Check total assigned net minutes per assigned weekday <= 1440 and interval overlaps across 0..6
    mins_by_assigned_day: Dict[int, int] = {}
    segments_by_day: Dict[int, List[Tuple[int, int, Shift, int]]] = {d: [] for d in range(7)}

    for assigned_day, sh in effective_entries:
        mins_by_assigned_day[assigned_day] = mins_by_assigned_day.get(assigned_day, 0) + sh.net_capacity_minutes
        if mins_by_assigned_day[assigned_day] > 1440:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Assigned shifts on {WEEKDAY_NAMES[assigned_day]} exceed 24 working hours.",
            )
        for seg_day, st_m, en_m in _shift_day_segments(sh, assigned_day):
            if en_m > st_m:
                segments_by_day[seg_day].append((st_m, en_m, sh, assigned_day))

    machine = db.get(Machine, machine_id)
    m_label = f"{machine.machine_code}" if machine else f"Machine #{machine_id}"
    for wd, segs in segments_by_day.items():
        segs.sort(key=lambda item: (item[0], item[1]))
        for i in range(len(segs) - 1):
            st1, en1, sh1, orig_d1 = segs[i]
            st2, en2, sh2, orig_d2 = segs[i + 1]
            if st2 < en1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Overlapping shift assignment on {m_label} ({WEEKDAY_NAMES[wd]}): "
                        f"'{sh1.code}' ({sh1.start_time.strftime('%H:%M')}-{sh1.end_time.strftime('%H:%M')}, {WEEKDAY_NAMES[orig_d1]}) "
                        f"overlaps '{sh2.code}' ({sh2.start_time.strftime('%H:%M')}-{sh2.end_time.strftime('%H:%M')}, {WEEKDAY_NAMES[orig_d2]})."
                    ),
                )


def _sync_machine_downtime_status(db: Session, machine_id: int) -> None:
    """Keep machine operational_status consistent with active downtime windows or execution sessions."""
    machine = db.get(Machine, machine_id)
    if not machine:
        return
    active_session = db.scalar(
        select(JobExecutionSession.id).where(
            JobExecutionSession.machine_id == machine_id,
            JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
        ).limit(1)
    )
    if active_session:
        return
    now_utc = datetime.now(timezone.utc)
    open_dts = db.scalars(
        select(MachineDowntime).where(
            MachineDowntime.machine_id == machine_id,
            MachineDowntime.is_resolved.is_(False),
        )
    ).all()
    active_now = []
    for dt in open_dts:
        st = dt.start_at if dt.start_at.tzinfo else dt.start_at.replace(tzinfo=timezone.utc)
        en = dt.end_at if (dt.end_at is None or dt.end_at.tzinfo) else dt.end_at.replace(tzinfo=timezone.utc)
        if st.astimezone(timezone.utc) <= now_utc and (en is None or en.astimezone(timezone.utc) >= now_utc):
            active_now.append(dt)
    if active_now:
        has_bd = any(d.downtime_type == "BREAKDOWN" for d in active_now)
        machine.operational_status = "BREAKDOWN" if has_bd else "MAINTENANCE"
    elif machine.operational_status in ("MAINTENANCE", "BREAKDOWN"):
        machine.operational_status = "IDLE"


def _rebalance_company_machines_and_enqueue(
    db: Session,
    *,
    machine_ids: List[int],
    actor: WorkspaceActor,
    trigger_reason: str,
    report_dates: Optional[List[date]] = None,
) -> None:
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    dates_to_enqueue = {today}
    if report_dates:
        for d in report_dates:
            dates_to_enqueue.add(d)
    seen_ym: set[Tuple[int, int]] = set()
    for d in sorted(dates_to_enqueue):
        ym = (d.year, d.month)
        if ym not in seen_ym:
            seen_ym.add(ym)
            enqueue_report_regeneration(
                db,
                planning_year=d.year,
                planning_month=d.month,
                trigger_reason=trigger_reason,
                triggered_by_id=actor.id,
            )
    db.commit()
    for mid in sorted(set(machine_ids)):
        rebalance_machine_schedule(
            db,
            machine_id=mid,
            actor=actor,
            trigger_reason=trigger_reason,
            commit=True,
        )


class DowntimeScheduleCreateRequest(BaseModel):
    machine_id: int
    downtime_type: str = Field(..., pattern="^(PLANNED_MAINTENANCE|BREAKDOWN)$")
    start_at: datetime
    end_at: datetime
    reason: str = Field(..., min_length=2, max_length=500)
    is_resolved: bool = False


class DowntimeScheduleUpdateRequest(BaseModel):
    machine_id: Optional[int] = None
    downtime_type: Optional[str] = Field(None, pattern="^(PLANNED_MAINTENANCE|BREAKDOWN)$")
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    reason: Optional[str] = Field(None, min_length=2, max_length=500)
    is_resolved: Optional[bool] = None


def _serialize_shift(s: Shift, assignments_count: int = 0) -> Dict:
    start_m = s.start_time.hour * 60 + s.start_time.minute
    end_m = s.end_time.hour * 60 + s.end_time.minute
    gross_m = (end_m - start_m) if not s.is_overnight else ((1440 - start_m) + end_m)
    return {
        "id": s.id,
        "code": s.code,
        "name": s.name,
        "start_time": s.start_time.strftime("%H:%M"),
        "end_time": s.end_time.strftime("%H:%M"),
        "is_overnight": s.is_overnight,
        "break_minutes": s.break_minutes,
        "gross_minutes": max(0, gross_m),
        "gross_hours": minutes_to_hours(max(0, gross_m)),
        "net_capacity_minutes": s.net_capacity_minutes,
        "net_capacity_hours": minutes_to_hours(s.net_capacity_minutes),
        "is_active": s.is_active,
        "assignments_count": assignments_count,
    }


@router.get("/shifts")
def list_shifts(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    shifts = db.scalars(
        select(Shift).where(Shift.company_id == current_user.company_id).order_by(Shift.code)
    ).all()
    s_ids = [s.id for s in shifts]
    assigns = (
        db.scalars(select(MachineShiftAssignment).where(MachineShiftAssignment.shift_id.in_(s_ids))).all()
        if s_ids
        else []
    )
    counts: Dict[int, int] = {}
    for a in assigns:
        counts[a.shift_id] = counts.get(a.shift_id, 0) + 1
    return [_serialize_shift(s, counts.get(s.id, 0)) for s in shifts]


@router.post("/shifts", status_code=status.HTTP_201_CREATED)
def create_shift(
    payload: ShiftCreateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    clean_code = payload.code.strip()
    clean_name = payload.name.strip()
    if not clean_code or not clean_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Shift code and name are required")
    if db.scalar(select(Shift).where(Shift.company_id == current_user.company_id, Shift.code == clean_code)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Shift code already exists")

    _, computed_net_mins = _compute_and_validate_shift_minutes(
        start_time=payload.start_time,
        end_time=payload.end_time,
        is_overnight=payload.is_overnight,
        break_minutes=payload.break_minutes,
    )
    shift = Shift(
        company_id=current_user.company_id,
        code=clean_code,
        name=clean_name,
        start_time=payload.start_time,
        end_time=payload.end_time,
        is_overnight=payload.is_overnight,
        break_minutes=payload.break_minutes,
        net_capacity_minutes=computed_net_mins,
    )
    db.add(shift)
    db.flush()
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="SHIFT_CREATE",
        entity_type="shift",
        entity_id=shift.id,
        updated_values={
            "code": clean_code,
            "name": clean_name,
            "start_time": payload.start_time.strftime("%H:%M"),
            "end_time": payload.end_time.strftime("%H:%M"),
            "is_overnight": payload.is_overnight,
            "break_minutes": payload.break_minutes,
            "net_capacity_minutes": computed_net_mins,
        },
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="shift", entity_id=shift.id, payload={"shift_id": shift.id})
    db.commit()
    db.refresh(shift)
    return _serialize_shift(shift, 0)


@router.patch("/shifts/{shift_id}")
def update_shift(
    shift_id: int,
    payload: ShiftUpdateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    shift = db.scalar(
        select(Shift).where(Shift.id == shift_id, Shift.company_id == current_user.company_id)
    )
    if not shift:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shift not found")

    prev = {
        "code": shift.code,
        "name": shift.name,
        "start_time": shift.start_time.strftime("%H:%M"),
        "end_time": shift.end_time.strftime("%H:%M"),
        "is_overnight": shift.is_overnight,
        "break_minutes": shift.break_minutes,
        "net_capacity_minutes": shift.net_capacity_minutes,
        "is_active": shift.is_active,
    }

    new_code = payload.code.strip() if payload.code is not None else shift.code
    new_name = payload.name.strip() if payload.name is not None else shift.name
    if not new_code or not new_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Shift code and name cannot be empty")
    dup = db.scalar(
        select(Shift).where(Shift.company_id == shift.company_id, Shift.code == new_code, Shift.id != shift_id)
    )
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Shift code '{new_code}' already exists")

    new_start = payload.start_time if payload.start_time is not None else shift.start_time
    new_end = payload.end_time if payload.end_time is not None else shift.end_time
    new_overnight = payload.is_overnight if payload.is_overnight is not None else shift.is_overnight
    new_break = payload.break_minutes if payload.break_minutes is not None else shift.break_minutes
    new_active = payload.is_active if payload.is_active is not None else shift.is_active

    _, computed_net_mins = _compute_and_validate_shift_minutes(
        start_time=new_start,
        end_time=new_end,
        is_overnight=new_overnight,
        break_minutes=new_break,
    )

    shift.code = new_code
    shift.name = new_name
    shift.start_time = new_start
    shift.end_time = new_end
    shift.is_overnight = new_overnight
    shift.break_minutes = new_break
    shift.net_capacity_minutes = computed_net_mins
    shift.is_active = new_active

    affected_machine_ids = list(
        set(
            db.scalars(
                select(MachineShiftAssignment.machine_id).where(MachineShiftAssignment.shift_id == shift.id)
            ).all()
        )
    )
    if new_active:
        for mid in affected_machine_ids:
            _validate_machine_shift_schedule_no_overlaps(
                db,
                machine_id=mid,
                override_shifts={shift.id: shift},
            )

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="SHIFT_UPDATE",
        entity_type="shift",
        entity_id=shift.id,
        previous_values=prev,
        updated_values={
            "code": shift.code,
            "name": shift.name,
            "start_time": shift.start_time.strftime("%H:%M"),
            "end_time": shift.end_time.strftime("%H:%M"),
            "is_overnight": shift.is_overnight,
            "break_minutes": shift.break_minutes,
            "net_capacity_minutes": shift.net_capacity_minutes,
            "is_active": shift.is_active,
        },
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="shift", entity_id=shift.id, payload={"shift_id": shift.id})
    active_mids = [
        mid
        for mid in affected_machine_ids
        if (m := db.get(Machine, mid)) is not None and m.is_active
    ]
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=active_mids,
        actor=current_user,
        trigger_reason="shift_updated",
    )
    db.refresh(shift)
    return _serialize_shift(shift, len(affected_machine_ids))


@router.get("/shifts/{shift_id}/dependencies")
def get_shift_dependencies(
    shift_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    shift = db.scalar(
        select(Shift).where(Shift.id == shift_id, Shift.company_id == current_user.company_id)
    )
    if not shift:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shift not found")

    rows = db.scalars(
        select(MachineShiftAssignment)
        .options(joinedload(MachineShiftAssignment.machine))
        .where(MachineShiftAssignment.shift_id == shift_id)
        .order_by(MachineShiftAssignment.machine_id, MachineShiftAssignment.day_of_week)
    ).unique().all()

    affected = [
        {
            "assignment_id": r.id,
            "machine_id": r.machine_id,
            "machine_code": r.machine.machine_code if r.machine else f"#{r.machine_id}",
            "machine_name": r.machine.machine_name if r.machine else "",
            "day_of_week": r.day_of_week,
            "day_name": WEEKDAY_NAMES[r.day_of_week],
            "is_working": r.is_working,
        }
        for r in rows
    ]
    alternatives = [
        _serialize_shift(alt)
        for alt in db.scalars(select(Shift).where(Shift.company_id == shift.company_id, Shift.id != shift_id).order_by(Shift.code)).all()
    ]
    return {
        "shift": _serialize_shift(shift, len(affected)),
        "affected_assignments": affected,
        "alternative_shifts": alternatives,
    }


@router.delete("/shifts/{shift_id}")
def delete_shift(
    shift_id: int,
    confirm: bool = Query(False),
    action: str = Query("remove", pattern="^(remove|reassign)$"),
    replacement_shift_id: Optional[int] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    shift = db.scalar(
        select(Shift).where(Shift.id == shift_id, Shift.company_id == current_user.company_id)
    )
    if not shift:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shift not found")

    assignments = db.scalars(
        select(MachineShiftAssignment)
        .options(joinedload(MachineShiftAssignment.machine))
        .where(MachineShiftAssignment.shift_id == shift_id)
    ).unique().all()

    if assignments and not confirm:
        affected_summary = ", ".join(
            f"{a.machine.machine_code if a.machine else a.machine_id} ({WEEKDAY_NAMES[a.day_of_week]})"
            for a in assignments
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Shift '{shift.name}' ({shift.code}) is assigned to: {affected_summary}. Confirm removal or reassignment before deleting.",
        )

    affected_machine_ids = sorted({a.machine_id for a in assignments})
    affected_log = [
        {
            "machine_id": a.machine_id,
            "machine_code": a.machine.machine_code if a.machine else None,
            "day_of_week": a.day_of_week,
            "day_name": WEEKDAY_NAMES[a.day_of_week],
        }
        for a in assignments
    ]

    if assignments and action == "reassign":
        if not replacement_shift_id or replacement_shift_id == shift_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select a valid replacement shift before reassigning.")
        replacement = db.get(Shift, replacement_shift_id)
        if not replacement:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Replacement shift not found")
        for a in assignments:
            dup = db.scalar(
                select(MachineShiftAssignment).where(
                    MachineShiftAssignment.machine_id == a.machine_id,
                    MachineShiftAssignment.shift_id == replacement.id,
                    MachineShiftAssignment.day_of_week == a.day_of_week,
                )
            )
            if dup:
                dup.is_working = dup.is_working or a.is_working
                db.delete(a)
            else:
                a.shift_id = replacement.id
        db.flush()
        for mid in affected_machine_ids:
            _validate_machine_shift_schedule_no_overlaps(db, machine_id=mid)
    else:
        for a in assignments:
            db.delete(a)
        db.flush()

    prev = {
        "code": shift.code,
        "name": shift.name,
        "start_time": shift.start_time.strftime("%H:%M"),
        "end_time": shift.end_time.strftime("%H:%M"),
        "is_overnight": shift.is_overnight,
        "break_minutes": shift.break_minutes,
        "net_capacity_minutes": shift.net_capacity_minutes,
    }
    db.delete(shift)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="SHIFT_DELETE",
        entity_type="shift",
        entity_id=shift_id,
        previous_values=prev,
        updated_values={
            "handling_action": action if assignments else "none",
            "replacement_shift_id": replacement_shift_id if action == "reassign" else None,
            "affected_assignments": affected_log,
        },
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="shift", entity_id=shift_id, payload={"shift_id": shift_id, "deleted": True})
    active_mids = [
        mid
        for mid in affected_machine_ids
        if (m := db.get(Machine, mid)) is not None and m.is_active
    ]
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=active_mids,
        actor=current_user,
        trigger_reason="shift_deleted",
    )
    return {
        "deleted": True,
        "shift_id": shift_id,
        "affected_machines_count": len(affected_machine_ids),
        "action_applied": action if assignments else "none",
    }


@router.get("/machine-shifts")
def list_machine_shifts(
    machine_id: Optional[int] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m_ids = list(db.scalars(select(Machine.id).where(Machine.company_id == current_user.company_id)).all())
    stmt = (
        select(MachineShiftAssignment)
        .options(joinedload(MachineShiftAssignment.machine), joinedload(MachineShiftAssignment.shift))
        .where(MachineShiftAssignment.machine_id.in_(m_ids) if m_ids else MachineShiftAssignment.id == -1)
        .order_by(MachineShiftAssignment.machine_id, MachineShiftAssignment.day_of_week, MachineShiftAssignment.id)
    )
    if machine_id is not None:
        stmt = stmt.where(MachineShiftAssignment.machine_id == machine_id)
    rows = db.scalars(stmt).unique().all()
    return [
        {
            "id": r.id,
            "machine_id": r.machine_id,
            "machine_code": r.machine.machine_code if r.machine else "",
            "machine_name": r.machine.machine_name if r.machine else "",
            "shift_id": r.shift_id,
            "shift_code": r.shift.code if r.shift else "",
            "shift_name": r.shift.name if r.shift else "",
            "start_time": r.shift.start_time.strftime("%H:%M") if r.shift else "",
            "end_time": r.shift.end_time.strftime("%H:%M") if r.shift else "",
            "is_overnight": r.shift.is_overnight if r.shift else False,
            "net_capacity_hours": minutes_to_hours(r.shift.net_capacity_minutes) if r.shift else 0.0,
            "day_of_week": r.day_of_week,
            "day_name": WEEKDAY_NAMES[r.day_of_week],
            "is_working": r.is_working,
        }
        for r in rows
    ]


@router.post("/machine-shifts")
def assign_machine_shift(
    payload: MachineShiftAssignRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    machine = db.scalar(select(Machine).where(Machine.id == payload.machine_id, Machine.company_id == current_user.company_id))
    shift = db.scalar(select(Shift).where(Shift.id == payload.shift_id, Shift.company_id == current_user.company_id))
    if not machine:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    if not shift:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shift not found")

    _validate_machine_shift_schedule_no_overlaps(
        db,
        machine_id=payload.machine_id,
        candidate=(None, payload.day_of_week, shift, payload.is_working),
    )

    existing = db.scalar(
        select(MachineShiftAssignment).where(
            MachineShiftAssignment.machine_id == payload.machine_id,
            MachineShiftAssignment.shift_id == payload.shift_id,
            MachineShiftAssignment.day_of_week == payload.day_of_week,
        )
    )
    prev = {"is_working": existing.is_working} if existing else None
    if existing:
        existing.is_working = payload.is_working
        aid = existing.id
    else:
        item = MachineShiftAssignment(
            machine_id=payload.machine_id,
            shift_id=payload.shift_id,
            day_of_week=payload.day_of_week,
            is_working=payload.is_working,
        )
        db.add(item)
        db.flush()
        aid = item.id

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_SHIFT_UPDATE" if prev else "MACHINE_SHIFT_ASSIGN",
        entity_type="machine_shift_assignment",
        entity_id=aid,
        previous_values=prev,
        updated_values={
            "machine_id": payload.machine_id,
            "machine_code": machine.machine_code,
            "shift_id": payload.shift_id,
            "shift_code": shift.code,
            "day_of_week": payload.day_of_week,
            "day_name": WEEKDAY_NAMES[payload.day_of_week],
            "is_working": payload.is_working,
        },
    )
    emit_realtime_event(
        db,
        event_type="calendar.updated",
        entity_type="machine_shift_assignment",
        entity_id=aid,
        payload={"machine_id": payload.machine_id},
    )
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=[payload.machine_id] if machine.is_active else [],
        actor=current_user,
        trigger_reason="machine_shift_updated",
    )
    return {"status": "saved", "id": aid}


@router.patch("/machine-shifts/{assignment_id}")
def update_machine_shift(
    assignment_id: int,
    payload: MachineShiftUpdateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    row = db.get(MachineShiftAssignment, assignment_id)
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine shift assignment not found")
    chk_m = db.get(Machine, row.machine_id)
    if not chk_m or chk_m.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine shift assignment not found")

    old_machine_id = row.machine_id
    prev = {
        "machine_id": row.machine_id,
        "shift_id": row.shift_id,
        "day_of_week": row.day_of_week,
        "is_working": row.is_working,
    }
    new_mid = payload.machine_id if payload.machine_id is not None else row.machine_id
    new_sid = payload.shift_id if payload.shift_id is not None else row.shift_id
    new_day = payload.day_of_week if payload.day_of_week is not None else row.day_of_week
    new_working = payload.is_working if payload.is_working is not None else row.is_working

    machine = db.scalar(select(Machine).where(Machine.id == new_mid, Machine.company_id == current_user.company_id))
    shift = db.scalar(select(Shift).where(Shift.id == new_sid, Shift.company_id == current_user.company_id))
    if not machine:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    if not shift:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shift not found")

    dup = db.scalar(
        select(MachineShiftAssignment).where(
            MachineShiftAssignment.machine_id == new_mid,
            MachineShiftAssignment.shift_id == new_sid,
            MachineShiftAssignment.day_of_week == new_day,
            MachineShiftAssignment.id != assignment_id,
        )
    )
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This shift is already assigned to that machine and weekday.")

    _validate_machine_shift_schedule_no_overlaps(
        db,
        machine_id=new_mid,
        candidate=(assignment_id, new_day, shift, new_working),
    )

    row.machine_id = new_mid
    row.shift_id = new_sid
    row.day_of_week = new_day
    row.is_working = new_working
    db.flush()

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_SHIFT_UPDATE",
        entity_type="machine_shift_assignment",
        entity_id=assignment_id,
        previous_values=prev,
        updated_values={
            "machine_id": new_mid,
            "shift_id": new_sid,
            "day_of_week": new_day,
            "day_name": WEEKDAY_NAMES[new_day],
            "is_working": new_working,
        },
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="machine_shift_assignment", entity_id=assignment_id, payload={"machine_id": new_mid})
    rebal_mids = []
    for mid in {old_machine_id, new_mid}:
        m = db.get(Machine, mid)
        if m and m.is_active:
            rebal_mids.append(mid)
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=rebal_mids,
        actor=current_user,
        trigger_reason="machine_shift_updated",
    )
    return {"status": "updated", "id": assignment_id}


@router.delete("/machine-shifts/{assignment_id}")
def delete_machine_shift(
    assignment_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    row = db.get(MachineShiftAssignment, assignment_id)
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine shift assignment not found")
    chk_m = db.get(Machine, row.machine_id)
    if not chk_m or chk_m.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine shift assignment not found")
    mid = row.machine_id
    prev = {
        "machine_id": row.machine_id,
        "shift_id": row.shift_id,
        "day_of_week": row.day_of_week,
        "is_working": row.is_working,
    }
    db.delete(row)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_SHIFT_DELETE",
        entity_type="machine_shift_assignment",
        entity_id=assignment_id,
        previous_values=prev,
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="machine_shift_assignment", entity_id=assignment_id, payload={"machine_id": mid, "deleted": True})
    m = db.get(Machine, mid)
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=[mid] if (m and m.is_active) else [],
        actor=current_user,
        trigger_reason="machine_shift_deleted",
    )
    return {"deleted": True}


@router.get("/holidays")
def list_holidays(
    year: int | None = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    stmt = select(Holiday).where(Holiday.company_id == current_user.company_id).order_by(Holiday.holiday_date)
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
    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Holiday name is required")
    h = Holiday(
        company_id=current_user.company_id,
        holiday_date=payload.holiday_date,
        name=clean_name,
        holiday_type="SPECIAL_WORKING_DAY" if payload.is_working_day else payload.holiday_type,
        is_working_day=payload.is_working_day,
        machine_id=payload.machine_id,
        notes=payload.notes,
    )
    db.add(h)
    db.flush()
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="HOLIDAY_CREATE",
        entity_type="holiday",
        entity_id=h.id,
        updated_values={"date": payload.holiday_date.isoformat(), "name": clean_name, "is_working_day": payload.is_working_day},
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="holiday", entity_id=h.id, payload={"holiday_id": h.id})
    active_mids = (
        [h.machine_id]
        if h.machine_id
        else list(db.scalars(select(Machine.id).where(Machine.company_id == current_user.company_id, Machine.is_active.is_(True))).all())
    )
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=active_mids,
        actor=current_user,
        trigger_reason="holiday_added",
        report_dates=[payload.holiday_date],
    )
    db.refresh(h)
    return {"id": h.id, "holiday_date": h.holiday_date.isoformat(), "name": h.name, "is_working_day": h.is_working_day}


@router.patch("/holidays/{holiday_id}")
def update_holiday(
    holiday_id: int,
    payload: HolidayUpdateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    h = db.scalar(select(Holiday).where(Holiday.id == holiday_id, Holiday.company_id == current_user.company_id))
    if not h:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Holiday not found")

    old_date = h.holiday_date
    old_mid = h.machine_id
    prev = {
        "holiday_date": h.holiday_date.isoformat(),
        "name": h.name,
        "holiday_type": h.holiday_type,
        "is_working_day": h.is_working_day,
        "machine_id": h.machine_id,
    }
    if payload.holiday_date is not None:
        h.holiday_date = payload.holiday_date
    if payload.name is not None:
        clean = payload.name.strip()
        if not clean:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Holiday name cannot be empty")
        h.name = clean
    if payload.is_working_day is not None:
        h.is_working_day = payload.is_working_day
    if payload.holiday_type is not None:
        h.holiday_type = payload.holiday_type
    elif payload.is_working_day is not None:
        h.holiday_type = "SPECIAL_WORKING_DAY" if h.is_working_day else "COMPANY"
    if payload.clear_machine_id:
        h.machine_id = None
    elif payload.machine_id is not None:
        h.machine_id = payload.machine_id
    if payload.notes is not None:
        h.notes = payload.notes

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="HOLIDAY_UPDATE",
        entity_type="holiday",
        entity_id=h.id,
        previous_values=prev,
        updated_values={
            "holiday_date": h.holiday_date.isoformat(),
            "name": h.name,
            "holiday_type": h.holiday_type,
            "is_working_day": h.is_working_day,
            "machine_id": h.machine_id,
        },
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="holiday", entity_id=h.id, payload={"holiday_id": h.id})

    all_active = list(db.scalars(select(Machine.id).where(Machine.company_id == current_user.company_id, Machine.is_active.is_(True), Machine.deleted_at.is_(None))).all())
    if old_mid is None or h.machine_id is None:
        target_mids = all_active
    else:
        target_mids = [mid for mid in {old_mid, h.machine_id} if mid in all_active]

    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=target_mids,
        actor=current_user,
        trigger_reason="holiday_updated",
        report_dates=[old_date, h.holiday_date],
    )
    db.refresh(h)
    return {
        "id": h.id,
        "holiday_date": h.holiday_date.isoformat(),
        "name": h.name,
        "holiday_type": h.holiday_type,
        "is_working_day": h.is_working_day,
        "machine_id": h.machine_id,
    }


@router.delete("/holidays/{holiday_id}")
def delete_holiday(
    holiday_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    h = db.scalar(select(Holiday).where(Holiday.id == holiday_id, Holiday.company_id == current_user.company_id))
    if not h:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Holiday not found")
    d = h.holiday_date
    target_mid = h.machine_id
    prev = {
        "holiday_date": h.holiday_date.isoformat(),
        "name": h.name,
        "holiday_type": h.holiday_type,
        "is_working_day": h.is_working_day,
        "machine_id": h.machine_id,
    }
    db.delete(h)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="HOLIDAY_DELETE",
        entity_type="holiday",
        entity_id=holiday_id,
        previous_values=prev,
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="holiday", entity_id=holiday_id, payload={"holiday_id": holiday_id, "deleted": True})
    active_mids = (
        [target_mid]
        if target_mid
        else list(db.scalars(select(Machine.id).where(Machine.company_id == current_user.company_id, Machine.is_active.is_(True), Machine.deleted_at.is_(None))).all())
    )
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=active_mids,
        actor=current_user,
        trigger_reason="holiday_removed",
        report_dates=[d],
    )
    return {"deleted": True}


@router.get("/exceptions")
def list_capacity_exceptions(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    machines = {m.id: m for m in db.scalars(select(Machine).where(Machine.company_id == current_user.company_id)).all()}
    m_ids = list(machines.keys())
    rows = (
        db.scalars(
            select(CapacityException)
            .where(CapacityException.machine_id.in_(m_ids))
            .order_by(CapacityException.exception_date.desc())
        ).all()
        if m_ids
        else []
    )
    return [
        {
            "id": e.id,
            "machine_id": e.machine_id,
            "machine_code": machines[e.machine_id].machine_code if e.machine_id in machines else "",
            "machine_name": machines[e.machine_id].machine_name if e.machine_id in machines else "",
            "exception_date": e.exception_date.isoformat(),
            "exception_type": e.exception_type,
            "override_hours": minutes_to_hours(e.override_minutes) if e.override_minutes is not None else None,
            "delta_minutes": e.delta_minutes,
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
    m = db.scalar(select(Machine).where(Machine.id == payload.machine_id, Machine.company_id == current_user.company_id))
    if not m:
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
    db.flush()
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="CAPACITY_EXCEPTION_CREATE",
        entity_type="capacity_exception",
        entity_id=exc.id,
        updated_values={
            "machine_id": payload.machine_id,
            "date": payload.exception_date.isoformat(),
            "type": payload.exception_type,
            "delta_minutes": payload.delta_minutes,
        },
        reason=payload.reason,
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="capacity_exception", entity_id=exc.id, payload={"machine_id": payload.machine_id})
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=[payload.machine_id] if m.is_active else [],
        actor=current_user,
        trigger_reason="capacity_exception_added",
        report_dates=[payload.exception_date],
    )
    db.refresh(exc)
    return {"id": exc.id}


@router.patch("/exceptions/{exception_id}")
def update_capacity_exception(
    exception_id: int,
    payload: CapacityExceptionUpdateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    exc = db.get(CapacityException, exception_id)
    if not exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Capacity exception not found")
    chk_m = db.get(Machine, exc.machine_id)
    if not chk_m or chk_m.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Capacity exception not found")
    old_mid = exc.machine_id
    old_date = exc.exception_date
    prev = {
        "machine_id": exc.machine_id,
        "exception_date": exc.exception_date.isoformat(),
        "exception_type": exc.exception_type,
        "override_minutes": exc.override_minutes,
        "delta_minutes": exc.delta_minutes,
        "reason": exc.reason,
    }
    if payload.machine_id is not None:
        if not db.get(Machine, payload.machine_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
        exc.machine_id = payload.machine_id
    if payload.exception_date is not None:
        exc.exception_date = payload.exception_date
    if payload.exception_type is not None:
        exc.exception_type = payload.exception_type
    if payload.clear_override:
        exc.override_minutes = None
    elif payload.override_minutes is not None:
        exc.override_minutes = payload.override_minutes
    if payload.delta_minutes is not None:
        exc.delta_minutes = payload.delta_minutes
    if payload.reason is not None:
        exc.reason = payload.reason.strip()

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="CAPACITY_EXCEPTION_UPDATE",
        entity_type="capacity_exception",
        entity_id=exc.id,
        previous_values=prev,
        updated_values={
            "machine_id": exc.machine_id,
            "exception_date": exc.exception_date.isoformat(),
            "exception_type": exc.exception_type,
            "override_minutes": exc.override_minutes,
            "delta_minutes": exc.delta_minutes,
        },
        reason=exc.reason,
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="capacity_exception", entity_id=exc.id, payload={"machine_id": exc.machine_id})
    active_mids = [
        mid for mid in {old_mid, exc.machine_id}
        if (m := db.get(Machine, mid)) is not None and m.is_active
    ]
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=active_mids,
        actor=current_user,
        trigger_reason="capacity_exception_updated",
        report_dates=[old_date, exc.exception_date],
    )
    return {"id": exc.id}


@router.delete("/exceptions/{exception_id}")
def delete_capacity_exception(
    exception_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    exc = db.get(CapacityException, exception_id)
    if not exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Capacity exception not found")
    chk_m = db.get(Machine, exc.machine_id)
    if not chk_m or chk_m.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Capacity exception not found")
    mid = exc.machine_id
    d = exc.exception_date
    prev = {
        "machine_id": exc.machine_id,
        "exception_date": exc.exception_date.isoformat(),
        "exception_type": exc.exception_type,
        "delta_minutes": exc.delta_minutes,
        "reason": exc.reason,
    }
    db.delete(exc)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="CAPACITY_EXCEPTION_DELETE",
        entity_type="capacity_exception",
        entity_id=exception_id,
        previous_values=prev,
    )
    emit_realtime_event(db, event_type="calendar.updated", entity_type="capacity_exception", entity_id=exception_id, payload={"machine_id": mid, "deleted": True})
    m = db.get(Machine, mid)
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=[mid] if (m and m.is_active) else [],
        actor=current_user,
        trigger_reason="capacity_exception_deleted",
        report_dates=[d],
    )
    return {"deleted": True}


@router.get("/downtime")
def list_downtime(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    machines = {m.id: m for m in db.scalars(select(Machine).where(Machine.company_id == current_user.company_id)).all()}
    m_ids = list(machines.keys())
    rows = (
        db.scalars(
            select(MachineDowntime)
            .where(MachineDowntime.machine_id.in_(m_ids))
            .order_by(MachineDowntime.start_at.desc())
            .limit(100)
        ).all()
        if m_ids
        else []
    )
    return [
        {
            "id": d.id,
            "machine_id": d.machine_id,
            "machine_code": machines[d.machine_id].machine_code if d.machine_id in machines else "",
            "machine_name": machines[d.machine_id].machine_name if d.machine_id in machines else "",
            "downtime_type": d.downtime_type,
            "start_at": (d.start_at if d.start_at.tzinfo else d.start_at.replace(tzinfo=timezone.utc)).isoformat(),
            "end_at": (d.end_at if d.end_at.tzinfo else d.end_at.replace(tzinfo=timezone.utc)).isoformat() if d.end_at else None,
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
    m = db.scalar(select(Machine).where(Machine.id == payload.machine_id, Machine.company_id == current_user.company_id))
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
        start_at=s_at.astimezone(timezone.utc),
        end_at=e_at.astimezone(timezone.utc),
        duration_minutes=dur_mins,
        reason=payload.reason,
        reported_by_id=current_user.id,
        is_resolved=payload.is_resolved,
    )
    db.add(dt)
    db.flush()
    _sync_machine_downtime_status(db, m.id)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_DOWNTIME_SCHEDULED",
        entity_type="machine_downtime",
        entity_id=dt.id,
        updated_values={"machine_id": m.id, "downtime_type": payload.downtime_type, "duration_minutes": dur_mins},
        reason=payload.reason,
    )
    emit_realtime_event(
        db,
        event_type="machine.status_changed",
        entity_type="machine",
        entity_id=m.id,
        payload={"machine_id": m.id, "operational_status": m.operational_status},
    )
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=[m.id] if m.is_active else [],
        actor=current_user,
        trigger_reason="downtime_scheduled",
        report_dates=[s_at.astimezone(tz).date(), e_at.astimezone(tz).date()],
    )
    db.refresh(dt)
    return {
        "id": dt.id,
        "machine_id": dt.machine_id,
        "downtime_type": dt.downtime_type,
        "duration_hours": minutes_to_hours(dt.duration_minutes),
        "is_resolved": dt.is_resolved,
    }


@router.patch("/downtime/{downtime_id}")
def update_machine_downtime(
    downtime_id: int,
    payload: DowntimeScheduleUpdateRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    dt = db.get(MachineDowntime, downtime_id)
    if not dt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downtime record not found")
    chk_m = db.get(Machine, dt.machine_id)
    if not chk_m or chk_m.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downtime record not found")
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    old_mid = dt.machine_id
    prev = {
        "machine_id": dt.machine_id,
        "downtime_type": dt.downtime_type,
        "start_at": dt.start_at.isoformat() if dt.start_at else None,
        "end_at": dt.end_at.isoformat() if dt.end_at else None,
        "duration_minutes": dt.duration_minutes,
        "reason": dt.reason,
        "is_resolved": dt.is_resolved,
    }

    if payload.machine_id is not None:
        if not db.get(Machine, payload.machine_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
        dt.machine_id = payload.machine_id
    if payload.downtime_type is not None:
        dt.downtime_type = payload.downtime_type

    cur_s = dt.start_at if dt.start_at.tzinfo else dt.start_at.replace(tzinfo=timezone.utc)
    cur_e = dt.end_at if (dt.end_at is None or dt.end_at.tzinfo) else dt.end_at.replace(tzinfo=timezone.utc)
    new_s = (payload.start_at if payload.start_at.tzinfo else payload.start_at.replace(tzinfo=tz)) if payload.start_at is not None else cur_s
    new_e = (payload.end_at if payload.end_at.tzinfo else payload.end_at.replace(tzinfo=tz)) if payload.end_at is not None else cur_e
    if new_e is not None and new_e <= new_s:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="End time must be after start time")
    dt.start_at = new_s.astimezone(timezone.utc)
    dt.end_at = new_e.astimezone(timezone.utc) if new_e is not None else None
    if new_e is not None:
        dt.duration_minutes = max(1, int((new_e - new_s).total_seconds() // 60))
    if payload.reason is not None:
        dt.reason = payload.reason.strip()
    if payload.is_resolved is not None:
        dt.is_resolved = payload.is_resolved
        if payload.is_resolved and dt.resolved_by_id is None:
            dt.resolved_by_id = current_user.id

    db.flush()
    for mid in {old_mid, dt.machine_id}:
        _sync_machine_downtime_status(db, mid)

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_DOWNTIME_UPDATE",
        entity_type="machine_downtime",
        entity_id=dt.id,
        previous_values=prev,
        updated_values={
            "machine_id": dt.machine_id,
            "downtime_type": dt.downtime_type,
            "duration_minutes": dt.duration_minutes,
            "is_resolved": dt.is_resolved,
        },
        reason=dt.reason,
    )
    emit_realtime_event(
        db,
        event_type="downtime.updated",
        entity_type="machine_downtime",
        entity_id=dt.id,
        payload={"machine_id": dt.machine_id, "downtime_id": dt.id},
    )
    report_dates = [new_s.astimezone(tz).date()]
    if new_e:
        report_dates.append(new_e.astimezone(tz).date())
    active_mids = [mid for mid in {old_mid, dt.machine_id} if (m := db.get(Machine, mid)) is not None and m.is_active]
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=active_mids,
        actor=current_user,
        trigger_reason="downtime_updated",
        report_dates=report_dates,
    )
    db.refresh(dt)
    return {
        "id": dt.id,
        "machine_id": dt.machine_id,
        "downtime_type": dt.downtime_type,
        "duration_hours": minutes_to_hours(dt.duration_minutes),
        "is_resolved": dt.is_resolved,
    }


@router.delete("/downtime/{downtime_id}")
def delete_machine_downtime(
    downtime_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    dt = db.get(MachineDowntime, downtime_id)
    if not dt:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downtime record not found")
    chk_m = db.get(Machine, dt.machine_id)
    if not chk_m or chk_m.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downtime record not found")
    tz = ZoneInfo(get_settings().COMPANY_TIMEZONE)
    mid = dt.machine_id
    st_date = (dt.start_at if dt.start_at.tzinfo else dt.start_at.replace(tzinfo=timezone.utc)).astimezone(tz).date()
    prev = {
        "machine_id": dt.machine_id,
        "downtime_type": dt.downtime_type,
        "start_at": dt.start_at.isoformat() if dt.start_at else None,
        "end_at": dt.end_at.isoformat() if dt.end_at else None,
        "duration_minutes": dt.duration_minutes,
        "reason": dt.reason,
        "is_resolved": dt.is_resolved,
    }
    db.delete(dt)
    db.flush()
    _sync_machine_downtime_status(db, mid)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_DOWNTIME_DELETE",
        entity_type="machine_downtime",
        entity_id=downtime_id,
        previous_values=prev,
    )
    emit_realtime_event(
        db,
        event_type="downtime.updated",
        entity_type="machine_downtime",
        entity_id=downtime_id,
        payload={"machine_id": mid, "deleted": True},
    )
    m = db.get(Machine, mid)
    _rebalance_company_machines_and_enqueue(
        db,
        machine_ids=[mid] if (m and m.is_active) else [],
        actor=current_user,
        trigger_reason="downtime_deleted",
        report_dates=[st_date],
    )
    return {"deleted": True}


@router.post("/downtime/{downtime_id}/resolve")
def resolve_machine_downtime(
    downtime_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    dt_chk = db.get(MachineDowntime, downtime_id)
    if not dt_chk:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downtime record not found")
    m_chk = db.get(Machine, dt_chk.machine_id)
    if not m_chk or m_chk.company_id != current_user.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Downtime record not found")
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
    machines = db.scalars(
        select(Machine).where(
            Machine.company_id == current_user.company_id,
            Machine.is_active.is_(True),
            Machine.deleted_at.is_(None),
        ).order_by(Machine.sort_order)
    ).all()
    days = (end_date - start_date).days + 1
    if days > 62:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Preview range limited to 62 days")
    result = []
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

