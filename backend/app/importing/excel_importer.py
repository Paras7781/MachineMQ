import csv
import hashlib
import json
import re
from datetime import date, datetime
from io import BytesIO, StringIO
from typing import Any, Dict, List, Optional, Set, Tuple

import openpyxl
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import WorkspaceActor
from app.models.job import DailyMachineAllocation, JobMachineCompatibility, JobProgressEntry, MachineJobQueue, ToolJob
from app.models.machine import Machine, MachineCategory
from app.models.reporting import ImportBatch, ImportError
from app.reporting.client_schedule_codec import (
    CLIENT_STATUS_ALIASES,
    VALID_CLIENT_WORK_STATUSES,
    generate_auto_job_number,
    parse_client_schedule_rows,
)
from app.scheduling.calculations import compute_remaining_minutes, hours_to_minutes
from app.scheduling.engine import rebalance_machine_schedule
from app.services.audit_service import record_audit
from app.services.report_queue_service import enqueue_report_regeneration

EXCEL_ERROR_TOKENS = {"#REF!", "#VALUE!", "#NAME?", "#DIV/0!", "#N/A", "#NUM!", "#NULL!"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB


def _is_excel_error(val: Any) -> bool:
    if isinstance(val, str):
        return val.strip().upper() in EXCEL_ERROR_TOKENS or val.strip().startswith("#")
    return False


def _parse_hours(val: Any) -> Tuple[Optional[float], Optional[str]]:
    if val is None or str(val).strip() == "":
        return 0.0, None
    if _is_excel_error(val):
        return None, f"Formula error value '{val}' cannot be imported"
    try:
        num = float(val)
        if num < 0:
            return None, f"Negative hours '{val}' are invalid"
        return num, None
    except (TypeError, ValueError):
        return None, f"Non-numeric hours value '{val}'"


def _normalize_header(h: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(h or "").strip().lower()).strip("_")


def _extract_utilization_machines(wb: openpyxl.Workbook) -> List[Dict[str, str]]:
    """Extract machine codes, names, and specifications from 'UTILIZATION ' sheet if present."""
    util_sheet = None
    for s in wb.sheetnames:
        if s.strip().upper() == "UTILIZATION":
            util_sheet = wb[s]
            break
    if not util_sheet:
        return []

    machines_meta: Dict[str, Dict[str, str]] = {}
    # Rows 3-7 have M1..M5 codes; Rows 10+ have "Okoma 1(M1)" and specifications
    for r in range(1, util_sheet.max_row + 1):
        a_val = str(util_sheet.cell(r, 1).value or "").strip()
        b_val = str(util_sheet.cell(r, 2).value or "").strip()
        # Look for patterns like "Okoma 1(M1)" or "SNK (M3 )"
        m = re.match(r"^(.+?)\(\s*(M\d+)\s*\)$", a_val, re.IGNORECASE)
        if m:
            m_name = m.group(1).strip()
            m_code = m.group(2).strip().upper()
            # Handle merged cell value for specification
            spec = b_val
            if not spec:
                for mr in util_sheet.merged_cells.ranges:
                    if mr.min_row <= r <= mr.max_row and mr.min_col <= 2 <= mr.max_col:
                        spec = str(util_sheet.cell(mr.min_row, mr.min_col).value or "").strip()
                        break
            spec_clean = " ".join(spec.split())
            cat_name = "General machining"
            if "finish" in spec_clean.lower():
                cat_name = "Finish machining"
            elif "rough" in spec_clean.lower():
                cat_name = "Rough machining"
            elif "pad" in spec_clean.lower() or "block" in spec_clean.lower():
                cat_name = "Pad/block machining"

            machines_meta[m_code] = {
                "machine_code": m_code,
                "machine_name": m_name,
                "category_name": cat_name,
                "specifications": spec_clean,
            }
    return list(machines_meta.values())


_PLANNING_SUMMARY_LABELS = (
    "daily ",
    "total",
    "available capacity",
    "balance capacity",
    "utilization",
    "machine status",
    "particulars",
)


def _try_parse_header_date(val: Any) -> Optional[date]:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def _parse_legacy_workbook(
    db: Session,
    *,
    filename: str,
    file_bytes: bytes,
    actor: WorkspaceActor,
    dry_run: bool,
    create_missing_machines: bool,
    machine_mapping_overrides: Optional[Dict[str, str]],
) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, str]], int, Optional[int], Optional[int]]:
    lower_name = filename.lower()
    raw_rows: List[List[Any]] = []
    extracted_machines: List[Dict[str, str]] = []
    plan_month: Optional[int] = None
    plan_year: Optional[int] = None

    if lower_name.endswith(".csv"):
        sheet_name = "CSV"
        try:
            text_data = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text_data = file_bytes.decode("latin-1")
        raw_rows = list(csv.reader(StringIO(text_data)))
        if not raw_rows:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV file is empty.")
        # Check optional Month/Year metadata row (MULTI_ROW CSV profile)
        for r_idx in range(min(12, len(raw_rows))):
            rv = raw_rows[r_idx]
            if len(rv) >= 7 and str(rv[0] or "").strip().lower() == "month":
                try:
                    plan_month = int(rv[1])
                    plan_year = int(rv[6])
                except (TypeError, ValueError):
                    plan_month = plan_year = None
                break
    else:
        try:
            wb = openpyxl.load_workbook(BytesIO(file_bytes), data_only=True)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid or corrupted .xlsx file: {exc}")

        sheet_name = None
        for candidate in wb.sheetnames:
            if "plan" in candidate.lower() or "master" in candidate.lower():
                sheet_name = candidate
                break
        if not sheet_name:
            sheet_name = wb.sheetnames[0]

        ws = wb[sheet_name]
        extracted_machines = _extract_utilization_machines(wb)

        # Check optional Month/Year metadata in Row 9 (original company format: B9=month, G9=year)
        if ws.max_row >= 9 and str(ws.cell(9, 1).value or "").strip().lower() == "month":
            try:
                plan_month = int(ws.cell(9, 2).value)
                plan_year = int(ws.cell(9, 7).value)
            except (TypeError, ValueError):
                plan_month = plan_year = None

        for r in range(1, ws.max_row + 1):
            raw_rows.append([ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1)])

    # Locate header row (check up to row 15; original workbook uses Row 11, MULTI_ROW CSV uses Row 9)
    header_row_idx: Optional[int] = None  # 1-indexed
    headers_raw: List[Any] = []
    for idx0 in range(min(15, len(raw_rows))):
        row_vals = raw_rows[idx0]
        normed = [_normalize_header(v) for v in row_vals]
        has_label = any(
            h in {"tool", "tool_name", "item_description", "item_desc", "description", "job_no", "job_order_no"}
            or ("tool" in h and h != "tool_id")
            for h in normed
        )
        has_other = any(
            "req" in h or "hours" in h or "status" in h or "machine" in h or "sr_no" in h or h in {"s_no", "sno"}
            for h in normed
        )
        if has_label and has_other:
            header_row_idx = idx0 + 1
            headers_raw = row_vals
            break

    if header_row_idx is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not detect expected planning or client schedule headers in '{sheet_name}'.",
        )

    headers = [str(v or "").strip() for v in headers_raw]
    norm_headers = [_normalize_header(h) for h in headers]

    def find_col(patterns: List[str], exact: Optional[List[str]] = None) -> Optional[int]:
        if exact:
            for idx, nh in enumerate(norm_headers):
                if nh in exact:
                    return idx
        for idx, nh in enumerate(norm_headers):
            if any(p in nh for p in patterns):
                return idx
        return None

    col_sno = find_col(["sr_no", "s_no", "sno", "serial"], exact=["sr_no", "s_no", "sno"])
    col_job = find_col(["job_order_no", "job_order", "job_no", "job_number", "job_id"])
    col_item = find_col(["item_no", "item_number"], exact=["item_no", "item_number"])
    col_tool = find_col(
        ["item_description", "item_desc", "tool_name", "tool", "description"],
        exact=["tool", "tool_name", "item_description", "description"],
    )
    col_req = find_col(
        ["required_hours", "required_hr", "required_hrs", "req_hrs", "req"],
        exact=["required_hours", "required_hr", "required_hrs", "req_hrs"],
    )
    col_comp = find_col(
        ["completed_hours", "completed_hrs", "completed_hr", "comp_hrs", "comp"],
        exact=["completed_hours", "completed_hrs", "completed_hr", "comp_hrs"],
    )
    col_stat = find_col(["work_status", "status"], exact=["work_status", "status"])
    col_mach = find_col(
        ["required_machine", "assigned_machine", "machine_name", "machine_code", "machine"],
        exact=["required_machine", "assigned_machine", "machine_name", "machine"],
    )

    if col_tool is None and col_job is None and col_req is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File is missing recognizable job/tool/hours columns.",
        )

    # Detect date + machine allocation columns:
    # Mode A: Flattened YYYY-MM-DD_M1 headers on header_row_idx
    # Mode B: Multi-row headers: date values (or dd-Mon labels) on header_row_idx, machine codes on header_row_idx + 1
    date_alloc_cols: List[Tuple[int, date, str]] = []
    for idx, raw_h in enumerate(headers):
        m = re.match(r"^(\d{4}-\d{2}-\d{2})_([A-Za-z0-9_-]+)$", raw_h.strip())
        if m:
            try:
                d = date.fromisoformat(m.group(1))
                date_alloc_cols.append((idx, d, m.group(2).strip().upper()))
            except ValueError:
                pass

    sub_header_row_idx: Optional[int] = None
    if not date_alloc_cols and header_row_idx < len(raw_rows):
        row_below_raw = raw_rows[header_row_idx]
        row_below = [str(v or "").strip().upper() for v in row_below_raw]
        has_dates_in_header = any(
            _try_parse_header_date(v) is not None
            or (plan_year and plan_month and re.match(r"^\d{1,2}-[A-Za-z]{3}$", str(v or "").strip()))
            for v in headers_raw[7:]
        )
        has_machine_subheaders = any(re.match(r"^[A-Z]+\d*$", val) for val in row_below[7:] if val)
        if has_dates_in_header and has_machine_subheaders:
            sub_header_row_idx = header_row_idx + 1
            current_date: Optional[date] = None
            for idx in range(7, min(len(headers_raw), len(row_below))):
                hv = headers_raw[idx]
                parsed_d = _try_parse_header_date(hv)
                if parsed_d is None and plan_year and plan_month:
                    s_hv = str(hv or "").strip()
                    if re.match(r"^\d{1,2}-[A-Za-z]{3}$", s_hv):
                        try:
                            parsed_d = datetime.strptime(f"{s_hv}-{plan_year}", "%d-%b-%Y").date()
                        except ValueError:
                            parsed_d = None
                if parsed_d is not None:
                    current_date = parsed_d
                m_code = row_below[idx]
                if current_date and m_code:
                    date_alloc_cols.append((idx, current_date, m_code))

    machines = db.scalars(select(Machine).where(Machine.company_id == actor.company_id)).all()
    machine_by_code = {m.machine_code.strip().upper(): m for m in machines}
    machine_by_name = {m.machine_name.strip().upper(): m for m in machines}
    active_by_code = {m.machine_code.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
    active_by_name = {m.machine_name.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
    overrides = {k.strip().upper(): v.strip().upper() for k, v in (machine_mapping_overrides or {}).items()}

    created_machines_count = 0
    if not dry_run and create_missing_machines and extracted_machines:
        for order_idx, em in enumerate(extracted_machines, start=1):
            code = em["machine_code"]
            if code not in machine_by_code:
                cat = db.scalar(
                    select(MachineCategory).where(
                        MachineCategory.company_id == actor.company_id,
                        MachineCategory.name == em["category_name"],
                    )
                )
                if not cat:
                    cat_code = re.sub(r"[^A-Z0-9]+", "_", em["category_name"].upper()).strip("_")[:32]
                    cat = MachineCategory(
                        company_id=actor.company_id,
                        code=cat_code,
                        name=em["category_name"],
                        sort_order=order_idx,
                    )
                    db.add(cat)
                    db.flush()
                new_m = Machine(
                    company_id=actor.company_id,
                    category_id=cat.id,
                    machine_code=code,
                    machine_name=em["machine_name"],
                    specifications=em["specifications"],
                    daily_available_minutes=0,
                    operational_status="IDLE",
                    is_active=True,
                    sort_order=order_idx,
                )
                db.add(new_m)
                db.flush()
                machine_by_code[code] = new_m
                machine_by_name[em["machine_name"].upper()] = new_m
                active_by_code[code] = new_m
                active_by_name[em["machine_name"].upper()] = new_m
                created_machines_count += 1

    def _row_cell(rv: List[Any], idx: Optional[int]) -> Any:
        if idx is None or idx >= len(rv):
            return None
        return rv[idx]

    parsed_rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    seen_job_numbers: set[str] = set()
    allocated_auto_nums: set[str] = set()

    for r in range(header_row_idx + 1, len(raw_rows) + 1):
        rv = raw_rows[r - 1]
        tool_raw = _row_cell(rv, col_tool)
        job_raw = _row_cell(rv, col_job)
        item_raw = _row_cell(rv, col_item)
        req_raw = _row_cell(rv, col_req)
        comp_raw = _row_cell(rv, col_comp)
        stat_raw = _row_cell(rv, col_stat)
        mach_raw = _row_cell(rv, col_mach)
        sno_raw = _row_cell(rv, col_sno)

        # Skip pure subheader row if it has NO job payload in columns A..G
        tool_str = str(tool_raw or "").strip()
        job_str_raw = str(job_raw or "").strip()
        payload_vals = [tool_raw, job_raw, req_raw, comp_raw, stat_raw, mach_raw]
        if all(v is None or str(v).strip() == "" for v in payload_vals):
            continue
        if r == sub_header_row_idx and not tool_str and not job_str_raw:
            continue
        if tool_str and any(tool_str.lower().startswith(p) for p in _PLANNING_SUMMARY_LABELS):
            continue

        provided_fields: Set[str] = set()
        if tool_str:
            provided_fields.add("item_description")

        sno_val = str(sno_raw if sno_raw is not None else r).strip()
        if sno_val.endswith(".0"):
            sno_val = sno_val[:-2]
        item_val = str(item_raw).strip() if item_raw is not None and str(item_raw).strip() != "" else sno_val
        if item_val.endswith(".0"):
            item_val = item_val[:-2]
        if item_raw is not None and str(item_raw).strip() != "":
            provided_fields.add("item_no")

        auto_generated_id = False
        if job_str_raw:
            job_num = job_str_raw
            provided_fields.add("job_order_no")
        elif plan_year and plan_month and sno_val:
            job_num = f"JOB-{plan_year}{plan_month:02d}-{sno_val.zfill(2)}"
        else:
            job_num = generate_auto_job_number(db, company_id=actor.company_id, allocated_numbers=allocated_auto_nums)
            auto_generated_id = True

        if job_num.lower() in seen_job_numbers:
            errors.append(
                {
                    "sheet_name": sheet_name,
                    "row_number": r,
                    "column_name": "Job No.",
                    "message": f"Duplicate job number '{job_num}' in workbook",
                    "raw_value": job_num,
                }
            )
            continue
        seen_job_numbers.add(job_num.lower())
        allocated_auto_nums.add(job_num.lower())

        # Required Hours: optional (incomplete job saved with 0.0h), reject negative/formula/non-numeric
        req_h = 0.0
        if req_raw is not None and str(req_raw).strip() != "":
            req_h_parsed, err_req = _parse_hours(req_raw)
            if err_req or req_h_parsed is None:
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r,
                        "column_name": "Required Hours",
                        "message": err_req or "Invalid required hours",
                        "raw_value": str(req_raw),
                    }
                )
                continue
            req_h = req_h_parsed
            if req_h > 0:
                provided_fields.add("required_hr")

        comp_h = 0.0
        if col_comp is not None and comp_raw is not None and str(comp_raw).strip() != "":
            comp_h_parsed, err_comp = _parse_hours(comp_raw)
            if err_comp or comp_h_parsed is None:
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r,
                        "column_name": "Completed Hours",
                        "message": err_comp or "Invalid completed hours",
                        "raw_value": str(comp_raw),
                    }
                )
                continue
            comp_h = comp_h_parsed
            provided_fields.add("completed_hrs")

        raw_mach = str(mach_raw or "").strip()
        mach_key = raw_mach.split("-")[0].strip().upper() if raw_mach else ""
        mach_key = overrides.get(mach_key, mach_key)
        matched_machine = (
            machine_by_code.get(mach_key)
            or machine_by_name.get(raw_mach.upper())
            or active_by_code.get(raw_mach.upper())
            or active_by_name.get(raw_mach.upper())
        )
        if raw_mach:
            provided_fields.add("machine_name")

        # Note: if r == sub_header_row_idx (Row 12 in original workbook), H12:EV12 contains machine labels ('M1', 'M2'),
        # NOT allocation hours for Job #1! Skip reading date allocations on sub_header_row_idx.
        alloc_entries: List[Tuple[int, date, float]] = []
        if r != sub_header_row_idx and req_h > 0:
            for c_idx, a_date, m_code in date_alloc_cols:
                if c_idx >= len(rv):
                    continue
                val = rv[c_idx]
                if val is None or str(val).strip() == "":
                    continue
                hrs, err_a = _parse_hours(val)
                if err_a or hrs is None:
                    errors.append(
                        {
                            "sheet_name": sheet_name,
                            "row_number": r,
                            "column_name": f"{a_date}_{m_code}",
                            "message": err_a or "Invalid allocation",
                            "raw_value": str(val),
                        }
                    )
                    continue
                if hrs > 0:
                    target_m = machine_by_code.get(overrides.get(m_code.upper(), m_code.upper()))
                    if target_m:
                        alloc_entries.append((target_m.id, a_date, hrs))

        is_incomplete = req_h <= 0
        raw_stat_str = str(stat_raw or "").strip()
        if raw_stat_str:
            mapped_status = CLIENT_STATUS_ALIASES.get(raw_stat_str.upper())
            if not mapped_status:
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r,
                        "column_name": "Status",
                        "message": f"Invalid Status '{raw_stat_str}'. Allowed: {', '.join(VALID_CLIENT_WORK_STATUSES)}.",
                        "raw_value": raw_stat_str,
                    }
                )
                continue
            provided_fields.add("work_status")
            if mapped_status == "RUNNING":
                mapped_status = "PAUSED" if comp_h > 0 else "PENDING"
            if mapped_status == "SCHEDULED" and (is_incomplete or not matched_machine):
                mapped_status = "PENDING"
                warnings.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r,
                        "message": f"Job '{job_num}' saved as PENDING (requires Required Hours > 0 and an active machine to schedule).",
                    }
                )
        else:
            # Safe status mapping: NEVER auto-mark partially completed imported jobs as RUNNING!
            if req_h > 0 and comp_h >= req_h:
                mapped_status = "COMPLETED"
            elif req_h > 0 and comp_h > 0:
                mapped_status = "PAUSED"
            else:
                mapped_status = "PENDING"

        if is_incomplete:
            warnings.append(
                {
                    "sheet_name": sheet_name,
                    "row_number": r,
                    "message": f"Incomplete job '{job_num}' (missing Required Hours) — saved as PENDING and excluded from scheduling.",
                }
            )

        bal_h = max(0.0, req_h - comp_h) if req_h > 0 else 0.0
        parsed_rows.append(
            {
                "row_number": r,
                "serial_number": sno_val,
                "job_number": job_num,
                "job_order_no": job_num,
                "item_no": item_val,
                "tool_name": tool_str,
                "required_hours": req_h,
                "completed_hours": comp_h,
                "remaining_hours": bal_h,
                "mapped_status": mapped_status,
                "machine_code": matched_machine.machine_code if matched_machine else (mach_key or None),
                "machine_id": matched_machine.id if matched_machine else None,
                "is_incomplete": is_incomplete,
                "auto_generated_id": auto_generated_id,
                "allocations_count": len(alloc_entries),
                "_alloc_entries": alloc_entries,
                "_provided_fields": provided_fields,
            }
        )

    return sheet_name, parsed_rows, errors, warnings, extracted_machines, created_machines_count, plan_year, plan_month


