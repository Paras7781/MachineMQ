from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models.machine import Machine, MachineCategory
from app.scheduling.calculations import (
    build_capacity_context,
    compute_utilization_pct,
    get_machine_day_summary,
    hours_to_minutes,
    minutes_to_hours,
)


def _matches_specifications(
    machine: Machine,
    required_specifications: Optional[str],
    category_id: Optional[int],
    compatible_machine_ids: Optional[List[int]],
) -> bool:
    if compatible_machine_ids and machine.id not in compatible_machine_ids:
        return False
    if category_id is not None and machine.category_id != category_id:
        return False
    if required_specifications and required_specifications.strip():
        tokens = [t.strip().lower() for t in required_specifications.replace(",", " ").split() if len(t.strip()) >= 2]
        haystack = " ".join(
            [
                machine.machine_code or "",
                machine.machine_name or "",
                machine.category.name if machine.category else "",
                machine.specifications or "",
                machine.machining_dimensions or "",
                " ".join(c.operation_type for c in machine.capabilities),
            ]
        ).lower()
        if tokens and not all(tok in haystack for tok in tokens):
            return False
    return True


def evaluate_new_job_capacity(
    db: Session,
    *,
    company_id: Optional[int] = None,
    job_order: Optional[str] = None,
    tool_name: Optional[str] = None,
    required_hours: float,
    setup_hours: float = 0.0,
    required_specifications: Optional[str] = None,
    category_id: Optional[int] = None,
    selected_machine_id: Optional[int] = None,
    compatible_machine_ids: Optional[List[int]] = None,
    earliest_start_date: date,
    delivery_deadline: date,
    priority: str = "NORMAL",
) -> Dict[str, Any]:
    """Evaluate compatible machines, available slots, completion estimates, shortages, and overload risks."""
    settings = get_settings()
    tz_name = settings.COMPANY_TIMEZONE
    needed_minutes = hours_to_minutes(required_hours) + hours_to_minutes(setup_hours)
    job_order_label = (job_order or tool_name or "").strip()

    category_name: Optional[str] = None
    if category_id is not None:
        cat_stmt = select(MachineCategory).where(MachineCategory.id == category_id, MachineCategory.deleted_at.is_(None))
        if company_id is not None:
            cat_stmt = cat_stmt.where(MachineCategory.company_id == company_id)
        cat = db.scalar(cat_stmt)
        category_name = cat.name if cat else None

    effective_machine_ids = list(compatible_machine_ids or [])
    if selected_machine_id is not None:
        effective_machine_ids = [selected_machine_id]

    m_stmt = (
        select(Machine)
        .options(joinedload(Machine.category), joinedload(Machine.capabilities))
        .where(Machine.is_active.is_(True), Machine.deleted_at.is_(None))
        .order_by(Machine.sort_order, Machine.machine_code)
    )
    if company_id is not None:
        m_stmt = m_stmt.where(Machine.company_id == company_id)
    machines = db.scalars(m_stmt).unique().all()
    machines = [m for m in machines if not (m.category and m.category.deleted_at is not None)]

    compatible = [
        m
        for m in machines
        if _matches_specifications(m, required_specifications, category_id, effective_machine_ids or None)
    ]

    horizon_end = max(delivery_deadline, earliest_start_date) + timedelta(days=60)
    # Preload shifts/holidays/downtime/allocations once to avoid N*days query amplification
    cap_ctx = None
    if compatible:
        ctx_company_id = company_id if company_id is not None else compatible[0].company_id
        if all(m.company_id == ctx_company_id for m in compatible):
            cap_ctx = build_capacity_context(db, ctx_company_id, earliest_start_date, horizon_end, tz_name)
    candidates: List[Dict[str, Any]] = []

    for m in compatible:
        cursor = earliest_start_date
        window_net_mins = 0
        window_planned_mins = 0
        window_free_mins = 0
        window_maint_mins = 0
        window_breakdown_mins = 0
        window_holiday_days = 0
        window_total_days = 0

        remaining_to_place = needed_minutes
        earliest_slot_date: Optional[date] = None
        estimated_completion_date: Optional[date] = None
        proposed_allocations: List[Dict[str, Any]] = []

        while cursor <= horizon_end:
            day_res = get_machine_day_summary(db, m, cursor, tz_name, ctx=cap_ctx)
            free_mins = max(0, day_res.available_minutes - day_res.planned_minutes)

            if cursor <= delivery_deadline:
                window_total_days += 1
                window_net_mins += day_res.available_minutes
                window_planned_mins += day_res.planned_minutes
                window_free_mins += free_mins
                window_maint_mins += day_res.maintenance_minutes
                window_breakdown_mins += day_res.breakdown_minutes
                if day_res.is_holiday:
                    window_holiday_days += 1

            if remaining_to_place > 0 and free_mins > 0:
                if earliest_slot_date is None:
                    earliest_slot_date = cursor
                alloc_mins = min(remaining_to_place, free_mins)
                proposed_allocations.append(
                    {
                        "date": cursor.isoformat(),
                        "hours": minutes_to_hours(alloc_mins),
                        "day_net_capacity_hours": minutes_to_hours(day_res.available_minutes),
                        "day_existing_load_hours": minutes_to_hours(day_res.planned_minutes),
                        "day_remaining_after_hours": minutes_to_hours(free_mins - alloc_mins),
                    }
                )
                remaining_to_place -= alloc_mins
                if remaining_to_place == 0:
                    estimated_completion_date = cursor

            if cursor > delivery_deadline and remaining_to_place == 0:
                break
            cursor += timedelta(days=1)

        shortage_mins = max(0, needed_minutes - window_free_mins)
        can_meet_deadline = shortage_mins == 0 and estimated_completion_date is not None and estimated_completion_date <= delivery_deadline
        expected_delay_days = (
            max(0, (estimated_completion_date - delivery_deadline).days)
            if estimated_completion_date is not None
            else None
        )
        deadline_status = (
            "MEETS_DEADLINE"
            if can_meet_deadline
            else ("DEADLINE_MISSED" if estimated_completion_date is not None else "BEYOND_HORIZON")
        )
        current_util = compute_utilization_pct(window_planned_mins, window_net_mins)
        projected_util = compute_utilization_pct(window_planned_mins + min(needed_minutes, window_free_mins + shortage_mins), window_net_mins)
        overload_risk = shortage_mins > 0 or (projected_util is not None and projected_util >= 90.0)

        unavailability_reasons: List[str] = []
        if m.operational_status in ("BREAKDOWN", "MAINTENANCE", "OFFLINE"):
            unavailability_reasons.append(f"Machine currently marked {m.operational_status}")
        if window_breakdown_mins > 0:
            unavailability_reasons.append(f"{minutes_to_hours(window_breakdown_mins)}h breakdown downtime in window")
        if window_maint_mins > 0:
            unavailability_reasons.append(f"{minutes_to_hours(window_maint_mins)}h planned maintenance in window")
        if window_net_mins == 0:
            if window_holiday_days == window_total_days and window_total_days > 0:
                unavailability_reasons.append("Selected dates fall entirely on holidays/non-working days")
            else:
                unavailability_reasons.append("Zero working shift/calendar capacity in selected window")
        elif window_free_mins == 0:
            unavailability_reasons.append("Machine is fully utilized (100% allocated) in selected window")
        elif shortage_mins > 0:
            unavailability_reasons.append(f"Insufficient remaining capacity ({minutes_to_hours(shortage_mins)}h shortfall)")

        candidates.append(
            {
                "machine_id": m.id,
                "machine_code": m.machine_code,
                "machine_name": m.machine_name,
                "category_id": m.category_id,
                "category_name": m.category.name if m.category else "",
                "specifications": m.specifications,
                "operational_status": m.operational_status,
                "window_net_capacity_hours": minutes_to_hours(window_net_mins),
                "window_allocated_hours": minutes_to_hours(window_planned_mins),
                "window_available_hours": minutes_to_hours(window_free_mins),
                "required_total_hours": minutes_to_hours(needed_minutes),
                "capacity_shortage_hours": minutes_to_hours(shortage_mins),
                "can_meet_deadline": can_meet_deadline,
                "deadline_status": deadline_status,
                "expected_delay_days": expected_delay_days,
                "overload_risk": overload_risk,
                "earliest_slot_date": earliest_slot_date.isoformat() if earliest_slot_date else None,
                "estimated_completion_date": estimated_completion_date.isoformat() if estimated_completion_date else None,
                "current_utilization_pct": current_util,
                "projected_utilization_pct": projected_util,
                "unavailability_reasons": unavailability_reasons,
                "proposed_allocations": proposed_allocations,
                "is_recommended": False,
                "is_best_available_late": False,
            }
        )

    # Rank: meets deadline first, then earliest completion, lowest shortage, lowest projected utilization
    candidates.sort(
        key=lambda c: (
            0 if c["can_meet_deadline"] else 1,
            c["estimated_completion_date"] or "9999-12-31",
            c["capacity_shortage_hours"],
            c["projected_utilization_pct"] if c["projected_utilization_pct"] is not None else 9999.0,
        )
    )
    any_feasible = any(c["can_meet_deadline"] for c in candidates)
    if candidates and candidates[0]["can_meet_deadline"]:
        candidates[0]["is_recommended"] = True
    elif candidates and candidates[0]["estimated_completion_date"] is not None:
        candidates[0]["is_best_available_late"] = True

    return {
        "job_order": job_order_label,
        "tool_name": job_order_label,
        "category_id": category_id,
        "category_name": category_name,
        "selected_machine_id": selected_machine_id,
        "required_hours": required_hours,
        "setup_hours": setup_hours,
        "total_required_hours": minutes_to_hours(needed_minutes),
        "earliest_start_date": earliest_start_date.isoformat(),
        "delivery_deadline": delivery_deadline.isoformat(),
        "priority": priority,
        "compatible_machines_count": len(candidates),
        "can_accept_within_deadline": any_feasible,
        "recommended_machine": candidates[0] if (candidates and candidates[0]["can_meet_deadline"]) else None,
        "best_available_machine": candidates[0] if candidates else None,
        "candidates": candidates,
    }
