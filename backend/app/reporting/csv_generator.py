import calendar
import csv
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models.job import DailyMachineAllocation, JobProgressEntry, ToolJob
from app.models.machine import Machine
from app.models.system import ApplicationSetting
from app.scheduling.calculations import (
    build_capacity_context,
    compute_balance_minutes,
    compute_utilization_pct,
    get_machine_monthly_summary,
    minutes_to_hours,
)

DANGEROUS_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Any) -> Any:
    """Prevent CSV spreadsheet formula injection while keeping valid negative numbers intact."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    s = str(value)
    if not s:
        return ""
    if s[0] in DANGEROUS_FORMULA_PREFIXES:
        if s[0] == "-":
            try:
                float(s)
                return s
            except ValueError:
                pass
        return "'" + s
    return s


def _write_csv_atomic(output_path: Path, rows: List[List[Any]]) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f"{output_path.stem}.{uuid.uuid4().hex}.tmp.csv")
    try:
        with open(tmp_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
            for row in rows:
                writer.writerow([sanitize_csv_cell(v) for v in row])
        tmp_path.replace(output_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return output_path


def get_configured_csv_profile(db: Session, company_id: Optional[int] = None) -> str:
    stmt = select(ApplicationSetting).where(ApplicationSetting.key == "csv_export_profile")
    if company_id is not None:
        stmt = stmt.where(ApplicationSetting.company_id == company_id)
    setting = db.scalar(stmt)
    if setting and setting.value.strip().upper() in ("FLATTENED", "MULTI_ROW"):
        return setting.value.strip().upper()
    return "FLATTENED"


def generate_monthly_planning_csv(
    db: Session,
    *,
    planning_year: int,
    planning_month: int,
    output_path: Path,
    profile: Optional[str] = None,
    company_id: Optional[int] = None,
) -> Path:
    """Generate Monthly Planning CSV matching original logical column order.
    Supports 'FLATTENED' (default) and 'MULTI_ROW' (original multi-row header & top summary structure).
    All calculated values are exported as evaluated values, never formulas.
    """
    settings = get_settings()
    eff_profile = (profile or get_configured_csv_profile(db, company_id)).upper()
    num_days = calendar.monthrange(planning_year, planning_month)[1]

    m_stmt = (
        select(Machine)
        .options(joinedload(Machine.category))
        .where(Machine.is_active.is_(True), Machine.deleted_at.is_(None))
        .order_by(Machine.sort_order, Machine.machine_code)
    )
    if company_id is not None:
        m_stmt = m_stmt.where(Machine.company_id == company_id)
    machines = db.scalars(m_stmt).unique().all()

    j_stmt = (
        select(ToolJob)
        .options(joinedload(ToolJob.assigned_machine))
        .where(ToolJob.status != "CANCELLED", ToolJob.deleted_at.is_(None))
        .order_by(ToolJob.is_urgent.desc(), ToolJob.id)
    )
    if company_id is not None:
        j_stmt = j_stmt.where(ToolJob.company_id == company_id)
    jobs = db.scalars(j_stmt).unique().all()

    start_date = date(planning_year, planning_month, 1)
    end_date = date(planning_year, planning_month, num_days)
    m_ids = [m.id for m in machines]
    allocations = (
        db.scalars(
            select(DailyMachineAllocation).where(
                DailyMachineAllocation.machine_id.in_(m_ids),
                DailyMachineAllocation.allocation_date >= start_date,
                DailyMachineAllocation.allocation_date <= end_date,
            )
        ).all()
        if m_ids
        else []
    )
    alloc_map = {(a.job_id, a.machine_id, a.allocation_date): a.planned_minutes for a in allocations}

    cap_ctx = build_capacity_context(db, machines[0].company_id, start_date, end_date, settings.COMPANY_TIMEZONE) if machines else None
    summaries = {
        m.id: get_machine_monthly_summary(db, m, planning_year, planning_month, settings.COMPANY_TIMEZONE, ctx=cap_ctx)
        for m in machines
    }

    rows: List[List[Any]] = []

    if eff_profile == "MULTI_ROW":
        # Reproduces original workbook's top summary block + multi-row headers (all evaluated values!)
        rows.append(["MONTHLY MACHINE CAPACITY & LOADING PLAN"])
        rows.append(["", "Particulars"] + [""] * (5 + num_days * len(machines)))
        for label, key in [
            ("Total Machine Load", "planned"),
            ("Available Capacity", "available"),
            ("Balance Capacity", "balance"),
            ("Utilization %", "util"),
            ("Machine Status", "status"),
        ]:
            s_row: List[Any] = ["", label, "", "", "", "", ""]
            for d_num in range(1, num_days + 1):
                for m in machines:
                    day_info = summaries[m.id]["daily"][d_num - 1]
                    if key == "planned":
                        s_row.append(f"{minutes_to_hours(day_info.planned_minutes):.2f}")
                    elif key == "available":
                        s_row.append(f"{minutes_to_hours(day_info.available_minutes):.2f}")
                    elif key == "balance":
                        s_row.append(f"{minutes_to_hours(day_info.balance_minutes):.2f}")
                    elif key == "util":
                        s_row.append(
                            f"{day_info.planned_utilization_pct:.0f}%"
                            if day_info.planned_utilization_pct is not None
                            else "N/A"
                        )
                    elif key == "status":
                        s_row.append(day_info.capacity_status)
            rows.append(s_row)

        rows.append(["Month", planning_month, "Year", "", "", "", planning_year])

        # Date Header Row + Machine Subheader Row
        date_row: List[Any] = ["Sr. No.", "Tool", "Required Hours", "Completed Hours", "Balance Hours", "Status", "Required Machine"]
        mach_row: List[Any] = ["", "", "", "", "", "", ""]
        for d_num in range(1, num_days + 1):
            d_obj = date(planning_year, planning_month, d_num)
            for idx, m in enumerate(machines):
                date_row.append(d_obj.strftime("%d-%b") if idx == 0 else "")
                mach_row.append(m.machine_code)
        rows.append(date_row)
        rows.append(mach_row)

        for job in jobs:
            j_row: List[Any] = [
                job.serial_number,
                job.tool_name,
                f"{minutes_to_hours(job.required_minutes):.2f}",
                f"{minutes_to_hours(job.completed_minutes):.2f}",
                f"{minutes_to_hours(job.remaining_minutes):.2f}",
                job.status,
                job.assigned_machine.machine_code if job.assigned_machine else "",
            ]
            for d_num in range(1, num_days + 1):
                d_obj = date(planning_year, planning_month, d_num)
                for m in machines:
                    mins = alloc_map.get((job.id, m.id, d_obj), 0)
                    j_row.append(f"{minutes_to_hours(mins):.2f}" if mins > 0 else "")
            rows.append(j_row)
    else:
        # Default FLATTENED unambiguous headers matching original logical column order
        date_machine_headers = [
            f"{date(planning_year, planning_month, d).isoformat()}_{m.machine_code}"
            for d in range(1, num_days + 1)
            for m in machines
        ]
        headers = [
            "Sr. No.",
            "Tool",
            "Required Hours",
            "Completed Hours",
            "Balance Hours",
            "Status",
            "Required Machine",
            *date_machine_headers,
        ]
        rows.append(headers)

        for job in jobs:
            row: List[Any] = [
                job.serial_number,
                job.tool_name,
                f"{minutes_to_hours(job.required_minutes):.2f}",
                f"{minutes_to_hours(job.completed_minutes):.2f}",
                f"{minutes_to_hours(job.remaining_minutes):.2f}",
                job.status,
                job.assigned_machine.machine_code if job.assigned_machine else "",
            ]
            for d_num in range(1, num_days + 1):
                d_obj = date(planning_year, planning_month, d_num)
                for m in machines:
                    mins = alloc_map.get((job.id, m.id, d_obj), 0)
                    row.append(f"{minutes_to_hours(mins):.2f}" if mins > 0 else "")
            rows.append(row)

        for label, key in [
            ("Total Machine Load", "planned"),
            ("Available Capacity", "available"),
            ("Balance Capacity", "balance"),
            ("Utilization %", "util"),
            ("Machine Status", "status"),
        ]:
            s_row = ["", label, "", "", "", "", ""]
            for d_num in range(1, num_days + 1):
                for m in machines:
                    day_info = summaries[m.id]["daily"][d_num - 1]
                    if key == "planned":
                        s_row.append(f"{minutes_to_hours(day_info.planned_minutes):.2f}")
                    elif key == "available":
                        s_row.append(f"{minutes_to_hours(day_info.available_minutes):.2f}")
                    elif key == "balance":
                        s_row.append(f"{minutes_to_hours(day_info.balance_minutes):.2f}")
                    elif key == "util":
                        s_row.append(
                            f"{day_info.planned_utilization_pct:.2f}"
                            if day_info.planned_utilization_pct is not None
                            else "N/A"
                        )
                    elif key == "status":
                        s_row.append(day_info.capacity_status)
            rows.append(s_row)

    return _write_csv_atomic(output_path, rows)


def generate_utilization_csv(
    db: Session, *, planning_year: int, planning_month: int, output_path: Path, company_id: Optional[int] = None
) -> Path:
    settings = get_settings()
    m_stmt = (
        select(Machine)
        .options(joinedload(Machine.category))
        .where(Machine.is_active.is_(True), Machine.deleted_at.is_(None))
        .order_by(Machine.sort_order, Machine.machine_code)
    )
    if company_id is not None:
        m_stmt = m_stmt.where(Machine.company_id == company_id)
    machines = db.scalars(m_stmt).unique().all()

    headers = [
        "Machine",
        "Machine Name",
        "Category",
        "Specifications",
        "Monthly Available Hours",
        "Planned Hours",
        "Actual Hours",
        "Balance Hours",
        "Utilization (%)",
        "Actual Utilization (%)",
    ]
    rows: List[List[Any]] = [headers]
    tot_a = tot_p = tot_act = 0
    num_days = calendar.monthrange(planning_year, planning_month)[1]
    u_ctx = (
        build_capacity_context(
            db,
            machines[0].company_id,
            date(planning_year, planning_month, 1),
            date(planning_year, planning_month, num_days),
            settings.COMPANY_TIMEZONE,
        )
        if machines
        else None
    )
    for m in machines:
        s = get_machine_monthly_summary(db, m, planning_year, planning_month, settings.COMPANY_TIMEZONE, ctx=u_ctx)
        tot_a += s["available_minutes"]
        tot_p += s["planned_minutes"]
        tot_act += s["actual_minutes"]
        rows.append(
            [
                s["machine_code"],
                s["machine_name"],
                s["category_name"],
                s["specifications"] or "",
                f"{s['available_hours']:.2f}",
                f"{s['planned_hours']:.2f}",
                f"{s['actual_hours']:.2f}",
                f"{s['balance_hours']:.2f}",
                f"{s['planned_utilization_pct']:.2f}" if s["planned_utilization_pct"] is not None else "N/A",
                f"{s['actual_utilization_pct']:.2f}" if s["actual_utilization_pct"] is not None else "N/A",
            ]
        )
    overall_p = compute_utilization_pct(tot_p, tot_a)
    overall_a = compute_utilization_pct(tot_act, tot_a)
    rows.append(
        [
            "OVERALL",
            "All Active Machines",
            "All Categories",
            "",
            f"{minutes_to_hours(tot_a):.2f}",
            f"{minutes_to_hours(tot_p):.2f}",
            f"{minutes_to_hours(tot_act):.2f}",
            f"{minutes_to_hours(compute_balance_minutes(tot_a, tot_p)):.2f}",
            f"{overall_p:.2f}" if overall_p is not None else "N/A",
            f"{overall_a:.2f}" if overall_a is not None else "N/A",
        ]
    )
    return _write_csv_atomic(output_path, rows)


def generate_normalized_allocations_csv(
    db: Session, *, planning_year: int, planning_month: int, output_path: Path, company_id: Optional[int] = None
) -> Path:
    num_days = calendar.monthrange(planning_year, planning_month)[1]
    start_date = date(planning_year, planning_month, 1)
    end_date = date(planning_year, planning_month, num_days)

    a_stmt = (
        select(DailyMachineAllocation)
        .options(joinedload(DailyMachineAllocation.machine), joinedload(DailyMachineAllocation.job))
        .where(
            DailyMachineAllocation.allocation_date >= start_date,
            DailyMachineAllocation.allocation_date <= end_date,
        )
        .order_by(DailyMachineAllocation.allocation_date, DailyMachineAllocation.machine_id)
    )
    p_stmt = select(JobProgressEntry).where(
        JobProgressEntry.work_date >= start_date,
        JobProgressEntry.work_date <= end_date,
    )
    if company_id is not None:
        c_mids = list(db.scalars(select(Machine.id).where(Machine.company_id == company_id)).all())
        c_jids = list(db.scalars(select(ToolJob.id).where(ToolJob.company_id == company_id)).all())
        a_stmt = a_stmt.where(DailyMachineAllocation.machine_id.in_(c_mids) if c_mids else DailyMachineAllocation.id == -1)
        p_stmt = p_stmt.where(JobProgressEntry.job_id.in_(c_jids) if c_jids else JobProgressEntry.id == -1)
    allocations = db.scalars(a_stmt).unique().all()

    progress_rows = db.scalars(p_stmt).all()
    actual_map: Dict[tuple[int, int, date], int] = defaultdict(int)
    for p in progress_rows:
        if p.machine_id:
            actual_map[(p.job_id, p.machine_id, p.work_date)] += p.minutes_delta

    headers = [
        "Date",
        "Machine ID",
        "Machine Name",
        "Job ID",
        "Tool Name",
        "Planned Hours",
        "Actual Hours",
        "Job Status",
    ]
    rows: List[List[Any]] = [headers]
    for a in allocations:
        act_mins = actual_map.get((a.job_id, a.machine_id, a.allocation_date), 0)
        rows.append(
            [
                a.allocation_date.isoformat(),
                a.machine.machine_code,
                a.machine.machine_name,
                a.job.job_number,
                a.job.tool_name,
                f"{minutes_to_hours(a.planned_minutes):.2f}",
                f"{minutes_to_hours(max(0, act_mins)):.2f}",
                a.job.status,
            ]
        )
    return _write_csv_atomic(output_path, rows)
