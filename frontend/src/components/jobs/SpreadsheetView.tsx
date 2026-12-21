import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Download,
  Loader2,
  Plus,
  Redo2,
  RefreshCw,
  Save,
  Search,
  Trash2,
  Undo2,
  Upload,
} from "lucide-react";
import { apiDownload, apiFetch } from "../../services/api";
import { DeleteConfirmModal } from "../ui/DeleteConfirmModal";
import { Modal } from "../ui/Modal";

interface SheetRow {
  client_row_id: string;
  job_id: number | null;
  job_number?: string;
  base_revision: number | null;
  job_order_no: string;
  item_description: string;
  item_no: string;
  required_hr: string;
  completed_hrs: string;
  work_status: string;
  machine_name: string;
  is_urgent?: boolean;
  is_dirty?: boolean;
  is_draft?: boolean;
  force_overwrite?: boolean;
  error_msg?: string | null;
  error_col?: string | null;
  conflict_msg?: string | null;
  conflict_server_row?: any | null;
}

interface SheetMachine {
  id: number;
  machine_code: string;
  machine_name: string;
  category_id: number;
  daily_available_hours: number;
}

interface SheetResponse {
  rows: Array<{
    sr_no: number;
    job_id: number;
    job_number: string;
    job_order_no: string;
    item_description: string;
    item_no: string;
    required_hr: number;
    completed_hrs: number;
    balance_hrs: number;
    is_overrun: boolean;
    overrun_hours: number;
    work_status: string;
    machine_id: number | null;
    machine_name: string;
    sync_revision: number;
    is_urgent: boolean;
  }>;
  machines: SheetMachine[];
  valid_statuses: string[];
  editable_statuses: string[];
  total: number;
}

type EditableColKey =
  | "job_order_no"
  | "item_description"
  | "item_no"
  | "required_hr"
  | "completed_hrs"
  | "work_status"
  | "machine_name";

type ColKey = "sr_no" | EditableColKey | "balance_hrs";

const COLUMNS: Array<{ key: ColKey; label: string; defaultWidth: number; editable: boolean; align?: "right" }> = [
  { key: "sr_no", label: "Sr no", defaultWidth: 64, editable: false, align: "right" },
  { key: "job_order_no", label: "Job order no", defaultWidth: 165, editable: true },
  { key: "item_description", label: "Item description", defaultWidth: 230, editable: true },
  { key: "item_no", label: "Item no", defaultWidth: 85, editable: true },
  { key: "required_hr", label: "Required hr", defaultWidth: 112, editable: true, align: "right" },
  { key: "completed_hrs", label: "Completed hrs", defaultWidth: 124, editable: true, align: "right" },
  { key: "balance_hrs", label: "Balance Hrs", defaultWidth: 124, editable: false, align: "right" },
  { key: "work_status", label: "Work status", defaultWidth: 138, editable: true },
  { key: "machine_name", label: "Machine name", defaultWidth: 165, editable: true },
];

const EDITABLE_KEYS: EditableColKey[] = [
  "job_order_no",
  "item_description",
  "item_no",
  "required_hr",
  "completed_hrs",
  "work_status",
  "machine_name",
];

function fromServerRow(r: SheetResponse["rows"][number]): SheetRow {
  return {
    client_row_id: `db-${r.job_id}`,
    job_id: r.job_id,
    job_number: r.job_number,
    base_revision: r.sync_revision,
    job_order_no: r.job_order_no,
    item_description: r.item_description,
    item_no: r.item_no,
    required_hr: String(r.required_hr),
    completed_hrs: String(r.completed_hrs),
    work_status: r.work_status,
    machine_name: r.machine_name || "",
    is_urgent: r.is_urgent,
    is_dirty: false,
    is_draft: false,
    error_msg: null,
    error_col: null,
    conflict_msg: null,
    conflict_server_row: null,
  };
}

function calcBalance(reqStr: string, compStr: string): { bal: number; overrun: number } {
  const req = Number(reqStr);
  const comp = Number(compStr || 0);
  if (!Number.isFinite(req) || !Number.isFinite(comp)) return { bal: 0, overrun: 0 };
  const diff = req - comp;
  return {
    bal: Math.round(Math.max(0, diff) * 100) / 100,
    overrun: Math.round(Math.max(0, -diff) * 100) / 100,
  };
}

function makeDraftRow(nextSeq: number): SheetRow {
  return {
    client_row_id: `draft-${Date.now()}-${nextSeq}-${Math.random().toString(36).slice(2, 6)}`,
    job_id: null,
    base_revision: null,
    job_order_no: "",
    item_description: "",
    item_no: "1",
    required_hr: "",
    completed_hrs: "0",
    work_status: "PENDING",
    machine_name: "",
    is_dirty: false,
    is_draft: true,
  };
}

function isRowReadyToSave(r: SheetRow): boolean {
  if (!r.is_dirty) return false;
  if (r.is_draft) {
    return Boolean(r.job_order_no.trim() && r.item_description.trim() && r.required_hr.trim() !== "");
  }
  return true;
}

