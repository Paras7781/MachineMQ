import hashlib
import json
import re
from datetime import date, datetime
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import WorkspaceActor
from app.models.job import DailyMachineAllocation, JobMachineCompatibility, JobProgressEntry, MachineJobQueue, ToolJob
from app.models.machine import Machine, MachineCategory
from app.models.reporting import ImportBatch, ImportError
from app.reporting.client_schedule_codec import parse_client_schedule_rows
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


def _parse_legacy_workbook(
    db: Session,
    *,
    file_bytes: bytes,
    actor: WorkspaceActor,
    dry_run: bool,
    create_missing_machines: bool,
    machine_mapping_overrides: Optional[Dict[str, str]],
) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, str]], int, Optional[int], Optional[int]]:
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
    plan_month: Optional[int] = None
    plan_year: Optional[int] = None
    if str(ws.cell(9, 1).value or "").strip().lower() == "month":
        try:
            plan_month = int(ws.cell(9, 2).value)
            plan_year = int(ws.cell(9, 7).value)
        except (TypeError, ValueError):
            plan_month = plan_year = None

    # Locate header row (check up to row 15; original workbook uses Row 11)
    header_row_idx: Optional[int] = None
    headers_raw: List[Any] = []
    for r in range(1, min(16, ws.max_row + 1)):
        row_vals = [ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1)]
        normed = [_normalize_header(v) for v in row_vals]
        if any("tool" in h for h in normed) and any("req" in h or "hours" in h for h in normed):
            header_row_idx = r
            headers_raw = row_vals
            break

    if header_row_idx is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not detect expected planning headers in worksheet '{sheet_name}'.",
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
    col_job = find_col(["job_no", "job_number", "job_id"])
    col_tool = find_col(["tool_name", "tool"], exact=["tool", "tool_name"])
    col_req = find_col(["required_hours", "req_hrs", "req"], exact=["required_hours", "req_hrs"])
    col_comp = find_col(["completed_hours", "comp_hrs", "comp"], exact=["completed_hours", "comp_hrs"])
    col_mach = find_col(["required_machine", "assigned_machine", "machine"], exact=["required_machine", "machine"])

    if col_tool is None or col_req is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workbook is missing required 'Tool' / 'Tool Name' or 'Required Hours' columns.",
        )

    # Detect date + machine allocation columns:
    # Mode A: Flattened YYYY-MM-DD_M1 headers on header_row_idx
    # Mode B: Original workbook multi-row headers: date values on header_row_idx (Row 11),
    #         machine codes (M1..M5) on header_row_idx + 1 (Row 12)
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
    if not date_alloc_cols and header_row_idx + 1 <= ws.max_row:
        # Check if header_row_idx has date objects and header_row_idx + 1 has machine codes like M1, M2
        row_below = [str(ws.cell(header_row_idx + 1, c).value or "").strip().upper() for c in range(1, ws.max_column + 1)]
        has_dates_in_header = any(isinstance(v, (datetime, date)) for v in headers_raw)
        has_machine_subheaders = any(re.match(r"^M\d+$", val) for val in row_below[7:])
        if has_dates_in_header and has_machine_subheaders:
            sub_header_row_idx = header_row_idx + 1
            current_date: Optional[date] = None
            for idx in range(7, ws.max_column):
                hv = headers_raw[idx]
                if isinstance(hv, datetime):
                    current_date = hv.date()
                elif isinstance(hv, date):
                    current_date = hv
                m_code = row_below[idx]
                if current_date and m_code:
                    date_alloc_cols.append((idx, current_date, m_code))

    machines = db.scalars(select(Machine).where(Machine.company_id == actor.company_id)).all()
    machine_by_code = {m.machine_code.strip().upper(): m for m in machines}
    machine_by_name = {m.machine_name.strip().upper(): m for m in machines}
    overrides = {k.strip().upper(): v.strip().upper() for k, v in (machine_mapping_overrides or {}).items()}

    # If committing and create_missing_machines=True, ensure extracted machines exist in DB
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
                created_machines_count += 1

    parsed_rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    seen_job_numbers: set[str] = set()

    for r in range(header_row_idx + 1, ws.max_row + 1):
        tool_val = ws.cell(row=r, column=col_tool + 1).value
        if tool_val is None or str(tool_val).strip() == "":
            continue
        tool_str = str(tool_val).strip()
        if tool_str.lower().startswith("daily ") or tool_str.lower().startswith("total"):
            continue

        sno_raw = ws.cell(row=r, column=col_sno + 1).value if col_sno is not None else r
        sno_val = str(sno_raw if sno_raw is not None else r).strip()
        if sno_val.endswith(".0"):
            sno_val = sno_val[:-2]

        if col_job is not None:
            job_num = str(ws.cell(row=r, column=col_job + 1).value or "").strip()
        else:
            job_num = ""

        if not job_num:
            if plan_year and plan_month:
                job_num = f"JOB-{plan_year}{plan_month:02d}-{sno_val.zfill(2)}"
            else:
                job_num = f"IMP-{sno_val}"

        if job_num in seen_job_numbers:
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
        seen_job_numbers.add(job_num)

        req_h, err_req = _parse_hours(ws.cell(row=r, column=col_req + 1).value)
        if err_req or req_h is None or req_h <= 0:
            errors.append(
                {
                    "sheet_name": sheet_name,
                    "row_number": r,
                    "column_name": "Required Hours",
                    "message": err_req or "Required hours must be > 0",
                    "raw_value": str(ws.cell(row=r, column=col_req + 1).value),
                }
            )
            continue

        comp_h = 0.0
        if col_comp is not None:
            comp_h, err_comp = _parse_hours(ws.cell(row=r, column=col_comp + 1).value)
            if err_comp or comp_h is None:
                errors.append(
                    {
                        "sheet_name": sheet_name,
                        "row_number": r,
                        "column_name": "Completed Hours",
                        "message": err_comp or "Invalid completed hours",
                        "raw_value": str(ws.cell(row=r, column=col_comp + 1).value),
                    }
                )
                continue

        raw_mach = str(ws.cell(row=r, column=col_mach + 1).value or "").strip() if col_mach is not None else ""
        mach_key = raw_mach.split("-")[0].strip().upper() if raw_mach else ""
        mach_key = overrides.get(mach_key, mach_key)
        matched_machine = machine_by_code.get(mach_key) or machine_by_name.get(raw_mach.upper())

        # Note: if r == sub_header_row_idx (Row 12 in original workbook), H12:EV12 contains machine labels ('M1', 'M2'),
        # NOT allocation hours for Job #1! Skip reading date allocations on sub_header_row_idx.
        alloc_entries: List[Tuple[int, date, float]] = []
        if r != sub_header_row_idx:
            for c_idx, a_date, m_code in date_alloc_cols:
                val = ws.cell(row=r, column=c_idx + 1).value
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

        # Safe status mapping: NEVER auto-mark partially completed imported jobs as RUNNING!
        if comp_h >= req_h:
            mapped_status = "COMPLETED"
        elif comp_h > 0:
            mapped_status = "PAUSED"
        elif matched_machine or mach_key:
            mapped_status = "SCHEDULED"
        else:
            mapped_status = "PENDING"

        parsed_rows.append(
            {
                "row_number": r,
                "serial_number": sno_val,
                "job_number": job_num,
                "tool_name": tool_str,
                "required_hours": req_h,
                "completed_hours": comp_h,
                "remaining_hours": max(0.0, req_h - comp_h),
                "mapped_status": mapped_status,
                "machine_code": matched_machine.machine_code if matched_machine else (mach_key or None),
                "machine_id": matched_machine.id if matched_machine else None,
                "allocations_count": len(alloc_entries),
                "_alloc_entries": alloc_entries,
            }
        )

    return sheet_name, parsed_rows, errors, extracted_machines, created_machines_count, plan_year, plan_month


