import React, { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut } from "lucide-react";
import { apiFetch } from "../services/api";
import { Modal } from "../components/ui/Modal";

type ViewMode = "daily" | "weekly" | "monthly";

const SEGMENT_COLORS: Record<string, string> = {
  PLANNED: "bg-blue-600 text-white border-blue-700",
  EXECUTION: "bg-emerald-600 text-white border-emerald-700",
  PAUSED: "bg-amber-500 text-slate-950 border-amber-600",
  URGENT: "bg-orange-600 text-white border-orange-700",
  COMPLETED: "bg-teal-600 text-white border-teal-700",
  SETUP: "bg-indigo-600 text-white border-indigo-700",
};

export function GanttSchedulePage() {
  const queryClient = useQueryClient();
  const [viewMode, setViewMode] = useState<ViewMode>("weekly");
  const [anchorDate, setAnchorDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [zoom, setZoom] = useState(1);
  const [machineFilter, setMachineFilter] = useState("");
  const [ganttErr, setGanttErr] = useState<string | null>(null);
  const [dragConfirm, setDragConfirm] = useState<{
    segment: any;
    newStartIso: string;
    newMachineId: number;
    conflicts: any[];
  } | null>(null);

  const range = useMemo(() => {
    const base = new Date(anchorDate + "T00:00:00");
    const days = viewMode === "daily" ? 1 : viewMode === "weekly" ? 7 : 30;
    const end = new Date(base);
    end.setDate(end.getDate() + days - 1);
    return {
      start: base.toISOString().slice(0, 10),
      end: end.toISOString().slice(0, 10),
      days,
    };
  }, [anchorDate, viewMode]);

  const { data: gantt, isLoading } = useQuery({
    queryKey: ["gantt", range.start, range.end, machineFilter],
    queryFn: () => {
      const qs = new URLSearchParams({ start_date: range.start, end_date: range.end });
      if (machineFilter) qs.set("machine_id", machineFilter);
      return apiFetch<any>(`/planning/gantt?${qs.toString()}`);
    },
  });

  const rescheduleMut = useMutation({
    mutationFn: (payload: { segment_id: number; new_start_at: string; new_machine_id: number; confirm_changes: boolean }) =>
      apiFetch<any>("/planning/segments/reschedule", { method: "POST", body: JSON.stringify(payload) }),
    onSuccess: (res, vars) => {
      setGanttErr(null);
      if (!vars.confirm_changes) {
        const seg = gantt?.segments?.find((s: any) => s.id === vars.segment_id);
        setDragConfirm({
          segment: seg,
          newStartIso: vars.new_start_at,
          newMachineId: vars.new_machine_id,
          conflicts: res.conflicts || [],
        });
      } else {
        setDragConfirm(null);
        queryClient.invalidateQueries({ queryKey: ["gantt"] });
      }
    },
    onError: (e: any) => setGanttErr(e?.message || "Failed to reschedule segment"),
  });

  const shiftAnchor = (deltaDays: number) => {
    const d = new Date(anchorDate + "T00:00:00");
    d.setDate(d.getDate() + deltaDays);
    setAnchorDate(d.toISOString().slice(0, 10));
  };

  const dayColumns = useMemo(() => {
    const cols: string[] = [];
    const d = new Date(range.start + "T00:00:00");
    for (let i = 0; i < range.days; i++) {
      cols.push(d.toISOString().slice(0, 10));
      d.setDate(d.getDate() + 1);
    }
    return cols;
  }, [range]);

  const winStartMs = new Date(range.start + "T00:00:00").getTime();
  const winEndMs = winStartMs + range.days * 86400_000;
  const totalSpanMs = Math.max(1, winEndMs - winStartMs);
  const nowMs = Date.now();
  const nowPct = ((nowMs - winStartMs) / totalSpanMs) * 100;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Interactive Machine Schedule (Gantt)</h1>
          <p className="text-xs text-slate-500">
            Visualizes planned, setup, active, paused, urgent split segments, maintenance, and holidays. Drag planned bars to reschedule.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex overflow-hidden rounded border border-slate-300 dark:border-slate-700">
            {(["daily", "weekly", "monthly"] as ViewMode[]).map((vm) => (
              <button
                key={vm}
                type="button"
                onClick={() => setViewMode(vm)}
                className={`px-2.5 py-1.5 font-medium capitalize ${
                  viewMode === vm ? "bg-navy-800 text-white" : "bg-white hover:bg-slate-50 dark:bg-slate-900"
                }`}
              >
                {vm}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1 rounded border border-slate-300 bg-white px-1.5 py-1 dark:border-slate-700 dark:bg-slate-900">
            <button type="button" onClick={() => shiftAnchor(-range.days)} className="p-0.5 hover:bg-slate-100 dark:hover:bg-slate-800">
              <ChevronLeft className="h-4 w-4" />
            </button>
            <input
              type="date"
              value={anchorDate}
              onChange={(e) => setAnchorDate(e.target.value)}
              className="bg-transparent text-xs focus:outline-none"
            />
            <button type="button" onClick={() => shiftAnchor(range.days)} className="p-0.5 hover:bg-slate-100 dark:hover:bg-slate-800">
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>

          <button type="button" onClick={() => setZoom((z) => Math.max(0.75, z - 0.25))} className="rounded border p-1.5 dark:border-slate-700">
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button type="button" onClick={() => setZoom((z) => Math.min(2.5, z + 0.25))} className="rounded border p-1.5 dark:border-slate-700">
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Color Legend */}
      {ganttErr && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">{ganttErr}</div>
      )}
      <div className="flex flex-wrap items-center gap-3 rounded border border-slate-200 bg-white px-3 py-2 text-[11px] dark:border-slate-800 dark:bg-slate-900">
        {[
          ["Scheduled", "bg-blue-600"],
          ["Running", "bg-emerald-600"],
          ["Paused", "bg-amber-500"],
          ["Urgent", "bg-orange-600"],
          ["Setup", "bg-indigo-600"],
          ["Completed", "bg-teal-600"],
          ["Breakdown / Maint.", "bg-red-600"],
        ].map(([label, cls]) => (
          <div key={label} className="flex items-center gap-1.5">
            <span className={`h-2.5 w-2.5 rounded-xs ${cls}`} />
            <span>{label}</span>
          </div>
        ))}
      </div>

      {/* Gantt Grid */}
      <div className="overflow-x-auto rounded-lg border border-slate-300 bg-white dark:border-slate-700 dark:bg-slate-900">
        {isLoading || !gantt ? (
          <div className="p-6 text-center text-xs text-slate-500">Loading Gantt schedule...</div>
        ) : (
          <div style={{ minWidth: `${Math.round(900 * zoom)}px` }} className="relative">
            {/* Timeline Header */}
            <div className="flex border-b border-slate-300 bg-navy-950 text-[11px] font-semibold text-white dark:border-slate-700">
              <div className="w-44 shrink-0 border-r border-navy-800 px-3 py-2">Machine</div>
              <div className="grid flex-1" style={{ gridTemplateColumns: `repeat(${dayColumns.length}, minmax(0, 1fr))` }}>
                {dayColumns.map((d) => {
                  const isSun = new Date(d + "T00:00:00").getDay() === 0;
                  return (
                    <div
                      key={d}
                      className={`border-r border-navy-800 px-1.5 py-2 text-center ${isSun ? "bg-amber-900/70 text-amber-200" : ""}`}
                    >
                      {d.slice(5)}
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Machine Rows */}
            <div className="relative divide-y divide-slate-200 dark:divide-slate-800">
              {/* Current Time Line */}
              {nowPct >= 0 && nowPct <= 100 && (
                <div
                  className="pointer-events-none absolute bottom-0 top-0 z-20 w-0.5 bg-red-500"
                  style={{ left: `calc(11rem + (100% - 11rem) * ${nowPct / 100})` }}
                />
              )}

              {gantt.machines.map((m: any) => {
                const segs = gantt.segments.filter((s: any) => s.machine_id === m.id);
                const dts = gantt.downtimes.filter((d: any) => d.machine_id === m.id);
                return (
                  <div key={m.id} className="flex min-h-[64px] items-stretch">
                    <div className="w-44 shrink-0 border-r border-slate-200 bg-slate-50 px-3 py-2 text-xs dark:border-slate-800 dark:bg-slate-800/50">
                      <div className="font-mono font-bold text-navy-900 dark:text-blue-400">{m.machine_code}</div>
                      <div className="truncate text-[11px] text-slate-600 dark:text-slate-400">{m.machine_name}</div>
                    </div>

                    <div
                      className="relative flex-1 bg-white dark:bg-slate-900"
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={(e) => {
                        const segId = Number(e.dataTransfer.getData("text/plain"));
                        if (!segId) return;
                        const rect = e.currentTarget.getBoundingClientRect();
                        const ratio = Math.max(0, Math.min(0.95, (e.clientX - rect.left) / rect.width));
                        const targetMs = winStartMs + ratio * totalSpanMs;
                        const snapped = new Date(Math.round(targetMs / 1800_000) * 1800_000);
                        rescheduleMut.mutate({
                          segment_id: segId,
                          new_start_at: snapped.toISOString(),
                          new_machine_id: m.id,
                          confirm_changes: false,
                        });
                      }}
                    >
                      {/* Holiday / Sunday Background Bands */}
                      <div className="absolute inset-0 grid" style={{ gridTemplateColumns: `repeat(${dayColumns.length}, minmax(0, 1fr))` }}>
                        {dayColumns.map((d) => {
                          const isHol =
                            new Date(d + "T00:00:00").getDay() === 0 ||
                            gantt.holidays.some((h: any) => h.date === d && !h.is_working_day && (!h.machine_id || h.machine_id === m.id));
                          return (
                            <div
                              key={d}
                              className={`border-r border-slate-100 dark:border-slate-800 ${
                                isHol ? "bg-amber-50/70 dark:bg-amber-950/20" : ""
                              }`}
                            />
                          );
                        })}
                      </div>

                      {/* Downtime / Breakdown Bands */}
                      {dts.map((dt: any) => {
                        const sMs = Math.max(winStartMs, new Date(dt.start_at).getTime());
                        const eMs = Math.min(winEndMs, new Date(dt.end_at).getTime());
                        if (eMs <= sMs) return null;
                        const left = ((sMs - winStartMs) / totalSpanMs) * 100;
                        const width = Math.max(1.5, ((eMs - sMs) / totalSpanMs) * 100);
                        return (
                          <div
                            key={`dt-${dt.id}`}
                            title={`${dt.downtime_type}: ${dt.reason}`}
                            style={{ left: `${left}%`, width: `${width}%` }}
                            className="absolute bottom-1 top-1 z-0 flex items-center justify-center rounded border border-red-400 bg-red-100/80 text-[10px] font-semibold text-red-800 dark:bg-red-950/60 dark:text-red-300"
                          >
                            {dt.downtime_type}
                          </div>
                        );
                      })}

                      {/* Job Execution & Planned Segments */}
                      {segs.map((seg: any) => {
                        const sMs = Math.max(winStartMs, new Date(seg.start_at).getTime());
                        const eMs = Math.min(winEndMs, new Date(seg.end_at).getTime());
                        if (eMs <= sMs) return null;
                        const left = ((sMs - winStartMs) / totalSpanMs) * 100;
                        const width = Math.max(2.5, ((eMs - sMs) / totalSpanMs) * 100);
                        const colorCls = SEGMENT_COLORS[seg.segment_type] || SEGMENT_COLORS.PLANNED;
                        return (
                          <div
                            key={seg.id}
                            draggable={!seg.is_actual}
                            onDragStart={(e) => e.dataTransfer.setData("text/plain", String(seg.id))}
                            title={`${seg.job_number} — ${seg.tool_name} (${seg.segment_type}) | ${seg.planned_hours}h | ${seg.start_at.slice(0, 16)} → ${seg.end_at.slice(0, 16)}`}
                            style={{ left: `${left}%`, width: `${width}%` }}
                            className={`absolute top-2.5 z-10 h-10 cursor-grab truncate rounded border px-1.5 py-0.5 text-[10px] shadow-xs ${colorCls}`}
                          >
                            <div className="truncate font-bold">{seg.job_number} ({seg.segment_type})</div>
                            <div className="truncate opacity-90">{seg.tool_name}</div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Drag & Drop Reschedule Confirmation Modal */}
      {dragConfirm && (
        <Modal open={true} onClose={() => setDragConfirm(null)} title="Confirm Schedule Change">
          <div className="space-y-3 text-xs">
            <p>
              Move <strong>{dragConfirm.segment?.job_number}</strong> to{" "}
              <strong>{dragConfirm.newStartIso.slice(0, 16).replace("T", " ")}</strong>?
            </p>
            {dragConfirm.conflicts.length > 0 && (
              <div className="rounded border border-red-300 bg-red-50 p-2.5 text-red-800">
                Overlap detected with {dragConfirm.conflicts.length} existing segment(s). Commit is blocked until conflict is resolved.
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setDragConfirm(null)} className="rounded border px-3 py-1.5">
                Cancel
              </button>
              <button
                type="button"
                disabled={dragConfirm.conflicts.length > 0 || rescheduleMut.isPending}
                onClick={() =>
                  rescheduleMut.mutate({
                    segment_id: dragConfirm.segment.id,
                    new_start_at: dragConfirm.newStartIso,
                    new_machine_id: dragConfirm.newMachineId,
                    confirm_changes: true,
                  })
                }
                className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white disabled:opacity-50"
              >
                Commit Schedule Change
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}

