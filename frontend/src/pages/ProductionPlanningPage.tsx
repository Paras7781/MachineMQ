import React, { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CalendarClock, Lock, RefreshCw, Search } from "lucide-react";
import { apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";
import { Modal } from "../components/ui/Modal";

interface MonthlyMatrixResponse {
  year: number;
  month: number;
  days_in_month: number;
  dates: string[];
  machines: Array<{ id: number; machine_code: string; machine_name: string; category_name: string }>;
  jobs: Array<{
    id: number;
    serial_number: string;
    job_number: string;
    tool_name: string;
    required_hours: number;
    completed_hours: number;
    remaining_hours: number;
    overrun_hours?: number;
    is_overrun?: boolean;
    setup_hours?: number;
    outstanding_setup_hours?: number;
    required_future_hours?: number;
    future_planned_hours?: number;
    unallocated_hours?: number;
    is_under_scheduled?: boolean;
    status: string;
    priority: string;
    is_urgent: boolean;
    assigned_machine_id: number | null;
    assigned_machine_code: string | null;
  }>;
  allocations: Record<string, number>;
  locked_cells?: string[];
  daily_summaries: Array<{
    date: string;
    machine_id: number;
    machine_code: string;
    available_hours: number;
    planned_hours: number;
    actual_hours: number;
    balance_hours: number;
    planned_utilization_pct: number | null;
    capacity_status: string;
    is_holiday: boolean;
    holiday_name: string | null;
  }>;
}

export function ProductionPlanningPage({
  planningYear,
  planningMonth,
}: {
  planningYear: number;
  planningMonth: number;
}) {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [machineFilter, setMachineFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [editCell, setEditCell] = useState<{
    jobId: number;
    jobNumber: string;
    toolName: string;
    machineId: number;
    machineCode: string;
    date: string;
    hours: number;
    isLocked: boolean;
  } | null>(null);
  const [autoRebalance, setAutoRebalance] = useState(true);
  const [allowOverload, setAllowOverload] = useState(false);
  const [overloadReason, setOverloadReason] = useState("");
  const [cellErr, setCellErr] = useState<string | null>(null);
  const [batchOpen, setBatchOpen] = useState(false);
  const [batchStartDate, setBatchStartDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [batchPreview, setBatchPreview] = useState<any | null>(null);
  const [batchErr, setBatchErr] = useState<string | null>(null);

  const { data: matrix, isLoading } = useQuery({
    queryKey: ["planning", planningYear, planningMonth, machineFilter, statusFilter, search],
    queryFn: () => {
      const qs = new URLSearchParams({
        year: String(planningYear),
        month: String(planningMonth),
      });
      if (machineFilter) qs.set("machine_id", machineFilter);
      if (statusFilter) qs.set("status", statusFilter);
      if (search) qs.set("search", search);
      return apiFetch<MonthlyMatrixResponse>(`/planning/monthly?${qs.toString()}`);
    },
  });

  const saveCellMut = useMutation({
    mutationFn: () =>
      apiFetch("/planning/allocations", {
        method: "PUT",
        body: JSON.stringify({
          machine_id: editCell!.machineId,
          job_id: editCell!.jobId,
          allocation_date: editCell!.date,
          planned_hours: Number(editCell!.hours),
          is_locked: editCell!.isLocked,
          auto_rebalance: autoRebalance,
          allow_overload: allowOverload,
          overload_reason: allowOverload ? overloadReason : null,
        }),
      }),
    onSuccess: () => {
      setCellErr(null);
      setEditCell(null);
      setAllowOverload(false);
      setOverloadReason("");
      queryClient.invalidateQueries({ queryKey: ["planning"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["utilization"] });
      queryClient.invalidateQueries({ queryKey: ["reports-status"] });
    },
    onError: (e: any) => setCellErr(e?.message || "Failed to update allocation"),
  });

  const rebalanceMut = useMutation({
    mutationFn: () =>
      apiFetch<any>("/planning/rebalance", {
        method: "POST",
        body: JSON.stringify({ include_locked: false }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["planning"] });
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["gantt"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-calendar"] });
      queryClient.invalidateQueries({ queryKey: ["utilization"] });
      queryClient.invalidateQueries({ queryKey: ["reports-status"] });
    },
  });

  const batchMut = useMutation({
    mutationFn: (previewOnly: boolean) =>
      apiFetch<any>("/planning/auto-schedule-batch", {
        method: "POST",
        body: JSON.stringify({
          start_date: batchStartDate,
          preview_only: previewOnly,
          replace_existing: true,
        }),
      }),
    onSuccess: (res, previewOnly) => {
      setBatchErr(null);
      if (previewOnly) {
        setBatchPreview(res);
      } else {
        setBatchOpen(false);
        setBatchPreview(null);
        queryClient.invalidateQueries({ queryKey: ["planning"] });
        queryClient.invalidateQueries({ queryKey: ["jobs"] });
        queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
        queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
        queryClient.invalidateQueries({ queryKey: ["dashboard"] });
        queryClient.invalidateQueries({ queryKey: ["gantt"] });
        queryClient.invalidateQueries({ queryKey: ["capacity-calendar"] });
        queryClient.invalidateQueries({ queryKey: ["utilization"] });
        queryClient.invalidateQueries({ queryKey: ["reports-status"] });
      }
    },
    onError: (e: any) => setBatchErr(e?.message || "Failed to auto-schedule jobs"),
  });

  const summaryLookup = useMemo(() => {
    const map: Record<string, MonthlyMatrixResponse["daily_summaries"][number]> = {};
    for (const s of matrix?.daily_summaries || []) {
      map[`${s.date}:${s.machine_id}`] = s;
    }
    return map;
  }, [matrix]);

  if (isLoading || !matrix) {
    return <div className="p-6 text-sm text-slate-500">Loading monthly production planning matrix...</div>;
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">
            Monthly Production Planning ({new Date(planningYear, planningMonth - 1, 1).toLocaleString("en-US", { month: "long", year: "numeric" })})
          </h1>
          <p className="text-xs text-slate-500">
            Click any date × machine cell to edit planned machining hours. Holidays and capacity overloads are highlighted automatically.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={rebalanceMut.isPending}
            onClick={() => rebalanceMut.mutate()}
            className="inline-flex items-center gap-1.5 rounded border border-navy-700 bg-white px-3 py-1.5 text-xs font-semibold text-navy-800 hover:bg-navy-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${rebalanceMut.isPending ? "animate-spin" : ""}`} /> Recalculate Schedule
          </button>
          <button
            type="button"
            onClick={() => {
              setBatchPreview(null);
              setBatchErr(null);
              setBatchOpen(true);
            }}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-navy-700"
          >
            <CalendarClock className="h-3.5 w-3.5" /> Auto-Schedule Jobs
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white p-2.5 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="relative min-w-[200px] flex-1">
          <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter tool name, job number, serial..."
            className="w-full rounded border border-slate-300 py-1.5 pl-8 pr-2.5 dark:border-slate-700 dark:bg-slate-800"
          />
        </div>
        <select
          value={machineFilter}
          onChange={(e) => setMachineFilter(e.target.value)}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
        >
          <option value="">All Machines</option>
          {matrix.machines.map((m) => (
            <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>
          ))}
        </select>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
        >
          <option value="">All Active Statuses</option>
          {["PENDING", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED"].map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
      </div>

      {/* Wide Scrollable Planning Matrix with Sticky Columns & Headers */}
      {matrix.machines.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-xs dark:border-slate-700 dark:bg-slate-900">
          <div className="text-sm font-bold text-slate-800 dark:text-slate-100">No Active Machines Available for Planning</div>
          <p className="mt-1 text-slate-500">
            Configure one or more machining centers in Machine Master to build the monthly planning matrix.
          </p>
        </div>
      ) : (
      <div className="max-h-[70vh] overflow-auto rounded-lg border border-slate-300 bg-white dark:border-slate-700 dark:bg-slate-900">
        <table className="border-collapse text-[11px]">
          <thead className="sticky top-0 z-20 bg-navy-950 text-white">
            <tr>
              <th rowSpan={2} className="md:sticky md:left-0 z-30 w-[48px] min-w-[48px] max-w-[48px] border border-navy-800 bg-navy-950 px-2 py-2">S.No</th>
              <th rowSpan={2} className="md:sticky md:left-[48px] z-30 w-[160px] min-w-[160px] max-w-[160px] border border-navy-800 bg-navy-950 px-2 py-2 text-left">Tool Name</th>
              <th rowSpan={2} className="md:sticky md:left-[208px] z-30 w-[58px] min-w-[58px] max-w-[58px] border border-navy-800 bg-navy-950 px-2 py-2 text-right">Req</th>
              <th rowSpan={2} className="md:sticky md:left-[266px] z-30 w-[64px] min-w-[64px] max-w-[64px] border border-navy-800 bg-navy-950 px-2 py-2 text-right">Comp</th>
              <th rowSpan={2} className="md:sticky md:left-[330px] z-30 w-[58px] min-w-[58px] max-w-[58px] border border-navy-800 bg-navy-950 px-2 py-2 text-right">Bal</th>
              <th rowSpan={2} className="min-w-[82px] border border-navy-800 bg-navy-950 px-2 py-2">Status</th>
              <th rowSpan={2} className="min-w-[74px] border border-navy-800 bg-navy-950 px-2 py-2">Machine</th>
              <th rowSpan={2} className="min-w-[92px] border border-navy-800 bg-navy-950 px-2 py-2 text-right">Future Planned Hours</th>
              <th rowSpan={2} className="min-w-[88px] border border-navy-800 bg-navy-950 px-2 py-2 text-right">Unallocated Hours</th>
              {matrix.dates.map((d) => {
                const isSun = new Date(d + "T00:00:00").getDay() === 0;
                return (
                  <th
                    key={d}
                    colSpan={matrix.machines.length}
                    className={`border border-navy-800 px-2 py-1 text-center font-semibold ${
                      isSun ? "bg-amber-800 text-amber-100" : "bg-navy-900"
                    }`}
                  >
                    {d.slice(5)}
                  </th>
                );
              })}
            </tr>
            <tr>
              {matrix.dates.map((d) =>
                matrix.machines.map((m) => {
                  const ds = summaryLookup[`${d}:${m.id}`];
                  return (
                    <th
                      key={`${d}-${m.id}`}
                      className={`min-w-[48px] border border-navy-800 px-1 py-1 text-center font-mono text-[10px] ${
                        ds?.is_holiday ? "bg-amber-900/70 text-amber-200" : "bg-navy-800"
                      }`}
                    >
                      {m.machine_code}
                    </th>
                  );
                })
              )}
            </tr>
          </thead>

          <tbody>
            {matrix.jobs.map((job) => {
              const outSetup = job.outstanding_setup_hours ?? 0;
              const reqFut = job.required_future_hours ?? Math.max(0, job.remaining_hours + outSetup);
              const futPlan = job.future_planned_hours ?? 0;
              const unallocHrs = job.unallocated_hours ?? Math.max(0, Number((reqFut - futPlan).toFixed(2)));
              const underScheduled = job.is_under_scheduled ?? (job.status !== "COMPLETED" && job.status !== "CANCELLED" && unallocHrs > 0);
              const rowBg = underScheduled
                ? "bg-amber-50/70 hover:bg-amber-100/60 dark:bg-amber-950/20 dark:hover:bg-amber-950/35"
                : "hover:bg-slate-50 dark:hover:bg-slate-800/50";
              const stickyCellBg = underScheduled ? "bg-amber-50 dark:bg-amber-950/40" : "bg-white dark:bg-slate-900";
              return (
              <tr key={job.id} className={rowBg}>
                <td className={`md:sticky md:left-0 z-10 w-[48px] min-w-[48px] max-w-[48px] border border-slate-200 px-2 py-1.5 text-center dark:border-slate-700 ${stickyCellBg}`}>
                  {job.serial_number}
                </td>
                <td className={`md:sticky md:left-[48px] z-10 w-[160px] min-w-[160px] max-w-[160px] border border-slate-200 px-2 py-1.5 font-medium dark:border-slate-700 ${stickyCellBg}`}>
                  <div className="truncate max-w-[144px]" title={`${job.job_number} — ${job.tool_name}`}>
                    {job.is_urgent && <span className="mr-1 font-bold text-orange-600">[URG]</span>}
                    {job.tool_name}
                  </div>
                </td>
                <td className={`md:sticky md:left-[208px] z-10 w-[58px] min-w-[58px] max-w-[58px] border border-slate-200 px-2 py-1.5 text-right tabular-nums dark:border-slate-700 ${stickyCellBg}`}>
                  {job.required_hours}
                </td>
                <td className={`md:sticky md:left-[266px] z-10 w-[64px] min-w-[64px] max-w-[64px] border border-slate-200 px-2 py-1.5 text-right tabular-nums dark:border-slate-700 ${stickyCellBg}`}>
                  <div>{job.completed_hours}</div>
                  {job.is_overrun && (
                    <div className="text-[10px] font-semibold text-red-600 dark:text-red-400">
                      +{job.overrun_hours}h over
                    </div>
                  )}
                </td>
                <td className={`md:sticky md:left-[330px] z-10 w-[58px] min-w-[58px] max-w-[58px] border border-slate-200 px-2 py-1.5 text-right font-semibold tabular-nums dark:border-slate-700 ${stickyCellBg}`}>
                  {job.remaining_hours}
                </td>
                <td className="border border-slate-200 px-2 py-1.5 dark:border-slate-700">
                  <StatusBadge status={job.status} />
                </td>
                <td className="border border-slate-200 px-2 py-1.5 text-center font-mono dark:border-slate-700">
                  {job.assigned_machine_code || "-"}
                </td>
                <td
                  className="border border-slate-200 px-2 py-1.5 text-right tabular-nums dark:border-slate-700"
                  title={`Machining rem: ${job.remaining_hours}h + Outstanding setup: ${outSetup}h = ${reqFut}h required`}
                >
                  {futPlan}h
                </td>
                <td
                  className={`border border-slate-200 px-2 py-1.5 text-right tabular-nums dark:border-slate-700 ${
                    underScheduled ? "font-bold text-amber-800 dark:text-amber-300" : "text-slate-500"
                  }`}
                  title={underScheduled ? `${unallocHrs}h not yet allocated across future working days` : "Fully scheduled"}
                >
                  {unallocHrs > 0 ? `${unallocHrs}h` : "0h"}
                </td>
                {matrix.dates.map((d) =>
                  matrix.machines.map((m) => {
                    const key = `${job.id}:${m.id}:${d}`;
                    const val = matrix.allocations[key] || 0;
                    const isLocked = Array.isArray(matrix.locked_cells)
                      ? matrix.locked_cells.includes(key)
                      : Boolean((matrix.locked_cells as any)?.[key]);
                    const ds = summaryLookup[`${d}:${m.id}`];
                    return (
                      <td
                        key={key}
                        onClick={() => {
                          setCellErr(null);
                          setAutoRebalance(true);
                          setEditCell({
                            jobId: job.id,
                            jobNumber: job.job_number,
                            toolName: job.tool_name,
                            machineId: m.id,
                            machineCode: m.machine_code,
                            date: d,
                            hours: val,
                            isLocked: val > 0 ? isLocked : true,
                          });
                        }}
                        title={isLocked ? "Locked manual allocation" : undefined}
                        className={`cursor-pointer border border-slate-200 px-1 py-1.5 text-right tabular-nums hover:bg-blue-100/70 dark:border-slate-700 dark:hover:bg-navy-800 ${ds?.is_holiday && val === 0 ? "bg-amber-50/70 dark:bg-amber-950/30" : ""} ${
                          isLocked
                            ? "bg-amber-100/80 font-bold text-amber-950 dark:bg-amber-950/60 dark:text-amber-200"
                            : val > 0
                              ? "bg-blue-50 font-semibold text-navy-900 dark:bg-navy-900/60 dark:text-blue-200"
                              : ""
                        }`}
                      >
                        <span className="inline-flex items-center justify-end gap-0.5">
                          {isLocked && val > 0 && <Lock className="h-2.5 w-2.5 shrink-0 text-amber-700 dark:text-amber-300" />}
                          {val > 0 ? val : ""}
                        </span>
                      </td>
                    );
                  })
                )}
              </tr>
              );
            })}

            {/* Summary Footer Rows */}
            {[
              { label: "Daily Planned Load (Hrs)", key: "planned_hours" },
              { label: "Daily Available Capacity (Hrs)", key: "available_hours" },
              { label: "Daily Balance Capacity (Hrs)", key: "balance_hours" },
              { label: "Daily Utilization (%)", key: "planned_utilization_pct" },
              { label: "Capacity Status", key: "capacity_status" },
            ].map((rowDef) => (
              <tr key={rowDef.key} className="bg-slate-100 font-semibold dark:bg-slate-800">
                <td colSpan={9} className="md:sticky md:left-0 z-10 border border-slate-300 bg-slate-100 px-3 py-1.5 text-right dark:border-slate-700 dark:bg-slate-800">
                  {rowDef.label}
                </td>
                {matrix.dates.map((d) =>
                  matrix.machines.map((m) => {
                    const ds = summaryLookup[`${d}:${m.id}`];
                    const v = ds ? (ds as any)[rowDef.key] : "";
                    const isOverload = ds?.capacity_status === "OVERLOAD";
                    const isHoliday = ds?.capacity_status === "HOLIDAY";
                    const statusLabel =
                      v === "AVAILABLE" ? "AVAIL" : v === "HOLIDAY" ? "HOLI" : v === "OVERLOAD" ? "OVER" : v;
                    return (
                      <td
                        key={`${rowDef.key}-${d}-${m.id}`}
                        title={rowDef.key === "capacity_status" ? String(v || "") : undefined}
                        className={`border border-slate-300 px-1 py-1 text-center tabular-nums dark:border-slate-700 ${
                          isOverload && (rowDef.key === "balance_hours" || rowDef.key === "capacity_status" || rowDef.key === "planned_utilization_pct")
                            ? "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300"
                            : isHoliday
                            ? "bg-amber-100/70 text-amber-900 dark:bg-amber-950/40 dark:text-amber-300"
                            : ""
                        }`}
                      >
                        {v === null || v === undefined ? "N/A" : rowDef.key === "capacity_status" ? statusLabel : v}
                      </td>
                    );
                  })
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      )}

      {/* Edit Allocation Modal */}
      {editCell && (
        <Modal
          open={true}
          onClose={() => setEditCell(null)}
          title={`Schedule Allocation — ${editCell.machineCode} on ${editCell.date}`}
          subtitle={`${editCell.jobNumber} — ${editCell.toolName}`}
        >
          <div className="space-y-3 text-xs">
            {cellErr && (
              <div className="flex items-start gap-2 rounded border border-red-300 bg-red-50 p-2.5 text-red-800">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>{cellErr}</span>
              </div>
            )}
            <div>
              <label className="mb-1 block font-semibold">Planned Machining Hours (0 to clear)</label>
              <input
                type="number"
                step="0.25"
                min="0"
                max="24"
                value={editCell.hours}
                onChange={(e) => setEditCell({ ...editCell, hours: Number(e.target.value) })}
                className="w-full rounded border border-slate-300 px-3 py-2 dark:border-slate-700 dark:bg-slate-800"
              />
            </div>

            <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-2.5 dark:border-slate-700 dark:bg-slate-800/60">
              <label className="flex items-center gap-2 font-semibold text-slate-800 dark:text-slate-200">
                <input
                  type="checkbox"
                  checked={editCell.isLocked}
                  onChange={(e) => setEditCell({ ...editCell, isLocked: e.target.checked })}
                />
                Lock Manual Cell (preserve when automatic rescheduling runs)
              </label>
              <label className="flex items-center gap-2 text-slate-700 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={autoRebalance}
                  onChange={(e) => setAutoRebalance(e.target.checked)}
                />
                Recalculate remaining unlocked working days automatically
              </label>
            </div>

            <div className="space-y-2 rounded border border-amber-200 bg-amber-50/70 p-2.5 dark:border-amber-800 dark:bg-amber-950/30">
              <label className="flex items-center gap-2 font-semibold text-amber-900 dark:text-amber-200">
                <input type="checkbox" checked={allowOverload} onChange={(e) => setAllowOverload(e.target.checked)} />
                Authorize Controlled Overload (if exceeding capacity)
              </label>
              {allowOverload && (
                <input
                  value={overloadReason}
                  onChange={(e) => setOverloadReason(e.target.value)}
                  placeholder="Mandatory overload authorization reason..."
                  className="w-full rounded border border-amber-300 bg-white px-2.5 py-1.5 dark:border-amber-700 dark:bg-slate-900"
                />
              )}
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditCell(null)} className="rounded border px-3 py-1.5">
                Cancel
              </button>
              <button
                type="button"
                disabled={saveCellMut.isPending}
                onClick={() => saveCellMut.mutate()}
                className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white hover:bg-navy-700"
              >
                Save Allocation
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* Batch Auto-Schedule Modal */}
      <Modal
        open={batchOpen}
        onClose={() => { setBatchOpen(false); setBatchPreview(null); }}
        title="Auto-Schedule Assigned Jobs Across Working Days"
        subtitle="Distributes remaining machining hours across available working days while respecting existing capacity, holidays, and maintenance."
        maxWidthClass="max-w-2xl"
      >
        <div className="space-y-3 text-xs">
          {batchErr && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{batchErr}</div>}
          <div>
            <label className="mb-1 block font-semibold">Start Date for Scheduling</label>
            <input
              type="date"
              value={batchStartDate}
              onChange={(e) => { setBatchStartDate(e.target.value); setBatchPreview(null); }}
              className="rounded border border-slate-300 px-3 py-1.5 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>

          {batchPreview && (
            <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-800/60">
              <div className="font-semibold">{batchPreview.count} assigned job(s) ready for scheduling:</div>
              {batchPreview.count === 0 ? (
                <div className="text-slate-500">No active jobs with assigned machines and remaining hours were found.</div>
              ) : (
                <div className="max-h-56 overflow-y-auto rounded border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
                  <table className="w-full text-left text-[11px]">
                    <thead className="bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                      <tr>
                        <th className="px-2 py-1.5">Job</th>
                        <th className="px-2 py-1.5">Machine</th>
                        <th className="px-2 py-1.5 text-right">Scheduled</th>
                        <th className="px-2 py-1.5">Start</th>
                        <th className="px-2 py-1.5">Est. Completion</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {(batchPreview.jobs || []).map((item: any) => (
                        <tr key={item.job_id}>
                          <td className="px-2 py-1 font-medium">{item.job_number} — {item.tool_name}</td>
                          <td className="px-2 py-1 font-mono">{item.machine_code}</td>
                          <td className="px-2 py-1 text-right tabular-nums font-semibold">{item.scheduled_hours}h</td>
                          <td className="px-2 py-1 font-mono">{item.estimated_start_date || "-"}</td>
                          <td className="px-2 py-1 font-mono">{item.estimated_completion_date || "-"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={() => setBatchOpen(false)} className="rounded border px-3 py-1.5">
              Cancel
            </button>
            <button
              type="button"
              disabled={batchMut.isPending}
              onClick={() => batchMut.mutate(true)}
              className="rounded border border-navy-700 px-3 py-1.5 font-semibold text-navy-800 hover:bg-navy-50 dark:text-blue-300"
            >
              Preview Batch Plan
            </button>
            <button
              type="button"
              disabled={!batchPreview || batchPreview.count === 0 || batchMut.isPending}
              onClick={() => batchMut.mutate(false)}
              className="rounded bg-emerald-700 px-3.5 py-1.5 font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
            >
              Confirm & Apply Schedule
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