export function SpreadsheetView() {
  const queryClient = useQueryClient();
  const [rows, setRows] = useState<SheetRow[]>([]);
  const [undoStack, setUndoStack] = useState<SheetRow[][]>([]);
  const [redoStack, setRedoStack] = useState<SheetRow[][]>([]);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [machineFilter, setMachineFilter] = useState("");
  const [sortCol, setSortCol] = useState<ColKey | null>(null);
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");
  const [includeCancelled, setIncludeCancelled] = useState(false);

  const [colWidths, setColWidths] = useState<Record<ColKey, number>>(() => {
    const map = {} as Record<ColKey, number>;
    for (const c of COLUMNS) map[c.key] = c.defaultWidth;
    return map;
  });

  const [activeCell, setActiveCell] = useState<{ rowId: string; colIdx: number } | null>(null);
  const [anchorCell, setAnchorCell] = useState<{ rowIdx: number; colIdx: number } | null>(null);
  const [editingCell, setEditingCell] = useState<{ rowId: string; colIdx: number } | null>(null);
  const [editValue, setEditValue] = useState("");
  const [rangeEnd, setRangeEnd] = useState<{ rowIdx: number; colIdx: number } | null>(null);

  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error" | "conflict">("saved");
  const [saveMessage, setSaveMessage] = useState<string>("All changes saved");

  const [deleteTarget, setDeleteTarget] = useState<SheetRow | null>(null);
  const [deleteErr, setDeleteErr] = useState<string | null>(null);

  const [importOpen, setImportOpen] = useState(false);
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importUpdateExisting, setImportUpdateExisting] = useState(true);
  const [importPreview, setImportPreview] = useState<any | null>(null);
  const [importErr, setImportErr] = useState<string | null>(null);

  const gridRef = useRef<HTMLDivElement>(null);
  const saveTimerRef = useRef<number | null>(null);
  const savingRef = useRef(false);
  const draftCounterRef = useRef(1);
  const rowsRef = useRef<SheetRow[]>(rows);
  rowsRef.current = rows;

  const { data: sheetData, isLoading, isFetching, refetch } = useQuery({
    queryKey: ["jobs-spreadsheet", includeCancelled],
    queryFn: () =>
      apiFetch<SheetResponse>(`/jobs/spreadsheet?include_cancelled=${includeCancelled}`),
    refetchInterval: 20_000,
  });

  const machines = sheetData?.machines || [];
  const editableStatuses = sheetData?.editable_statuses || [
    "PENDING",
    "SCHEDULED",
    "PAUSED",
    "COMPLETED",
    "CANCELLED",
  ];

  // Merge fresh server rows while preserving any dirty, errored, conflicted, or draft local rows
  useEffect(() => {
    if (!sheetData) return;
    setRows((prev) => {
      if (prev.length === 0) {
        return sheetData.rows.map(fromServerRow);
      }
      const prevByJobId = new Map<number, SheetRow>();
      for (const p of prev) {
        if (p.job_id !== null) prevByJobId.set(p.job_id, p);
      }
      const next: SheetRow[] = [];
      for (const sr of sheetData.rows) {
        const local = prevByJobId.get(sr.job_id);
        if (local && (local.is_dirty || local.error_msg || local.conflict_msg)) {
          // If server moved forward while local row is dirty, flag conflict rather than silently overwriting!
          if (local.base_revision !== null && sr.sync_revision !== local.base_revision && !local.conflict_msg) {
            next.push({
              ...local,
              conflict_msg: `Updated on another screen (your rev ${local.base_revision}, server rev ${sr.sync_revision}).`,
              conflict_server_row: sr,
            });
          } else {
            next.push(local);
          }
        } else {
          next.push(fromServerRow(sr));
        }
      }
      // Preserve unsaved local draft rows
      for (const p of prev) {
        if (p.is_draft) {
          next.push(p);
        }
      }
      return next;
    });
  }, [sheetData]);

  const invalidateRelated = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ["jobs"] });
    queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
    queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
    queryClient.invalidateQueries({ queryKey: ["planning"] });
    queryClient.invalidateQueries({ queryKey: ["gantt"] });
    queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    queryClient.invalidateQueries({ queryKey: ["utilization"] });
    queryClient.invalidateQueries({ queryKey: ["capacity-calendar"] });
    queryClient.invalidateQueries({ queryKey: ["reports-status"] });
    queryClient.invalidateQueries({ queryKey: ["audit"] });
    queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
  }, [queryClient]);

  const performSave = useCallback(async (overrideRows?: SheetRow[]) => {
    if (savingRef.current) return;
    const current = overrideRows ?? rowsRef.current;
    const toSave = current.filter((r) => isRowReadyToSave(r) && (!r.conflict_msg || r.force_overwrite));
    if (toSave.length === 0) return;

    savingRef.current = true;
    setSaveState("saving");
    setSaveMessage(`Saving ${toSave.length} row(s)...`);

    try {
      const resp = await apiFetch<{
        created_count: number;
        updated_count: number;
        results: Array<{
          client_row_id: string;
          job_id: number | null;
          status: "saved" | "error" | "conflict";
          column?: string;
          message?: string;
          server_row?: SheetResponse["rows"][number] | null;
        }>;
      }>("/jobs/spreadsheet/batch-save", {
        method: "POST",
        body: JSON.stringify({
          rows: toSave.map((r) => ({
            client_row_id: r.client_row_id,
            job_id: r.job_id,
            base_revision: r.base_revision,
            force_overwrite: Boolean(r.force_overwrite),
            job_order_no: r.job_order_no,
            item_description: r.item_description,
            item_no: r.item_no || "1",
            required_hr: r.required_hr,
            completed_hrs: r.completed_hrs === "" ? "0" : r.completed_hrs,
            work_status: r.work_status,
            machine_name: r.machine_name,
          })),
        }),
      });

      const resMap = new Map(resp.results.map((item) => [item.client_row_id, item]));
      let errCount = 0;
      let conflictCount = 0;

      setRows((prev) =>
        prev.map((r) => {
          const outcome = resMap.get(r.client_row_id);
          if (!outcome) return r;
          if (outcome.status === "saved" && outcome.server_row) {
            return fromServerRow(outcome.server_row);
          }
          if (outcome.status === "conflict") {
            conflictCount += 1;
            return {
              ...r,
              force_overwrite: false,
              conflict_msg: outcome.message || "Concurrent modification detected.",
              conflict_server_row: outcome.server_row || null,
              error_msg: null,
              error_col: outcome.column || null,
            };
          }
          errCount += 1;
          return {
            ...r,
            force_overwrite: false,
            error_msg: outcome.message || "Validation failed.",
            error_col: outcome.column || null,
            conflict_msg: null,
          };
        })
      );

      if (conflictCount > 0) {
        setSaveState("conflict");
        setSaveMessage(`${conflictCount} conflict(s) detected — review highlighted row(s)`);
      } else if (errCount > 0) {
        setSaveState("error");
        setSaveMessage(`${errCount} row(s) failed to save — fix highlighted errors`);
      } else {
        setSaveState("saved");
        const ts = new Date().toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
        setSaveMessage(`Saved at ${ts}`);
      }

      if (resp.created_count > 0 || resp.updated_count > 0) {
        invalidateRelated();
        queryClient.invalidateQueries({ queryKey: ["jobs-spreadsheet"] });
      }
    } catch (e: any) {
      setSaveState("error");
      setSaveMessage(e?.message || "Network error — changes not saved yet. Click Retry.");
    } finally {
      savingRef.current = false;
    }
  }, [invalidateRelated, queryClient]);

  const scheduleAutoSave = useCallback(() => {
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    setSaveState((prev) => (prev === "conflict" ? "conflict" : "idle"));
    setSaveMessage("Unsaved changes...");
    saveTimerRef.current = window.setTimeout(() => {
      performSave();
    }, 600);
  }, [performSave]);

  const pushUndoSnapshot = useCallback((snapshot: SheetRow[]) => {
    setUndoStack((prev) => [...prev.slice(-24), snapshot]);
    setRedoStack([]);
  }, []);

  const applyCellUpdates = useCallback(
    (updates: Array<{ rowId: string; col: EditableColKey; value: string }>, autoAddDrafts?: SheetRow[]) => {
      setRows((prev) => {
        pushUndoSnapshot(prev);
        let next = [...prev];
        if (autoAddDrafts && autoAddDrafts.length > 0) {
          next = [...next, ...autoAddDrafts];
        }
        const byId = new Map<string, Array<{ col: EditableColKey; value: string }>>();
        for (const u of updates) {
          const list = byId.get(u.rowId) || [];
          list.push({ col: u.col, value: u.value });
          byId.set(u.rowId, list);
        }
        return next.map((r) => {
          const rowUpdates = byId.get(r.client_row_id);
          if (!rowUpdates) return r;
          const updated: SheetRow = {
            ...r,
            is_dirty: true,
            error_msg: null,
            error_col: null,
          };
          for (const { col, value } of rowUpdates) {
            if (r.work_status === "RUNNING" && (col === "work_status" || col === "completed_hrs")) {
              updated.error_msg = "Pause or complete RUNNING job in Operator Workspace before editing status/completed hours.";
              updated.error_col = col;
              continue;
            }
            updated[col] = value;
          }
          return updated;
        });
      });
      scheduleAutoSave();
    },
    [pushUndoSnapshot, scheduleAutoSave]
  );

  useEffect(() => {
    return () => {
      if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    };
  }, []);

  const handleUndo = useCallback(() => {
    setUndoStack((prev) => {
      if (prev.length === 0) return prev;
      const last = prev[prev.length - 1];
      setRedoStack((r) => [...r, rowsRef.current]);
      setRows(last);
      if (last.some((r) => isRowReadyToSave(r))) {
        scheduleAutoSave();
      } else {
        setSaveState("saved");
        setSaveMessage("Reverted — all changes saved");
      }
      return prev.slice(0, -1);
    });
  }, [scheduleAutoSave]);

  const handleRedo = useCallback(() => {
    setRedoStack((prev) => {
      if (prev.length === 0) return prev;
      const restored = prev[prev.length - 1];
      setUndoStack((u) => [...u, rowsRef.current]);
      setRows(restored);
      if (restored.some((r) => isRowReadyToSave(r))) {
        scheduleAutoSave();
      }
      return prev.slice(0, -1);
    });
  }, [scheduleAutoSave]);

  const displayedRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    let list = rows.filter((r) => {
      if (r.is_draft) return true;
      if (statusFilter && r.work_status !== statusFilter) return false;
      if (machineFilter) {
        if (machineFilter === "__UNASSIGNED__") {
          if (r.machine_name) return false;
        } else if (r.machine_name !== machineFilter) {
          return false;
        }
      }
      if (q) {
        const hay = `${r.job_order_no} ${r.item_description} ${r.item_no} ${r.work_status} ${r.machine_name}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (sortCol && sortCol !== "sr_no") {
      const drafts = list.filter((r) => r.is_draft);
      const saved = list.filter((r) => !r.is_draft);
      saved.sort((a, b) => {
        let va: string | number = "";
        let vb: string | number = "";
        if (sortCol === "balance_hrs") {
          va = calcBalance(a.required_hr, a.completed_hrs).bal;
          vb = calcBalance(b.required_hr, b.completed_hrs).bal;
        } else if (sortCol === "required_hr" || sortCol === "completed_hrs") {
          va = Number(a[sortCol] || 0);
          vb = Number(b[sortCol] || 0);
        } else {
          va = String(a[sortCol] || "").toLowerCase();
          vb = String(b[sortCol] || "").toLowerCase();
        }
        if (va < vb) return sortDir === "asc" ? -1 : 1;
        if (va > vb) return sortDir === "asc" ? 1 : -1;
        return 0;
      });
      list = [...saved, ...drafts];
    }
    return list;
  }, [rows, search, statusFilter, machineFilter, sortCol, sortDir]);

  const handleSort = (col: ColKey) => {
    if (col === "sr_no") return;
    if (sortCol === col) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortCol(col);
      setSortDir("asc");
    }
  };

  const addDraftRow = () => {
    const draft = makeDraftRow(draftCounterRef.current++);
    setRows((prev) => [...prev, draft]);
    setActiveCell({ rowId: draft.client_row_id, colIdx: 0 });
    setEditingCell({ rowId: draft.client_row_id, colIdx: 0 });
    setEditValue("");
  };

  const startEditing = (row: SheetRow, colIdx: number, initialValue?: string) => {
    if (editingCell && editingCell.rowId === row.client_row_id && editingCell.colIdx === colIdx && initialValue === undefined) {
      return;
    }
    const key = EDITABLE_KEYS[colIdx];
    if (!key) return;
    if (row.work_status === "RUNNING" && (key === "work_status" || key === "completed_hrs")) return;
    setActiveCell({ rowId: row.client_row_id, colIdx });
    setEditingCell({ rowId: row.client_row_id, colIdx });
    setEditValue(initialValue !== undefined ? initialValue : String(row[key] ?? ""));
  };

  const commitEdit = (move?: "down" | "right" | "left") => {
    if (!editingCell) return;
    const rowIdx = displayedRows.findIndex((r) => r.client_row_id === editingCell.rowId);
    const row = displayedRows[rowIdx];
    const key = EDITABLE_KEYS[editingCell.colIdx];
    if (row && key && String(row[key] ?? "") !== editValue) {
      applyCellUpdates([{ rowId: row.client_row_id, col: key, value: editValue }]);
    }
    setEditingCell(null);
    if (move && rowIdx >= 0) {
      if (move === "down" && rowIdx + 1 < displayedRows.length) {
        setActiveCell({ rowId: displayedRows[rowIdx + 1].client_row_id, colIdx: editingCell.colIdx });
      } else if (move === "right" && editingCell.colIdx + 1 < EDITABLE_KEYS.length) {
        setActiveCell({ rowId: row.client_row_id, colIdx: editingCell.colIdx + 1 });
      } else if (move === "left" && editingCell.colIdx > 0) {
        setActiveCell({ rowId: row.client_row_id, colIdx: editingCell.colIdx - 1 });
      }
    }
  };

  const getSelectedBounds = () => {
    if (!activeCell) return null;
    const activeRowIdx = displayedRows.findIndex((r) => r.client_row_id === activeCell.rowId);
    if (activeRowIdx < 0) return null;
    if (!anchorCell || !rangeEnd) {
      return { r1: activeRowIdx, r2: activeRowIdx, c1: activeCell.colIdx, c2: activeCell.colIdx };
    }
    return {
      r1: Math.min(anchorCell.rowIdx, rangeEnd.rowIdx),
      r2: Math.max(anchorCell.rowIdx, rangeEnd.rowIdx),
      c1: Math.min(anchorCell.colIdx, rangeEnd.colIdx),
      c2: Math.max(anchorCell.colIdx, rangeEnd.colIdx),
    };
  };

  const handleCopy = useCallback(
    (e: React.ClipboardEvent) => {
      if (editingCell) return; // let native input copy work inside editor
      const b = getSelectedBounds();
      if (!b) return;
      const lines: string[] = [];
      for (let r = b.r1; r <= b.r2; r++) {
        const row = displayedRows[r];
        if (!row) continue;
        const vals: string[] = [];
        for (let c = b.c1; c <= b.c2; c++) {
          vals.push(String(row[EDITABLE_KEYS[c]] ?? ""));
        }
        lines.push(vals.join("\t"));
      }
      e.clipboardData.setData("text/plain", lines.join("\n"));
      e.preventDefault();
    },
    [editingCell, activeCell, anchorCell, rangeEnd, displayedRows]
  );

  const handlePaste = useCallback(
    (e: React.ClipboardEvent) => {
      const text = e.clipboardData.getData("text/plain");
      if (!text) return;
      const isMultiCell = text.includes("\t") || text.includes("\n") || text.includes("\r");
      if (editingCell && !isMultiCell) return; // let native paste work for single-value text edits
      if (!activeCell) return;
      e.preventDefault();
      if (editingCell) {
        setEditingCell(null);
      }
      const startRowIdx = displayedRows.findIndex((r) => r.client_row_id === activeCell.rowId);
      if (startRowIdx < 0) return;

      const matrix = text
        .replace(/\r\n/g, "\n")
        .replace(/\r/g, "\n")
        .split("\n")
        .filter((line, idx, arr) => !(idx === arr.length - 1 && line === ""))
        .map((line) => line.split("\t"));

      const updates: Array<{ rowId: string; col: EditableColKey; value: string }> = [];
      const newDrafts: SheetRow[] = [];

      matrix.forEach((cols, rOffset) => {
        const targetIdx = startRowIdx + rOffset;
        let targetRowId: string;
        if (targetIdx < displayedRows.length) {
          targetRowId = displayedRows[targetIdx].client_row_id;
        } else {
          const extra = makeDraftRow(draftCounterRef.current++);
          newDrafts.push(extra);
          targetRowId = extra.client_row_id;
        }
        cols.forEach((val, cOffset) => {
          const colIdx = activeCell.colIdx + cOffset;
          if (colIdx < EDITABLE_KEYS.length) {
            updates.push({ rowId: targetRowId, col: EDITABLE_KEYS[colIdx], value: val.trim() });
          }
        });
      });

      if (updates.length > 0) {
        applyCellUpdates(updates, newDrafts);
      }
    },
    [editingCell, activeCell, displayedRows, applyCellUpdates]
  );

  const handleGridKeyDown = (e: React.KeyboardEvent) => {
    if (editingCell) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) handleRedo();
      else handleUndo();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
      e.preventDefault();
      handleRedo();
      return;
    }
    if (!activeCell) return;
    const rIdx = displayedRows.findIndex((r) => r.client_row_id === activeCell.rowId);
    if (rIdx < 0) return;

    if (e.key === "ArrowDown") {
      e.preventDefault();
      const nextR = Math.min(displayedRows.length - 1, rIdx + 1);
      setActiveCell({ rowId: displayedRows[nextR].client_row_id, colIdx: activeCell.colIdx });
      if (e.shiftKey) setRangeEnd({ rowIdx: nextR, colIdx: activeCell.colIdx });
      else {
        setAnchorCell({ rowIdx: nextR, colIdx: activeCell.colIdx });
        setRangeEnd(null);
      }
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      const nextR = Math.max(0, rIdx - 1);
      setActiveCell({ rowId: displayedRows[nextR].client_row_id, colIdx: activeCell.colIdx });
      if (e.shiftKey) setRangeEnd({ rowIdx: nextR, colIdx: activeCell.colIdx });
      else {
        setAnchorCell({ rowIdx: nextR, colIdx: activeCell.colIdx });
        setRangeEnd(null);
      }
    } else if (e.key === "ArrowRight" || (e.key === "Tab" && !e.shiftKey)) {
      e.preventDefault();
      const nextC = Math.min(EDITABLE_KEYS.length - 1, activeCell.colIdx + 1);
      setActiveCell({ rowId: activeCell.rowId, colIdx: nextC });
      setAnchorCell({ rowIdx: rIdx, colIdx: nextC });
      setRangeEnd(null);
    } else if (e.key === "ArrowLeft" || (e.key === "Tab" && e.shiftKey)) {
      e.preventDefault();
      const nextC = Math.max(0, activeCell.colIdx - 1);
      setActiveCell({ rowId: activeCell.rowId, colIdx: nextC });
      setAnchorCell({ rowIdx: rIdx, colIdx: nextC });
      setRangeEnd(null);
    } else if (e.key === "Enter" || e.key === "F2") {
      e.preventDefault();
      startEditing(displayedRows[rIdx], activeCell.colIdx);
    } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      startEditing(displayedRows[rIdx], activeCell.colIdx, e.key);
    }
  };

  // Column resizing drag
  const beginResize = (colKey: ColKey, e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    const startX = e.clientX;
    const startW = colWidths[colKey];
    const onMove = (ev: MouseEvent) => {
      const nextW = Math.max(56, Math.min(480, startW + (ev.clientX - startX)));
      setColWidths((prev) => ({ ...prev, [colKey]: nextW }));
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const deleteMut = useMutation({
    mutationFn: (row: SheetRow) => apiFetch(`/jobs/${row.job_id}?reason=Deleted+from+Spreadsheet+View`, { method: "DELETE" }),
    onSuccess: (_res, row) => {
      setDeleteTarget(null);
      setDeleteErr(null);
      setRows((prev) => prev.filter((r) => r.client_row_id !== row.client_row_id));
      invalidateRelated();
      queryClient.invalidateQueries({ queryKey: ["jobs-spreadsheet"] });
      setSaveState("saved");
      setSaveMessage(`Deleted ${row.job_order_no}`);
    },
    onError: (e: any) => setDeleteErr(e?.message || "Failed to delete job"),
  });

  const handleRequestDelete = (row: SheetRow) => {
    if (row.is_draft) {
      setRows((prev) => prev.filter((r) => r.client_row_id !== row.client_row_id));
      return;
    }
    setDeleteErr(null);
    setDeleteTarget(row);
  };

  const resolveConflictReload = (rowId: string, serverRow: any) => {
    setRows((prev) =>
      prev.map((r) => (r.client_row_id === rowId && serverRow ? fromServerRow(serverRow) : r))
    );
    setSaveState("saved");
    setSaveMessage("Reloaded latest server version");
    refetch();
  };

  const resolveConflictOverwrite = (rowId: string) => {
    const nextRows = rowsRef.current.map((r) =>
      r.client_row_id === rowId ? { ...r, is_dirty: true, force_overwrite: true } : r
    );
    setRows(nextRows);
    performSave(nextRows);
  };

  const importMut = useMutation({
    mutationFn: async (commit: boolean) => {
      if (!importFile) throw new Error("Choose an .xlsx or .csv file first.");
      const fd = new FormData();
      fd.append("file", importFile);
      if (commit) fd.append("update_existing", String(importUpdateExisting));
      return apiFetch<any>(commit ? "/imports/commit" : "/imports/preview", {
        method: "POST",
        body: fd,
      });
    },
    onSuccess: (res) => {
      setImportErr(null);
      setImportPreview(res);
      if (!res.is_dry_run) {
        invalidateRelated();
        queryClient.invalidateQueries({ queryKey: ["jobs-spreadsheet"] });
      }
    },
    onError: (e: any) => setImportErr(e?.message || "Import failed"),
  });

  const bounds = getSelectedBounds();
  const dirtyCount = rows.filter((r) => r.is_dirty).length;
  const errorRows = rows.filter((r) => r.error_msg);
  const conflictRows = rows.filter((r) => r.conflict_msg);

  const effectiveSaveState: "idle" | "saving" | "saved" | "error" | "conflict" =
    saveState === "saving"
      ? "saving"
      : conflictRows.length > 0
      ? "conflict"
      : errorRows.length > 0 || saveState === "error"
      ? "error"
      : saveState === "idle" || dirtyCount > 0
      ? "idle"
      : "saved";
  const effectiveSaveMessage =
    effectiveSaveState === "saving"
      ? saveMessage
      : effectiveSaveState === "conflict"
      ? `${conflictRows.length} conflict(s) detected — review highlighted row(s)`
      : effectiveSaveState === "error"
      ? errorRows.length > 0
        ? `${errorRows.length} row(s) have validation errors — not saved`
        : saveMessage
      : effectiveSaveState === "idle"
      ? "Unsaved changes..."
      : saveMessage;

  return (
    <div className="space-y-3">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white p-2.5 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={addDraftRow}
            className="inline-flex items-center gap-1 rounded bg-navy-800 px-2.5 py-1.5 font-semibold text-white hover:bg-navy-700"
          >
            <Plus className="h-3.5 w-3.5" /> Add Row
          </button>
          <button
            type="button"
            disabled={undoStack.length === 0}
            onClick={handleUndo}
            title="Undo (Ctrl+Z)"
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1.5 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700"
          >
            <Undo2 className="h-3.5 w-3.5" /> Undo
          </button>
          <button
            type="button"
            disabled={redoStack.length === 0}
            onClick={handleRedo}
            title="Redo (Ctrl+Y)"
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1.5 hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700"
          >
            <Redo2 className="h-3.5 w-3.5" /> Redo
          </button>
          <button
            type="button"
            onClick={() => performSave()}
            disabled={dirtyCount === 0 && saveState !== "error"}
            className="inline-flex items-center gap-1 rounded border border-emerald-600 px-2.5 py-1.5 font-semibold text-emerald-700 hover:bg-emerald-50 disabled:opacity-40 dark:text-emerald-300"
          >
            <Save className="h-3.5 w-3.5" /> {saveState === "error" ? "Retry Save" : "Save Now"}
          </button>
          <button
            type="button"
            onClick={() => {
              setImportOpen(true);
              setImportPreview(null);
              setImportErr(null);
            }}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1.5 font-medium hover:bg-slate-100 dark:border-slate-700"
          >
            <Upload className="h-3.5 w-3.5" /> Import Excel/CSV
          </button>
          <button
            type="button"
            onClick={() => apiDownload("/jobs/spreadsheet/export?format=xlsx", "MachinaIQ_Master_Schedule.xlsx")}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1.5 font-medium hover:bg-slate-100 dark:border-slate-700"
          >
            <Download className="h-3.5 w-3.5" /> Export XLSX
          </button>
          <button
            type="button"
            onClick={() => apiDownload("/jobs/spreadsheet/export?format=csv", "MachinaIQ_Master_Schedule.csv")}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1.5 font-medium hover:bg-slate-100 dark:border-slate-700"
          >
            <Download className="h-3.5 w-3.5" /> Export CSV
          </button>
        </div>

        {/* Auto-save indicator pill */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => refetch()}
            title="Refresh from database"
            className="rounded border border-slate-300 p-1.5 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />
          </button>
          <div
            data-testid="spreadsheet-save-status"
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold ${
              effectiveSaveState === "saving"
                ? "border-blue-300 bg-blue-50 text-blue-800 dark:border-blue-800 dark:bg-blue-950/40 dark:text-blue-300"
                : effectiveSaveState === "error"
                ? "border-red-300 bg-red-50 text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-300"
                : effectiveSaveState === "conflict"
                ? "border-amber-400 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-300"
                : effectiveSaveState === "idle"
                ? "border-slate-300 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                : "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300"
            }`}
          >
            {effectiveSaveState === "saving" && <Loader2 className="h-3 w-3 animate-spin" />}
            {effectiveSaveState === "saved" && <CheckCircle2 className="h-3 w-3" />}
            {(effectiveSaveState === "error" || effectiveSaveState === "conflict") && <AlertTriangle className="h-3 w-3" />}
            <span>{effectiveSaveMessage}</span>
          </div>
        </div>
      </div>

      {/* Filters Row */}
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white p-2 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="relative min-w-[210px] flex-1">
          <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search job order, description, item no, machine..."
            className="w-full rounded border border-slate-300 py-1.5 pl-8 pr-2.5 dark:border-slate-700 dark:bg-slate-800"
          />
        </div>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
        >
          <option value="">All Statuses</option>
          {["PENDING", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED", "CANCELLED"].map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
        <select
          value={machineFilter}
          onChange={(e) => setMachineFilter(e.target.value)}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
        >
          <option value="">All Machines</option>
          <option value="__UNASSIGNED__">Unassigned</option>
          {machines.map((m) => (
            <option key={m.id} value={m.machine_name}>{m.machine_name}</option>
          ))}
        </select>
        <label className="inline-flex items-center gap-1.5 px-1 text-[11px] text-slate-600 dark:text-slate-300">
          <input
            type="checkbox"
            checked={includeCancelled}
            onChange={(e) => setIncludeCancelled(e.target.checked)}
          />
          Show cancelled
        </label>
        <span className="text-[11px] text-slate-500">
          Tip: Click cell to select, double-click or type to edit, Tab/Enter/Arrows navigate, Ctrl+C/V copy/paste cells
        </span>
      </div>

      {/* Inline error / conflict alerts */}
      {(errorRows.length > 0 || conflictRows.length > 0) && (
        <div className="space-y-2">
          {errorRows.map((er) => (
            <div key={`err-${er.client_row_id}`} className="flex flex-wrap items-center justify-between gap-2 rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
              <span>
                <strong>{er.job_order_no || "Draft row"}:</strong> {er.error_msg}
              </span>
              <button type="button" onClick={() => performSave()} className="rounded border border-red-400 px-2 py-0.5 text-[11px] font-semibold hover:bg-red-100">
                Retry
              </button>
            </div>
          ))}
          {conflictRows.map((cr) => (
            <div key={`cf-${cr.client_row_id}`} className="flex flex-wrap items-center justify-between gap-2 rounded border border-amber-400 bg-amber-50 px-3 py-2 text-xs text-amber-950 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
              <span>
                <strong>Conflict — {cr.job_order_no} (Item {cr.item_no}):</strong> {cr.conflict_msg}
                {cr.conflict_server_row && (
                  <span className="ml-1 font-normal">
                    (Server: {cr.conflict_server_row.required_hr}h req, {cr.conflict_server_row.completed_hrs}h done, {cr.conflict_server_row.work_status}, {cr.conflict_server_row.machine_name || "Unassigned"})
                  </span>
                )}
              </span>
              <div className="flex gap-1.5">
                {cr.conflict_server_row && (
                  <button
                    type="button"
                    onClick={() => resolveConflictReload(cr.client_row_id, cr.conflict_server_row)}
                    className="rounded border border-slate-400 bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-800 hover:bg-slate-100"
                  >
                    Use Server Version
                  </button>
                )}
                {cr.conflict_server_row?.work_status !== "RUNNING" && (
                  <button
                    type="button"
                    onClick={() => resolveConflictOverwrite(cr.client_row_id)}
                    className="rounded bg-amber-700 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-amber-800"
                  >
                    Keep My Edit
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Spreadsheet Grid */}
      <div
        ref={gridRef}
        tabIndex={0}
        onKeyDown={handleGridKeyDown}
        onCopy={handleCopy}
        onPaste={handlePaste}
        className="max-h-[62vh] overflow-auto rounded-lg border border-slate-300 bg-white outline-none focus:ring-2 focus:ring-navy-600/30 dark:border-slate-700 dark:bg-slate-900"
        data-testid="spreadsheet-grid"
      >
        <table className="w-max min-w-full border-collapse text-xs">
          <thead className="sticky top-0 z-20 bg-slate-100 text-[11px] font-bold uppercase text-slate-700 shadow-sm dark:bg-slate-800 dark:text-slate-200">
            <tr>
              {COLUMNS.map((col) => (
                <th
                  key={col.key}
                  style={{ width: colWidths[col.key], minWidth: colWidths[col.key] }}
                  className={`select-none border-b border-r border-slate-300 px-2.5 py-2 text-left dark:border-slate-700 ${
                    col.key === "sr_no"
                      ? "sticky left-0 z-30 bg-slate-100 dark:bg-slate-800"
                      : "relative"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => handleSort(col.key)}
                    className={`flex w-full items-center gap-1 ${col.align === "right" ? "justify-end" : "justify-between"}`}
                  >
                    <span className="truncate">{col.label}</span>
                    {sortCol === col.key && (sortDir === "asc" ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                  </button>
                  <div
                    onMouseDown={(e) => beginResize(col.key, e)}
                    className="absolute right-0 top-0 h-full w-1.5 cursor-col-resize hover:bg-blue-400/70"
                    title="Drag to resize column"
                  />
                </th>
              ))}
              <th className="w-12 border-b border-slate-300 px-2 py-2 text-center dark:border-slate-700">Del</th>
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr>
                <td colSpan={10} className="p-6 text-center text-slate-500">
                  Loading spreadsheet from database...
                </td>
              </tr>
            ) : displayedRows.length === 0 ? (
              <tr>
                <td colSpan={10} className="p-6 text-center text-slate-500">
                  No tool jobs yet. Click <strong>Add Row</strong> or <strong>Import Excel/CSV</strong> to start.
                </td>
              </tr>
            ) : (
              displayedRows.map((row, rowIdx) => {
                const { bal, overrun } = calcBalance(row.required_hr, row.completed_hrs);
                const rowTone = row.conflict_msg
                  ? "bg-amber-50/80 dark:bg-amber-950/30"
                  : row.error_msg
                  ? "bg-red-50/70 dark:bg-red-950/30"
                  : row.is_dirty
                  ? "bg-blue-50/40 dark:bg-blue-950/20"
                  : "";

                return (
                  <tr key={row.client_row_id} className={`border-b border-slate-200 dark:border-slate-800 ${rowTone}`}>
                    {/* 1. Sr no */}
                    <td className="sticky left-0 z-10 border-r border-slate-200 bg-slate-50 px-2.5 py-1.5 text-right font-mono text-[11px] text-slate-500 dark:border-slate-800 dark:bg-slate-800">
                      {rowIdx + 1}
                    </td>

                    {/* 2..9. Columns matching exact client 9-column format */}
                    {COLUMNS.slice(1).map((col) => {
                      if (col.key === "balance_hrs") {
                        return (
                          <td
                            key="balance_hrs"
                            className="border-r border-slate-200 bg-slate-50/60 px-2.5 py-1.5 text-right font-mono font-semibold tabular-nums dark:border-slate-800 dark:bg-slate-800/30"
                          >
                            <span>{bal}</span>
                            {overrun > 0 && (
                              <span className="ml-1 rounded bg-red-100 px-1 py-0.5 text-[10px] font-semibold text-red-700 dark:bg-red-950/60 dark:text-red-300">
                                +{overrun}
                              </span>
                            )}
                          </td>
                        );
                      }

                      const edIdx = EDITABLE_KEYS.indexOf(col.key as EditableColKey);
                      const isActive = activeCell?.rowId === row.client_row_id && activeCell.colIdx === edIdx;
                      const isEditing = editingCell?.rowId === row.client_row_id && editingCell.colIdx === edIdx;
                      const inRange = Boolean(
                        bounds &&
                          rowIdx >= bounds.r1 &&
                          rowIdx <= bounds.r2 &&
                          edIdx >= bounds.c1 &&
                          edIdx <= bounds.c2
                      );
                      const hasColErr = row.error_col === col.key;
                      const isRunningLocked =
                        row.work_status === "RUNNING" && (col.key === "work_status" || col.key === "completed_hrs");
                      const cellVal = row[col.key as EditableColKey];

                      return (
                        <td
                          key={col.key}
                          onClick={(e) => {
                            if (editingCell && (editingCell.rowId !== row.client_row_id || editingCell.colIdx !== edIdx)) {
                              commitEdit();
                            }
                            setActiveCell({ rowId: row.client_row_id, colIdx: edIdx });
                            if (e.shiftKey && anchorCell) {
                              setRangeEnd({ rowIdx, colIdx: edIdx });
                            } else {
                              setAnchorCell({ rowIdx, colIdx: edIdx });
                              setRangeEnd(null);
                            }
                          }}
                          onDoubleClick={() => startEditing(row, edIdx)}
                          className={`relative border-r border-slate-200 px-0 py-0 dark:border-slate-800 ${
                            hasColErr ? "ring-2 ring-inset ring-red-500" : isActive ? "ring-2 ring-inset ring-blue-600" : inRange ? "bg-blue-100/50 dark:bg-blue-900/30" : ""
                          } ${isRunningLocked ? "bg-amber-50/40 dark:bg-amber-950/20" : ""}`}
                          title={
                            isRunningLocked
                              ? "RUNNING timer active — pause or complete in Operator Workspace"
                              : hasColErr
                              ? row.error_msg || undefined
                              : undefined
                          }
                        >
                          {isEditing ? (
                            col.key === "work_status" ? (
                              <select
                                autoFocus
                                value={editValue}
                                onChange={(e) => {
                                  const nextVal = e.target.value;
                                  setEditValue(nextVal);
                                  applyCellUpdates([{ rowId: row.client_row_id, col: "work_status", value: nextVal }]);
                                  setEditingCell(null);
                                }}
                                onBlur={() => commitEdit()}
                                onKeyDown={(e) => {
                                  if (e.key === "Escape") setEditingCell(null);
                                  else if (e.key === "Tab") {
                                    e.preventDefault();
                                    commitEdit(e.shiftKey ? "left" : "right");
                                  }
                                }}
                                className="h-8 w-full bg-white px-2 text-xs outline-none dark:bg-slate-900"
                              >
                                {editableStatuses.map((s) => (
                                  <option key={s} value={s}>{s}</option>
                                ))}
                              </select>
                            ) : col.key === "machine_name" ? (
                              <select
                                autoFocus
                                value={editValue}
                                onChange={(e) => {
                                  const nextVal = e.target.value;
                                  setEditValue(nextVal);
                                  applyCellUpdates([{ rowId: row.client_row_id, col: "machine_name", value: nextVal }]);
                                  setEditingCell(null);
                                }}
                                onBlur={() => commitEdit()}
                                onKeyDown={(e) => {
                                  if (e.key === "Escape") setEditingCell(null);
                                  else if (e.key === "Tab") {
                                    e.preventDefault();
                                    commitEdit(e.shiftKey ? "left" : "right");
                                  }
                                }}
                                className="h-8 w-full bg-white px-2 text-xs outline-none dark:bg-slate-900"
                              >
                                <option value="">Unassigned</option>
                                {machines.map((m) => (
                                  <option key={m.id} value={m.machine_name}>
                                    {m.machine_name} ({m.machine_code})
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <input
                                autoFocus
                                type={col.key === "required_hr" || col.key === "completed_hrs" ? "number" : "text"}
                                step={col.key === "required_hr" || col.key === "completed_hrs" ? "0.25" : undefined}
                                value={editValue}
                                onChange={(e) => setEditValue(e.target.value)}
                                onBlur={() => commitEdit()}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.preventDefault();
                                    commitEdit("down");
                                  } else if (e.key === "Tab") {
                                    e.preventDefault();
                                    commitEdit(e.shiftKey ? "left" : "right");
                                  } else if (e.key === "Escape") {
                                    e.preventDefault();
                                    setEditingCell(null);
                                  }
                                }}
                                className={`h-8 w-full bg-white px-2 text-xs outline-none dark:bg-slate-900 ${col.align === "right" ? "text-right font-mono" : ""}`}
                              />
                            )
                          ) : (
                            <div
                              className={`flex h-8 items-center truncate px-2.5 ${col.align === "right" ? "justify-end font-mono tabular-nums" : ""} ${
                                col.key === "work_status" && cellVal === "RUNNING"
                                  ? "font-bold text-emerald-700 dark:text-emerald-300"
                                  : col.key === "work_status" && cellVal === "COMPLETED"
                                  ? "font-semibold text-teal-700 dark:text-teal-300"
                                  : ""
                              }`}
                            >
                              {cellVal || (col.key === "machine_name" ? <span className="text-slate-400">—</span> : "")}
                            </div>
                          )}
                        </td>
                      );
                    })}

                    {/* Delete button */}
                    <td className="px-1.5 py-1 text-center">
                      <button
                        type="button"
                        onClick={() => handleRequestDelete(row)}
                        aria-label={`Delete row ${row.job_order_no || rowIdx + 1}`}
                        title={row.work_status === "RUNNING" ? "Pause/complete RUNNING job before deleting" : "Delete row"}
                        className="rounded p-1 text-red-600 hover:bg-red-50 dark:hover:bg-red-950/40"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {/* Delete Confirmation Modal */}
      <DeleteConfirmModal
        open={Boolean(deleteTarget)}
        onClose={() => { setDeleteTarget(null); setDeleteErr(null); }}
        onConfirm={() => deleteTarget && deleteMut.mutate(deleteTarget)}
        entityType="Tool Job"
        entityLabel={deleteTarget ? `${deleteTarget.job_order_no} (Item ${deleteTarget.item_no})` : ""}
        consequences={
          deleteTarget?.work_status === "RUNNING"
            ? "This job is currently RUNNING with an active timer. Pause or complete it in Operator Workspace before deleting."
            : "Unused jobs are permanently deleted. Jobs with completed hours or execution history are safely archived so audit records stay intact."
        }
        errorMessage={deleteErr}
        isPending={deleteMut.isPending}
        disabled={deleteTarget?.work_status === "RUNNING"}
      />

      {/* Import Excel/CSV Modal */}
      <Modal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        title="Import Excel or CSV into Spreadsheet View"
        subtitle="Preview and validate records before writing directly to MachinaIQ database."
        maxWidthClass="max-w-2xl"
      >
        <div className="space-y-3 text-xs">
          {importErr && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{importErr}</div>}
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="file"
              accept=".xlsx,.csv"
              onChange={(e) => {
                setImportFile(e.target.files?.[0] || null);
                setImportPreview(null);
                setImportErr(null);
              }}
              className="rounded border border-slate-300 p-1.5 dark:border-slate-700"
            />
            <label className="inline-flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={importUpdateExisting}
                onChange={(e) => setImportUpdateExisting(e.target.checked)}
              />
              Update matching existing jobs
            </label>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={!importFile || importMut.isPending}
              onClick={() => importMut.mutate(false)}
              className="rounded border border-navy-700 px-3 py-1.5 font-semibold text-navy-800 hover:bg-navy-50 disabled:opacity-50"
            >
              Preview &amp; Validate
            </button>
            <button
              type="button"
              disabled={!importFile || importMut.isPending || !importPreview || !importPreview.is_dry_run || !(importPreview.valid_rows > 0)}
              onClick={() => importMut.mutate(true)}
              className="rounded bg-navy-800 px-3 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
            >
              Commit Import
            </button>
          </div>

          {importPreview && (
            <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-800/50">
              <div className="flex flex-wrap gap-4">
                <span>Mode: <strong>{importPreview.is_dry_run ? "PREVIEW" : "IMPORTED"}</strong></span>
                <span className="text-emerald-700">Valid: <strong>{importPreview.valid_rows}</strong></span>
                <span className="text-red-700">Errors: <strong>{importPreview.error_rows}</strong></span>
                {!importPreview.is_dry_run && (
                  <span>Created: <strong>{importPreview.created_jobs_count}</strong> • Updated: <strong>{importPreview.updated_jobs_count}</strong></span>
                )}
              </div>
              {importPreview.errors?.length > 0 && (
                <div className="max-h-40 overflow-y-auto rounded border border-red-200 bg-red-50 p-2 text-red-900">
                  {importPreview.errors.map((er: any, idx: number) => (
                    <div key={idx}>Row {er.row_number} ({er.column_name}): {er.message}</div>
                  ))}
                </div>
              )}
              {!importPreview.is_dry_run && (
                <button
                  type="button"
                  onClick={() => setImportOpen(false)}
                  className="rounded bg-emerald-700 px-3 py-1 font-semibold text-white hover:bg-emerald-800"
                >
                  Done — View in Spreadsheet
                </button>
              )}
            </div>
          )}
        </div>
      </Modal>
    </div>
  );
}
