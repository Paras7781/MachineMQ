import calendar
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional
import uuid

import openpyxl
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models.job import DailyMachineAllocation, ToolJob
from app.models.machine import Machine
from app.scheduling.calculations import build_capacity_context, get_machine_monthly_summary, minutes_to_hours

# Reference workbook palette & styles
FILL_PARTICULARS = PatternFill("solid", fgColor="FCFCFC")
FILL_YELLOW = PatternFill("solid", fgColor="FFFF00")
FILL_AMBER = PatternFill("solid", fgColor="FFC000")
FILL_GREEN = PatternFill("solid", fgColor="92D050")
FILL_RED = PatternFill("solid", fgColor="FF0000")
FILL_PAUSED = PatternFill("solid", fgColor="FDE68A")

FONT_TITLE = Font(name="Calibri", size=20, bold=True, color="000000")
FONT_LABEL = Font(name="Segoe UI", size=12, bold=False, color="0D0D0D")
FONT_HEADER = Font(name="Segoe UI", size=11, bold=False, color="0D0D0D")
FONT_FORMULA = Font(name="Arial Unicode MS", size=10, bold=False, color="0D0D0D")
FONT_BODY = Font(name="Calibri", size=11, bold=False, color="000000")

DOTTED_SIDE = Side(style="dotted", color="94A3B8")
DOTTED_BORDER = Border(left=DOTTED_SIDE, right=DOTTED_SIDE, top=DOTTED_SIDE, bottom=DOTTED_SIDE)

THIN_SIDE = Side(style="thin", color="000000")
THIN_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)


