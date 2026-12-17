import React, { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Calendar, CheckCircle, Pencil, Plus, Trash2 } from "lucide-react";
import { apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";
import { Modal } from "../components/ui/Modal";
import type { Machine } from "../types";

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

interface ShiftCalculation {
  valid: boolean;
  error: string | null;
  grossMinutes: number;
  netMinutes: number;
  netHours: number;
}

function format12h(hhmm: string): string {
  if (!hhmm || !hhmm.includes(":")) return hhmm;
  const [hStr, mStr] = hhmm.split(":");
  const h = Number(hStr);
  if (!Number.isFinite(h)) return hhmm;
  const suffix = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${mStr} ${suffix}`;
}

function computeShiftTiming(start: string, end: string, isOvernight: boolean, breakMinutesStr: string): ShiftCalculation {
  if (!start || !end) {
    return { valid: false, error: null, grossMinutes: 0, netMinutes: 0, netHours: 0 };
  }
  const [sh, sm] = start.split(":").map(Number);
  const [eh, em] = end.split(":").map(Number);
  if (![sh, sm, eh, em].every(Number.isFinite)) {
    return { valid: false, error: "Invalid start or end time.", grossMinutes: 0, netMinutes: 0, netHours: 0 };
  }
  const startM = sh * 60 + sm;
  const endM = eh * 60 + em;
  const breakM = Number(breakMinutesStr || 0);

  if (startM === endM) {
    return {
      valid: false,
      error: "Shift start time and end time cannot be identical (0-minute duration).",
      grossMinutes: 0,
      netMinutes: 0,
      netHours: 0,
    };
  }
  if (!isOvernight && endM < startM) {
    return {
      valid: false,
      error: "End time is earlier than start time. Check AM/PM or enable 'Shift ends the following day' for overnight shifts.",
      grossMinutes: 0,
      netMinutes: 0,
      netHours: 0,
    };
  }
  if (isOvernight && endM > startM) {
    return {
      valid: false,
      error: "Overnight shift end time must be earlier than start time (crossing midnight).",
      grossMinutes: 0,
      netMinutes: 0,
      netHours: 0,
    };
  }

  const grossM = !isOvernight ? endM - startM : 1440 - startM + endM;
  if (!Number.isFinite(breakM) || breakM < 0 || breakM >= grossM) {
    return {
      valid: false,
      error: `Break duration (${Number.isFinite(breakM) ? breakM : 0}m) must be 0 or less than shift duration (${grossM}m).`,
      grossMinutes: grossM,
      netMinutes: 0,
      netHours: 0,
    };
  }
  const netM = grossM - Math.round(breakM);
  return {
    valid: true,
    error: null,
    grossMinutes: grossM,
    netMinutes: netM,
    netHours: Number((netM / 60).toFixed(2)),
  };
}

function toDatetimeLocalValue(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 16);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function CapacityCalendarPage({ planningYear }: { planningYear: number }) {
  const queryClient = useQueryClient();
  const canWrite = true;

  // Create Shift form state (kept blank initially)
  const [shiftCode, setShiftCode] = useState("");
  const [shiftName, setShiftName] = useState("");
  const [shiftStart, setShiftStart] = useState("");
  const [shiftEnd, setShiftEnd] = useState("");
  const [shiftOvernight, setShiftOvernight] = useState(false);
  const [shiftBreakMinutes, setShiftBreakMinutes] = useState("");
  const [shiftError, setShiftError] = useState<string | null>(null);

  // Edit Shift Modal state
  const [editShift, setEditShift] = useState<{
    id: number;
    code: string;
    name: string;
    start_time: string;
    end_time: string;
    is_overnight: boolean;
    break_minutes: string;
    is_active: boolean;
  } | null>(null);
  const [editShiftErr, setEditShiftErr] = useState<string | null>(null);

  // Delete Shift Confirmation Modal state
  const [deleteShiftModal, setDeleteShiftModal] = useState<{
    shift: any;
    affected: any[];
    alternatives: any[];
    action: "remove" | "reassign";
    replacementShiftId: string;
    error: string | null;
  } | null>(null);

  // Machine Shift Assignment state
  const [assignmentMachineId, setAssignmentMachineId] = useState("");
  const [assignmentShiftId, setAssignmentShiftId] = useState("");
  const [assignmentDay, setAssignmentDay] = useState("");
  const [assignmentWorking, setAssignmentWorking] = useState(true);
  const [assignmentErr, setAssignmentErr] = useState<string | null>(null);

  const [editAssignment, setEditAssignment] = useState<{
    id: number;
    machine_id: string;
    shift_id: string;
    day_of_week: string;
    is_working: boolean;
  } | null>(null);
  const [editAssignErr, setEditAssignErr] = useState<string | null>(null);

  // Holiday state
  const [holDate, setHolDate] = useState("");
  const [holName, setHolName] = useState("");
  const [holWorking, setHolWorking] = useState(false);
  const [holErr, setHolErr] = useState<string | null>(null);
  const [editHoliday, setEditHoliday] = useState<{
    id: number;
    holiday_date: string;
    name: string;
    is_working_day: boolean;
    machine_id: string;
    notes: string;
  } | null>(null);
  const [editHolErr, setEditHolErr] = useState<string | null>(null);

  // Capacity Exception state
  const [excMachineId, setExcMachineId] = useState<number>(0);
  const [excDate, setExcDate] = useState("");
  const [excType, setExcType] = useState("OVERTIME");
  const [excDeltaMins, setExcDeltaMins] = useState(120);
  const [excReason, setExcReason] = useState("");
  const [excErr, setExcErr] = useState<string | null>(null);
  const [editExc, setEditExc] = useState<{
    id: number;
    machine_id: number;
    exception_date: string;
    exception_type: string;
    delta_minutes: number;
    reason: string;
  } | null>(null);
  const [editExcErr, setEditExcErr] = useState<string | null>(null);

  // Downtime / Maintenance state
  const [dtMachineId, setDtMachineId] = useState<number>(0);
  const [dtType, setDtType] = useState("PLANNED_MAINTENANCE");
  const [dtStart, setDtStart] = useState("");
  const [dtEnd, setDtEnd] = useState("");
  const [dtReason, setDtReason] = useState("");
  const [dtErr, setDtErr] = useState<string | null>(null);
  const [editDt, setEditDt] = useState<{
    id: number;
    machine_id: number;
    downtime_type: string;
    start_at: string;
    end_at: string;
    reason: string;
    is_resolved: boolean;
  } | null>(null);
  const [editDtErr, setEditDtErr] = useState<string | null>(null);

  // Generic confirmation dialog for deleting assignments / holidays / exceptions / downtime
  const [confirmDelete, setConfirmDelete] = useState<{
    title: string;
    message: string;
    onConfirm: () => void;
  } | null>(null);

  const { data: shifts = [] } = useQuery({
    queryKey: ["shifts"],
    queryFn: () => apiFetch<any[]>("/calendar/shifts"),
  });
  const { data: machineShifts = [] } = useQuery({
    queryKey: ["machine-shifts"],
    queryFn: () => apiFetch<any[]>("/calendar/machine-shifts"),
  });
  const { data: holidays = [] } = useQuery({
    queryKey: ["holidays", planningYear],
    queryFn: () => apiFetch<any[]>(`/calendar/holidays?year=${planningYear}`),
  });
  const { data: exceptions = [] } = useQuery({
    queryKey: ["capacity-exceptions"],
    queryFn: () => apiFetch<any[]>("/calendar/exceptions"),
  });
  const { data: downtime = [] } = useQuery({
    queryKey: ["downtime"],
    queryFn: () => apiFetch<any[]>("/calendar/downtime"),
  });
  const { data: machines = [] } = useQuery({
    queryKey: ["machines"],
    queryFn: () => apiFetch<Machine[]>("/machines"),
  });

  const invalidateCalendarAndPlanning = () => {
    for (const key of [
      "shifts",
      "machine-shifts",
      "holidays",
      "capacity-exceptions",
      "downtime",
      "machines",
      "capacity-dashboard",
      "machine-capacity",
      "utilization",
      "planning",
      "gantt",
      "dashboard",
      "reports-status",
      "audit",
    ]) {
      queryClient.invalidateQueries({ queryKey: [key] });
    }
  };

  const createShiftCalc = useMemo(
    () => computeShiftTiming(shiftStart, shiftEnd, shiftOvernight, shiftBreakMinutes),
    [shiftStart, shiftEnd, shiftOvernight, shiftBreakMinutes]
  );

  const editShiftCalc = useMemo(
    () =>
      editShift
        ? computeShiftTiming(editShift.start_time, editShift.end_time, editShift.is_overnight, editShift.break_minutes)
        : null,
    [editShift]
  );

  const addShiftMut = useMutation({
    mutationFn: () => {
      if (!createShiftCalc.valid) {
        throw new Error(createShiftCalc.error || "Please enter valid shift timings.");
      }
      return apiFetch("/calendar/shifts", {
        method: "POST",
        body: JSON.stringify({
          code: shiftCode.trim(),
          name: shiftName.trim(),
          start_time: shiftStart,
          end_time: shiftEnd,
          is_overnight: shiftOvernight,
          break_minutes: Number(shiftBreakMinutes || 0),
          net_capacity_minutes: createShiftCalc.netMinutes,
        }),
      });
    },
    onSuccess: () => {
      setShiftCode("");
      setShiftName("");
      setShiftStart("");
      setShiftEnd("");
      setShiftOvernight(false);
      setShiftBreakMinutes("");
      setShiftError(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setShiftError(e?.message || "Failed to create shift"),
  });

  const updateShiftMut = useMutation({
    mutationFn: () => {
      if (!editShift || !editShiftCalc?.valid) {
        throw new Error(editShiftCalc?.error || "Please enter valid shift timings.");
      }
      return apiFetch(`/calendar/shifts/${editShift.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          code: editShift.code.trim(),
          name: editShift.name.trim(),
          start_time: editShift.start_time,
          end_time: editShift.end_time,
          is_overnight: editShift.is_overnight,
          break_minutes: Number(editShift.break_minutes || 0),
          is_active: editShift.is_active,
        }),
      });
    },
    onSuccess: () => {
      setEditShift(null);
      setEditShiftErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setEditShiftErr(e?.message || "Failed to update shift"),
  });

  const openDeleteShiftDialog = async (shift: any) => {
    try {
      const deps = await apiFetch<any>(`/calendar/shifts/${shift.id}/dependencies`);
      const alts = deps.alternative_shifts || [];
      setDeleteShiftModal({
        shift: deps.shift || shift,
        affected: deps.affected_assignments || [],
        alternatives: alts,
        action: "remove",
        replacementShiftId: alts[0]?.id ? String(alts[0].id) : "",
        error: null,
      });
    } catch (e: any) {
      setShiftError(e?.message || "Failed to inspect shift assignments");
    }
  };

  const deleteShiftMut = useMutation({
    mutationFn: () => {
      if (!deleteShiftModal) throw new Error("No shift selected");
      const qs = new URLSearchParams({
        confirm: "true",
        action: deleteShiftModal.affected.length > 0 ? deleteShiftModal.action : "remove",
      });
      if (deleteShiftModal.affected.length > 0 && deleteShiftModal.action === "reassign" && deleteShiftModal.replacementShiftId) {
        qs.set("replacement_shift_id", deleteShiftModal.replacementShiftId);
      }
      return apiFetch(`/calendar/shifts/${deleteShiftModal.shift.id}?${qs.toString()}`, { method: "DELETE" });
    },
    onSuccess: () => {
      setDeleteShiftModal(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) =>
      setDeleteShiftModal((prev) => (prev ? { ...prev, error: e?.message || "Failed to delete shift" } : null)),
  });

  const assignShiftMut = useMutation({
    mutationFn: () =>
      apiFetch("/calendar/machine-shifts", {
        method: "POST",
        body: JSON.stringify({
          machine_id: Number(assignmentMachineId),
          shift_id: Number(assignmentShiftId),
          day_of_week: Number(assignmentDay),
          is_working: assignmentWorking,
        }),
      }),
    onSuccess: () => {
      setAssignmentErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setAssignmentErr(e?.message || "Failed to assign shift"),
  });

  const updateAssignMut = useMutation({
    mutationFn: () =>
      apiFetch(`/calendar/machine-shifts/${editAssignment!.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          machine_id: Number(editAssignment!.machine_id),
          shift_id: Number(editAssignment!.shift_id),
          day_of_week: Number(editAssignment!.day_of_week),
          is_working: editAssignment!.is_working,
        }),
      }),
    onSuccess: () => {
      setEditAssignment(null);
      setEditAssignErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setEditAssignErr(e?.message || "Failed to update assignment"),
  });

  const delAssignMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/calendar/machine-shifts/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirmDelete(null);
      invalidateCalendarAndPlanning();
    },
  });

  const addHolidayMut = useMutation({
    mutationFn: () =>
      apiFetch("/calendar/holidays", {
        method: "POST",
        body: JSON.stringify({ holiday_date: holDate, name: holName, is_working_day: holWorking }),
      }),
    onSuccess: () => {
      setHolDate("");
      setHolName("");
      setHolErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setHolErr(e?.message || "Failed to save holiday"),
  });

  const updateHolidayMut = useMutation({
    mutationFn: () =>
      apiFetch(`/calendar/holidays/${editHoliday!.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          holiday_date: editHoliday!.holiday_date,
          name: editHoliday!.name,
          is_working_day: editHoliday!.is_working_day,
          machine_id: editHoliday!.machine_id ? Number(editHoliday!.machine_id) : null,
          clear_machine_id: !editHoliday!.machine_id,
          notes: editHoliday!.notes || null,
        }),
      }),
    onSuccess: () => {
      setEditHoliday(null);
      setEditHolErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setEditHolErr(e?.message || "Failed to update holiday"),
  });

  const delHolidayMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/calendar/holidays/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirmDelete(null);
      invalidateCalendarAndPlanning();
    },
  });

  const addExcMut = useMutation({
    mutationFn: () =>
      apiFetch("/calendar/exceptions", {
        method: "POST",
        body: JSON.stringify({
          machine_id: Number(excMachineId || machines[0]?.id),
          exception_date: excDate,
          exception_type: excType,
          delta_minutes: Number(excDeltaMins),
          reason: excReason,
        }),
      }),
    onSuccess: () => {
      setExcDate("");
      setExcReason("");
      setExcErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setExcErr(e?.message || "Failed to add exception"),
  });

  const updateExcMut = useMutation({
    mutationFn: () =>
      apiFetch(`/calendar/exceptions/${editExc!.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          machine_id: Number(editExc!.machine_id),
          exception_date: editExc!.exception_date,
          exception_type: editExc!.exception_type,
          delta_minutes: Number(editExc!.delta_minutes),
          reason: editExc!.reason,
        }),
      }),
    onSuccess: () => {
      setEditExc(null);
      setEditExcErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setEditExcErr(e?.message || "Failed to update exception"),
  });

  const delExcMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/calendar/exceptions/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirmDelete(null);
      invalidateCalendarAndPlanning();
    },
  });

  const addDtMut = useMutation({
    mutationFn: () =>
      apiFetch("/calendar/downtime", {
        method: "POST",
        body: JSON.stringify({
          machine_id: Number(dtMachineId || machines[0]?.id),
          downtime_type: dtType,
          start_at: dtStart,
          end_at: dtEnd,
          reason: dtReason,
        }),
      }),
    onSuccess: () => {
      setDtReason("");
      setDtErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setDtErr(e?.message || "Failed to schedule downtime"),
  });

  const updateDtMut = useMutation({
    mutationFn: () =>
      apiFetch(`/calendar/downtime/${editDt!.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          machine_id: Number(editDt!.machine_id),
          downtime_type: editDt!.downtime_type,
          start_at: editDt!.start_at,
          end_at: editDt!.end_at,
          reason: editDt!.reason,
          is_resolved: editDt!.is_resolved,
        }),
      }),
    onSuccess: () => {
      setEditDt(null);
      setEditDtErr(null);
      invalidateCalendarAndPlanning();
    },
    onError: (e: any) => setEditDtErr(e?.message || "Failed to update downtime"),
  });

  const delDtMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/calendar/downtime/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirmDelete(null);
      invalidateCalendarAndPlanning();
    },
  });

  const resolveDtMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/calendar/downtime/${id}/resolve`, { method: "POST" }),
    onSuccess: () => invalidateCalendarAndPlanning(),
  });

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold text-navy-950 dark:text-white">Capacity Calendar, Shifts & Downtime</h1>
        <p className="text-xs text-slate-500">
          Configure shifts, machine working days, holidays, special working days, capacity exceptions, and planned maintenance. Changes automatically recalculate machine capacity, future planning, and reports.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Shifts & Machine Shift Assignments */}
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 flex items-center gap-2 text-sm font-bold">
            <Calendar className="h-4 w-4 text-navy-700 dark:text-blue-400" /> Configured Shifts
          </h2>
          {canWrite && (
            <div className="mb-4 grid grid-cols-2 gap-2 text-xs">
              <input aria-label="Shift code" value={shiftCode} onChange={(e) => setShiftCode(e.target.value)} placeholder="Shift code (e.g., S1)" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input aria-label="Shift name" value={shiftName} onChange={(e) => setShiftName(e.target.value)} placeholder="Shift name" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <label className="flex items-center gap-1.5">
                Start
                <input aria-label="Shift start time" type="time" value={shiftStart} onChange={(e) => setShiftStart(e.target.value)} className="min-w-0 flex-1 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </label>
              <label className="flex items-center gap-1.5">
                End
                <input aria-label="Shift end time" type="time" value={shiftEnd} onChange={(e) => setShiftEnd(e.target.value)} className="min-w-0 flex-1 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </label>
              <input aria-label="Shift break minutes" type="number" min="0" max="480" value={shiftBreakMinutes} onChange={(e) => setShiftBreakMinutes(e.target.value)} placeholder="Break minutes (e.g., 30)" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <div className="flex items-center justify-between rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                <span className="text-slate-500">Auto Net Hours</span>
                <input
                  aria-label="Shift net hours"
                  type="number"
                  readOnly
                  value={createShiftCalc.valid ? createShiftCalc.netHours : ""}
                  placeholder="Auto"
                  className="w-16 bg-transparent text-right font-bold tabular-nums text-navy-800 outline-none dark:text-blue-300"
                />
              </div>
              <label className="col-span-2 flex items-center gap-2">
                <input type="checkbox" checked={shiftOvernight} onChange={(e) => setShiftOvernight(e.target.checked)} />
                Shift ends the following day (Overnight)
              </label>
              {shiftStart && shiftEnd && createShiftCalc.valid && (
                <div className="col-span-2 rounded bg-blue-50/70 px-2.5 py-1 text-[11px] text-navy-900 dark:bg-navy-900/50 dark:text-blue-200">
                  {format12h(shiftStart)} – {format12h(shiftEnd)}{shiftOvernight ? " (+1 day)" : ""} • Gross {(createShiftCalc.grossMinutes / 60).toFixed(2)}h − Break {Number(shiftBreakMinutes || 0)}m = <strong>{createShiftCalc.netHours}h net</strong>
                </div>
              )}
              {(createShiftCalc.error || shiftError) && (
                <div role="alert" className="col-span-2 rounded border border-red-300 bg-red-50 p-2 text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200">
                  {shiftError || createShiftCalc.error}
                </div>
              )}
              <button
                type="button"
                disabled={!shiftCode.trim() || !shiftName.trim() || !createShiftCalc.valid || addShiftMut.isPending}
                onClick={() => addShiftMut.mutate()}
                className="col-span-2 inline-flex items-center justify-center gap-1 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" /> Add Shift
              </button>
            </div>
          )}

          {/* Configured Shift List with Edit & Delete */}
          <div className="space-y-2 text-xs">
            {shifts.length === 0 ? (
              <div className="text-slate-500">No shifts configured yet. Add the shifts used at your facility.</div>
            ) : shifts.map((s) => (
              <div key={s.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 p-2.5 dark:border-slate-700">
                <div>
                  <div className="flex items-center gap-1.5 font-semibold">
                    <span>{s.name} ({s.code})</span>
                    {!s.is_active && <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] text-slate-600">Inactive</span>}
                  </div>
                  <div className="text-[11px] text-slate-500">
                    {format12h(s.start_time)} – {format12h(s.end_time)} ({s.start_time}–{s.end_time}) {s.is_overnight ? "• Overnight" : ""} • Break: {s.break_minutes}m
                    {s.assignments_count > 0 ? ` • Assigned: ${s.assignments_count}` : ""}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span className="font-bold tabular-nums text-navy-800 dark:text-blue-400">{s.net_capacity_hours}h</span>
                  <button
                    type="button"
                    aria-label={`Edit shift ${s.code}`}
                    onClick={() => {
                      setEditShiftErr(null);
                      setEditShift({
                        id: s.id,
                        code: s.code,
                        name: s.name,
                        start_time: s.start_time,
                        end_time: s.end_time,
                        is_overnight: Boolean(s.is_overnight),
                        break_minutes: String(s.break_minutes ?? 0),
                        is_active: s.is_active !== false,
                      });
                    }}
                    className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                  >
                    <Pencil className="h-3 w-3" /> Edit
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete shift ${s.code}`}
                    onClick={() => openDeleteShiftDialog(s)}
                    className="inline-flex items-center gap-1 rounded border border-red-200 px-2 py-1 text-[11px] font-medium text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950/40"
                  >
                    <Trash2 className="h-3 w-3" /> Delete
                  </button>
                </div>
              </div>
            ))}
          </div>

          {canWrite && shifts.length > 0 && machines.length > 0 && (
            <div className="mt-4 border-t border-slate-200 pt-3 dark:border-slate-700">
              <h3 className="mb-2 text-xs font-bold">Assign Shift to Machine Working Day</h3>
              <div className="grid grid-cols-2 gap-2 text-xs">
                <select aria-label="Assignment machine" value={assignmentMachineId} onChange={(e) => setAssignmentMachineId(e.target.value)} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                  <option value="">Select machine</option>
                  {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
                </select>
                <select aria-label="Assignment shift" value={assignmentShiftId} onChange={(e) => setAssignmentShiftId(e.target.value)} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                  <option value="">Select shift</option>
                  {shifts.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.net_capacity_hours}h)</option>)}
                </select>
                <select aria-label="Assignment weekday" value={assignmentDay} onChange={(e) => setAssignmentDay(e.target.value)} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                  <option value="">Select weekday</option>
                  {WEEKDAYS.map((day, index) => <option key={day} value={index}>{day}</option>)}
                </select>
                <label className="flex items-center gap-2">
                  <input type="checkbox" checked={assignmentWorking} onChange={(e) => setAssignmentWorking(e.target.checked)} />
                  Working day
                </label>
                <button
                  type="button"
                  disabled={!assignmentMachineId || !assignmentShiftId || assignmentDay === "" || assignShiftMut.isPending}
                  onClick={() => assignShiftMut.mutate()}
                  className="col-span-2 rounded bg-navy-800 py-1.5 font-semibold text-white disabled:opacity-50"
                >
                  Save Machine Shift Assignment
                </button>
              </div>
              {assignmentErr && <div role="alert" className="mt-2 rounded border border-red-300 bg-red-50 p-2 text-xs text-red-800">{assignmentErr}</div>}

              {/* Machine Shift Assignments Table / List */}
              {machineShifts.length > 0 && (
                <div className="mt-3 max-h-44 space-y-1.5 overflow-y-auto text-xs">
                  {machineShifts.map((ms) => (
                    <div key={ms.id} className="flex items-center justify-between rounded bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800">
                      <div>
                        <strong>{ms.machine_code}</strong> • {ms.day_name} • {ms.shift_code} ({ms.start_time}–{ms.end_time}){" "}
                        <span className="text-[10px] text-slate-500">({ms.is_working ? `${ms.net_capacity_hours}h Work` : "Off"})</span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          aria-label={`Edit assignment ${ms.machine_code} ${ms.day_name}`}
                          onClick={() => {
                            setEditAssignErr(null);
                            setEditAssignment({
                              id: ms.id,
                              machine_id: String(ms.machine_id),
                              shift_id: String(ms.shift_id),
                              day_of_week: String(ms.day_of_week),
                              is_working: Boolean(ms.is_working),
                            });
                          }}
                          className="rounded border border-slate-300 px-1.5 py-0.5 text-[10px] hover:bg-slate-100 dark:border-slate-700"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          aria-label={`Delete assignment ${ms.machine_code} ${ms.day_name}`}
                          onClick={() =>
                            setConfirmDelete({
                              title: "Delete Machine Shift Assignment",
                              message: `Remove shift '${ms.shift_name}' on ${ms.day_name} from ${ms.machine_code}? Capacity will recalculate automatically.`,
                              onConfirm: () => delAssignMut.mutate(ms.id),
                            })
                          }
                          className="text-red-600 hover:text-red-800"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
          {canWrite && machines.length === 0 && (
            <div className="mt-3 text-xs text-slate-500">Add a machine before assigning shifts to working days.</div>
          )}
        </div>

        {/* Holidays & Special Working Days */}
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 text-sm font-bold">Holidays & Special Working Days ({planningYear})</h2>
          {canWrite && (
            <div className="mb-3 flex flex-wrap gap-2 text-xs">
              <input type="date" aria-label="Holiday date" value={holDate} onChange={(e) => setHolDate(e.target.value)} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input aria-label="Holiday name" value={holName} onChange={(e) => setHolName(e.target.value)} placeholder="Holiday / Special Day name" className="flex-1 rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <label className="flex items-center gap-1 text-[11px]">
                <input type="checkbox" checked={holWorking} onChange={(e) => setHolWorking(e.target.checked)} />
                Special Work Day
              </label>
              <button
                type="button"
                disabled={!holDate || !holName.trim() || addHolidayMut.isPending}
                onClick={() => addHolidayMut.mutate()}
                className="inline-flex items-center gap-1 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" /> Add
              </button>
              {holErr && <div role="alert" className="w-full rounded border border-red-300 bg-red-50 p-2 text-red-800">{holErr}</div>}
            </div>
          )}
          <div className="max-h-64 space-y-1.5 overflow-y-auto text-xs">
            {holidays.length === 0 ? (
              <div className="text-slate-500">No holidays recorded for {planningYear}.</div>
            ) : (
              holidays.map((h) => (
                <div key={h.id} className="flex items-center justify-between rounded bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800">
                  <div>
                    <strong className="tabular-nums">{h.holiday_date}</strong> — {h.name}{" "}
                    <span className="text-[10px] text-slate-500">({h.is_working_day ? "Special Work Day" : "Holiday Off"})</span>
                  </div>
                  {canWrite && (
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        aria-label={`Edit holiday ${h.name}`}
                        onClick={() => {
                          setEditHolErr(null);
                          setEditHoliday({
                            id: h.id,
                            holiday_date: h.holiday_date,
                            name: h.name,
                            is_working_day: Boolean(h.is_working_day),
                            machine_id: h.machine_id ? String(h.machine_id) : "",
                            notes: h.notes || "",
                          });
                        }}
                        className="rounded border border-slate-300 px-1.5 py-0.5 text-[10px] hover:bg-slate-100 dark:border-slate-700"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete holiday ${h.name}`}
                        onClick={() =>
                          setConfirmDelete({
                            title: "Delete Holiday / Special Day",
                            message: `Delete '${h.name}' (${h.holiday_date})? Capacity and planning schedules will recalculate automatically.`,
                            onConfirm: () => delHolidayMut.mutate(h.id),
                          })
                        }
                        className="text-red-600 hover:text-red-800"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>

        {/* Capacity Exceptions */}
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 text-sm font-bold">Machine Capacity Exceptions (Overtime / Reduced)</h2>
          {canWrite && (
            <div className="mb-3 grid grid-cols-2 gap-2 text-xs">
              <select value={excMachineId || machines[0]?.id || ""} onChange={(e) => setExcMachineId(Number(e.target.value))} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
              </select>
              <input type="date" value={excDate} onChange={(e) => setExcDate(e.target.value)} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <select value={excType} onChange={(e) => setExcType(e.target.value)} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                <option value="OVERTIME">OVERTIME (+min)</option>
                <option value="REDUCED">REDUCED (-min)</option>
              </select>
              <input type="number" value={excDeltaMins} onChange={(e) => setExcDeltaMins(Number(e.target.value))} placeholder="Delta minutes" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input value={excReason} onChange={(e) => setExcReason(e.target.value)} placeholder="Exception reason..." className="col-span-2 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              {excErr && <div role="alert" className="col-span-2 rounded border border-red-300 bg-red-50 p-2 text-red-800">{excErr}</div>}
              <button
                type="button"
                disabled={!excDate || !excReason || machines.length === 0 || addExcMut.isPending}
                onClick={() => addExcMut.mutate()}
                className="col-span-2 rounded bg-navy-800 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                Add Capacity Exception
              </button>
            </div>
          )}
          <div className="max-h-48 space-y-1.5 overflow-y-auto text-xs">
            {exceptions.length === 0 ? <div className="text-slate-500">No capacity exceptions recorded.</div> : exceptions.map((e) => (
              <div key={e.id} className="flex items-start justify-between gap-2 rounded bg-slate-50 p-2 dark:bg-slate-800">
                <div>
                  <div className="font-semibold">
                    {e.machine_code || `Machine #${e.machine_id}`} • {e.exception_date} • {e.exception_type} ({e.delta_hours}h)
                  </div>
                  <div className="text-[11px] text-slate-500">{e.reason}</div>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    aria-label={`Edit exception ${e.id}`}
                    onClick={() => {
                      setEditExcErr(null);
                      setEditExc({
                        id: e.id,
                        machine_id: e.machine_id,
                        exception_date: e.exception_date,
                        exception_type: e.exception_type,
                        delta_minutes: e.delta_minutes ?? Math.round((e.delta_hours || 0) * 60),
                        reason: e.reason,
                      });
                    }}
                    className="rounded border border-slate-300 px-1.5 py-0.5 text-[10px] hover:bg-slate-100 dark:border-slate-700"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete exception ${e.id}`}
                    onClick={() =>
                      setConfirmDelete({
                        title: "Delete Capacity Exception",
                        message: `Remove ${e.exception_type} exception on ${e.exception_date}? Machine capacity and schedules will recalculate automatically.`,
                        onConfirm: () => delExcMut.mutate(e.id),
                      })
                    }
                    className="text-red-600 hover:text-red-800"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Downtime & Planned Maintenance */}
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 text-sm font-bold">Machine Breakdowns & Planned Maintenance</h2>
          {canWrite && machines.length > 0 && (
            <div className="mb-3 grid grid-cols-2 gap-2 text-xs">
              <select
                value={dtMachineId || machines[0]?.id || ""}
                onChange={(e) => setDtMachineId(Number(e.target.value))}
                className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800"
              >
                {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
              </select>
              <select
                value={dtType}
                onChange={(e) => setDtType(e.target.value)}
                className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800"
              >
                <option value="PLANNED_MAINTENANCE">Planned Maintenance</option>
                <option value="BREAKDOWN">Machine Breakdown</option>
              </select>
              <input
                type="datetime-local"
                aria-label="Downtime Start"
                value={dtStart}
                onChange={(e) => setDtStart(e.target.value)}
                className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800"
              />
              <input
                type="datetime-local"
                aria-label="Downtime End"
                value={dtEnd}
                onChange={(e) => setDtEnd(e.target.value)}
                className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800"
              />
              <input
                value={dtReason}
                onChange={(e) => setDtReason(e.target.value)}
                placeholder="Maintenance / breakdown reason..."
                className="col-span-2 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800"
              />
              {dtErr && <div role="alert" className="col-span-2 rounded border border-red-300 bg-red-50 p-2 text-red-800">{dtErr}</div>}
              <button
                type="button"
                disabled={!dtStart || !dtEnd || !dtReason.trim() || addDtMut.isPending}
                onClick={() => addDtMut.mutate()}
                className="col-span-2 rounded bg-navy-800 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
              >
                Schedule Downtime / Breakdown
              </button>
            </div>
          )}
          <div className="max-h-72 space-y-2 overflow-y-auto text-xs">
            {downtime.length === 0 ? (
              <div className="text-slate-500">No machine downtime events recorded.</div>
            ) : (
              downtime.map((d) => (
                <div key={d.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 p-2.5 dark:border-slate-700">
                  <div>
                    <div className="flex items-center gap-2 font-semibold">
                      <span>{d.machine_code || `Machine #${d.machine_id}`}</span>
                      <StatusBadge status={d.downtime_type} />
                      <span className="tabular-nums text-[11px] text-slate-500">{d.duration_hours}h</span>
                    </div>
                    <div className="mt-0.5 text-[11px] text-slate-500">{d.reason}</div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {d.is_resolved ? (
                      <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-400">
                        <CheckCircle className="h-3.5 w-3.5" /> Resolved
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => resolveDtMut.mutate(d.id)}
                        className="rounded bg-emerald-600 px-2 py-0.5 font-semibold text-white hover:bg-emerald-700"
                      >
                        Resolve
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label={`Edit downtime ${d.id}`}
                      onClick={() => {
                        setEditDtErr(null);
                        setEditDt({
                          id: d.id,
                          machine_id: d.machine_id,
                          downtime_type: d.downtime_type,
                          start_at: toDatetimeLocalValue(d.start_at),
                          end_at: toDatetimeLocalValue(d.end_at),
                          reason: d.reason,
                          is_resolved: Boolean(d.is_resolved),
                        });
                      }}
                      className="rounded border border-slate-300 px-1.5 py-0.5 text-[10px] hover:bg-slate-100 dark:border-slate-700"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      aria-label={`Delete downtime ${d.id}`}
                      onClick={() =>
                        setConfirmDelete({
                          title: "Delete Maintenance / Downtime Record",
                          message: `Delete ${d.downtime_type} record '${d.reason}'? Machine availability and future schedules will recalculate automatically.`,
                          onConfirm: () => delDtMut.mutate(d.id),
                        })
                      }
                      className="text-red-600 hover:text-red-800"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* Edit Shift Modal */}
      {editShift && (
        <Modal
          open={true}
          onClose={() => setEditShift(null)}
          title={`Edit Shift — ${editShift.code}`}
          subtitle="Modifying timings, breaks, or overnight status automatically recalculates net working hours and affected schedules."
        >
          <div className="space-y-3 text-xs">
            {(editShiftErr || editShiftCalc?.error) && (
              <div role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">
                {editShiftErr || editShiftCalc?.error}
              </div>
            )}
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block font-semibold">Shift Code *</label>
                <input value={editShift.code} onChange={(e) => setEditShift({ ...editShift, code: e.target.value })} className="w-full rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </div>
              <div>
                <label className="mb-1 block font-semibold">Shift Name *</label>
                <input value={editShift.name} onChange={(e) => setEditShift({ ...editShift, name: e.target.value })} className="w-full rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </div>
              <div>
                <label className="mb-1 block font-semibold">Start Time</label>
                <input type="time" value={editShift.start_time} onChange={(e) => setEditShift({ ...editShift, start_time: e.target.value })} className="w-full rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </div>
              <div>
                <label className="mb-1 block font-semibold">End Time</label>
                <input type="time" value={editShift.end_time} onChange={(e) => setEditShift({ ...editShift, end_time: e.target.value })} className="w-full rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </div>
              <div>
                <label className="mb-1 block font-semibold">Break Minutes</label>
                <input type="number" min="0" max="480" value={editShift.break_minutes} onChange={(e) => setEditShift({ ...editShift, break_minutes: e.target.value })} className="w-full rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </div>
              <div className="flex flex-col justify-end rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                <span className="text-[10px] text-slate-500">Auto Net Working Hours</span>
                <span className="text-sm font-bold tabular-nums text-navy-800 dark:text-blue-300">
                  {editShiftCalc?.valid ? `${editShiftCalc.netHours}h` : "Invalid"}
                </span>
              </div>
            </div>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={editShift.is_overnight} onChange={(e) => setEditShift({ ...editShift, is_overnight: e.target.checked })} />
              Shift ends the following day (Overnight)
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={editShift.is_active} onChange={(e) => setEditShift({ ...editShift, is_active: e.target.checked })} />
              Shift Active
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditShift(null)} className="rounded border px-3 py-1.5">Cancel</button>
              <button
                type="button"
                disabled={!editShift.code.trim() || !editShift.name.trim() || !editShiftCalc?.valid || updateShiftMut.isPending}
                onClick={() => updateShiftMut.mutate()}
                className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                Save Shift Changes
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* Delete Shift Confirmation Modal with Dependency Check */}
      {deleteShiftModal && (
        <Modal
          open={true}
          onClose={() => setDeleteShiftModal(null)}
          title={`Delete Shift — ${deleteShiftModal.shift.name} (${deleteShiftModal.shift.code})`}
          subtitle="Verify affected machine assignments before confirming permanent deletion."
        >
          <div className="space-y-3 text-xs">
            {deleteShiftModal.error && (
              <div role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">
                {deleteShiftModal.error}
              </div>
            )}
            {deleteShiftModal.affected.length === 0 ? (
              <div className="rounded border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-800">
                This shift has no active machine assignments. Confirm deletion to remove it and log the change in Audit Logs.
              </div>
            ) : (
              <div className="space-y-2.5">
                <div className="flex items-start gap-2 rounded border border-amber-300 bg-amber-50 p-2.5 text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                  <AlertTriangle className="h-4 w-4 shrink-0" />
                  <div>
                    <div className="font-semibold">This shift is assigned to {deleteShiftModal.affected.length} machine working-day slot(s):</div>
                    <ul className="mt-1 list-disc pl-4 text-[11px]">
                      {deleteShiftModal.affected.map((a) => (
                        <li key={a.assignment_id}>
                          <strong>{a.machine_code}</strong> ({a.machine_name}) — {a.day_name} ({a.is_working ? "Working" : "Off"})
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
                <div className="space-y-1.5 rounded border border-slate-200 p-2.5 dark:border-slate-700">
                  <label className="flex items-center gap-2 font-medium">
                    <input
                      type="radio"
                      name="shiftDelAction"
                      checked={deleteShiftModal.action === "remove"}
                      onChange={() => setDeleteShiftModal({ ...deleteShiftModal, action: "remove" })}
                    />
                    Remove these machine assignments (machines fall back to their default daily capacity)
                  </label>
                  <label className="flex items-center gap-2 font-medium">
                    <input
                      type="radio"
                      name="shiftDelAction"
                      disabled={deleteShiftModal.alternatives.length === 0}
                      checked={deleteShiftModal.action === "reassign"}
                      onChange={() => setDeleteShiftModal({ ...deleteShiftModal, action: "reassign" })}
                    />
                    Reassign these slots to another shift
                  </label>
                  {deleteShiftModal.action === "reassign" && deleteShiftModal.alternatives.length > 0 && (
                    <select
                      aria-label="Replacement shift"
                      value={deleteShiftModal.replacementShiftId}
                      onChange={(e) => setDeleteShiftModal({ ...deleteShiftModal, replacementShiftId: e.target.value })}
                      className="mt-1 w-full rounded border bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
                    >
                      {deleteShiftModal.alternatives.map((alt) => (
                        <option key={alt.id} value={alt.id}>
                          {alt.name} ({alt.code} • {alt.start_time}–{alt.end_time} • {alt.net_capacity_hours}h)
                        </option>
                      ))}
                    </select>
                  )}
                </div>
              </div>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setDeleteShiftModal(null)} className="rounded border px-3 py-1.5">Cancel</button>
              <button
                type="button"
                disabled={deleteShiftMut.isPending}
                onClick={() => deleteShiftMut.mutate()}
                className="rounded bg-red-600 px-3.5 py-1.5 font-semibold text-white hover:bg-red-700 disabled:opacity-50"
              >
                Confirm Delete Shift
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* Edit Machine Shift Assignment Modal */}
      {editAssignment && (
        <Modal open={true} onClose={() => setEditAssignment(null)} title="Edit Machine Shift Assignment">
          <div className="space-y-3 text-xs">
            {editAssignErr && <div role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{editAssignErr}</div>}
            <div className="grid grid-cols-2 gap-2">
              <select value={editAssignment.machine_id} onChange={(e) => setEditAssignment({ ...editAssignment, machine_id: e.target.value })} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
              </select>
              <select value={editAssignment.shift_id} onChange={(e) => setEditAssignment({ ...editAssignment, shift_id: e.target.value })} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                {shifts.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.net_capacity_hours}h)</option>)}
              </select>
              <select value={editAssignment.day_of_week} onChange={(e) => setEditAssignment({ ...editAssignment, day_of_week: e.target.value })} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                {WEEKDAYS.map((day, idx) => <option key={day} value={idx}>{day}</option>)}
              </select>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={editAssignment.is_working} onChange={(e) => setEditAssignment({ ...editAssignment, is_working: e.target.checked })} />
                Working day
              </label>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditAssignment(null)} className="rounded border px-3 py-1.5">Cancel</button>
              <button type="button" disabled={updateAssignMut.isPending} onClick={() => updateAssignMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">Save Assignment</button>
            </div>
          </div>
        </Modal>
      )}

      {/* Edit Holiday / Special Working Day Modal */}
      {editHoliday && (
        <Modal open={true} onClose={() => setEditHoliday(null)} title="Edit Holiday / Special Working Day">
          <div className="space-y-3 text-xs">
            {editHolErr && <div role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{editHolErr}</div>}
            <div className="grid grid-cols-2 gap-2">
              <input type="date" value={editHoliday.holiday_date} onChange={(e) => setEditHoliday({ ...editHoliday, holiday_date: e.target.value })} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input value={editHoliday.name} onChange={(e) => setEditHoliday({ ...editHoliday, name: e.target.value })} placeholder="Name" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
            </div>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={editHoliday.is_working_day} onChange={(e) => setEditHoliday({ ...editHoliday, is_working_day: e.target.checked })} />
              Special Working Day (overrides Sunday/off-day closure)
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditHoliday(null)} className="rounded border px-3 py-1.5">Cancel</button>
              <button type="button" disabled={!editHoliday.holiday_date || !editHoliday.name.trim() || updateHolidayMut.isPending} onClick={() => updateHolidayMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">Save Changes</button>
            </div>
          </div>
        </Modal>
      )}

      {/* Edit Capacity Exception Modal */}
      {editExc && (
        <Modal open={true} onClose={() => setEditExc(null)} title="Edit Capacity Exception">
          <div className="space-y-3 text-xs">
            {editExcErr && <div role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{editExcErr}</div>}
            <div className="grid grid-cols-2 gap-2">
              <select value={editExc.machine_id} onChange={(e) => setEditExc({ ...editExc, machine_id: Number(e.target.value) })} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
              </select>
              <input type="date" value={editExc.exception_date} onChange={(e) => setEditExc({ ...editExc, exception_date: e.target.value })} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <select value={editExc.exception_type} onChange={(e) => setEditExc({ ...editExc, exception_type: e.target.value })} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                <option value="OVERTIME">OVERTIME (+min)</option>
                <option value="REDUCED">REDUCED (-min)</option>
              </select>
              <input type="number" value={editExc.delta_minutes} onChange={(e) => setEditExc({ ...editExc, delta_minutes: Number(e.target.value) })} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input value={editExc.reason} onChange={(e) => setEditExc({ ...editExc, reason: e.target.value })} className="col-span-2 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditExc(null)} className="rounded border px-3 py-1.5">Cancel</button>
              <button type="button" disabled={!editExc.exception_date || !editExc.reason.trim() || updateExcMut.isPending} onClick={() => updateExcMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">Save Exception</button>
            </div>
          </div>
        </Modal>
      )}

      {/* Edit Downtime / Maintenance Modal */}
      {editDt && (
        <Modal open={true} onClose={() => setEditDt(null)} title="Edit Maintenance / Downtime Record">
          <div className="space-y-3 text-xs">
            {editDtErr && <div role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{editDtErr}</div>}
            <div className="grid grid-cols-2 gap-2">
              <select value={editDt.machine_id} onChange={(e) => setEditDt({ ...editDt, machine_id: Number(e.target.value) })} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
              </select>
              <select value={editDt.downtime_type} onChange={(e) => setEditDt({ ...editDt, downtime_type: e.target.value })} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                <option value="PLANNED_MAINTENANCE">Planned Maintenance</option>
                <option value="BREAKDOWN">Machine Breakdown</option>
              </select>
              <input type="datetime-local" value={editDt.start_at} onChange={(e) => setEditDt({ ...editDt, start_at: e.target.value })} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input type="datetime-local" value={editDt.end_at} onChange={(e) => setEditDt({ ...editDt, end_at: e.target.value })} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input value={editDt.reason} onChange={(e) => setEditDt({ ...editDt, reason: e.target.value })} className="col-span-2 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
            </div>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={editDt.is_resolved} onChange={(e) => setEditDt({ ...editDt, is_resolved: e.target.checked })} />
              Marked as Resolved
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditDt(null)} className="rounded border px-3 py-1.5">Cancel</button>
              <button type="button" disabled={!editDt.start_at || !editDt.end_at || !editDt.reason.trim() || updateDtMut.isPending} onClick={() => updateDtMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">Save Downtime</button>
            </div>
          </div>
        </Modal>
      )}

      {/* Generic Delete Confirmation Dialog */}
      {confirmDelete && (
        <Modal open={true} onClose={() => setConfirmDelete(null)} title={confirmDelete.title}>
          <div className="space-y-4 text-xs">
            <p className="text-slate-700 dark:text-slate-300">{confirmDelete.message}</p>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setConfirmDelete(null)} className="rounded border px-3 py-1.5">Cancel</button>
              <button type="button" onClick={confirmDelete.onConfirm} className="rounded bg-red-600 px-3.5 py-1.5 font-semibold text-white hover:bg-red-700">
                Confirm Delete
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
