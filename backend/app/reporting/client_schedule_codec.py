import csv
import io
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models.job import ToolJob
from app.models.machine import Machine
from app.reporting.csv_generator import sanitize_csv_cell
from app.scheduling.calculations import compute_remaining_minutes, minutes_to_hours

# Exact Row 2 headers preserved from reference/Master_Schedule_2026_12.xlsx
CLIENT_XLSX_HEADERS = [
    "Sr no ",
    "Job order no",
    "Item description",
    "Item no ",
    "Required hr",
    "Completed hrs",
    "Balance Hrs",
    "Work status",
    "Machine name ",
]

CLIENT_CSV_HEADERS = [
    "Sr no",
    "Job order no",
    "Item description",
    "Item no",
    "Required hr",
    "Completed hrs",
    "Balance Hrs",
    "Work status",
    "Machine name",
]

CLIENT_STATUS_ALIASES: Dict[str, str] = {
    "PENDING": "PENDING",
    "OPEN": "PENDING",
    "NEW": "PENDING",
    "NOT STARTED": "PENDING",
    "SCHEDULED": "SCHEDULED",
    "PLANNED": "SCHEDULED",
    "RUNNING": "RUNNING",
    "IN PROGRESS": "PAUSED",
    "IN_PROGRESS": "PAUSED",
    "WIP": "PAUSED",
    "ACTIVE": "PAUSED",
    "PAUSED": "PAUSED",
    "HOLD": "PAUSED",
    "ON HOLD": "PAUSED",
    "COMPLETED": "COMPLETED",
    "COMPLETE": "COMPLETED",
    "DONE": "COMPLETED",
    "CLOSED": "COMPLETED",
    "CANCELLED": "CANCELLED",
    "CANCELED": "CANCELLED",
}

VALID_CLIENT_WORK_STATUSES = [
    "PENDING",
    "SCHEDULED",
    "RUNNING",
    "PAUSED",
    "COMPLETED",
    "CANCELLED",
]


def _normalize_col_key(val: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(val or "").strip().lower()).strip("_")


def is_client_schedule_headers(raw_headers: List[Any]) -> bool:
    """Detect 9-column client schedule headers (even when optional columns are omitted).

    Returns False for Monthly Planning matrix headers (e.g. 'Tool' + 'Required Machine'
    or flattened 'YYYY-MM-DD_M1' columns) so they route to the planning-header parser.
    """
    non_empty = [str(v).strip() for v in raw_headers if v is not None and str(v).strip() != ""]
    if not non_empty:
        return False
    norm = {_normalize_col_key(v) for v in non_empty}
    has_date_matrix = any(re.match(r"^\d{4}-\d{2}-\d{2}_[A-Za-z0-9_-]+$", s) for s in non_empty)
    has_legacy_planning = bool(norm & {"tool", "tool_name"}) and (
        bool(norm & {"required_machine", "assigned_machine"}) or has_date_matrix
    )
    if has_legacy_planning or has_date_matrix:
        return False
    if "job_no" in norm and bool(norm & {"tool", "tool_name"}) and not (norm & {"job_order_no", "job_order_number", "job_order"}):
        return False
    has_order = bool(norm & {"job_order_no", "job_order_number", "job_order"})
    has_desc = bool(norm & {"item_description", "item_desc"})
    has_item_no = bool(norm & {"item_no", "item_number"})
    has_req = bool(norm & {"required_hr", "required_hrs", "required_hours"})
    has_comp = bool(norm & {"completed_hrs", "completed_hr", "completed_hours"})
    has_stat = bool(norm & {"work_status", "status"})
    has_mach = bool(norm & {"machine_name", "machine_code", "machine"})
    has_bal = bool(norm & {"balance_hrs", "balance_hr", "balance_hours"})
    if has_order:
        return True
    recognized_count = sum([has_desc, has_item_no, has_req, has_comp, has_bal, has_stat, has_mach])
    if has_desc and recognized_count >= 1:
        return True
    return recognized_count >= 2


