from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models.machine import Machine
from app.scheduling.calculations import (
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
    tool_name: str,
    required_hours: float,
    setup_hours: float = 0.0,
    required_specifications: Optional[str] = None,
    category_id: Optional[int] = None,
    compatible_machine_ids: Optional[List[int]] = None,
    earliest_start_date: date,
    delivery_deadline: date,
    priority: str = "NORMAL",
) -> Dict[str, Any]:
    """Evaluate compatible machines, available slots, completion estimates, shortages, and overload risks."""
    settings = get_settings()
    tz_name = settings.COMPANY_TIMEZONE
    needed_minutes = hours_to_minutes(required_hours) + hours_to_minutes(setup_hours)

    machines = (
        db.scalars(
            select(Machine)
            .options(joinedload(Machine.category), joinedload(Machine.capabilities))
            .where(Machine.is_active.is_(True))
            .order_by(Machine.sort_order, Machine.machine_code)
        )
        .unique()
        .all()
    )

    compatible = [
        m
        for m in machines
        if _matches_specifications(m, required_specifications, category_id, compatible_machine_ids)
    ]

    horizon_end = max(delivery_deadline, earliest_start_date) + timedelta(days=60)
    candidates: List[Dict[str, Any]] = []

    for m in compatible:
        cursor = earliest_start_date
        window_net_mins = 0
        window_planned_mins = 0
        window_free_mins = 0

        remaining_to_place = needed_minutes
        earliest_slot_date: Optional[date] = None
        estimated_completion_date: Optional[date] = None
        proposed_allocations: List[Dict[str, Any]] = []

        while cursor <= horizon_end:
            day_res = get_machine_day_summary(db, m, cursor, tz_name)
            free_mins = max(0, day_res.available_minutes - day_res.planned_minutes)

            if cursor <= delivery_deadline:
                window_net_mins += day_res.available_minutes
                window_planned_mins += day_res.planned_minutes
                window_free_mins += free_mins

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
        current_util = compute_utilization_pct(window_planned_mins, window_net_mins)
        projected_util = compute_utilization_pct(window_planned_mins + min(needed_minutes, window_free_mins + shortage_mins), window_net_mins)
        overload_risk = shortage_mins > 0 or (projected_util is not None and projected_util >= 90.0)

        candidates.append(
            {
                "machine_id": m.id,
                "machine_code": m.machine_code,
                "machine_name": m.machine_name,
                "category_name": m.category.name if m.category else "",
                "specifications": m.specifications,
                "operational_status": m.operational_status,
                "window_net_capacity_hours": minutes_to_hours(window_net_mins),
                "window_allocated_hours": minutes_to_hours(window_planned_mins),
                "window_available_hours": minutes_to_hours(window_free_mins),
                "required_total_hours": minutes_to_hours(needed_minutes),
                "capacity_shortage_hours": minutes_to_hours(shortage_mins),
                "can_meet_deadline": can_meet_deadline,
                "overload_risk": overload_risk,
                "earliest_slot_date": earliest_slot_date.isoformat() if earliest_slot_date else None,
                "estimated_completion_date": estimated_completion_date.isoformat() if estimated_completion_date else None,
                "current_utilization_pct": current_util,
                "projected_utilization_pct": projected_util,
                "proposed_allocations": proposed_allocations,
                "is_recommended": False,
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
    if candidates:
        candidates[0]["is_recommended"] = True

    any_feasible = any(c["can_meet_deadline"] for c in candidates)
    return {
        "tool_name": tool_name,
        "required_hours": required_hours,
        "setup_hours": setup_hours,
        "total_required_hours": minutes_to_hours(needed_minutes),
        "earliest_start_date": earliest_start_date.isoformat(),
        "delivery_deadline": delivery_deadline.isoformat(),
        "priority": priority,
        "compatible_machines_count": len(candidates),
        "can_accept_within_deadline": any_feasible,
        "recommended_machine": candidates[0] if candidates else None,
        "candidates": candidates,
    }