def preview_or_import_excel(
    db: Session,
    *,
    filename: str,
    file_bytes: bytes,
    actor: WorkspaceActor,
    dry_run: bool = True,
    update_existing: bool = True,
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
        extracted_machines: List[Dict[str, str]] = []
        created_machines_count = 0
        plan_year: Optional[int] = None
        plan_month: Optional[int] = None
    elif lower_name.endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not detect expected client schedule columns in CSV file.",
        )
    else:
        (
            sheet_name,
            parsed_rows,
            errors,
            extracted_machines,
            created_machines_count,
            plan_year,
            plan_month,
        ) = _parse_legacy_workbook(
            db,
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
            rem_m = compute_remaining_minutes(req_m, comp_m)
            overrun_m = max(0, comp_m - req_m)

            if existing:
                if not update_existing:
                    continue
                existing.tool_name = item["tool_name"]
                existing.serial_number = item["serial_number"]
                if item.get("job_order_no"):
                    existing.job_order_no = item["job_order_no"]
                if item.get("item_no"):
                    existing.item_no = item["item_no"]
                existing.required_minutes = req_m
                if comp_m > existing.completed_minutes:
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
                existing.remaining_minutes = compute_remaining_minutes(existing.required_minutes, existing.completed_minutes)
                existing_overrun = max(0, existing.completed_minutes - existing.required_minutes)
                existing.is_overrun = existing_overrun > 0
                existing.overrun_minutes = existing_overrun
                if existing.status != "RUNNING":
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
                    if existing.status not in ("COMPLETED", "CANCELLED"):
                        q_row = db.scalar(
                            select(MachineJobQueue).where(
                                MachineJobQueue.machine_id == item["machine_id"],
                                MachineJobQueue.job_id == existing.id,
                            )
                        )
                        if not q_row:
                            db.add(MachineJobQueue(machine_id=item["machine_id"], job_id=existing.id, queue_position=item["row_number"]))
                    affected_machine_ids.add(item["machine_id"])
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
                    if item["mapped_status"] not in ("COMPLETED", "CANCELLED"):
                        db.add(MachineJobQueue(machine_id=item["machine_id"], job_id=job_obj.id, queue_position=item["row_number"]))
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
    }