def generate_auto_job_number(
    db: Session,
    *,
    company_id: int,
    allocated_numbers: Optional[Set[str]] = None,
) -> str:
    """Generate a unique internal job identifier (AUTO-YYYYMM-NNNN) scoped to the company."""
    ym = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).strftime("%Y%m")
    prefix = f"AUTO-{ym}-"
    existing_nums = db.scalars(
        select(ToolJob.job_number).where(
            ToolJob.company_id == company_id,
            ToolJob.job_number.ilike(f"{prefix}%"),
        )
    ).all()
    taken = {str(n).lower() for n in existing_nums}
    if allocated_numbers:
        taken |= {str(n).lower() for n in allocated_numbers}
    max_seq = 0
    for n in taken:
        if n.startswith(prefix.lower()):
            tail = n[len(prefix):]
            if tail.isdigit():
                max_seq = max(max_seq, int(tail))
    seq = max_seq + 1
    while f"{prefix}{seq:04d}".lower() in taken:
        seq += 1
    return f"{prefix}{seq:04d}"


def _clean_item_no(val: Any, fallback: str = "1") -> str:
    if val is None or str(val).strip() == "":
        return fallback
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def canonical_job_number(
    db: Session,
    *,
    company_id: int,
    job_order_no: str,
    item_no: str,
) -> Tuple[Optional[ToolJob], str]:
    """
    Resolve an existing ToolJob stably via (job_order_no, item_no) or canonical job_number,
    or derive a conflict-free canonical job_number for new items under the same job_order_no.
    """
    clean_order = job_order_no.strip()
    clean_item = _clean_item_no(item_no, "1")

    existing = db.scalar(
        select(ToolJob).where(
            ToolJob.company_id == company_id,
            ToolJob.deleted_at.is_(None),
            func.lower(ToolJob.job_order_no) == clean_order.lower(),
            func.lower(func.coalesce(ToolJob.item_no, ToolJob.serial_number)) == clean_item.lower(),
        )
    )
    if existing:
        return existing, existing.job_number

    # Check legacy rows imported/created before job_order_no existed
    legacy = db.scalar(
        select(ToolJob).where(
            ToolJob.company_id == company_id,
            ToolJob.deleted_at.is_(None),
            func.lower(ToolJob.job_number) == clean_order.lower(),
        )
    )
    if legacy:
        legacy_item = _clean_item_no(legacy.item_no or legacy.serial_number, "1")
        if legacy.job_order_no is None and legacy_item.lower() == clean_item.lower():
            return legacy, legacy.job_number

    # Compound key if job_order_no already used (even archived)
    any_legacy = db.scalar(
        select(ToolJob.id).where(
            ToolJob.company_id == company_id,
            func.lower(ToolJob.job_number) == clean_order.lower(),
        )
    )
    compound = f"{clean_order}-{clean_item}"
    existing_comp = db.scalar(
        select(ToolJob).where(
            ToolJob.company_id == company_id,
            ToolJob.deleted_at.is_(None),
            func.lower(ToolJob.job_number) == compound.lower(),
        )
    )
    if existing_comp:
        return existing_comp, existing_comp.job_number

    if any_legacy is None:
        return None, clean_order
    if db.scalar(select(ToolJob.id).where(ToolJob.company_id == company_id, func.lower(ToolJob.job_number) == compound.lower())):
        return None, f"{compound}-R"
    return None, compound


def build_client_schedule_rows(db: Session, company_id: Optional[int] = None) -> List[Dict[str, Any]]:
    stmt = (
        select(ToolJob)
        .options(joinedload(ToolJob.assigned_machine))
        .where(ToolJob.status != "CANCELLED", ToolJob.deleted_at.is_(None))
        .order_by(ToolJob.is_urgent.desc(), ToolJob.id.asc())
    )
    if company_id is not None:
        stmt = stmt.where(ToolJob.company_id == company_id)
    jobs = db.scalars(stmt).unique().all()

    rows: List[Dict[str, Any]] = []
    for idx, job in enumerate(jobs, start=1):
        req_h = round(minutes_to_hours(job.required_minutes), 2)
        comp_h = round(minutes_to_hours(job.completed_minutes), 2)
        bal_h = round(minutes_to_hours(compute_remaining_minutes(job.required_minutes, job.completed_minutes)), 2)
        order_no = (job.job_order_no or job.job_number or "").strip()
        item_no = _clean_item_no(job.item_no or job.serial_number, str(idx))
        rows.append(
            {
                "job_id": job.id,
                "sr_no": idx,
                "job_order_no": order_no,
                "item_description": job.tool_name,
                "item_no": item_no,
                "required_hr": req_h,
                "completed_hrs": comp_h,
                "balance_hrs": bal_h,
                "work_status": job.status,
                "machine_name": job.assigned_machine.machine_name if job.assigned_machine else "",
                "sync_revision": int(getattr(job, "sync_revision", 1) or 1),
            }
        )
    return rows