def preview_or_import_excel(
    db: Session,
    *,
    filename: str,
    file_bytes: bytes,
    actor: WorkspaceActor,
    dry_run: bool = True,
    update_existing: bool = True,
    overwrite_blanks: bool = False,
    create_missing_machines: bool = True,
    machine_mapping_overrides: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    lower_name = filename.lower()
    if not (lower_name.endswith(".xlsx") or lower_name.endswith(".csv")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only .xlsx and .csv workbooks are supported")
    if len(file_bytes) == 0 or len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty or exceeds the 15 MB limit.",
        )

    checksum = hashlib.sha256(file_bytes).hexdigest()
    client_parsed = None
    try:
        client_parsed = parse_client_schedule_rows(
            db,
            filename=filename,
            file_bytes=file_bytes,
            company_id=actor.company_id,
            machine_mapping_overrides=machine_mapping_overrides,
        )
    except HTTPException:
        raise
    except Exception as exc:
        if lower_name.endswith(".csv"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid or corrupted .csv file: {exc}")

    is_client_format = bool(client_parsed and client_parsed.get("detected"))
    if is_client_format:
        sheet_name = client_parsed["sheet_name"]
        parsed_rows = client_parsed["parsed_rows"]
        errors = client_parsed["errors"]
        warnings = client_parsed.get("warnings", [])
        extracted_machines: List[Dict[str, str]] = []
        created_machines_count = 0
        plan_year: Optional[int] = None
        plan_month: Optional[int] = None
    else:
        (
            sheet_name,
            parsed_rows,
            errors,
            warnings,
            extracted_machines,
            created_machines_count,
            plan_year,
            plan_month,
        ) = _parse_legacy_workbook(
            db,
            filename=filename,
            file_bytes=file_bytes,
            actor=actor,
            dry_run=dry_run,
            create_missing_machines=create_missing_machines,
            machine_mapping_overrides=machine_mapping_overrides,
        )

    batch = ImportBatch(
        company_id=actor.company_id,
        filename=filename,
        file_checksum=checksum,
        imported_by_id=actor.id,
        is_dry_run=dry_run,
        status="PREVIEW" if dry_run else "COMMITTED",
        total_rows=len(parsed_rows) + len(errors),
        valid_rows=len(parsed_rows),
        error_rows=len(errors),
        summary_json=json.dumps(
            {
                "sheet_name": sheet_name,
                "planning_year": plan_year,
                "planning_month": plan_month,
                "machines_detected": len(extracted_machines),
            }
        ),
    )
    db.add(batch)
    db.flush()

    for err in errors:
        db.add(
            ImportError(
                batch_id=batch.id,
                sheet_name=err["sheet_name"],
                row_number=err["row_number"],
                column_name=err.get("column_name"),
                severity="ERROR",
                message=err["message"],
                raw_value=err.get("raw_value"),
            )
        )

    created_count = 0
    updated_count = 0
    touched_months: set[Tuple[int, int]] = set()
    affected_machine_ids: set[int] = set()
    if plan_year and plan_month:
        touched_months.add((plan_year, plan_month))

    if not dry_run:
        for item in parsed_rows:
            existing = None
            if item.get("existing_job_id"):
                cand_existing = db.get(ToolJob, item["existing_job_id"])
                if cand_existing and cand_existing.company_id == actor.company_id and cand_existing.deleted_at is None:
                    existing = cand_existing
            if not existing:
                existing = db.scalar(
                    select(ToolJob).where(
                        ToolJob.company_id == actor.company_id,
                        ToolJob.deleted_at.is_(None),
                        ToolJob.job_number == item["job_number"],
                    )
                )
            req_m = hours_to_minutes(item["required_hours"])
            comp_m = hours_to_minutes(item["completed_hours"])
            rem_m = compute_remaining_minutes(req_m, comp_m) if req_m > 0 else 0
            overrun_m = max(0, comp_m - req_m) if req_m > 0 else 0
            provided = item.get("_provided_fields") or set()

            if existing:
                if not update_existing:
                    continue
                if overwrite_blanks or "item_description" in provided:
                    existing.tool_name = item["tool_name"]
                if item.get("serial_number"):
                    existing.serial_number = item["serial_number"]
                if item.get("job_order_no") and (overwrite_blanks or "job_order_no" in provided):
                    existing.job_order_no = item["job_order_no"]
                if item.get("item_no") and (overwrite_blanks or "item_no" in provided):
                    existing.item_no = item["item_no"]
                if overwrite_blanks or "required_hr" in provided:
                    existing.required_minutes = req_m
                if (overwrite_blanks or "completed_hrs" in provided) and comp_m > existing.completed_minutes:
                    delta_m = comp_m - existing.completed_minutes
                    existing.completed_minutes = comp_m
                    db.add(
                        JobProgressEntry(
                            job_id=existing.id,
                            machine_id=item["machine_id"] or existing.assigned_machine_id,
                            recorded_by_id=actor.id,
                            entry_type="IMPORT",
                            minutes_delta=delta_m,
                            cumulative_completed_minutes=comp_m,
                            work_date=date.today(),
                            reason=f"Excel import batch #{batch.id}",
                        )
                    )
                if existing.required_minutes > 0:
                    existing.remaining_minutes = compute_remaining_minutes(existing.required_minutes, existing.completed_minutes)
                    existing_overrun = max(0, existing.completed_minutes - existing.required_minutes)
                    existing.is_overrun = existing_overrun > 0
                    existing.overrun_minutes = existing_overrun
                else:
                    existing.remaining_minutes = 0
                    existing.is_overrun = False
                    existing.overrun_minutes = 0
                if existing.status != "RUNNING" and (overwrite_blanks or "work_status" in provided or not is_client_format):
                    if item["mapped_status"] == "SCHEDULED" and existing.required_minutes <= 0:
                        existing.status = "PENDING"
                    else:
                        existing.status = item["mapped_status"]
                if item["machine_id"]:
                    old_m_id = existing.assigned_machine_id
                    if old_m_id and old_m_id != item["machine_id"]:
                        affected_machine_ids.add(old_m_id)
                        stale_q = db.scalars(
                            select(MachineJobQueue).where(
                                MachineJobQueue.job_id == existing.id,
                                MachineJobQueue.machine_id != item["machine_id"],
                            )
                        ).all()
                        for sq in stale_q:
                            db.delete(sq)
                    existing.assigned_machine_id = item["machine_id"]
                    compat = db.scalar(
                        select(JobMachineCompatibility).where(
                            JobMachineCompatibility.job_id == existing.id,
                            JobMachineCompatibility.machine_id == item["machine_id"],
                        )
                    )
                    if not compat:
                        db.add(JobMachineCompatibility(job_id=existing.id, machine_id=item["machine_id"]))
                    if existing.status not in ("COMPLETED", "CANCELLED") and existing.required_minutes > 0:
                        q_row = db.scalar(
                            select(MachineJobQueue).where(
                                MachineJobQueue.machine_id == item["machine_id"],
                                MachineJobQueue.job_id == existing.id,
                            )
                        )
                        if not q_row:
                            db.add(MachineJobQueue(machine_id=item["machine_id"], job_id=existing.id, queue_position=item["row_number"]))
                    if existing.required_minutes > 0:
                        affected_machine_ids.add(item["machine_id"])
                elif overwrite_blanks and existing.assigned_machine_id and existing.status != "RUNNING":
                    affected_machine_ids.add(existing.assigned_machine_id)
                    existing.assigned_machine_id = None
                    for sq in db.scalars(select(MachineJobQueue).where(MachineJobQueue.job_id == existing.id)).all():
                        db.delete(sq)
                existing.sync_revision = int(getattr(existing, "sync_revision", 1) or 1) + 1
                job_obj = existing
                updated_count += 1
            else:
                job_obj = ToolJob(
                    company_id=actor.company_id,
                    job_number=item["job_number"],
                    serial_number=item["serial_number"],
                    job_order_no=item.get("job_order_no") or item["job_number"],
                    item_no=item.get("item_no") or item["serial_number"],
                    tool_name=item["tool_name"],
                    required_minutes=req_m,
                    completed_minutes=comp_m,
                    remaining_minutes=rem_m,
                    is_overrun=overrun_m > 0,
                    overrun_minutes=overrun_m,
                    assigned_machine_id=item["machine_id"],
                    priority="NORMAL",
                    status=item["mapped_status"],
                    created_by_id=actor.id,
                    sync_revision=1,
                    notes=f"Imported from {filename} (batch #{batch.id})",
                )
                db.add(job_obj)
                db.flush()
                if item["machine_id"]:
                    db.add(JobMachineCompatibility(job_id=job_obj.id, machine_id=item["machine_id"]))
                    if item["mapped_status"] not in ("COMPLETED", "CANCELLED") and req_m > 0:
                        db.add(MachineJobQueue(machine_id=item["machine_id"], job_id=job_obj.id, queue_position=item["row_number"]))
                    if req_m > 0:
                        affected_machine_ids.add(item["machine_id"])
                if comp_m > 0:
                    db.add(
                        JobProgressEntry(
                            job_id=job_obj.id,
                            machine_id=item["machine_id"],
                            recorded_by_id=actor.id,
                            entry_type="IMPORT",
                            minutes_delta=comp_m,
                            cumulative_completed_minutes=comp_m,
                            work_date=date.today(),
                            reason=f"Initial progress imported from {filename}",
                        )
                    )
                created_count += 1

            for m_id, a_date, hrs in item["_alloc_entries"]:
                touched_months.add((a_date.year, a_date.month))
                alloc = db.scalar(
                    select(DailyMachineAllocation).where(
                        DailyMachineAllocation.machine_id == m_id,
                        DailyMachineAllocation.job_id == job_obj.id,
                        DailyMachineAllocation.allocation_date == a_date,
                    )
                )
                p_mins = hours_to_minutes(hrs)
                if alloc:
                    alloc.planned_minutes = p_mins
                else:
                    db.add(
                        DailyMachineAllocation(
                            machine_id=m_id,
                            job_id=job_obj.id,
                            allocation_date=a_date,
                            planned_minutes=p_mins,
                            created_by_id=actor.id,
                        )
                    )

        batch.created_jobs_count = created_count
        batch.updated_jobs_count = updated_count

        if is_client_format:
            db.flush()
            for m_id in sorted(affected_machine_ids):
                rebalance_machine_schedule(
                    db,
                    machine_id=m_id,
                    actor=actor,
                    trigger_reason=f"client_import_batch_{batch.id}",
                    account_elapsed_today=True,
                    commit=False,
                )
            if not touched_months:
                today_d = date.today()
                touched_months.add((today_d.year, today_d.month))

        for yr, mo in touched_months:
            enqueue_report_regeneration(
                db,
                planning_year=yr,
                planning_month=mo,
                trigger_reason=f"excel_import_batch_{batch.id}",
                triggered_by_id=actor.id,
            )

        record_audit(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="EXCEL_IMPORT_COMMIT",
            entity_type="import_batch",
            entity_id=batch.id,
            updated_values={
                "filename": filename,
                "created_machines": created_machines_count,
                "created_jobs": created_count,
                "updated_jobs": updated_count,
                "error_rows": len(errors),
            },
        )

    db.commit()

    clean_preview = [{k: v for k, v in item.items() if not k.startswith("_")} for item in parsed_rows]
    return {
        "batch_id": batch.id,
        "filename": filename,
        "sheet_name": sheet_name,
        "planning_year": plan_year,
        "planning_month": plan_month,
        "machines_detected": extracted_machines,
        "created_machines_count": created_machines_count,
        "is_dry_run": dry_run,
        "total_rows": batch.total_rows,
        "valid_rows": batch.valid_rows,
        "error_rows": batch.error_rows,
        "created_jobs_count": created_count,
        "updated_jobs_count": updated_count,
        "preview_rows": clean_preview,
        "errors": errors,
        "warnings": warnings,
    }