def generate_master_schedule_excel(
    db: Session,
    *,
    planning_year: int,
    planning_month: int,
    output_path: Path,
    template_path: Optional[Path] = None,
    company_id: Optional[int] = None,
) -> Path:
    """Generate Master Schedule workbook matching reference 'Monthly Planning' & 'UTILIZATION ' structure."""
    settings = get_settings()
    tz_name = settings.COMPANY_TIMEZONE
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
    m_ids = [m.id for m in machines]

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
    alloc_map: Dict[tuple[int, int, date], int] = {
        (a.job_id, a.machine_id, a.allocation_date): a.planned_minutes for a in allocations
    }

    cap_ctx = build_capacity_context(db, machines[0].company_id, start_date, end_date, tz_name) if machines else None
    machine_summaries = [get_machine_monthly_summary(db, m, planning_year, planning_month, tz_name, ctx=cap_ctx) for m in machines]
    summary_by_machine = {s["machine_id"]: s for s in machine_summaries}

    wb = openpyxl.Workbook()
    ws_plan = wb.active
    ws_plan.title = "Monthly Planning"
    ws_util = wb.create_sheet(title="UTILIZATION ")

    wb.calculation.calcMode = "auto"
    wb.calculation.fullCalcOnLoad = True

    n_machines = len(machines)
    fixed_cols = 7  # A..G
    total_date_cols = num_days * n_machines
    last_col_idx = fixed_cols + max(1, total_date_cols)
    last_col_letter = get_column_letter(last_col_idx)

    # Jobs start at Row 13 so Row 12 remains dedicated to H12.. machine subheaders
    # and =SUM(H13:H{last_job_row}) covers 100% of jobs without skipping Row 12.
    first_job_row = 13
    last_job_row = max(first_job_row, first_job_row + len(jobs) - 1)

    # Row 1: Title Banner (exact reference text & font)
    ws_plan["A1"] = "\t\nMONTHLY MACHINE CAPACITY & LOADING PLAN"
    ws_plan["A1"].font = FONT_TITLE
    ws_plan["A1"].border = DOTTED_BORDER
    ws_plan.row_dimensions[1].height = 26.25

    # Rows 2-7: Top Summary Labels in Column B (exact reference coordinates)
    top_labels = [
        (2, "Particulars", Alignment(horizontal="center", vertical="center", wrap_text=True)),
        (3, "Total Machine Load", Alignment(vertical="center", wrap_text=True)),
        (4, "Available Capacity", Alignment(vertical="center", wrap_text=True)),
        (5, "Balance Capacity", Alignment(vertical="center", wrap_text=True)),
        (6, "Utilization %", Alignment(vertical="center", wrap_text=True)),
        (7, "Machine Status", Alignment(vertical="center", wrap_text=True)),
    ]
    for r_idx, text, align in top_labels:
        cell = ws_plan.cell(row=r_idx, column=2, value=text)
        cell.font = FONT_LABEL
        cell.fill = FILL_PARTICULARS
        cell.alignment = align
        cell.border = DOTTED_BORDER
    ws_plan.row_dimensions[2].height = 17.25
    ws_plan.row_dimensions[3].height = 34.5
    ws_plan.row_dimensions[4].height = 34.5
    ws_plan.row_dimensions[5].height = 34.5
    ws_plan.row_dimensions[6].height = 17.25
    ws_plan.row_dimensions[7].height = 17.25
    ws_plan.row_dimensions[8].height = 17.25

    # Row 9: Month & Year metadata (exact reference coordinates & yellow fill)
    ws_plan.row_dimensions[9].height = 17.25
    for col_i, val, fnt in [
        (1, "Month", FONT_LABEL),
        (2, planning_month, FONT_BODY),
        (3, "Year", FONT_BODY),
        (7, planning_year, FONT_HEADER),
    ]:
        c = ws_plan.cell(row=9, column=col_i, value=val)
        c.font = fnt
        c.fill = FILL_YELLOW
        c.border = DOTTED_BORDER
    for col_i in (4, 5, 6):
        c = ws_plan.cell(row=9, column=col_i)
        c.fill = FILL_YELLOW
        c.border = DOTTED_BORDER

    # Row 11: Fixed Column Headers (A11:G11)
    ws_plan.row_dimensions[11].height = 51.75
    fixed_headers = [
        (1, "Sr. No.", FILL_PARTICULARS, FONT_LABEL),
        (2, "Tool", None, FONT_HEADER),
        (3, "Required Hours", FILL_PARTICULARS, FONT_LABEL),
        (4, "Completed Hours", FILL_PARTICULARS, FONT_LABEL),
        (5, "Balance Hours", None, FONT_HEADER),
        (6, "Status", None, FONT_HEADER),
        (7, "Required Machine", FILL_PARTICULARS, FONT_LABEL),
    ]
    for c_i, label, fill, fnt in fixed_headers:
        c = ws_plan.cell(row=11, column=c_i, value=label)
        c.font = fnt
        if fill:
            c.fill = fill
        c.alignment = Alignment(vertical="center", wrap_text=True)
        c.border = DOTTED_BORDER

    # Row 12: Machine Subheader Separator in A12:G12 + Machine Codes in H12..
    ws_plan.cell(row=12, column=7, value="Machine ->").font = FONT_HEADER
    for c_i in range(1, fixed_cols + 1):
        ws_plan.cell(row=12, column=c_i).border = DOTTED_BORDER

    # Dynamic Date Columns (1..days_in_month) x Machines (M1..Mn)
    col_cursor = fixed_cols + 1
    for day_num in range(1, num_days + 1):
        d = date(planning_year, planning_month, day_num)
        day_start_col = col_cursor
        day_start_letter = get_column_letter(day_start_col)
        is_sunday = d.weekday() == 6

        for m_idx, m in enumerate(machines):
            col_letter = get_column_letter(col_cursor)
            day_res = summary_by_machine[m.id]["daily"][day_num - 1]

            # Row 11 Date Header (exact d-mmm format; Sundays highlighted yellow)
            if m_idx == 0 or is_sunday or day_res.is_holiday:
                d_cell = ws_plan.cell(row=11, column=col_cursor, value=datetime(d.year, d.month, d.day))
                d_cell.number_format = "d-mmm"
                d_cell.font = FONT_HEADER
            else:
                d_cell = ws_plan.cell(row=11, column=col_cursor)
            d_cell.border = DOTTED_BORDER
            if is_sunday or day_res.is_holiday:
                d_cell.fill = FILL_YELLOW

            # Row 12 Machine Subheader
            m_cell = ws_plan.cell(row=12, column=col_cursor, value=m.machine_code)
            m_cell.font = FONT_BODY
            m_cell.alignment = Alignment(horizontal="center", vertical="center")
            m_cell.border = DOTTED_BORDER

            # Rows 3-7 Formulas matching reference workbook structure
            c3 = ws_plan.cell(row=3, column=col_cursor, value=f"=SUM({col_letter}{first_job_row}:{col_letter}{last_job_row})")
            c3.font = FONT_FORMULA
            c3.alignment = Alignment(vertical="center")
            c3.border = DOTTED_BORDER

            avail_hrs = minutes_to_hours(day_res.available_minutes)
            # Preserve WEEKDAY check while ensuring holidays / custom capacities resolve accurately
            cap_formula = (
                f"=IF(WEEKDAY({day_start_letter}$11,2)=7,0,{avail_hrs:g})"
                if not day_res.is_holiday
                else f"=IF(WEEKDAY({day_start_letter}$11,2)=7,0,0)"
            )
            c4 = ws_plan.cell(row=4, column=col_cursor, value=cap_formula)
            c4.font = FONT_FORMULA
            c4.alignment = Alignment(vertical="center")
            c4.border = DOTTED_BORDER

            c5 = ws_plan.cell(row=5, column=col_cursor, value=f"={col_letter}4-{col_letter}3")
            c5.font = FONT_FORMULA
            c5.border = DOTTED_BORDER

            c6 = ws_plan.cell(row=6, column=col_cursor, value=f"=IFERROR({col_letter}3/{col_letter}4,0)")
            c6.font = FONT_FORMULA
            c6.number_format = "0%"
            c6.border = DOTTED_BORDER

            c7 = ws_plan.cell(
                row=7,
                column=col_cursor,
                value=f'=IF({col_letter}4=0,IF({col_letter}3>0,"OVERLOAD","HOLIDAY"),IF({col_letter}3>{col_letter}4,"OVERLOAD",IF({col_letter}3={col_letter}4,"FULL","AVAILABLE")))',
            )
            c7.font = FONT_FORMULA
            c7.border = DOTTED_BORDER

            # Apply static fill matching reference conditional status so headless viewers also show colors
            if day_res.capacity_status == "HOLIDAY":
                c7.fill = FILL_YELLOW
            elif day_res.capacity_status == "OVERLOAD":
                c7.fill = FILL_RED
            elif day_res.capacity_status == "FULL":
                c7.fill = FILL_AMBER
            else:
                c7.fill = FILL_GREEN

            ws_plan.column_dimensions[col_letter].width = 11.85
            col_cursor += 1

    # Job Rows (Row 13+)
    for idx, job in enumerate(jobs):
        r = first_job_row + idx
        sno_val = int(job.serial_number) if str(job.serial_number).isdigit() else job.serial_number
        req_h = minutes_to_hours(job.required_minutes)
        comp_h = minutes_to_hours(job.completed_minutes)

        ws_plan.cell(row=r, column=1, value=sno_val).font = FONT_BODY
        ws_plan.cell(row=r, column=2, value=job.tool_name).font = FONT_BODY
        ws_plan.cell(row=r, column=3, value=req_h).font = FONT_BODY
        ws_plan.cell(row=r, column=4, value=comp_h).font = FONT_BODY

        e_cell = ws_plan.cell(row=r, column=5, value=f"=MAX(0,C{r}-D{r})")
        e_cell.font = FONT_FORMULA

        # Authoritative DB status (never wrongly marks PAUSED as RUNNING)
        f_cell = ws_plan.cell(row=r, column=6, value=job.status)
        f_cell.font = FONT_BODY
        f_cell.alignment = Alignment(horizontal="center")

        mach_code = job.assigned_machine.machine_code if job.assigned_machine else ""
        ws_plan.cell(row=r, column=7, value=mach_code).font = FONT_BODY

        status_fill = (
            FILL_GREEN
            if job.status == "COMPLETED"
            else FILL_AMBER
            if job.status == "RUNNING"
            else FILL_PAUSED
            if job.status == "PAUSED"
            else FILL_YELLOW
        )
        for c_i in range(1, fixed_cols + 1):
            cell = ws_plan.cell(row=r, column=c_i)
            cell.border = DOTTED_BORDER
            if c_i in (1, 2, 3, 4, 6):
                cell.fill = status_fill

        col_cursor = fixed_cols + 1
        style_empty_grid = (num_days * n_machines * len(jobs)) <= 200_000
        for day_num in range(1, num_days + 1):
            d = date(planning_year, planning_month, day_num)
            for m in machines:
                mins = alloc_map.get((job.id, m.id, d), 0)
                if mins > 0 or style_empty_grid:
                    c = ws_plan.cell(row=r, column=col_cursor, value=minutes_to_hours(mins) if mins > 0 else None)
                    c.font = FONT_BODY
                    c.border = DOTTED_BORDER
                col_cursor += 1

    # Conditional Formatting Rules matching reference workbook
    if n_machines > 0:
        status_range = f"H7:{last_col_letter}8"
        ws_plan.conditional_formatting.add(
            status_range, FormulaRule(formula=['IF(H7="HOLIDAY",1,0)'], fill=FILL_YELLOW)
        )
        ws_plan.conditional_formatting.add(
            status_range, FormulaRule(formula=['IF(H7="OVERLOAD",1,0)'], fill=FILL_RED)
        )
        ws_plan.conditional_formatting.add(
            status_range, FormulaRule(formula=['IF(H7="AVAILABLE",1,0)'], fill=FILL_GREEN)
        )
        ws_plan.conditional_formatting.add(
            status_range, FormulaRule(formula=['IF(H7="FULL",1,0)'], fill=FILL_AMBER)
        )

    job_cf_range = f"A{first_job_row}:D{last_job_row} F{first_job_row}:F{last_job_row}"
    ws_plan.conditional_formatting.add(
        job_cf_range, FormulaRule(formula=[f'$F{first_job_row}="PENDING"'], fill=FILL_YELLOW)
    )
    ws_plan.conditional_formatting.add(
        job_cf_range, FormulaRule(formula=[f'$F{first_job_row}="RUNNING"'], fill=FILL_AMBER)
    )
    ws_plan.conditional_formatting.add(
        job_cf_range, FormulaRule(formula=[f'$F{first_job_row}="COMPLETED"'], fill=FILL_GREEN)
    )

    # Exact column widths from reference workbook
    fixed_widths = {
        "A": 13.14,
        "B": 17.86,
        "C": 13.0,
        "D": 14.0,
        "E": 13.0,
        "F": 14.71,
        "G": 12.29,
    }
    for col_l, w in fixed_widths.items():
        ws_plan.column_dimensions[col_l].width = w

    ws_plan.freeze_panes = "H13"
    ws_plan.page_setup.orientation = ws_plan.ORIENTATION_LANDSCAPE
    ws_plan.page_setup.paperSize = ws_plan.PAPERSIZE_A3
    ws_plan.sheet_properties.pageSetUpPr.fitToPage = True
    ws_plan.page_setup.fitToWidth = 1
    ws_plan.page_setup.fitToHeight = 0

    # --- WORKSHEET 2: 'UTILIZATION ' ---
    ws_util.row_dimensions[2].height = 69.0
    util_headers = [
        (1, "Machine"),
        (2, "Monthly Available Hours"),
        (3, "Planned Hours"),
        (4, "Balance Hours"),
        (5, "Utilization"),
        (6, "Utilization (%) as per Machining Category   "),
        (7, "Overall Utilization"),
    ]
    for c_i, h in util_headers:
        c = ws_util.cell(row=2, column=c_i, value=h)
        c.font = FONT_LABEL
        c.fill = FILL_PARTICULARS
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    start_m_row = 3
    end_m_row = start_m_row + max(0, n_machines - 1)

    for idx, m in enumerate(machines):
        r = start_m_row + idx
        ws_util.row_dimensions[r].height = 17.25

        ca = ws_util.cell(row=r, column=1, value=m.machine_code)
        ca.font = FONT_LABEL
        ca.fill = FILL_PARTICULARS
        ca.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ca.border = THIN_BORDER

        # Fixed MOD index = idx (fixes M5 =5 bug in original workbook!)
        cb = ws_util.cell(
            row=r,
            column=2,
            value=(
                f"=SUMPRODUCT((MOD(COLUMN('Monthly Planning'!$H$4:${last_col_letter}$4)"
                f"-COLUMN('Monthly Planning'!$H$4),{n_machines})={idx})*'Monthly Planning'!$H$4:${last_col_letter}$4)"
            ),
        )
        cb.font = FONT_FORMULA
        cb.alignment = Alignment(horizontal="center", vertical="center")
        cb.border = THIN_BORDER

        cc = ws_util.cell(
            row=r,
            column=3,
            value=(
                f"=SUMPRODUCT((MOD(COLUMN('Monthly Planning'!$H$3:${last_col_letter}$3)"
                f"-COLUMN('Monthly Planning'!$H$3),{n_machines})={idx})*'Monthly Planning'!$H$3:${last_col_letter}$3)"
            ),
        )
        cc.font = FONT_LABEL
        cc.fill = FILL_PARTICULARS
        cc.alignment = Alignment(horizontal="center", vertical="center")
        cc.border = THIN_BORDER

        cd = ws_util.cell(row=r, column=4, value=f"=B{r}-C{r}")
        cd.font = FONT_LABEL
        cd.fill = FILL_PARTICULARS
        cd.alignment = Alignment(horizontal="center", vertical="center")
        cd.border = THIN_BORDER

        ce = ws_util.cell(row=r, column=5, value=f"=IFERROR(C{r}/B{r},0)")
        ce.font = FONT_FORMULA
        ce.number_format = "0%"
        ce.alignment = Alignment(horizontal="center", vertical="center")
        ce.border = THIN_BORDER

    # Merge contiguous Category Utilization blocks in Column F
    if n_machines > 0:
        grp_start = 0
        while grp_start < n_machines:
            cat_name = machines[grp_start].category.name if machines[grp_start].category else ""
            grp_end = grp_start
            while grp_end + 1 < n_machines and (machines[grp_end + 1].category.name if machines[grp_end + 1].category else "") == cat_name:
                grp_end += 1
            r_start = start_m_row + grp_start
            r_end = start_m_row + grp_end
            if r_end > r_start:
                ws_util.merge_cells(start_row=r_start, start_column=6, end_row=r_end, end_column=6)
            cf = ws_util.cell(row=r_start, column=6, value=f"=IFERROR(SUM(C{r_start}:C{r_end})/SUM(B{r_start}:B{r_end}),0)")
            cf.font = FONT_BODY
            cf.number_format = "0%"
            cf.alignment = Alignment(horizontal="center", vertical="center")
            for rr in range(r_start, r_end + 1):
                ws_util.cell(row=rr, column=6).border = THIN_BORDER
            grp_start = grp_end + 1

        # Overall Utilization in Column G (weighted sum/sum rather than flawed AVERAGE!)
        if end_m_row > start_m_row:
            ws_util.merge_cells(start_row=start_m_row, start_column=7, end_row=end_m_row, end_column=7)
        cg = ws_util.cell(
            row=start_m_row,
            column=7,
            value=f"=IFERROR(SUM(C{start_m_row}:C{end_m_row})/SUM(B{start_m_row}:B{end_m_row}),0)",
        )
        cg.font = FONT_BODY
        cg.number_format = "0%"
        cg.alignment = Alignment(horizontal="center", vertical="center")
        for rr in range(start_m_row, end_m_row + 1):
            ws_util.cell(row=rr, column=7).border = THIN_BORDER

    # Machine Identification & Specification Table (starts 2 rows below machine utilization table -> Row 9 for 5 machines)
    id_header_row = (end_m_row + 2) if n_machines > 0 else 9
    ws_util.row_dimensions[id_header_row].height = 34.5
    c_id_h = ws_util.cell(row=id_header_row, column=1, value="Machine Identification ")
    c_id_h.font = FONT_LABEL
    c_id_h.fill = FILL_PARTICULARS
    c_id_h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c_id_h.border = THIN_BORDER

    c_sp_h = ws_util.cell(row=id_header_row, column=2, value="Specification ")
    c_sp_h.font = FONT_BODY
    c_sp_h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c_sp_h.border = THIN_BORDER

    grp_start = 0
    while grp_start < n_machines:
        cat_name = machines[grp_start].category.name if machines[grp_start].category else ""
        spec_val = machines[grp_start].specifications or ""
        grp_end = grp_start
        while grp_end + 1 < n_machines and (machines[grp_end + 1].category.name if machines[grp_end + 1].category else "") == cat_name:
            grp_end += 1

        r_start = id_header_row + 1 + grp_start
        r_end = id_header_row + 1 + grp_end
        for offset in range(grp_start, grp_end + 1):
            m = machines[offset]
            rr = id_header_row + 1 + offset
            ws_util.row_dimensions[rr].height = 24.0
            cm = ws_util.cell(row=rr, column=1, value=f"{m.machine_name} ({m.machine_code})")
            cm.font = FONT_LABEL
            cm.fill = FILL_PARTICULARS
            cm.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cm.border = THIN_BORDER

        if r_end > r_start:
            ws_util.merge_cells(start_row=r_start, start_column=2, end_row=r_end, end_column=2)
        cs = ws_util.cell(
            row=r_start,
            column=2,
            value=f"{cat_name}\n{spec_val}".strip(),
        )
        cs.font = FONT_BODY
        cs.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for rr in range(r_start, r_end + 1):
            ws_util.cell(row=rr, column=2).border = THIN_BORDER
        grp_start = grp_end + 1

    ws_util.column_dimensions["A"].width = 18.0
    ws_util.column_dimensions["B"].width = 24.0
    ws_util.column_dimensions["C"].width = 14.0
    ws_util.column_dimensions["D"].width = 14.0
    ws_util.column_dimensions["E"].width = 13.0
    ws_util.column_dimensions["F"].width = 20.0
    ws_util.column_dimensions["G"].width = 18.0
    ws_util.page_setup.orientation = ws_util.ORIENTATION_LANDSCAPE
    ws_util.sheet_properties.pageSetUpPr.fitToPage = True
    ws_util.page_setup.fitToWidth = 1
    ws_util.page_setup.fitToHeight = 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f"{output_path.stem}.{uuid.uuid4().hex}.tmp.xlsx")
    try:
        wb.save(tmp_path)

        verify_wb = openpyxl.load_workbook(tmp_path, read_only=True)
        try:
            if "Monthly Planning" not in verify_wb.sheetnames or "UTILIZATION " not in verify_wb.sheetnames:
                raise ValueError("Generated Excel workbook failed sheet validation")
        finally:
            verify_wb.close()

        tmp_path.replace(output_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return output_path
