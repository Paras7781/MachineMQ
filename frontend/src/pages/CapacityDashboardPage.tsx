import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, Calculator, Calendar, CheckCircle2, Cpu, Plus, TrendingDown, Upload, Wrench } from "lucide-react";
import { apiFetch } from "../services/api";
import { useAuth } from "../hooks/useAuth";
import { PriorityBadge, StatusBadge } from "../components/ui/Badges";

type PeriodFilter = "daily" | "weekly" | "monthly" | "custom";

export function CapacityDashboardPage({
  planningYear,
  planningMonth,
}: {
  planningYear: number;
  planningMonth: number;
}) {
  const navigate = useNavigate();
  const { hasPermission } = useAuth();
  const [period, setPeriod] = useState<PeriodFilter>("monthly");
  const [customStart, setCustomStart] = useState(() => new Date().toISOString().slice(0, 10));
  const [customEnd, setCustomEnd] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() + 14);
    return d.toISOString().slice(0, 10);
  });

  const { data, isLoading } = useQuery({
    queryKey: ["capacity-dashboard", period, planningYear, planningMonth, customStart, customEnd],
    queryFn: () => {
      const qs = new URLSearchParams({ period });
      if (period === "monthly") {
        qs.set("year", String(planningYear));
        qs.set("month", String(planningMonth));
      } else if (period === "custom") {
        qs.set("start_date", customStart);
        qs.set("end_date", customEnd);
      }
      return apiFetch<any>(`/capacity/dashboard?${qs.toString()}`);
    },
  });

  if (isLoading || !data) {
    return <div className="p-6 text-sm text-slate-500">Calculating machine shop capacity overview...</div>;
  }

  const s = data.summary;
  const capacityCards = [
    { label: "Total Machines", value: `${data.machine_capacity_rows.length}`, sub: "Active machines" },
    { label: "Total Daily Capacity", value: `${s.total_daily_capacity_hours}h`, sub: "Shop net today" },
    { label: "Total Weekly Capacity", value: `${s.total_weekly_capacity_hours}h`, sub: "Current Mon–Sun" },
    { label: "Total Monthly Capacity", value: `${s.total_monthly_capacity_hours}h`, sub: "Selected month net" },
    { label: "Gross Machine Capacity", value: `${s.gross_capacity_hours}h`, sub: `${data.start_date} → ${data.end_date}` },
    { label: "Net Available Capacity", value: `${s.net_available_capacity_hours}h`, sub: `-${s.unavailable_hours}h unavail.`, accent: "text-navy-800 dark:text-blue-400" },
    { label: "Allocated Machining Hrs", value: `${s.allocated_machining_hours}h`, sub: "Scheduled load", accent: "text-blue-700 dark:text-blue-400" },
    { label: "Confirmed Productive Hrs", value: `${s.confirmed_productive_hours}h`, sub: "Verified output", accent: "text-emerald-700 dark:text-emerald-400" },
    { label: "Unallocated Capacity", value: `${s.unallocated_capacity_hours}h`, sub: "Net minus allocated", accent: s.unallocated_capacity_hours < 0 ? "text-red-600" : "text-teal-700 dark:text-teal-400" },
    { label: "Remaining Job Workload", value: `${s.remaining_job_workload_hours}h`, sub: "Open job backlog", accent: "text-amber-700 dark:text-amber-400" },
    { label: "Planned Utilization", value: s.planned_utilization_pct !== null ? `${s.planned_utilization_pct}%` : "N/A", sub: "Allocated / Net" },
    { label: "Actual Utilization", value: s.actual_utilization_pct !== null ? `${s.actual_utilization_pct}%` : "N/A", sub: "Productive / Net" },
    { label: "Overloaded / Underutil.", value: `${s.overloaded_machines_count} / ${s.underutilized_machines_count}`, sub: "Machines flagged", accent: s.overloaded_machines_count > 0 ? "text-red-600" : "" },
  ];

  return (
    <div className="space-y-4">
      {/* Header + Period Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Machine Capacity & Utilization Dashboard</h1>
          <p className="text-xs text-slate-500">
            Centralized machine capacity availability, workload balance, utilization, and delivery feasibility ({data.start_date} to {data.end_date}).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex overflow-hidden rounded border border-slate-300 dark:border-slate-700">
            {(["daily", "weekly", "monthly", "custom"] as PeriodFilter[]).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setPeriod(p)}
                className={`px-3 py-1.5 font-semibold capitalize ${
                  period === p ? "bg-navy-800 text-white" : "bg-white hover:bg-slate-50 dark:bg-slate-900"
                }`}
              >
                {p}
              </button>
            ))}
          </div>

          {period === "custom" && (
            <div className="flex items-center gap-1.5">
              <input
                type="date"
                value={customStart}
                onChange={(e) => setCustomStart(e.target.value)}
                className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-800"
              />
              <span>→</span>
              <input
                type="date"
                value={customEnd}
                onChange={(e) => setCustomEnd(e.target.value)}
                className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
          )}

          <button
            type="button"
            onClick={() => navigate("/capacity-checker")}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white hover:bg-navy-700"
          >
            <Calculator className="h-3.5 w-3.5" /> Check New Job Capacity
          </button>
        </div>
      </div>

      {/* Primary Capacity KPI Grid */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
        {capacityCards.map((c) => (
          <div
            key={c.label}
            className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900"
          >
            <div className="truncate text-[11px] font-medium text-slate-500 dark:text-slate-400">{c.label}</div>
            <div className={`mt-1 text-xl font-bold tabular-nums ${c.accent || "text-slate-900 dark:text-white"}`}>
              {c.value}
            </div>
            <div className="mt-0.5 truncate text-[10px] text-slate-400">{c.sub}</div>
          </div>
        ))}
      </div>

      {/* Empty Database Setup Prompt */}
      {data.machine_capacity_rows.length === 0 && (
        <div className="rounded-lg border border-dashed border-navy-300 bg-white p-6 text-center dark:border-navy-700 dark:bg-slate-900">
          <Cpu className="mx-auto h-8 w-8 text-navy-700 dark:text-blue-400" />
          <h2 className="mt-2 text-base font-bold text-navy-950 dark:text-white">
            No Machines Configured Yet
          </h2>
          <p className="mx-auto mt-1 max-w-xl text-xs text-slate-500">
            Start from a clean database by adding your actual shop-floor machines, configuring working calendars and shifts,
            creating tool jobs, and planning allocations. Capacity, utilization, and Excel/CSV reports calculate dynamically.
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2 text-xs">
            {hasPermission("machines:write") && (
              <button
                type="button"
                onClick={() => navigate("/machines")}
                className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3.5 py-2 font-semibold text-white hover:bg-navy-700"
              >
                <Plus className="h-3.5 w-3.5" /> Add Machine
              </button>
            )}
            <button
              type="button"
              onClick={() => navigate("/calendar")}
              className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-2 font-semibold hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800"
            >
              <Calendar className="h-3.5 w-3.5" /> Configure Working Hours
            </button>
            {hasPermission("jobs:create") && (
              <button
                type="button"
                onClick={() => navigate("/jobs")}
                className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-2 font-semibold hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800"
              >
                <Wrench className="h-3.5 w-3.5" /> Create Tool Job
              </button>
            )}
            {hasPermission("imports:execute") && (
              <button
                type="button"
                onClick={() => navigate("/import")}
                className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-2 font-semibold text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
              >
                <Upload className="h-3.5 w-3.5" /> Optional: Import Excel Schedule
              </button>
            )}
          </div>
        </div>
      )}

      {/* Machine-Wise Capacity Table */}
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2.5 dark:border-slate-800">
          <h2 className="flex items-center gap-2 text-sm font-bold text-navy-950 dark:text-white">
            <Cpu className="h-4 w-4 text-navy-700 dark:text-blue-400" />
            Machine-Wise Available Hours & Utilization
          </h2>
          <button
            type="button"
            onClick={() => navigate("/machine-capacity")}
            className="text-xs font-semibold text-navy-700 hover:underline dark:text-blue-400"
          >
            Open Detailed Machine Capacity →
          </button>
        </div>
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
            <tr>
              <th className="px-3 py-2">Machine</th>
              <th className="px-3 py-2">Category</th>
              <th className="px-3 py-2 text-right">Daily Hrs</th>
              <th className="px-3 py-2 text-right">Gross (h)</th>
              <th className="px-3 py-2 text-right">Maint/BD (h)</th>
              <th className="px-3 py-2 text-right">Net Avail (h)</th>
              <th className="px-3 py-2 text-right">Allocated (h)</th>
              <th className="px-3 py-2 text-right">Productive (h)</th>
              <th className="px-3 py-2 text-right">Unallocated (h)</th>
              <th className="px-3 py-2 text-right">Planned %</th>
              <th className="px-3 py-2 text-right">Actual %</th>
              <th className="px-3 py-2">Capacity Status</th>
              <th className="px-3 py-2">Upcoming Job</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {data.machine_capacity_rows.map((m: any) => (
              <tr key={m.machine_id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                <td className="px-3 py-2 font-semibold">
                  <span className="mr-1.5 font-mono text-navy-800 dark:text-blue-400">{m.machine_code}</span>
                  {m.machine_name}
                </td>
                <td className="px-3 py-2 text-slate-500">{m.category_name}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.daily_configured_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.gross_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums text-amber-700 dark:text-amber-400">
                  {(m.downtime_hours ?? (m.maintenance_hours + m.breakdown_hours)).toFixed(2)}
                </td>
                <td className="px-3 py-2 text-right tabular-nums font-semibold">{m.net_capacity_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums text-blue-700 dark:text-blue-400">{m.allocated_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums text-emerald-700 dark:text-emerald-400">{m.confirmed_productive_hours}</td>
                <td className={`px-3 py-2 text-right tabular-nums font-bold ${m.unallocated_hours < 0 ? "text-red-600" : "text-teal-700 dark:text-teal-400"}`}>
                  {m.unallocated_hours}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">
                  {m.planned_utilization_pct !== null ? `${m.planned_utilization_pct}%` : "N/A"}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">
                  {m.actual_utilization_pct !== null ? `${m.actual_utilization_pct}%` : "N/A"}
                </td>
                <td className="px-3 py-2"><StatusBadge status={m.capacity_status} /></td>
                <td className="px-3 py-2 text-[11px]">
                  {m.upcoming_job ? `${m.upcoming_job.job_number} (${m.upcoming_job.remaining_hours}h)` : "-"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Charts & Capacity Alerts */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase text-slate-500">
            Machine Net Capacity vs Allocated vs Confirmed Productive Hours
          </h3>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.machine_capacity_rows}>
                <CartesianGrid strokeDasharray="3 3" stroke="#CBD5E1" />
                <XAxis dataKey="machine_code" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="net_capacity_hours" name="Net Capacity (h)" fill="#64748B" />
                <Bar dataKey="allocated_hours" name="Allocated (h)" fill="#1E3A5F" />
                <Bar dataKey="confirmed_productive_hours" name="Productive (h)" fill="#0D9488" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase text-slate-500">
            Daily Capacity vs Allocated Load Trend
          </h3>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.daily_capacity_series}>
                <CartesianGrid strokeDasharray="3 3" stroke="#CBD5E1" />
                <XAxis dataKey="date" tick={{ fontSize: 10 }} tickFormatter={(v) => v.slice(5)} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="net_capacity_hours" name="Net Capacity (h)" fill="#94A3B8" />
                <Bar dataKey="allocated_hours" name="Allocated (h)" fill="#2563EB" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Overloaded, Underutilized & Estimated Completion Dates */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 flex items-center gap-1.5 text-xs font-bold uppercase text-red-700 dark:text-red-400">
            <AlertTriangle className="h-4 w-4" /> Overloaded Machines
          </h3>
          <div className="space-y-1.5 text-xs">
            {data.overloaded_machines.length === 0 ? (
              <div className="flex items-center gap-1.5 text-emerald-700 dark:text-emerald-400">
                <CheckCircle2 className="h-4 w-4" /> No overloaded machines in selected period.
              </div>
            ) : (
              data.overloaded_machines.map((m: any) => (
                <div key={m.machine_id} className="flex justify-between rounded border border-red-200 bg-red-50 p-2 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
                  <strong>{m.machine_code} — {m.machine_name}</strong>
                  <span className="tabular-nums font-bold">{m.allocated_hours}h / {m.net_capacity_hours}h ({m.planned_utilization_pct}%)</span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 flex items-center gap-1.5 text-xs font-bold uppercase text-amber-700 dark:text-amber-400">
            <TrendingDown className="h-4 w-4" /> Underutilized Machines (&lt;50%)
          </h3>
          <div className="space-y-1.5 text-xs">
            {data.underutilized_machines.length === 0 ? (
              <div className="text-slate-500">
                {data.machine_capacity_rows.length === 0
                  ? "No machines configured."
                  : "No machines flagged as underutilized in this period."}
              </div>
            ) : (
              data.underutilized_machines.map((m: any) => (
                <div key={m.machine_id} className="flex justify-between rounded bg-slate-50 p-2 dark:bg-slate-800">
                  <span><strong>{m.machine_code}</strong> — {m.machine_name}</span>
                  <span className="tabular-nums">{m.unallocated_hours}h free ({m.planned_utilization_pct ?? 0}%)</span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-bold uppercase text-slate-600 dark:text-slate-400">
            Estimated Job Completion Dates
          </h3>
          <div className="max-h-52 space-y-1.5 overflow-y-auto text-xs">
            {data.estimated_job_completions.map((j: any) => (
              <div key={j.job_id} className="flex items-center justify-between rounded bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800">
                <div className="truncate pr-2">
                  <span className="font-semibold">{j.job_number}</span> ({j.machine_code || "Unassigned"})
                </div>
                <div className="flex items-center gap-2 shrink-0 tabular-nums">
                  <span>{j.remaining_workload_hours}h</span>
                  <span className="font-semibold text-navy-800 dark:text-blue-400">{j.estimated_completion_date || "TBD"}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