def generate_client_schedule_excel(
    db: Session,
    *,
    output_path: Path,
    company_id: Optional[int] = None,
    blank_template: bool = False,
) -> Path:
    """
    Generate client-format XLSX matching Master_Schedule_2026_12.xlsx:
    - Worksheet 'Sheet1'
    - Row 1 blank
    - Row 2 exact 9 headers (A..I)
    - Calibri 11pt font & preserved column widths
    - Calculated Balance Hrs (=MAX(0,E{r}-F{r})) and dropdown validation for Work status & Machine name
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    wb.calculation.calcMode = "auto"
    wb.calculation.fullCalcOnLoad = True

    base_font = Font(name="Calibri", size=11, bold=False)
    header_font = Font(name="Calibri", size=11, bold=True)

    # Row 1 intentionally left blank to preserve client workbook structure
    for col_idx, label in enumerate(CLIENT_XLSX_HEADERS, start=1):
        c = ws.cell(row=2, column=col_idx, value=label)
        c.font = header_font
        c.alignment = Alignment(vertical="center")

    col_widths = {
        "A": 10.0,
        "B": 21.33203125,
        "C": 22.0,
        "D": 12.0,
        "E": 14.88671875,
        "F": 20.109375,
        "G": 15.77734375,
        "H": 16.0,
        "I": 20.0,
    }
    for col_letter, width in col_widths.items():
        ws.column_dimensions[col_letter].width = width

    rows = [] if blank_template else build_client_schedule_rows(db, company_id=company_id)

    if blank_template:
        # Populate Sr no 1..10 template rows with empty editable cells and live Balance formula
        for idx in range(1, 11):
            r = 2 + idx
            ws.cell(row=r, column=1, value=idx).font = base_font
            for c_i in range(2, 10):
                cell = ws.cell(row=r, column=c_i, value=None)
                cell.font = base_font
            ws.cell(row=r, column=7, value=f'=IF(E{r}="","",MAX(0,E{r}-N(F{r})))').font = base_font
        max_validation_row = 500
    else:
        for idx, item in enumerate(rows, start=1):
            r = 2 + idx
            item_no_val: Any = int(item["item_no"]) if str(item["item_no"]).isdigit() else item["item_no"]
            ws.cell(row=r, column=1, value=item["sr_no"]).font = base_font
            ws.cell(row=r, column=2, value=item["job_order_no"]).font = base_font
            ws.cell(row=r, column=3, value=item["item_description"]).font = base_font
            ws.cell(row=r, column=4, value=item_no_val).font = base_font
            ws.cell(row=r, column=5, value=(item["required_hr"] if item["required_hr"] > 0 else None)).font = base_font
            ws.cell(row=r, column=6, value=item["completed_hrs"]).font = base_font
            bal_formula = f"=MAX(0,E{r}-F{r})" if item["required_hr"] > 0 else f'=IF(E{r}="","",MAX(0,E{r}-N(F{r})))'
            ws.cell(row=r, column=7, value=bal_formula).font = base_font
            ws.cell(row=r, column=8, value=item["work_status"]).font = base_font
            ws.cell(row=r, column=9, value=item["machine_name"] or None).font = base_font
        max_validation_row = max(500, 2 + len(rows) + 100)

    # Dynamic active machine validation dropdown list + status validation list
    m_stmt = select(Machine).where(Machine.is_active.is_(True), Machine.deleted_at.is_(None)).order_by(Machine.sort_order, Machine.machine_name)
    if company_id is not None:
        m_stmt = m_stmt.where(Machine.company_id == company_id)
    active_machines = db.scalars(m_stmt).all()

    ws_lists = wb.create_sheet(title="_Lists")
    ws_lists.sheet_state = "hidden"
    ws_lists.cell(row=1, column=1, value="MachineNames")
    ws_lists.cell(row=1, column=2, value="WorkStatuses")
    for idx, m in enumerate(active_machines, start=2):
        ws_lists.cell(row=idx, column=1, value=m.machine_name)
    for idx, st in enumerate(VALID_CLIENT_WORK_STATUSES, start=2):
        ws_lists.cell(row=idx, column=2, value=st)

    status_dv = DataValidation(
        type="list",
        formula1=f"=_Lists!$B$2:$B${1 + len(VALID_CLIENT_WORK_STATUSES)}",
        allow_blank=True,
    )
    status_dv.error = "Select a valid Work status (PENDING, SCHEDULED, RUNNING, PAUSED, COMPLETED, CANCELLED)."
    ws.add_data_validation(status_dv)
    status_dv.add(f"H3:H{max_validation_row}")

    if active_machines:
        mach_dv = DataValidation(
            type="list",
            formula1=f"=_Lists!$A$2:$A${1 + len(active_machines)}",
            allow_blank=True,
        )
        mach_dv.error = "Select a configured active machine name from MachinaIQ."
        ws.add_data_validation(mach_dv)
        mach_dv.add(f"I3:I{max_validation_row}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f"{output_path.stem}.{uuid.uuid4().hex}.tmp.xlsx")
    try:
        wb.save(tmp_path)
        tmp_path.replace(output_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return output_path


def generate_client_schedule_csv(
    db: Session,
    *,
    output_path: Path,
    company_id: Optional[int] = None,
    blank_template: bool = False,
) -> Path:
    csv_rows: List[List[Any]] = [CLIENT_CSV_HEADERS]
    if not blank_template:
        for item in build_client_schedule_rows(db, company_id=company_id):
            csv_rows.append(
                [
                    item["sr_no"],
                    item["job_order_no"],
                    item["item_description"],
                    item["item_no"],
                    f"{item['required_hr']:.2f}",
                    f"{item['completed_hrs']:.2f}",
                    f"{item['balance_hrs']:.2f}",
                    item["work_status"],
                    item["machine_name"],
                ]
            )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f"{output_path.stem}.{uuid.uuid4().hex}.tmp.csv")
    try:
        with open(tmp_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
            for r in csv_rows:
                writer.writerow([sanitize_csv_cell(v) for v in r])
        tmp_path.replace(output_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return output_path


def parse_client_schedule_rows(
    db: Session,
    *,
    filename: str,
    file_bytes: bytes,
    company_id: int,
    machine_mapping_overrides: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Parse either client-format XLSX (Sheet1 with up to 9 columns) or client-format CSV.
    Accepts partially filled rows and missing optional columns while strictly rejecting
    invalid values (negative hours, formula errors, unknown machines, invalid statuses,
    and explicit duplicate Job order no + Item no keys).
    """
    lower = filename.lower()
    raw_rows: List[Tuple[int, List[Any]]] = []
    sheet_name = "CSV"

    if lower.endswith(".csv"):
        try:
            text_data = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text_data = file_bytes.decode("latin-1")
        reader = list(csv.reader(io.StringIO(text_data)))
        for idx, vals in enumerate(reader, start=1):
            raw_rows.append((idx, vals))
    else:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        sheet_name = "Sheet1" if "Sheet1" in wb.sheetnames else wb.sheetnames[0]
        ws = wb[sheet_name]
        for r in range(1, ws.max_row + 1):
            raw_rows.append((r, [ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1)]))

    header_row_idx: Optional[int] = None
    header_vals: List[Any] = []
    for r_num, vals in raw_rows[:15]:
        if is_client_schedule_headers(vals):
            header_row_idx = r_num
            header_vals = vals
            break

    if header_row_idx is None:
        return {"detected": False}

    norm_headers = [_normalize_col_key(v) for v in header_vals]

    def _find(candidates: List[str]) -> Optional[int]:
        for idx, nh in enumerate(norm_headers):
            if nh in candidates:
                return idx
        for idx, nh in enumerate(norm_headers):
            if any(c in nh for c in candidates):
                return idx
        return None

    col_sr = _find(["sr_no", "s_no", "sno", "serial"])
    col_order = _find(["job_order_no", "job_order_number", "job_order"])
    col_desc = _find(["item_description", "item_desc", "tool_name", "description", "tool"])
    col_item = _find(["item_no", "item_number"])
    col_req = _find(["required_hr", "required_hrs", "required_hours", "req_hrs"])
    col_comp = _find(["completed_hrs", "completed_hr", "completed_hours", "comp_hrs"])
    col_stat = _find(["work_status", "status"])
    col_mach = _find(["machine_name", "machine_code", "machine"])

    machines = db.scalars(select(Machine).where(Machine.company_id == company_id)).all()
    active_by_name = {m.machine_name.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
    active_by_code = {m.machine_code.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
    inactive_names = {m.machine_name.strip().upper() for m in machines if not m.is_active or m.deleted_at is not None} | {
        m.machine_code.strip().upper() for m in machines if not m.is_active or m.deleted_at is not None
    }
    overrides = {k.strip().upper(): v.strip().upper() for k, v in (machine_mapping_overrides or {}).items()}

    parsed_rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    seen_keys: set[Tuple[str, str]] = set()
    allocated_job_numbers: set[str] = set()

    def _cell(vals: List[Any], idx: Optional[int]) -> Any:
        if idx is None or idx >= len(vals):
            return None
        return vals[idx]

    def _is_err(val: Any) -> bool:
        return isinstance(val, str) and (val.strip().upper().startswith("#"))

    for r_num, vals in raw_rows:
        if r_num <= header_row_idx:
            continue

        v_order = _cell(vals, col_order)
        v_desc = _cell(vals, col_desc)
        v_item = _cell(vals, col_item)
        v_req = _cell(vals, col_req)
        v_comp = _cell(vals, col_comp)
        v_stat = _cell(vals, col_stat)
        v_mach = _cell(vals, col_mach)
        v_sr = _cell(vals, col_sr)

        # Ignore completely empty rows & blank template rows (even when Sr no is pre-filled)
        payload_cells = [v_order, v_desc, v_item, v_req, v_comp, v_stat, v_mach]
        if all(c is None or str(c).strip() == "" for c in payload_cells):
            continue

        provided_fields: Set[str] = set()
        order_raw_str = _clean_item_no(v_order, "")
        desc_str = str(v_desc or "").strip()
        sr_str = _clean_item_no(v_sr, str(r_num - header_row_idx))
        item_raw_present = v_item is not None and str(v_item).strip() != ""
        item_str = _clean_item_no(v_item, "1")

        if order_raw_str:
            provided_fields.add("job_order_no")
        if desc_str:
            provided_fields.add("item_description")
        if item_raw_present:
            provided_fields.add("item_no")

        # Duplicate validation applies to explicitly provided (Job order no, Item no)
        if order_raw_str:
            dedup_key = (order_raw_str.lower(), item_str.lower())
            if dedup_key in seen_keys:
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r_num,
                        "column_name": "Job order no / Item no",
                        "message": f"Duplicate Job order no '{order_raw_str}' + Item no '{item_str}' in workbook",
                        "raw_value": f"{order_raw_str}:{item_str}",
                    }
                )
                continue
            seen_keys.add(dedup_key)

        # Required hr is optional (incomplete job saved with 0.0h until entered)
        req_h = 0.0
        has_req = v_req is not None and str(v_req).strip() != ""
        if has_req:
            if _is_err(v_req):
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r_num,
                        "column_name": "Required hr",
                        "message": f"Formula error '{v_req}' in Required hr",
                        "raw_value": str(v_req),
                    }
                )
                continue
            try:
                req_h = float(v_req)
                if req_h < 0:
                    raise ValueError("negative")
            except (TypeError, ValueError):
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r_num,
                        "column_name": "Required hr",
                        "message": f"Invalid Required hr value '{v_req}' (cannot be negative or non-numeric)",
                        "raw_value": str(v_req),
                    }
                )
                continue
            if req_h > 0:
                provided_fields.add("required_hr")

        # Completed hrs defaults to 0.0 when blank
        comp_h = 0.0
        has_comp = v_comp is not None and str(v_comp).strip() != ""
        if has_comp:
            if _is_err(v_comp):
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r_num,
                        "column_name": "Completed hrs",
                        "message": f"Formula error '{v_comp}' in Completed hrs",
                        "raw_value": str(v_comp),
                    }
                )
                continue
            try:
                comp_h = float(v_comp)
                if comp_h < 0:
                    raise ValueError("negative")
            except (TypeError, ValueError):
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r_num,
                        "column_name": "Completed hrs",
                        "message": f"Invalid Completed hrs value '{v_comp}' (cannot be negative or non-numeric)",
                        "raw_value": str(v_comp),
                    }
                )
                continue
            provided_fields.add("completed_hrs")

        # Machine assignment is optional; non-blank values must match an active machine
        raw_mach = str(v_mach or "").strip()
        matched_machine: Optional[Machine] = None
        if raw_mach:
            mk = overrides.get(raw_mach.upper(), raw_mach.upper())
            matched_machine = active_by_name.get(mk) or active_by_code.get(mk)
            if not matched_machine:
                hint = " (machine is deactivated)" if mk in inactive_names else ""
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r_num,
                        "column_name": "Machine name",
                        "message": f"Unknown Machine name '{raw_mach}'{hint}. Add or activate it in Machine Master first.",
                        "raw_value": raw_mach,
                    }
                )
                continue
            provided_fields.add("machine_name")

        is_incomplete = req_h <= 0
        raw_stat = str(v_stat or "").strip()
        row_warning: Optional[str] = None
        if raw_stat:
            norm_stat = raw_stat.upper()
            mapped_status = CLIENT_STATUS_ALIASES.get(norm_stat)
            if not mapped_status:
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r_num,
                        "column_name": "Work status",
                        "message": f"Invalid Work status '{raw_stat}'. Allowed: {', '.join(VALID_CLIENT_WORK_STATUSES)}.",
                        "raw_value": raw_stat,
                    }
                )
                continue
            provided_fields.add("work_status")
            # Safety rule for standalone import: never fabricate active RUNNING execution from a static file
            if mapped_status == "RUNNING":
                mapped_status = "PAUSED" if comp_h > 0 else "PENDING"
            if mapped_status == "SCHEDULED" and (is_incomplete or matched_machine is None):
                mapped_status = "PENDING"
                row_warning = "Saved as PENDING because scheduling requires Required hr > 0 and an active machine."
        else:
            mapped_status = "PENDING"

        auto_generated_id = False
        if order_raw_str:
            existing_job, canon_job_no = canonical_job_number(
                db,
                company_id=company_id,
                job_order_no=order_raw_str,
                item_no=item_str,
            )
            if not existing_job and canon_job_no.lower() in allocated_job_numbers:
                canon_job_no = f"{order_raw_str}-{item_str}"
                if canon_job_no.lower() in allocated_job_numbers:
                    canon_job_no = generate_auto_job_number(
                        db, company_id=company_id, allocated_numbers=allocated_job_numbers
                    )
            order_str = order_raw_str
        else:
            existing_job = None
            canon_job_no = generate_auto_job_number(
                db, company_id=company_id, allocated_numbers=allocated_job_numbers
            )
            order_str = canon_job_no
            auto_generated_id = True

        allocated_job_numbers.add(canon_job_no.lower())
        if row_warning:
            warnings.append({"sheet_name": sheet_name, "row_number": r_num, "message": row_warning})
        elif is_incomplete:
            warnings.append(
                {
                    "sheet_name": sheet_name,
                    "row_number": r_num,
                    "message": f"Incomplete job '{order_str}' (missing Required hr) — saved as draft/PENDING and excluded from scheduling until completed.",
                }
            )

        bal_h = round(max(0.0, req_h - comp_h), 2) if req_h > 0 else 0.0
        overrun_h = round(max(0.0, comp_h - req_h), 2) if req_h > 0 else 0.0

        parsed_rows.append(
            {
                "row_number": r_num,
                "serial_number": sr_str,
                "job_order_no": order_str,
                "item_no": item_str,
                "job_number": canon_job_no,
                "existing_job_id": existing_job.id if existing_job else None,
                "tool_name": desc_str,
                "required_hours": round(req_h, 2),
                "completed_hours": round(comp_h, 2),
                "remaining_hours": bal_h,
                "overrun_hours": overrun_h,
                "mapped_status": mapped_status,
                "raw_status": raw_stat.upper() if raw_stat else "",
                "machine_code": matched_machine.machine_code if matched_machine else None,
                "machine_id": matched_machine.id if matched_machine else None,
                "machine_name": matched_machine.machine_name if matched_machine else "",
                "is_incomplete": is_incomplete,
                "auto_generated_id": auto_generated_id,
                "allocations_count": 0,
                "_alloc_entries": [],
                "_provided_fields": provided_fields,
            }
        )

    return {
        "detected": True,
        "sheet_name": sheet_name,
        "parsed_rows": parsed_rows,
        "errors": errors,
        "warnings": warnings,
    }
