import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Cpu, Settings2 } from "lucide-react";
import { apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";

export function MachineCapacityPage({
  planningYear,
  planningMonth,
}: {
  planningYear: number;
  planningMonth: number;
}) {
  const navigate = useNavigate();
  const [selectedMachineId, setSelectedMachineId] = useState<number | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["machine-capacity", planningYear, planningMonth],
    queryFn: () => apiFetch<any>(`/capacity/machines?year=${planningYear}&month=${planningMonth}`),
  });

  if (isLoading || !data) {
    return <div className="p-6 text-sm text-slate-500">Loading machine-wise capacity planning...</div>;
  }

  const machines = data.machines || [];
  const active = machines.find((m: any) => m.machine_id === selectedMachineId) || machines[0];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">
            Machine-Wise Capacity Planning ({data.start_date} → {data.end_date})
          </h1>
          <p className="text-xs text-slate-500">
            Gross working hours, maintenance & breakdown deductions, net capacity, allocated load, confirmed productive output, and date-wise capacity calendar.
          </p>
        </div>
        <button
          type="button"
          onClick={() => navigate("/machines")}
          className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900"
        >
          <Settings2 className="h-3.5 w-3.5" /> Manage Machine Master
        </button>
      </div>

      {/* Machine-Wise Summary Table */}
      {machines.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-xs dark:border-slate-700 dark:bg-slate-900">
          <Cpu className="mx-auto h-7 w-7 text-slate-400" />
          <div className="mt-2 font-semibold text-slate-700 dark:text-slate-200">No active machines found</div>
          <p className="mt-1 text-slate-500">Add machines and configure working hours in Machine Master to inspect date-wise capacity calendars.</p>
          <button
            type="button"
            onClick={() => navigate("/machines")}
            className="mt-3 inline-flex items-center gap-1.5 rounded bg-navy-800 px-3.5 py-2 font-semibold text-white hover:bg-navy-700"
          >
            <Settings2 className="h-3.5 w-3.5" /> Add Machine
          </button>
        </div>
      ) : (
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
            <tr>
              <th className="px-3 py-2.5">Machine</th>
              <th className="px-3 py-2.5 text-right">Daily Hrs</th>
              <th className="px-3 py-2.5 text-right">Work Days</th>
              <th className="px-3 py-2.5 text-right">Gross (h)</th>
              <th className="px-3 py-2.5 text-right">Maint (h)</th>
              <th className="px-3 py-2.5 text-right">Breakdown (h)</th>
              <th className="px-3 py-2.5 text-right">Net Cap (h)</th>
              <th className="px-3 py-2.5 text-right">Allocated (h)</th>
              <th className="px-3 py-2.5 text-right">Productive (h)</th>
              <th className="px-3 py-2.5 text-right">Remaining Avail (h)</th>
              <th className="px-3 py-2.5 text-right">Planned %</th>
              <th className="px-3 py-2.5 text-right">Actual %</th>
              <th className="px-3 py-2.5">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {machines.map((m: any) => (
              <tr
                key={m.machine_id}
                onClick={() => setSelectedMachineId(m.machine_id)}
                className={`cursor-pointer ${
                  active?.machine_id === m.machine_id ? "bg-blue-50/70 dark:bg-navy-900/50" : "hover:bg-slate-50 dark:hover:bg-slate-800/40"
                }`}
              >
                <td className="px-3 py-2 font-semibold">
                  <span className="mr-1.5 font-mono text-navy-800 dark:text-blue-400">{m.machine_code}</span>
                  {m.machine_name}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{m.daily_configured_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.working_days}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.gross_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.maintenance_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums text-red-700 dark:text-red-400">{m.breakdown_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums font-bold">{m.net_capacity_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums text-blue-700 dark:text-blue-400">{m.allocated_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums text-emerald-700 dark:text-emerald-400">{m.confirmed_productive_hours}</td>
                <td className={`px-3 py-2 text-right tabular-nums font-bold ${m.unallocated_hours < 0 ? "text-red-600" : "text-teal-700 dark:text-teal-400"}`}>
                  {m.unallocated_hours}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{m.planned_utilization_pct ?? "N/A"}%</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.actual_utilization_pct ?? "N/A"}%</td>
                <td className="px-3 py-2"><StatusBadge status={m.capacity_status} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      )}

      {/* Selected Machine Date-Wise Capacity Calendar + Upcoming Jobs */}
      {active && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="lg:col-span-2 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-3 flex items-center gap-2 text-sm font-bold">
              <Cpu className="h-4 w-4 text-navy-700 dark:text-blue-400" />
              {active.machine_code} — {active.machine_name} Date-Wise Capacity Calendar
            </h2>
            <div className="max-h-96 overflow-y-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="sticky top-0 border-b bg-slate-50 text-[11px] uppercase dark:border-slate-800 dark:bg-slate-800">
                  <tr>
                    <th className="px-2.5 py-2">Date</th>
                    <th className="px-2.5 py-2 text-right">Gross (h)</th>
                    <th className="px-2.5 py-2 text-right">Maint/BD (h)</th>
                    <th className="px-2.5 py-2 text-right">Net Cap (h)</th>
                    <th className="px-2.5 py-2 text-right">Alloc (h)</th>
                    <th className="px-2.5 py-2 text-right">Avail Rem (h)</th>
                    <th className="px-2.5 py-2 text-right">Util %</th>
                    <th className="px-2.5 py-2">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {active.date_calendar.map((d: any) => (
                    <tr key={d.date} className={d.is_holiday ? "bg-amber-50/50 dark:bg-amber-950/20" : ""}>
                      <td className="px-2.5 py-1.5 font-mono">
                        {d.date} {d.holiday_name ? <span className="text-[10px] text-amber-700">({d.holiday_name})</span> : ""}
                      </td>
                      <td className="px-2.5 py-1.5 text-right tabular-nums">{d.gross_hours}</td>
                      <td className="px-2.5 py-1.5 text-right tabular-nums">{(d.downtime_hours ?? (d.maintenance_hours + d.breakdown_hours)).toFixed(2)}</td>
                      <td className="px-2.5 py-1.5 text-right tabular-nums font-semibold">{d.net_capacity_hours}</td>
                      <td className="px-2.5 py-1.5 text-right tabular-nums">{d.allocated_hours}</td>
                      <td className={`px-2.5 py-1.5 text-right tabular-nums font-semibold ${d.unallocated_hours < 0 ? "text-red-600" : ""}`}>
                        {d.unallocated_hours}
                      </td>
                      <td className="px-2.5 py-1.5 text-right tabular-nums">{d.planned_utilization_pct ?? "N/A"}%</td>
                      <td className="px-2.5 py-1.5"><StatusBadge status={d.capacity_status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="mb-3 text-sm font-bold">Upcoming Jobs on {active.machine_code}</h2>
            <div className="space-y-2 text-xs">
              {active.upcoming_jobs.length === 0 ? (
                <div className="text-slate-500">No upcoming jobs queued.</div>
              ) : (
                active.upcoming_jobs.map((j: any) => (
                  <div key={j.job_id} className="rounded border border-slate-200 p-2.5 dark:border-slate-700">
                    <div className="flex items-center justify-between font-semibold">
                      <span>{j.job_number} — {j.tool_name}</span>
                      <StatusBadge status={j.status} />
                    </div>
                    <div className="mt-1 flex justify-between text-[11px] text-slate-500 tabular-nums">
                      <span>Priority: {j.priority}</span>
                      <span>Remaining: <strong>{j.remaining_hours}h</strong></span>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
