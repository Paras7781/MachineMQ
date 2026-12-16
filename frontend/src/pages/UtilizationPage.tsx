import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";

type UtilPeriod = "daily" | "weekly" | "monthly";

export function UtilizationPage({
  planningYear,
  planningMonth,
}: {
  planningYear: number;
  planningMonth: number;
}) {
  const [period, setPeriod] = useState<UtilPeriod>("monthly");
  const [anchorDate, setAnchorDate] = useState(() => new Date().toISOString().slice(0, 10));

  const { data, isLoading } = useQuery({
    queryKey: ["utilization", planningYear, planningMonth, period, anchorDate],
    queryFn: () => {
      const qs = new URLSearchParams({
        year: String(planningYear),
        month: String(planningMonth),
        period,
      });
      if (period !== "monthly") qs.set("start_date", anchorDate);
      return apiFetch<any>(`/utilization?${qs.toString()}`);
    },
  });

  if (isLoading || !data) {
    return <div className="p-6 text-sm text-slate-500">Calculating machine and category utilization...</div>;
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">
            Machine & Category Utilization ({new Date(planningYear, planningMonth - 1, 1).toLocaleString("en-US", { month: "long", year: "numeric" })})
          </h1>
          <p className="text-xs text-slate-500">
            Utilization across {data.start_date} → {data.end_date}: allocated and actual machining hours divided by net available capacity.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex overflow-hidden rounded border border-slate-300 dark:border-slate-700">
            {(["daily", "weekly", "monthly"] as UtilPeriod[]).map((p) => (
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
          {period !== "monthly" && (
            <input
              type="date"
              value={anchorDate}
              onChange={(e) => setAnchorDate(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-800"
            />
          )}
        </div>
      </div>

      {/* Overall Summary Banner */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8">
        {[
          ["Available Hrs", `${data.overall.available_hours}h`],
          ["Planned Hrs", `${data.overall.planned_hours}h`],
          ["Actual Hrs", `${data.overall.actual_hours}h`],
          ["Balance Hrs", `${data.overall.balance_hours}h`],
          ["Planned Util.", data.overall.planned_utilization_pct !== null ? `${data.overall.planned_utilization_pct}%` : "N/A"],
          ["Actual Util.", data.overall.actual_utilization_pct !== null ? `${data.overall.actual_utilization_pct}%` : "N/A"],
          ["Overloaded", `${data.overall.overloaded_count ?? 0}`],
          ["Underutilized", `${data.overall.underutilized_count ?? 0}`],
        ].map(([label, val]) => (
          <div key={label} className="rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
            <div className="text-[11px] text-slate-500">{label}</div>
            <div className="mt-1 text-lg font-bold tabular-nums">{val}</div>
          </div>
        ))}
      </div>

      {/* Chart */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-2 text-xs font-semibold uppercase text-slate-500">Machine Utilization Comparison</h2>
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data.machines}>
              <CartesianGrid strokeDasharray="3 3" stroke="#CBD5E1" />
              <XAxis dataKey="machine_code" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} />
              <Tooltip />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar dataKey="planned_utilization_pct" name="Planned Util %" fill="#1E3A5F" />
              <Bar dataKey="actual_utilization_pct" name="Actual Util %" fill="#0D9488" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Machine-wise Table */}
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
            <tr>
              <th className="px-3 py-2.5">Machine</th>
              <th className="px-3 py-2.5">Name</th>
              <th className="px-3 py-2.5">Category</th>
              <th className="px-3 py-2.5 text-right">Available (h)</th>
              <th className="px-3 py-2.5 text-right">Planned (h)</th>
              <th className="px-3 py-2.5 text-right">Actual (h)</th>
              <th className="px-3 py-2.5 text-right">Balance (h)</th>
              <th className="px-3 py-2.5 text-right">Planned %</th>
              <th className="px-3 py-2.5 text-right">Actual %</th>
              <th className="px-3 py-2.5">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {data.machines.map((m: any) => (
              <tr key={m.machine_id}>
                <td className="px-3 py-2 font-mono font-bold">{m.machine_code}</td>
                <td className="px-3 py-2 font-medium">{m.machine_name}</td>
                <td className="px-3 py-2">{m.category_name}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.available_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.planned_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{m.actual_hours}</td>
                <td className={`px-3 py-2 text-right tabular-nums font-semibold ${m.balance_hours < 0 ? "text-red-600" : ""}`}>
                  {m.balance_hours}
                </td>
                <td className="px-3 py-2 text-right tabular-nums font-semibold">
                  {m.planned_utilization_pct !== null ? `${m.planned_utilization_pct}%` : "N/A"}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">
                  {m.actual_utilization_pct !== null ? `${m.actual_utilization_pct}%` : "N/A"}
                </td>
                <td className="px-3 py-2">
                  <StatusBadge status={m.capacity_status || "AVAILABLE"} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Category Summary */}
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="border-b px-3 py-2 text-xs font-bold dark:border-slate-800">Category-Wise Utilization</div>
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
            <tr>
              <th className="px-3 py-2">Category</th>
              <th className="px-3 py-2 text-right">Available (h)</th>
              <th className="px-3 py-2 text-right">Planned (h)</th>
              <th className="px-3 py-2 text-right">Actual (h)</th>
              <th className="px-3 py-2 text-right">Balance (h)</th>
              <th className="px-3 py-2 text-right">Planned %</th>
              <th className="px-3 py-2 text-right">Actual %</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {data.categories.map((c: any) => (
              <tr key={c.category_name}>
                <td className="px-3 py-2 font-semibold">{c.category_name}</td>
                <td className="px-3 py-2 text-right tabular-nums">{c.available_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{c.planned_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{c.actual_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{c.balance_hours}</td>
                <td className="px-3 py-2 text-right tabular-nums">{c.planned_utilization_pct ?? "N/A"}%</td>
                <td className="px-3 py-2 text-right tabular-nums">{c.actual_utilization_pct ?? "N/A"}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

