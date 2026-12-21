"""Safe Windows Microsoft Excel COM integration for live two-way sync without losing unsaved edits."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

try:
    import pythoncom
    import pywintypes
    import win32com.client

    COM_AVAILABLE = os.name == "nt"
except ImportError:
    pythoncom = None  # type: ignore[assignment]
    pywintypes = None  # type: ignore[assignment]
    win32com = None  # type: ignore[assignment]
    COM_AVAILABLE = False

from sync_client.workbook_io import VALID_WORK_STATUSES, compute_file_checksum


@dataclass
class ExcelComState:
    is_open: bool = False
    has_unsaved_changes: bool = False
    busy: bool = False
    reason: str = ""


def _norm_key(val: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(val or "").strip().lower()).strip("_")


def _col_letter(col_idx: int) -> str:
    result = ""
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _norm_paths(p: Path | str) -> set[str]:
    s = str(p)
    return {
        os.path.normcase(os.path.abspath(s)),
        os.path.normcase(os.path.realpath(s)),
    }


def _com_call_retry(fn: Callable[[], Any], attempts: int = 4, delay: float = 0.15) -> Any:
    """Retry momentary Excel COM RPC_E_CALL_REJECTED (-2147418111) busy responses cleanly."""
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:
            hresult = getattr(exc, "hresult", None) or (exc.args[0] if getattr(exc, "args", None) else None)
            if hresult == -2147418111 and i + 1 < attempts:
                time.sleep(delay)
                continue
            raise


def _find_open_workbook_com(target_path: Path):
    """Locate an already-open Excel Workbook via ROT or active Excel instance. Never launches Excel."""
    if not COM_AVAILABLE:
        return None
    target_norms = _norm_paths(target_path)

    # 1. Inspect Running Object Table for exact workbook moniker (finds across multiple Excel PIDs)
    try:
        rot = pythoncom.GetRunningObjectTable()
        bind_ctx = pythoncom.CreateBindCtx(0)
        enum_monikers = rot.EnumRunning()
        while True:
            batch = enum_monikers.Next(1)
            if not batch:
                break
            moniker = batch[0]
            try:
                disp_name = moniker.GetDisplayName(bind_ctx, None)
            except Exception:
                continue
            if not disp_name:
                continue
            if _norm_paths(disp_name) & target_norms:
                obj = rot.GetObject(moniker)
                wb = win32com.client.Dispatch(obj)
                return wb
    except Exception:
        pass

    # 2. Fallback to primary GetActiveObject("Excel.Application")
    try:
        excel = win32com.client.GetActiveObject("Excel.Application")
        for wb in excel.Workbooks:
            try:
                full = str(wb.FullName)
                if _norm_paths(full) & target_norms:
                    return wb
            except Exception:
                continue
    except Exception:
        pass
    return None


def inspect_open_excel_workbook(target_path: Path) -> ExcelComState:
    """Check whether target_path is open in Excel and whether it has unsaved edits or active editing."""
    if not COM_AVAILABLE or target_path.suffix.lower() != ".xlsx":
        return ExcelComState()
    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
        wb = _find_open_workbook_com(target_path)
        if wb is None:
            return ExcelComState(is_open=False)
        try:
            saved = bool(_com_call_retry(lambda: wb.Saved))
            excel = _com_call_retry(lambda: wb.Application)
            ready = bool(_com_call_retry(lambda: getattr(excel, "Ready", True)))
            if not saved:
                return ExcelComState(
                    is_open=True,
                    has_unsaved_changes=True,
                    busy=not ready,
                    reason="Excel has unsaved changes — press Ctrl+S in Excel to sync.",
                )
            if not ready:
                return ExcelComState(
                    is_open=True,
                    has_unsaved_changes=False,
                    busy=True,
                    reason="Excel cell editor is active — waiting before refreshing.",
                )
            return ExcelComState(is_open=True, has_unsaved_changes=False, busy=False)
        except Exception as exc:
            return ExcelComState(
                is_open=True,
                has_unsaved_changes=False,
                busy=True,
                reason=f"Excel is currently busy ({exc}); retry queued.",
            )
    except Exception:
        return ExcelComState()
    finally:
        if initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def _find_header_and_cols_com(ws) -> Tuple[Optional[int], Dict[str, int]]:
    for r_num in range(1, 16):
        vals = [ws.Cells(r_num, c).Value for c in range(1, 16)]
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
            return r_num, cols
    return None, {}


def update_open_workbook_via_com(
    target_path: Path,
    *,
    rows: List[Dict[str, Any]],
    machines: List[Dict[str, Any]],
) -> Tuple[bool, str, str]:
    """
    Safely apply synced server rows in-place into an open, unmodified Excel workbook via COM.
    Returns (applied_ok, new_disk_sha256, message).
    Refuses cleanly if wb.Saved is False, Excel is busy/editing a cell, or COM is unavailable.
    """
    if not COM_AVAILABLE or target_path.suffix.lower() != ".xlsx":
        return False, "", "COM unavailable"

    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
        wb = _find_open_workbook_com(target_path)
        if wb is None:
            return False, "", "Workbook not open in Excel"

        excel = wb.Application
        if not bool(wb.Saved):
            return False, "", "Excel has unsaved changes — press Ctrl+S first."
        if not bool(getattr(excel, "Ready", True)):
            return False, "", "Excel cell editor is active; queued for next moment."
        if bool(getattr(wb, "ReadOnly", False)):
            return False, "", "Workbook is opened read-only in Excel."

        ws = None
        for idx in range(1, wb.Worksheets.Count + 1):
            cand = wb.Worksheets(idx)
            if cand.Name == "Sheet1":
                ws = cand
                break
        if ws is None:
            ws = wb.Worksheets(1)

        header_row, cols = _find_header_and_cols_com(ws)
        if header_row is None:
            return False, "", "Could not locate client 9-column headers in open workbook."

        prev_screen = bool(excel.ScreenUpdating)
        try:
            excel.ScreenUpdating = False

            first_data_row = header_row + 1
            used_last_row = max(first_data_row, int(ws.UsedRange.Row + ws.UsedRange.Rows.Count - 1))

            req_let = _col_letter(cols["required_hr"])
            comp_let = _col_letter(cols["completed_hrs"])

            # Clear stale values from old data rows cleanly while preserving cell formatting/borders
            last_to_clear = max(used_last_row, first_data_row + len(rows))
            for col_pos in cols.values():
                ws.Range(ws.Cells(first_data_row, col_pos), ws.Cells(last_to_clear, col_pos)).ClearContents()

            for idx, item in enumerate(rows, start=1):
                r_i = header_row + idx
                if idx > 1 and r_i > used_last_row:
                    # Preserve template formatting for newly appended rows
                    try:
                        ws.Rows(first_data_row).Copy()
                        ws.Rows(r_i).PasteSpecial(Paste=-4122)  # xlPasteFormats
                        excel.CutCopyMode = False
                    except Exception:
                        pass
                item_raw = str(item.get("item_no", "1") or "1").strip()
                item_val: Any = int(item_raw) if item_raw.isdigit() else item_raw
                ws.Cells(r_i, cols["sr_no"]).Value = item.get("sr_no", idx)
                ws.Cells(r_i, cols["job_order_no"]).Value = item.get("job_order_no", "")
                ws.Cells(r_i, cols["item_description"]).Value = item.get("item_description", "")
                ws.Cells(r_i, cols["item_no"]).Value = item_val
                ws.Cells(r_i, cols["required_hr"]).Value = float(item.get("required_hr", 0))
                ws.Cells(r_i, cols["completed_hrs"]).Value = float(item.get("completed_hrs", 0))
                ws.Cells(r_i, cols["balance_hrs"]).Formula = f"=MAX(0,{req_let}{r_i}-{comp_let}{r_i})"
                ws.Cells(r_i, cols["work_status"]).Value = item.get("work_status", "")
                ws.Cells(r_i, cols["machine_name"]).Value = item.get("machine_name") or ""

            # Refresh hidden _Lists worksheet & active machine dropdown
            ws_lists = None
            for idx in range(1, wb.Worksheets.Count + 1):
                if wb.Worksheets(idx).Name == "_Lists":
                    ws_lists = wb.Worksheets(idx)
                    break
            if ws_lists is None:
                ws_lists = wb.Worksheets.Add(After=wb.Worksheets(wb.Worksheets.Count))
                ws_lists.Name = "_Lists"
            ws_lists.Visible = 0  # xlSheetHidden
            ws_lists.UsedRange.ClearContents()
            ws_lists.Cells(1, 1).Value = "MachineNames"
            ws_lists.Cells(1, 2).Value = "WorkStatuses"

            m_names = [m.get("machine_name", "") for m in machines if m.get("machine_name")]
            for idx, m_name in enumerate(m_names, start=2):
                ws_lists.Cells(idx, 1).Value = m_name
            for idx, st in enumerate(VALID_WORK_STATUSES, start=2):
                ws_lists.Cells(idx, 2).Value = st

            max_val_row = max(500, header_row + len(rows) + 100)
            stat_rng = ws.Range(ws.Cells(first_data_row, cols["work_status"]), ws.Cells(max_val_row, cols["work_status"]))
            stat_rng.Validation.Delete()
            stat_rng.Validation.Add(
                Type=3,  # xlValidateList
                AlertStyle=1,
                Formula1=f"=_Lists!$B$2:$B${1 + len(VALID_WORK_STATUSES)}",
            )
            stat_rng.Validation.IgnoreBlank = True
            stat_rng.Validation.ErrorTitle = "Invalid Work Status"
            stat_rng.Validation.ErrorMessage = "Select PENDING, SCHEDULED, RUNNING, PAUSED, COMPLETED, or CANCELLED."

            mach_rng = ws.Range(ws.Cells(first_data_row, cols["machine_name"]), ws.Cells(max_val_row, cols["machine_name"]))
            mach_rng.Validation.Delete()
            if m_names:
                mach_rng.Validation.Add(
                    Type=3,
                    AlertStyle=1,
                    Formula1=f"=_Lists!$A$2:$A${1 + len(m_names)}",
                )
                mach_rng.Validation.IgnoreBlank = True
                mach_rng.Validation.ErrorTitle = "Invalid Machine Name"
                mach_rng.Validation.ErrorMessage = "Select an active machine configured in MachinaIQ."

            if not bool(_com_call_retry(lambda: getattr(excel, "Ready", True))):
                return False, "", "Excel became busy during live update."
            _com_call_retry(lambda: wb.Save())
            new_sha = compute_file_checksum(target_path)
            return True, new_sha, "Live-updated open Excel workbook cleanly."
        finally:
            try:
                excel.ScreenUpdating = prev_screen
            except Exception:
                pass
    except Exception as exc:
        return False, "", f"Excel COM update deferred ({exc})"
    finally:
        if initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass
