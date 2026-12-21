import csv
import hashlib
import io
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.datavalidation import DataValidation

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

VALID_WORK_STATUSES = ["PENDING", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED", "CANCELLED"]


def _norm_key(val: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(val or "").strip().lower()).strip("_")


def _clean_text(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def compute_file_checksum(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_excel_locked(path: Path) -> Tuple[bool, str]:
    """
    Detect whether Microsoft Excel currently holds an active lock on the workbook
    (presence of ~$ lock file or exclusive file lock preventing safe write).
    """
    if not path.exists():
        return False, ""
    lock_sibling = path.with_name(f"~${path.name}")
    if lock_sibling.exists():
        return True, f"Excel lock file detected ({lock_sibling.name}); close or save in Excel before remote overwrite."
    try:
        with open(path, "r+b"):
            pass
    except PermissionError:
        return True, "File is exclusively locked by another program (Excel)."
    except OSError:
        return True, "File is temporarily busy."
    return False, ""


def create_workbook_backup(path: Path, max_backups: int = 20) -> Optional[Path]:
    if not path.exists():
        return None
    backup_dir = path.parent / "MachinaIQ_Sync_Backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"{path.stem}_{ts}{path.suffix}"
    shutil.copy2(path, dest)
    backups = sorted(backup_dir.glob(f"{path.stem}_*{path.suffix}"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[max_backups:]:
        try:
            old.unlink()
        except OSError:
            pass
    return dest


def read_local_workbook_snapshot(path: Path) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Read a consistent saved snapshot of a 9-column client XLSX or CSV safely even while Excel keeps
    the file open (returns (snapshot_sha256, rows, local_parse_errors)).
    """
    import tempfile

    raw_bytes = path.read_bytes()
    snap_sha = hashlib.sha256(raw_bytes).hexdigest()
    lower = path.name.lower()
    raw_rows: List[Tuple[int, List[Any]]] = []

    if lower.endswith(".csv"):
        if not raw_bytes or not raw_bytes.strip():
            raise ValueError("CSV file is empty or incomplete (in-progress write).")
        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            text_data = raw_bytes.decode("utf-16")
        else:
            try:
                text_data = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                text_data = raw_bytes.decode("latin-1")
        if "\x00" in text_data:
            raise ValueError("CSV file contains null bytes or is still being written.")
        for idx, row in enumerate(csv.reader(io.StringIO(text_data)), start=1):
            raw_rows.append((idx, list(row)))
    else:
        if not raw_bytes or not raw_bytes.strip():
            raise ValueError("Excel workbook is empty or incomplete (in-progress write).")
        tmp_fd, tmp_name = tempfile.mkstemp(prefix="miq_snap_", suffix=".xlsx")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(tmp_fd, "wb") as tfh:
                tfh.write(raw_bytes)
            wb = openpyxl.load_workbook(tmp_path, data_only=True, read_only=False)
            try:
                ws = wb["Sheet1"] if "Sheet1" in wb.sheetnames else wb[wb.sheetnames[0]]
                for r_idx, row_vals in enumerate(ws.iter_rows(values_only=True), start=1):
                    raw_rows.append((r_idx, list(row_vals)))
            finally:
                wb.close()
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    rows, errs = _parse_raw_rows(raw_rows)
    return snap_sha, rows, errs


def read_local_workbook(path: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Read 9-column client XLSX or CSV into normalized row dictionaries for /api/v1/sync/push.
    Returns (rows, local_parse_errors).
    """
    _, rows, errs = read_local_workbook_snapshot(path)
    return rows, errs


def _parse_raw_rows(raw_rows: List[Tuple[int, List[Any]]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:

    header_row_idx: Optional[int] = None
    header_vals: List[Any] = []
    for r_num, vals in raw_rows[:15]:
        norm = {_norm_key(v) for v in vals if v is not None and str(v).strip()}
        if (norm & {"job_order_no", "job_order_number", "job_order"}) and (
            norm & {"item_description", "item_desc", "tool_name", "required_hr", "required_hrs"}
        ):
            header_row_idx = r_num
            header_vals = vals
            break

    if header_row_idx is None:
        return [], [{"row_number": 1, "column_name": "Header", "message": "Missing client Master_Schedule 9-column header row"}]

    norm_headers = [_norm_key(v) for v in header_vals]

    def _find(candidates: List[str]) -> Optional[int]:
        for idx, nh in enumerate(norm_headers):
            if nh in candidates:
                return idx
        for idx, nh in enumerate(norm_headers):
            if any(c in nh for c in candidates):
                return idx
        return None

    col_sr = _find(["sr_no", "s_no", "sno"])
    col_order = _find(["job_order_no", "job_order_number", "job_order"])
    col_desc = _find(["item_description", "item_desc", "tool_name", "description"])
    col_item = _find(["item_no", "item_number"])
    col_req = _find(["required_hr", "required_hrs", "required_hours"])
    col_comp = _find(["completed_hrs", "completed_hr", "completed_hours"])
    col_bal = _find(["balance_hrs", "balance_hr", "balance"])
    col_stat = _find(["work_status", "status"])
    col_mach = _find(["machine_name", "machine_code", "machine"])

    def _cell(vals: List[Any], idx: Optional[int]) -> Any:
        if idx is None or idx >= len(vals):
            return None
        return vals[idx]

    out_rows: List[Dict[str, Any]] = []
    for r_num, vals in raw_rows:
        if r_num <= header_row_idx:
            continue
        v_order = _cell(vals, col_order)
        v_desc = _cell(vals, col_desc)
        v_item = _cell(vals, col_item)
        v_req = _cell(vals, col_req)
        v_comp = _cell(vals, col_comp)
        v_bal = _cell(vals, col_bal)
        v_stat = _cell(vals, col_stat)
        v_mach = _cell(vals, col_mach)
        v_sr = _cell(vals, col_sr)

        if all(c is None or str(c).strip() == "" for c in (v_order, v_desc, v_item, v_req, v_comp, v_stat, v_mach)):
            continue

        out_rows.append(
            {
                "row_number": r_num,
                "sr_no": _clean_text(v_sr) or str(r_num - header_row_idx),
                "job_order_no": _clean_text(v_order),
                "item_description": str(v_desc or "").strip(),
                "item_no": _clean_text(v_item) or "1",
                "required_hr": v_req,
                "completed_hrs": v_comp if v_comp is not None and str(v_comp).strip() != "" else 0,
                "balance_hrs": v_bal,
                "work_status": str(v_stat or "").strip(),
                "machine_name": str(v_mach or "").strip(),
            }
        )

    return out_rows, []


def _csv_sanitize(val: Any) -> str:
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _detect_header_and_cols(ws) -> Tuple[Optional[int], Dict[str, int]]:
    for r_idx in range(1, min(16, ws.max_row + 1)):
        vals = [ws.cell(row=r_idx, column=c).value for c in range(1, max(10, ws.max_column + 1))]
        norm = [_norm_key(v) for v in vals]
        norm_set = {k for k in norm if k}
        if (norm_set & {"job_order_no", "job_order_number", "job_order"}) and (
            norm_set & {"item_description", "item_desc", "tool_name", "required_hr", "required_hrs"}
        ):
            def _find(cands: List[str]) -> Optional[int]:
                for idx, nh in enumerate(norm, start=1):
                    if nh in cands:
                        return idx
                for idx, nh in enumerate(norm, start=1):
                    if any(c in nh for c in cands):
                        return idx
                return None

            cols = {
                "sr_no": _find(["sr_no", "s_no", "sno"]) or 1,
                "job_order_no": _find(["job_order_no", "job_order_number", "job_order"]) or 2,
                "item_description": _find(["item_description", "item_desc", "tool_name", "description"]) or 3,
                "item_no": _find(["item_no", "item_number"]) or 4,
                "required_hr": _find(["required_hr", "required_hrs", "required_hours"]) or 5,
                "completed_hrs": _find(["completed_hrs", "completed_hr", "completed_hours"]) or 6,
                "balance_hrs": _find(["balance_hrs", "balance_hr", "balance"]) or 7,
                "work_status": _find(["work_status", "status"]) or 8,
                "machine_name": _find(["machine_name", "machine_code", "machine"]) or 9,
            }
            return r_idx, cols
    return None, {}


def _copy_row_template_style(ws, template_row: int, target_row: int, col_indices: List[int], fallback_font: Font) -> None:
    from copy import copy

    for c_i in col_indices:
        src = ws.cell(row=template_row, column=c_i)
        dst = ws.cell(row=target_row, column=c_i)
        if src.has_style:
            dst.font = copy(src.font)
            dst.fill = copy(src.fill)
            dst.border = copy(src.border)
            dst.alignment = copy(src.alignment)
            dst.number_format = src.number_format
        else:
            dst.font = fallback_font


def write_local_workbook_atomic(
    path: Path,
    *,
    rows: List[Dict[str, Any]],
    machines: List[Dict[str, Any]],
) -> str:
    """
    Create timestamped backup and atomically write synced canonical rows in client 9-column format.
    When an existing valid .xlsx workbook exists, preserves its title rows, styles, fills, borders,
    column widths, number formats, extra sheets, and formulas instead of rebuilding from scratch.
    Returns SHA-256 checksum of the newly written file.
    """
    from openpyxl.utils import get_column_letter

    locked, lock_reason = is_excel_locked(path)
    if locked:
        raise PermissionError(lock_reason)

    path.parent.mkdir(parents=True, exist_ok=True)
    create_workbook_backup(path)

    tmp_path = path.with_name(f"{path.stem}.{uuid.uuid4().hex}.tmp{path.suffix}")
    try:
        if path.name.lower().endswith(".csv"):
            with open(tmp_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
                writer.writerow([_csv_sanitize(h) for h in CLIENT_CSV_HEADERS])
                for idx, r in enumerate(rows, start=1):
                    writer.writerow(
                        [
                            _csv_sanitize(r.get("sr_no", idx)),
                            _csv_sanitize(r.get("job_order_no", "")),
                            _csv_sanitize(r.get("item_description", "")),
                            _csv_sanitize(r.get("item_no", "1")),
                            f"{float(r.get('required_hr', 0)):.2f}",
                            f"{float(r.get('completed_hrs', 0)):.2f}",
                            f"{float(r.get('balance_hrs', 0)):.2f}",
                            _csv_sanitize(r.get("work_status", "")),
                            _csv_sanitize(r.get("machine_name", "")),
                        ]
                    )
        else:
            wb = None
            ws = None
            header_row: Optional[int] = None
            cols: Dict[str, int] = {}

            if path.exists():
                try:
                    wb = openpyxl.load_workbook(path)
                    ws = wb["Sheet1"] if "Sheet1" in wb.sheetnames else wb[wb.sheetnames[0]]
                    header_row, cols = _detect_header_and_cols(ws)
                    if header_row is None:
                        wb.close()
                        wb = None
                        ws = None
                except Exception:
                    if wb is not None:
                        try:
                            wb.close()
                        except Exception:
                            pass
                    wb = None
                    ws = None

            base_font = Font(name="Calibri", size=11, bold=False)
            header_font = Font(name="Calibri", size=11, bold=True)

            if wb is None or ws is None or header_row is None:
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Sheet1"
                header_row = 2
                cols = {
                    "sr_no": 1,
                    "job_order_no": 2,
                    "item_description": 3,
                    "item_no": 4,
                    "required_hr": 5,
                    "completed_hrs": 6,
                    "balance_hrs": 7,
                    "work_status": 8,
                    "machine_name": 9,
                }
                for col_idx, label in enumerate(CLIENT_XLSX_HEADERS, start=1):
                    c = ws.cell(row=header_row, column=col_idx, value=label)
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
                template_row = header_row + 1
            else:
                template_row = header_row + 1

            wb.calculation.calcMode = "auto"
            wb.calculation.fullCalcOnLoad = True

            col_list = list(cols.values())
            req_letter = get_column_letter(cols["required_hr"])
            comp_letter = get_column_letter(cols["completed_hrs"])
            stat_letter = get_column_letter(cols["work_status"])
            mach_letter = get_column_letter(cols["machine_name"])
            old_max_row = ws.max_row

            for idx, item in enumerate(rows, start=1):
                r_i = header_row + idx
                if r_i != template_row and (r_i > old_max_row or not ws.cell(row=r_i, column=cols["job_order_no"]).has_style):
                    _copy_row_template_style(ws, template_row, r_i, col_list, base_font)
                item_no_raw = _clean_text(item.get("item_no", "1"))
                item_no_val: Any = int(item_no_raw) if item_no_raw.isdigit() else item_no_raw

                def _set(col_key: str, val: Any) -> None:
                    c = ws.cell(row=r_i, column=cols[col_key])
                    c.value = val
                    if not c.has_style:
                        c.font = base_font

                _set("sr_no", item.get("sr_no", idx))
                _set("job_order_no", item.get("job_order_no", ""))
                _set("item_description", item.get("item_description", ""))
                _set("item_no", item_no_val)
                _set("required_hr", float(item.get("required_hr", 0)))
                _set("completed_hrs", float(item.get("completed_hrs", 0)))
                _set("balance_hrs", f"=MAX(0,{req_letter}{r_i}-{comp_letter}{r_i})")
                _set("work_status", item.get("work_status", ""))
                _set("machine_name", item.get("machine_name") or None)

            # Clear stale cells below the last synced row without deleting sheet styling/structure
            for stale_r in range(header_row + len(rows) + 1, old_max_row + 1):
                for c_i in col_list:
                    ws.cell(row=stale_r, column=c_i).value = None

            max_validation_row = max(500, header_row + len(rows) + 100)
            if "_Lists" in wb.sheetnames:
                ws_lists = wb["_Lists"]
                for r_clr in range(1, ws_lists.max_row + 1):
                    ws_lists.cell(row=r_clr, column=1).value = None
                    ws_lists.cell(row=r_clr, column=2).value = None
            else:
                ws_lists = wb.create_sheet(title="_Lists")
            ws_lists.sheet_state = "hidden"
            ws_lists.cell(row=1, column=1, value="MachineNames")
            ws_lists.cell(row=1, column=2, value="WorkStatuses")
            m_names = [m.get("machine_name", "") for m in machines if m.get("machine_name")]
            for idx, m_name in enumerate(m_names, start=2):
                ws_lists.cell(row=idx, column=1, value=m_name)
            for idx, st in enumerate(VALID_WORK_STATUSES, start=2):
                ws_lists.cell(row=idx, column=2, value=st)

            # Replace existing status/machine list validations cleanly without accumulating duplicates
            ws.data_validations.dataValidation = [
                dv
                for dv in ws.data_validations.dataValidation
                if "_Lists!" not in str(getattr(dv, "formula1", "") or "")
            ]

            first_data_row = header_row + 1
            dv_status = DataValidation(
                type="list",
                formula1=f"=_Lists!$B$2:$B${1 + len(VALID_WORK_STATUSES)}",
                allow_blank=True,
            )
            dv_status.errorTitle = "Invalid Work Status"
            dv_status.error = "Select a valid Work status (PENDING, SCHEDULED, RUNNING, PAUSED, COMPLETED, CANCELLED)."
            ws.add_data_validation(dv_status)
            dv_status.add(f"{stat_letter}{first_data_row}:{stat_letter}{max_validation_row}")

            if m_names:
                dv_mach = DataValidation(
                    type="list",
                    formula1=f"=_Lists!$A$2:$A${1 + len(m_names)}",
                    allow_blank=True,
                )
                dv_mach.errorTitle = "Invalid Machine Name"
                dv_mach.error = "Select an active configured machine name from MachinaIQ."
                ws.add_data_validation(dv_mach)
                dv_mach.add(f"{mach_letter}{first_data_row}:{mach_letter}{max_validation_row}")

            wb.save(tmp_path)
            wb.close()

        os.replace(tmp_path, path)
        return compute_file_checksum(path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
