import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models.calendar import CapacityException, Holiday, MachineDowntime, MachineShiftAssignment, Shift
from app.models.job import DailyMachineAllocation, JobProgressEntry
from app.models.machine import Machine


def hours_to_minutes(hours: float | Decimal | int) -> int:
    dec = Decimal(str(hours))
    minutes = (dec * Decimal("60")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(minutes)


def minutes_to_hours(minutes: int) -> float:
    return float((Decimal(minutes) / Decimal("60")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute_remaining_minutes(required_minutes: int, completed_minutes: int) -> int:
    return max(0, required_minutes - completed_minutes)


def compute_overrun_minutes(required_minutes: int, completed_minutes: int) -> int:
    return max(0, completed_minutes - required_minutes)


def compute_balance_minutes(available_minutes: int, planned_minutes: int) -> int:
    return available_minutes - planned_minutes


def compute_utilization_pct(load_minutes: int, available_minutes: int) -> Optional[float]:
    if available_minutes <= 0:
        return None
    pct = (Decimal(load_minutes) / Decimal(available_minutes)) * Decimal("100")
    return float(pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute_capacity_status(available_minutes: int, planned_minutes: int, is_holiday: bool) -> str:
    if available_minutes == 0 and planned_minutes == 0 and is_holiday:
        return "HOLIDAY"
    if planned_minutes > available_minutes:
        return "OVERLOAD"
    if available_minutes > 0 and planned_minutes == available_minutes:
        return "FULL"
    if available_minutes == 0 and planned_minutes == 0:
        return "HOLIDAY"
    return "AVAILABLE"


@dataclass
class DailyCapacityResult:
    target_date: date
    gross_minutes: int
    unavailable_minutes: int
    holiday_unavailable_minutes: int
    maintenance_minutes: int
    breakdown_minutes: int
    available_minutes: int  # Net capacity in minutes
    planned_minutes: int
    actual_minutes: int
    balance_minutes: int  # Unallocated capacity = net - planned
    planned_utilization_pct: Optional[float]
    actual_utilization_pct: Optional[float]
    capacity_status: str
    is_holiday: bool
    is_working_day: bool
    holiday_name: Optional[str]
    downtime_minutes: int = 0


@dataclass
class CapacityContext:
    """Batch-preloaded calendar, shift, downtime, and allocation lookup maps to avoid N+1 SQL queries."""

    holidays_by_date: Dict[date, List[Holiday]] = field(default_factory=lambda: defaultdict(list))
    assignments_by_machine_weekday: Dict[Tuple[int, int], List[MachineShiftAssignment]] = field(default_factory=lambda: defaultdict(list))
    shifts_by_id: Dict[int, Shift] = field(default_factory=dict)
    exceptions_by_machine_date: Dict[Tuple[int, date], List[CapacityException]] = field(default_factory=lambda: defaultdict(list))
    downtime_by_machine: Dict[int, List[MachineDowntime]] = field(default_factory=lambda: defaultdict(list))
    planned_by_machine_date: Dict[Tuple[int, date], int] = field(default_factory=dict)
    actual_by_machine_date: Dict[Tuple[int, date], int] = field(default_factory=dict)


def build_capacity_context(
    db: Session,
    company_id: int,
    start_date: date,
    end_date: date,
    tz_name: str = "Asia/Kolkata",
) -> CapacityContext:
    ctx = CapacityContext()
    tz = ZoneInfo(tz_name)
    range_start = datetime.combine(start_date, time.min, tzinfo=tz)
    range_end = datetime.combine(end_date, time.min, tzinfo=tz) + timedelta(days=1)

    for h in db.scalars(
        select(Holiday).where(
            Holiday.company_id == company_id,
            Holiday.holiday_date >= start_date,
            Holiday.holiday_date <= end_date,
        )
    ).all():
        ctx.holidays_by_date[h.holiday_date].append(h)

    for s in db.scalars(select(Shift).where(Shift.company_id == company_id)).all():
        ctx.shifts_by_id[s.id] = s

    for a in db.scalars(
        select(MachineShiftAssignment)
        .join(Machine, Machine.id == MachineShiftAssignment.machine_id)
        .where(Machine.company_id == company_id)
    ).all():
        ctx.assignments_by_machine_weekday[(a.machine_id, a.day_of_week)].append(a)

    for exc in db.scalars(
        select(CapacityException)
        .join(Machine, Machine.id == CapacityException.machine_id)
        .where(
            Machine.company_id == company_id,
            CapacityException.exception_date >= start_date,
            CapacityException.exception_date <= end_date,
        )
    ).all():
        ctx.exceptions_by_machine_date[(exc.machine_id, exc.exception_date)].append(exc)

    for dt in db.scalars(
        select(MachineDowntime)
        .join(Machine, Machine.id == MachineDowntime.machine_id)
        .where(
            Machine.company_id == company_id,
            MachineDowntime.start_at < range_end,
            (MachineDowntime.end_at.is_(None)) | (MachineDowntime.end_at > range_start),
        )
    ).all():
        ctx.downtime_by_machine[dt.machine_id].append(dt)

    for mid, alloc_date, tot in db.execute(
        select(
            DailyMachineAllocation.machine_id,
            DailyMachineAllocation.allocation_date,
            func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0),
        )
        .join(Machine, Machine.id == DailyMachineAllocation.machine_id)
        .where(
            Machine.company_id == company_id,
            DailyMachineAllocation.allocation_date >= start_date,
            DailyMachineAllocation.allocation_date <= end_date,
        )
        .group_by(DailyMachineAllocation.machine_id, DailyMachineAllocation.allocation_date)
    ).all():
        ctx.planned_by_machine_date[(int(mid), alloc_date)] = int(tot or 0)

    for mid, work_date, tot in db.execute(
        select(
            JobProgressEntry.machine_id,
            JobProgressEntry.work_date,
            func.coalesce(func.sum(JobProgressEntry.minutes_delta), 0),
        )
        .join(Machine, Machine.id == JobProgressEntry.machine_id)
        .where(
            Machine.company_id == company_id,
            JobProgressEntry.machine_id.is_not(None),
            JobProgressEntry.work_date >= start_date,
            JobProgressEntry.work_date <= end_date,
        )
        .group_by(JobProgressEntry.machine_id, JobProgressEntry.work_date)
    ).all():
        ctx.actual_by_machine_date[(int(mid), work_date)] = max(0, int(tot or 0))

    return ctx


def _merge_intervals_minutes(intervals: List[Tuple[datetime, datetime]]) -> int:
    """Compute union duration in integer minutes across potentially overlapping intervals."""
    if not intervals:
        return 0
    sorted_iv = sorted(intervals, key=lambda x: x[0])
    merged: List[Tuple[datetime, datetime]] = [sorted_iv[0]]
    for st, en in sorted_iv[1:]:
        prev_st, prev_en = merged[-1]
        if st <= prev_en:
            merged[-1] = (prev_st, max(prev_en, en))
        else:
            merged.append((st, en))
    total_secs = sum(max(0.0, (en - st).total_seconds()) for st, en in merged)
    return int(total_secs // 60)


def _downtime_breakdown_for_day(
    db: Session, machine_id: int, target_date: date, tz_name: str, ctx: Optional[CapacityContext] = None
) -> Tuple[int, int, int]:
    """Return (merged_total_minutes, merged_maintenance_minutes, merged_breakdown_minutes) without double counting."""
    tz = ZoneInfo(tz_name)
    day_start = datetime.combine(target_date, time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)

    if ctx is not None:
        rows = ctx.downtime_by_machine.get(machine_id, [])
    else:
        rows = db.scalars(
            select(MachineDowntime).where(
                MachineDowntime.machine_id == machine_id,
                MachineDowntime.start_at < day_end,
                (MachineDowntime.end_at.is_(None)) | (MachineDowntime.end_at > day_start),
            )
        ).all()

    all_iv: List[Tuple[datetime, datetime]] = []
    maint_iv: List[Tuple[datetime, datetime]] = []
    bd_iv: List[Tuple[datetime, datetime]] = []

    for dt in rows:
        st = dt.start_at if dt.start_at.tzinfo else dt.start_at.replace(tzinfo=ZoneInfo("UTC"))
        en = dt.end_at
        if en is None:
            en = day_end
        elif en.tzinfo is None:
            en = en.replace(tzinfo=ZoneInfo("UTC"))

        overlap_start = max(day_start, st.astimezone(tz))
        overlap_end = min(day_end, en.astimezone(tz))
        if overlap_end > overlap_start:
            pair = (overlap_start, overlap_end)
            all_iv.append(pair)
            if dt.downtime_type == "PLANNED_MAINTENANCE":
                maint_iv.append(pair)
            else:
                bd_iv.append(pair)

    return (
        _merge_intervals_minutes(all_iv),
        _merge_intervals_minutes(maint_iv),
        _merge_intervals_minutes(bd_iv),
    )


def get_machine_daily_capacity_breakdown(
    db: Session,
    machine: Machine,
    target_date: date,
    tz_name: str = "Asia/Kolkata",
    ctx: Optional[CapacityContext] = None,
) -> Dict:
    """Compute gross, unavailable (holiday, maintenance, breakdown, reduced), and net capacity without double-counting."""
    weekday = target_date.weekday()
    if ctx is not None:
        hols = [h for h in ctx.holidays_by_date.get(target_date, []) if h.machine_id in (machine.id, None)]
        holiday = next((h for h in hols if h.machine_id == machine.id), hols[0] if hols else None)
        assignments = ctx.assignments_by_machine_weekday.get((machine.id, weekday), [])
    else:
        holiday = db.scalar(
            select(Holiday)
            .where(
                Holiday.company_id == machine.company_id,
                Holiday.holiday_date == target_date,
                (Holiday.machine_id == machine.id) | (Holiday.machine_id.is_(None)),
            )
            .order_by(Holiday.machine_id.desc())
        )

        assignments = db.scalars(
            select(MachineShiftAssignment).where(
                MachineShiftAssignment.machine_id == machine.id,
                MachineShiftAssignment.day_of_week == weekday,
            )
        ).all()

    # 1. Configured working capacity (Gross)
    if assignments:
        configured_minutes = 0
        for a in assignments:
            if a.is_working:
                shift = ctx.shifts_by_id.get(a.shift_id) if ctx is not None else db.get(Shift, a.shift_id)
                if shift and shift.is_active:
                    configured_minutes += shift.net_capacity_minutes
        if configured_minutes == 0 and holiday and holiday.is_working_day:
            configured_minutes = machine.daily_available_minutes
    elif holiday and holiday.is_working_day:
        configured_minutes = machine.daily_available_minutes
    elif weekday == 6:
        configured_minutes = 0
    else:
        configured_minutes = machine.daily_available_minutes

    gross_minutes = configured_minutes
    is_holiday = False
    holiday_name: Optional[str] = None
    holiday_unavailable = 0
    exception_unavailable = 0

    if holiday and not holiday.is_working_day:
        is_holiday = True
        holiday_name = holiday.name
        holiday_unavailable = gross_minutes
    elif gross_minutes == 0:
        is_holiday = True
        holiday_name = "Sunday Off" if weekday == 6 else "Weekly Off"
    elif holiday and holiday.is_working_day:
        holiday_name = holiday.name

    # 2. Capacity exceptions (overtime adds to gross; reduced/override below gross adds to unavailable)
    if ctx is not None:
        exceptions = ctx.exceptions_by_machine_date.get((machine.id, target_date), [])
    else:
        exceptions = db.scalars(
            select(CapacityException).where(
                CapacityException.machine_id == machine.id,
                CapacityException.exception_date == target_date,
            )
        ).all()
    for exc in exceptions:
        if exc.override_minutes is not None:
            target = max(0, exc.override_minutes)
            if target > gross_minutes:
                gross_minutes = target
                is_holiday = False
                holiday_unavailable = 0
            elif not is_holiday:
                exception_unavailable += max(0, gross_minutes - target)
        else:
            if exc.delta_minutes > 0:
                gross_minutes += exc.delta_minutes
                is_holiday = False
                holiday_unavailable = 0
            elif exc.delta_minutes < 0 and not is_holiday:
                exception_unavailable += abs(exc.delta_minutes)

    # 3. Planned maintenance & breakdown (interval union prevents overlap double-counting)
    dt_total, maint_mins, bd_mins = _downtime_breakdown_for_day(db, machine.id, target_date, tz_name, ctx=ctx)

    if is_holiday and holiday_unavailable >= gross_minutes:
        effective_unavailable = gross_minutes
        dt_mins_eff = 0
        maint_mins_eff = 0
        bd_mins_eff = 0
    else:
        # Clamp unavailable to configured gross working capacity
        raw_unavail = holiday_unavailable + exception_unavailable + dt_total
        effective_unavailable = min(gross_minutes, max(0, raw_unavail))
        dt_mins_eff = min(gross_minutes, dt_total)
        maint_mins_eff = min(gross_minutes, maint_mins)
        bd_mins_eff = min(gross_minutes, bd_mins)

    net_minutes = max(0, gross_minutes - effective_unavailable)
    is_working_day = net_minutes > 0 or (not is_holiday and gross_minutes > 0)

    return {
        "gross_minutes": gross_minutes,
        "unavailable_minutes": effective_unavailable,
        "holiday_unavailable_minutes": holiday_unavailable,
        "downtime_minutes": dt_mins_eff,
        "maintenance_minutes": maint_mins_eff,
        "breakdown_minutes": bd_mins_eff,
        "net_minutes": net_minutes,
        "is_holiday": is_holiday,
        "is_working_day": is_working_day,
        "holiday_name": holiday_name,
    }


def get_machine_current_day_remaining_minutes(
    db: Session,
    machine: Machine,
    now_local: datetime,
    tz_name: str = "Asia/Kolkata",
    ctx: Optional[CapacityContext] = None,
) -> int:
    """
    Compute remaining usable machining capacity for now_local.date(), accounting for:
    - configured shift windows & overnight shift continuation
    - elapsed shift/day hours prior to now_local
    - breaks, holidays, exceptions, maintenance, and breakdowns
    """
    tz = ZoneInfo(tz_name)
    local_dt = now_local.astimezone(tz) if now_local.tzinfo else now_local.replace(tzinfo=tz)
    target_date = local_dt.date()
    info = get_machine_daily_capacity_breakdown(db, machine, target_date, tz_name, ctx=ctx)
    net_minutes = int(info["net_minutes"])
    if net_minutes <= 0:
        return 0

    weekday = target_date.weekday()
    prev_date = target_date - timedelta(days=1)
    prev_weekday = prev_date.weekday()

    if ctx is not None:
        today_assignments = ctx.assignments_by_machine_weekday.get((machine.id, weekday), [])
        prev_assignments = ctx.assignments_by_machine_weekday.get((machine.id, prev_weekday), [])
    else:
        today_assignments = db.scalars(
            select(MachineShiftAssignment).where(
                MachineShiftAssignment.machine_id == machine.id,
                MachineShiftAssignment.day_of_week == weekday,
            )
        ).all()
        prev_assignments = db.scalars(
            select(MachineShiftAssignment).where(
                MachineShiftAssignment.machine_id == machine.id,
                MachineShiftAssignment.day_of_week == prev_weekday,
            )
        ).all()

    active_today = [a for a in today_assignments if a.is_working]
    has_any_shift = bool(active_today)
    if not has_any_shift:
        # Unshifted shop day: remaining time until local midnight capped by net_minutes
        day_end = datetime.combine(target_date + timedelta(days=1), time.min, tzinfo=tz)
        mins_left_in_day = max(0, int((day_end - local_dt).total_seconds() // 60))
        return min(net_minutes, mins_left_in_day)

    remaining_shift_mins = 0
    for a in active_today:
        shift = ctx.shifts_by_id.get(a.shift_id) if ctx is not None else db.get(Shift, a.shift_id)
        if not shift or not shift.is_active:
            continue
        sh_start = datetime.combine(target_date, shift.start_time, tzinfo=tz)
        sh_end = datetime.combine(
            target_date + timedelta(days=1) if shift.is_overnight else target_date,
            shift.end_time,
            tzinfo=tz,
        )
        total_span_mins = max(1, int((sh_end - sh_start).total_seconds() // 60))
        if local_dt >= sh_end:
            continue
        eff_start = max(local_dt, sh_start)
        rem_span_mins = max(0, int((sh_end - eff_start).total_seconds() // 60))
        net_ratio = shift.net_capacity_minutes / total_span_mins
        remaining_shift_mins += int(round(rem_span_mins * net_ratio))

    # Also account for yesterday's overnight shift tail continuing into early hours of today
    for pa in prev_assignments:
        if not pa.is_working:
            continue
        shift = ctx.shifts_by_id.get(pa.shift_id) if ctx is not None else db.get(Shift, pa.shift_id)
        if not shift or not shift.is_active or not shift.is_overnight:
            continue
        tail_end = datetime.combine(target_date, shift.end_time, tzinfo=tz)
        sh_start_yday = datetime.combine(prev_date, shift.start_time, tzinfo=tz)
        total_span_mins = max(1, int((tail_end - sh_start_yday).total_seconds() // 60))
        if local_dt < tail_end:
            rem_tail = max(0, int((tail_end - local_dt).total_seconds() // 60))
            net_ratio = shift.net_capacity_minutes / total_span_mins
            remaining_shift_mins += int(round(rem_tail * net_ratio))

    return min(net_minutes, max(0, remaining_shift_mins))


def get_machine_daily_capacity_info(
    db: Session, machine: Machine, target_date: date, tz_name: str = "Asia/Kolkata"
) -> tuple[int, bool, Optional[str]]:
    info = get_machine_daily_capacity_breakdown(db, machine, target_date, tz_name)
    return info["net_minutes"], info["is_holiday"], info["holiday_name"]


def get_machine_daily_planned_minutes(db: Session, machine_id: int, target_date: date) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(DailyMachineAllocation.planned_minutes), 0)).where(
            DailyMachineAllocation.machine_id == machine_id,
            DailyMachineAllocation.allocation_date == target_date,
        )
    )
    return int(total or 0)


def get_machine_daily_actual_minutes(db: Session, machine_id: int, target_date: date) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(JobProgressEntry.minutes_delta), 0)).where(
            JobProgressEntry.machine_id == machine_id,
            JobProgressEntry.work_date == target_date,
        )
    )
    return max(0, int(total or 0))


def get_machine_day_summary(
    db: Session,
    machine: Machine,
    target_date: date,
    tz_name: str = "Asia/Kolkata",
    ctx: Optional[CapacityContext] = None,
) -> DailyCapacityResult:
    info = get_machine_daily_capacity_breakdown(db, machine, target_date, tz_name, ctx=ctx)
    available = info["net_minutes"]
    if ctx is not None:
        planned = ctx.planned_by_machine_date.get((machine.id, target_date), 0)
        actual = ctx.actual_by_machine_date.get((machine.id, target_date), 0)
    else:
        planned = get_machine_daily_planned_minutes(db, machine.id, target_date)
        actual = get_machine_daily_actual_minutes(db, machine.id, target_date)
    balance = compute_balance_minutes(available, planned)
    planned_util = compute_utilization_pct(planned, available)
    actual_util = compute_utilization_pct(actual, available)
    cap_status = compute_capacity_status(available, planned, info["is_holiday"])
    return DailyCapacityResult(
        target_date=target_date,
        gross_minutes=info["gross_minutes"],
        unavailable_minutes=info["unavailable_minutes"],
        holiday_unavailable_minutes=info["holiday_unavailable_minutes"],
        maintenance_minutes=info["maintenance_minutes"],
        breakdown_minutes=info["breakdown_minutes"],
        available_minutes=available,
        planned_minutes=planned,
        actual_minutes=actual,
        balance_minutes=balance,
        planned_utilization_pct=planned_util,
        actual_utilization_pct=actual_util,
        capacity_status=cap_status,
        is_holiday=info["is_holiday"],
        is_working_day=info["is_working_day"],
        holiday_name=info["holiday_name"],
        downtime_minutes=info["downtime_minutes"],
    )


def get_machine_period_summary(
    db: Session,
    machine: Machine,
    start_date: date,
    end_date: date,
    tz_name: str = "Asia/Kolkata",
    ctx: Optional[CapacityContext] = None,
) -> Dict:
    total_gross = 0
    total_unavail = 0
    total_hol_unavail = 0
    total_dt = 0
    total_maint = 0
    total_bd = 0
    total_avail = 0
    total_planned = 0
    total_actual = 0
    working_days = 0
    daily: List[DailyCapacityResult] = []

    cursor = start_date
    while cursor <= end_date:
        res = get_machine_day_summary(db, machine, cursor, tz_name, ctx=ctx)
        daily.append(res)
        total_gross += res.gross_minutes
        total_unavail += res.unavailable_minutes
        total_hol_unavail += res.holiday_unavailable_minutes
        total_dt += res.downtime_minutes
        total_maint += res.maintenance_minutes
        total_bd += res.breakdown_minutes
        total_avail += res.available_minutes
        total_planned += res.planned_minutes
        total_actual += res.actual_minutes
        if res.available_minutes > 0:
            working_days += 1
        cursor += timedelta(days=1)

    balance = compute_balance_minutes(total_avail, total_planned)
    planned_util = compute_utilization_pct(total_planned, total_avail)
    actual_util = compute_utilization_pct(total_actual, total_avail)

    if total_avail == 0 and total_planned == 0:
        period_status = "NO_CAPACITY"
    elif balance < 0:
        period_status = "OVERLOAD"
    elif balance == 0:
        period_status = "FULL"
    elif planned_util is not None and planned_util < 50.0:
        period_status = "UNDERUTILIZED"
    else:
        period_status = "NORMAL"

    return {
        "machine_id": machine.id,
        "machine_code": machine.machine_code,
        "machine_name": machine.machine_name,
        "category_id": machine.category_id,
        "category_name": machine.category.name if machine.category else "",
        "specifications": machine.specifications,
        "machining_dimensions": machine.machining_dimensions,
        "daily_configured_hours": minutes_to_hours(machine.daily_available_minutes),
        "operational_status": machine.operational_status,
        "working_days": working_days,
        "gross_minutes": total_gross,
        "unavailable_minutes": total_unavail,
        "holiday_unavailable_minutes": total_hol_unavail,
        "downtime_minutes": total_dt,
        "maintenance_minutes": total_maint,
        "breakdown_minutes": total_bd,
        "available_minutes": total_avail,
        "planned_minutes": total_planned,
        "actual_minutes": total_actual,
        "balance_minutes": balance,
        "gross_hours": minutes_to_hours(total_gross),
        "unavailable_hours": minutes_to_hours(total_unavail),
        "downtime_hours": minutes_to_hours(total_dt),
        "maintenance_hours": minutes_to_hours(total_maint),
        "breakdown_hours": minutes_to_hours(total_bd),
        "available_hours": minutes_to_hours(total_avail),
        "net_capacity_hours": minutes_to_hours(total_avail),
        "planned_hours": minutes_to_hours(total_planned),
        "actual_hours": minutes_to_hours(total_actual),
        "balance_hours": minutes_to_hours(balance),
        "unallocated_hours": minutes_to_hours(balance),
        "planned_utilization_pct": planned_util,
        "actual_utilization_pct": actual_util,
        "capacity_status": period_status,
        "daily": daily,
    }


def get_machine_monthly_summary(
    db: Session,
    machine: Machine,
    year: int,
    month: int,
    tz_name: str = "Asia/Kolkata",
    ctx: Optional[CapacityContext] = None,
) -> Dict:
    num_days = calendar.monthrange(year, month)[1]
    return get_machine_period_summary(
        db,
        machine,
        date(year, month, 1),
        date(year, month, num_days),
        tz_name,
        ctx=ctx,
    )
