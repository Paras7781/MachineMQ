import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Calendar, CheckCircle, Plus, Trash2 } from "lucide-react";
import { apiFetch } from "../services/api";
import { useAuth } from "../hooks/useAuth";
import { StatusBadge } from "../components/ui/Badges";
import type { Machine } from "../types";

export function CapacityCalendarPage({ planningYear }: { planningYear: number }) {
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();
  const canWrite = hasPermission("calendar:write");

  const [holDate, setHolDate] = useState("");
  const [holName, setHolName] = useState("");
  const [holWorking, setHolWorking] = useState(false);
  const [shiftCode, setShiftCode] = useState("");
  const [shiftName, setShiftName] = useState("");
  const [shiftStart, setShiftStart] = useState("");
  const [shiftEnd, setShiftEnd] = useState("");
  const [shiftOvernight, setShiftOvernight] = useState(false);
  const [shiftBreakMinutes, setShiftBreakMinutes] = useState("");
  const [shiftCapacityHours, setShiftCapacityHours] = useState("");
  const [shiftError, setShiftError] = useState<string | null>(null);
  const [assignmentMachineId, setAssignmentMachineId] = useState("");
  const [assignmentShiftId, setAssignmentShiftId] = useState("");
  const [assignmentDay, setAssignmentDay] = useState("");
  const [assignmentWorking, setAssignmentWorking] = useState(true);

  const [excMachineId, setExcMachineId] = useState<number>(1);
  const [excDate, setExcDate] = useState("");
  const [excType, setExcType] = useState("OVERTIME");
  const [excDeltaMins, setExcDeltaMins] = useState(120);
  const [excReason, setExcReason] = useState("");

  const [dtMachineId, setDtMachineId] = useState<number>(0);
  const [dtType, setDtType] = useState("PLANNED_MAINTENANCE");
  const [dtStart, setDtStart] = useState("");
  const [dtEnd, setDtEnd] = useState("");
  const [dtReason, setDtReason] = useState("");

  const { data: shifts = [] } = useQuery({
    queryKey: ["shifts"],
    queryFn: () => apiFetch<any[]>("/calendar/shifts"),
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

  const addShiftMut = useMutation({
    mutationFn: () =>
      apiFetch("/calendar/shifts", {
        method: "POST",
        body: JSON.stringify({
          code: shiftCode.trim(),
          name: shiftName.trim(),
          start_time: shiftStart,
          end_time: shiftEnd,
          is_overnight: shiftOvernight,
          break_minutes: Number(shiftBreakMinutes || 0),
          net_capacity_minutes: Math.round(Number(shiftCapacityHours) * 60),
        }),
      }),
    onSuccess: () => {
      setShiftCode("");
      setShiftName("");
      setShiftStart("");
      setShiftEnd("");
      setShiftOvernight(false);
      setShiftBreakMinutes("");
      setShiftCapacityHours("");
      setShiftError(null);
      queryClient.invalidateQueries({ queryKey: ["shifts"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
    },
    onError: (e: any) => setShiftError(e?.message || "Failed to create shift"),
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
      setShiftError(null);
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["utilization"] });
      queryClient.invalidateQueries({ queryKey: ["planning"] });
    },
    onError: (e: any) => setShiftError(e?.message || "Failed to assign shift"),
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
      queryClient.invalidateQueries({ queryKey: ["holidays"] });
    },
  });

  const delHolidayMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/calendar/holidays/${id}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["holidays"] }),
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
      queryClient.invalidateQueries({ queryKey: ["capacity-exceptions"] });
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
      queryClient.invalidateQueries({ queryKey: ["downtime"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["utilization"] });
      queryClient.invalidateQueries({ queryKey: ["planning"] });
      queryClient.invalidateQueries({ queryKey: ["machines"] });
    },
  });

  const resolveDtMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/calendar/downtime/${id}/resolve`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries(),
  });

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold text-navy-950 dark:text-white">Capacity Calendar, Shifts & Downtime</h1>
        <p className="text-xs text-slate-500">
          Configure your actual shifts, machine working days, holidays, exceptions, and downtime.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Shifts */}
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 flex items-center gap-2 text-sm font-bold">
            <Calendar className="h-4 w-4 text-navy-700 dark:text-blue-400" /> Configured Shifts
          </h2>
          {canWrite && (
            <div className="mb-4 grid grid-cols-2 gap-2 text-xs">
              <input aria-label="Shift code" value={shiftCode} onChange={(e) => setShiftCode(e.target.value)} placeholder="Shift code" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input aria-label="Shift name" value={shiftName} onChange={(e) => setShiftName(e.target.value)} placeholder="Shift name" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <label className="flex items-center gap-1.5">
                Start time
                <input aria-label="Shift start time" type="time" value={shiftStart} onChange={(e) => setShiftStart(e.target.value)} className="min-w-0 flex-1 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </label>
              <label className="flex items-center gap-1.5">
                End time
                <input aria-label="Shift end time" type="time" value={shiftEnd} onChange={(e) => setShiftEnd(e.target.value)} className="min-w-0 flex-1 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              </label>
              <input aria-label="Shift break minutes" type="number" min="0" max="480" value={shiftBreakMinutes} onChange={(e) => setShiftBreakMinutes(e.target.value)} placeholder="Break minutes" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input aria-label="Shift net hours" type="number" min="0" max="24" step="0.25" value={shiftCapacityHours} onChange={(e) => setShiftCapacityHours(e.target.value)} placeholder="Net working hours" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <label className="col-span-2 flex items-center gap-2">
                <input type="checkbox" checked={shiftOvernight} onChange={(e) => setShiftOvernight(e.target.checked)} />
                Shift ends the following day
              </label>
              {shiftError && <div role="alert" className="col-span-2 rounded border border-red-300 bg-red-50 p-2 text-red-800">{shiftError}</div>}
              <button
                type="button"
                disabled={!shiftCode.trim() || !shiftName.trim() || !shiftStart || !shiftEnd || !shiftCapacityHours || addShiftMut.isPending}
                onClick={() => addShiftMut.mutate()}
                className="col-span-2 inline-flex items-center justify-center gap-1 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" /> Add Shift
              </button>
            </div>
          )}
          <div className="space-y-2 text-xs">
            {shifts.length === 0 ? (
              <div className="text-slate-500">No shifts configured yet. Add the shifts used at your facility.</div>
            ) : shifts.map((s) => (
              <div key={s.id} className="flex items-center justify-between rounded border border-slate-200 p-2.5 dark:border-slate-700">
                <div>
                  <div className="font-semibold">{s.name} ({s.code})</div>
                  <div className="text-[11px] text-slate-500">
                    {s.start_time} – {s.end_time} {s.is_overnight ? "(Overnight)" : ""} • Break: {s.break_minutes}m
                  </div>
                </div>
                <span className="font-bold tabular-nums text-navy-800 dark:text-blue-400">{s.net_capacity_hours}h</span>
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
                  {shifts.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
                <select aria-label="Assignment weekday" value={assignmentDay} onChange={(e) => setAssignmentDay(e.target.value)} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                  <option value="">Select weekday</option>
                  {["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((day, index) => <option key={day} value={index}>{day}</option>)}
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
              {shiftError && <div role="alert" className="mt-2 rounded border border-red-300 bg-red-50 p-2 text-xs text-red-800">{shiftError}</div>}
            </div>
          )}
          {canWrite && machines.length === 0 && (
            <div className="mt-3 text-xs text-slate-500">Add a machine before assigning shifts to working days.</div>
          )}
        </div>

        {/* Holidays */}
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 text-sm font-bold">Holidays & Special Working Days ({planningYear})</h2>
          {canWrite && (
            <div className="mb-3 flex flex-wrap gap-2 text-xs">
              <input type="date" value={holDate} onChange={(e) => setHolDate(e.target.value)} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input value={holName} onChange={(e) => setHolName(e.target.value)} placeholder="Holiday name" className="flex-1 rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <label className="flex items-center gap-1 text-[11px]">
                <input type="checkbox" checked={holWorking} onChange={(e) => setHolWorking(e.target.checked)} />
                Special Work Day
              </label>
              <button
                type="button"
                disabled={!holDate || !holName || addHolidayMut.isPending}
                onClick={() => addHolidayMut.mutate()}
                className="inline-flex items-center gap-1 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" /> Add
              </button>
            </div>
          )}
          <div className="max-h-52 space-y-1.5 overflow-y-auto text-xs">
            {holidays.length === 0 ? (
              <div className="text-slate-500">No holidays recorded for {planningYear}.</div>
            ) : (
              holidays.map((h) => (
                <div key={h.id} className="flex items-center justify-between rounded bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800">
                  <div>
                    <strong className="tabular-nums">{h.holiday_date}</strong> — {h.name}{" "}
                    <span className="text-[10px] text-slate-500">({h.is_working_day ? "Working" : "Off"})</span>
                  </div>
                  {canWrite && (
                    <button type="button" onClick={() => delHolidayMut.mutate(h.id)} className="text-red-600 hover:text-red-800">
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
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
              <select value={excMachineId} onChange={(e) => setExcMachineId(Number(e.target.value))} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
              </select>
              <input type="date" value={excDate} onChange={(e) => setExcDate(e.target.value)} className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <select value={excType} onChange={(e) => setExcType(e.target.value)} className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800">
                <option value="OVERTIME">OVERTIME (+min)</option>
                <option value="REDUCED">REDUCED (-min)</option>
              </select>
              <input type="number" value={excDeltaMins} onChange={(e) => setExcDeltaMins(Number(e.target.value))} placeholder="Delta minutes" className="rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <input value={excReason} onChange={(e) => setExcReason(e.target.value)} placeholder="Exception reason..." className="col-span-2 rounded border px-2 py-1.5 dark:border-slate-700 dark:bg-slate-800" />
              <button
                type="button"
                disabled={!excDate || !excReason || addExcMut.isPending}
                onClick={() => addExcMut.mutate()}
                className="col-span-2 rounded bg-navy-800 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                Add Capacity Exception
              </button>
            </div>
          )}
          <div className="max-h-44 space-y-1.5 overflow-y-auto text-xs">
            {exceptions.length === 0 ? <div className="text-slate-500">No capacity exceptions recorded.</div> : exceptions.map((e) => (
              <div key={e.id} className="rounded bg-slate-50 p-2 dark:bg-slate-800">
                <div className="flex justify-between font-semibold">
                  <span>Machine #{e.machine_id} • {e.exception_date}</span>
                  <span>{e.exception_type} ({e.delta_hours}h)</span>
                </div>
                <div className="text-[11px] text-slate-500">{e.reason}</div>
              </div>
            ))}
          </div>
        </div>

        {/* Downtime & Breakdowns */}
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
                <div key={d.id} className="flex items-center justify-between rounded border border-slate-200 p-2.5 dark:border-slate-700">
                  <div>
                    <div className="flex items-center gap-2 font-semibold">
                      <span>Machine #{d.machine_id}</span>
                      <StatusBadge status={d.downtime_type} />
                    </div>
                    <div className="mt-0.5 text-[11px] text-slate-500">{d.reason}</div>
                  </div>
                  {d.is_resolved ? (
                    <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-400">
                      <CheckCircle className="h-3.5 w-3.5" /> Resolved
                    </span>
                  ) : (
                    canWrite && (
                      <button
                        type="button"
                        onClick={() => resolveDtMut.mutate(d.id)}
                        className="rounded bg-emerald-600 px-2.5 py-1 font-semibold text-white hover:bg-emerald-700"
                      >
                        Resolve
                      </button>
                    )
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

