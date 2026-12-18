import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { apiFetch } from "../services/api";
import { formatIstDateTime } from "../utils/time";

export function AuditLogsPage() {
  const [action, setAction] = useState("");
  const [actor, setActor] = useState("");

  const { data: logs = [], isLoading } = useQuery({
    queryKey: ["audit-logs", action, actor],
    queryFn: () => {
      const qs = new URLSearchParams({ page_size: "100" });
      if (action) qs.set("action", action);
      if (actor) qs.set("actor_username", actor);
      return apiFetch<any[]>(`/audit-logs?${qs.toString()}`);
    },
  });

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold text-navy-950 dark:text-white">Immutable Audit Logs</h1>
        <p className="text-xs text-slate-500">Tamper-evident chronological trail of production, scheduling, security, and report operations.</p>
      </div>

      <div className="flex flex-wrap gap-2 rounded-lg border border-slate-200 bg-white p-2.5 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="relative flex-1 min-w-[180px]">
          <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
          <input
            value={action}
            onChange={(e) => setAction(e.target.value)}
            placeholder="Filter action (e.g., JOB_PAUSE, URGENT)..."
            className="w-full rounded border border-slate-300 py-1.5 pl-8 pr-2.5 dark:border-slate-700 dark:bg-slate-800"
          />
        </div>
        <input
          value={actor}
          onChange={(e) => setActor(e.target.value)}
          placeholder="Filter actor username..."
          className="rounded border border-slate-300 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
        />
      </div>

      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
            <tr>
              <th className="px-3 py-2.5">Timestamp</th>
              <th className="px-3 py-2.5">Actor</th>
              <th className="px-3 py-2.5">Action</th>
              <th className="px-3 py-2.5">Entity</th>
              <th className="px-3 py-2.5">Reason / Details</th>
              <th className="px-3 py-2.5">Correlation ID</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {isLoading ? (
              <tr><td colSpan={6} className="p-4 text-center text-slate-500">Loading audit logs...</td></tr>
            ) : logs.map((l) => (
              <tr key={l.id}>
                <td className="px-3 py-2 tabular-nums whitespace-nowrap">{formatIstDateTime(l.created_at)}</td>
                <td className="px-3 py-2 font-semibold">{l.actor_username}</td>
                <td className="px-3 py-2 font-mono text-navy-800 dark:text-blue-400">{l.action}</td>
                <td className="px-3 py-2">{l.entity_type} #{l.entity_id || "-"}</td>
                <td className="px-3 py-2 text-slate-600 dark:text-slate-400">
                  {l.reason || (l.updated_values ? JSON.stringify(l.updated_values) : "-")}
                </td>
                <td className="px-3 py-2 font-mono text-[10px] text-slate-400">{l.correlation_id?.slice(0, 12)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

