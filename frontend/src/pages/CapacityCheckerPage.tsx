import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertTriangle, Calculator, CheckCircle2, Sparkles } from "lucide-react";
import { apiFetch } from "../services/api";
import { useAuth } from "../hooks/useAuth";
import { StatusBadge } from "../components/ui/Badges";
import type { MachineCategory } from "../types";

export function CapacityCheckerPage() {
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();

  const todayStr = new Date().toISOString().slice(0, 10);
  const weekAhead = (() => {
    const d = new Date();
    d.setDate(d.getDate() + 7);
    return d.toISOString().slice(0, 10);
  })();

  const [toolName, setToolName] = useState("");
  const [jobNumber, setJobNumber] = useState("");
  const [requiredHours, setRequiredHours] = useState(24);
  const [setupHours, setSetupHours] = useState(0.5);
  const [categoryId, setCategoryId] = useState<string>("");
  const [specs, setSpecs] = useState("");
  const [earliestStart, setEarliestStart] = useState(todayStr);
  const [deadline, setDeadline] = useState(weekAhead);
  const [priority, setPriority] = useState("NORMAL");
  const [result, setResult] = useState<any | null>(null);
  const [acceptedMsg, setAcceptedMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const { data: categories = [] } = useQuery({
    queryKey: ["machine-categories"],
    queryFn: () => apiFetch<MachineCategory[]>("/machines/categories"),
  });

  const evalMut = useMutation({
    mutationFn: () =>
      apiFetch<any>("/capacity/checker/evaluate", {
        method: "POST",
        body: JSON.stringify({
          tool_name: toolName,
          required_hours: Number(requiredHours),
          setup_hours: Number(setupHours),
          required_specifications: specs || null,
          category_id: categoryId ? Number(categoryId) : null,
          earliest_start_date: earliestStart,
          delivery_deadline: deadline,
          priority,
        }),
      }),
    onSuccess: (res) => {
      setErr(null);
      setAcceptedMsg(null);
      setResult(res);
    },
    onError: (e: any) => setErr(e?.message || "Capacity evaluation failed"),
  });

  const acceptMut = useMutation({
    mutationFn: (cand: any) =>
      apiFetch<any>("/capacity/checker/accept", {
        method: "POST",
        body: JSON.stringify({
          job_number: jobNumber || null,
          tool_name: toolName,
          operation_type: cand.category_name || "General machining",
          required_hours: Number(requiredHours),
          setup_hours: Number(setupHours),
          machine_id: cand.machine_id,
          compatible_machine_ids: (result?.candidates || []).map((c: any) => c.machine_id),
          delivery_deadline: deadline,
          priority,
          allocations: cand.proposed_allocations.map((a: any) => ({
            allocation_date: a.date,
            hours: a.hours,
          })),
        }),
      }),
    onSuccess: (res) => {
      setErr(null);
      setAcceptedMsg(`Confirmed and scheduled ${res.job_number} on ${res.machine_code} (${res.allocations_created} daily slots created).`);
      queryClient.invalidateQueries();
    },
    onError: (e: any) => setErr(e?.message || "Failed to accept and schedule job"),
  });

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold text-navy-950 dark:text-white">New Job Capacity Checker</h1>
        <p className="text-xs text-slate-500">
          Evaluate whether a new job can be accepted before committing: checks compatible machines, free slots, estimated completion, shortages, and overload impact.
        </p>
      </div>

      {/* Input Form */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        {err && <div className="mb-3 rounded border border-red-300 bg-red-50 p-2.5 text-xs text-red-800">{err}</div>}
        {acceptedMsg && (
          <div className="mb-3 flex items-center gap-2 rounded border border-emerald-300 bg-emerald-50 p-2.5 text-xs font-semibold text-emerald-900">
            <CheckCircle2 className="h-4 w-4" />
            <span>{acceptedMsg}</span>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label className="mb-1 block font-semibold">Tool Name *</label>
            <input
              value={toolName}
              onChange={(e) => setToolName(e.target.value)}
              placeholder="e.g., Die Block Rev-2"
              className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="mb-1 block font-semibold">Required Machining Hours *</label>
            <input
              type="number"
              step="0.5"
              min="0.5"
              value={requiredHours}
              onChange={(e) => setRequiredHours(Number(e.target.value))}
              className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="mb-1 block font-semibold">Setup Hours</label>
            <input
              type="number"
              step="0.25"
              min="0"
              value={setupHours}
              onChange={(e) => setSetupHours(Number(e.target.value))}
              className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="mb-1 block font-semibold">Machining Category</label>
            <select
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            >
              <option value="">Any Category</option>
              {categories.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block font-semibold">Required Specifications / Operation</label>
            <input
              value={specs}
              onChange={(e) => setSpecs(e.target.value)}
              placeholder="e.g., Finish, 2-4meter, Contouring"
              className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="mb-1 block font-semibold">Earliest Start Date *</label>
            <input
              type="date"
              value={earliestStart}
              onChange={(e) => setEarliestStart(e.target.value)}
              className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="mb-1 block font-semibold">Delivery Deadline *</label>
            <input
              type="date"
              value={deadline}
              onChange={(e) => setDeadline(e.target.value)}
              className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <div>
            <label className="mb-1 block font-semibold">Priority</label>
            <select
              value={priority}
              onChange={(e) => setPriority(e.target.value)}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            >
              {["LOW", "NORMAL", "HIGH", "URGENT"].map((p) => (
                <option key={p} value={p}>{p}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3 dark:border-slate-800">
          <div className="text-xs text-slate-500">
            Optional Job No. if confirming:{" "}
            <input
              value={jobNumber}
              onChange={(e) => setJobNumber(e.target.value)}
              placeholder="Auto JOB-..."
              className="ml-1 rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <button
            type="button"
            disabled={!toolName.trim() || evalMut.isPending}
            onClick={() => evalMut.mutate()}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-4 py-2 text-xs font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
          >
            <Calculator className="h-4 w-4" /> Check Capacity & Feasibility
          </button>
        </div>
      </div>

      {/* Results */}
      {result && (
        <div className="space-y-3">
          <div
            className={`flex items-center justify-between rounded-lg border p-3.5 text-xs ${
              result.can_accept_within_deadline
                ? "border-emerald-300 bg-emerald-50 text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/30 dark:text-emerald-200"
                : "border-red-300 bg-red-50 text-red-950 dark:border-red-800 dark:bg-red-950/30 dark:text-red-200"
            }`}
          >
            <div className="flex items-center gap-2 font-semibold">
              {result.can_accept_within_deadline ? <CheckCircle2 className="h-4 w-4" /> : <AlertTriangle className="h-4 w-4" />}
              <span>
                {result.can_accept_within_deadline
                  ? `Feasible: ${result.recommended_machine?.machine_code} can absorb ${result.total_required_hours}h and complete by ${result.recommended_machine?.estimated_completion_date}.`
                  : `Capacity Shortage: No compatible machine can finish ${result.total_required_hours}h before ${result.delivery_deadline} without overload/reallocation.`}
              </span>
            </div>
            <span>{result.compatible_machines_count} compatible machine(s)</span>
          </div>

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {result.compatible_machines_count === 0 && (
              <div className="lg:col-span-2 rounded-lg border border-dashed border-slate-300 bg-white p-6 text-center text-xs dark:border-slate-700 dark:bg-slate-900">
                <div className="font-semibold text-slate-800 dark:text-slate-100">No Active Compatible Machines Configured</div>
                <p className="mt-1 text-slate-500">
                  Add machining centers or adjust machine categories/specifications in Machine Master before evaluating capacity.
                </p>
                <Link
                  to="/machines"
                  className="mt-3 inline-block rounded bg-navy-800 px-3.5 py-2 font-semibold text-white hover:bg-navy-700"
                >
                  Open Machine Master
                </Link>
              </div>
            )}
            {result.candidates.map((cand: any) => (
              <div
                key={cand.machine_id}
                className={`rounded-lg border bg-white p-4 text-xs dark:bg-slate-900 ${
                  cand.is_recommended ? "border-navy-700 ring-1 ring-navy-700/30 dark:border-blue-500" : "border-slate-200 dark:border-slate-800"
                }`}
              >
                <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-2 dark:border-slate-800">
                  <div>
                    <div className="flex items-center gap-2 font-bold text-sm">
                      <span className="font-mono text-navy-800 dark:text-blue-400">{cand.machine_code}</span>
                      <span>{cand.machine_name}</span>
                      {cand.is_recommended && (
                        <span className="inline-flex items-center gap-1 rounded bg-navy-800 px-2 py-0.5 text-[10px] text-white">
                          <Sparkles className="h-3 w-3" /> Recommended
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-500">{cand.category_name} • {cand.specifications || "-"}</div>
                  </div>
                  <StatusBadge status={cand.can_meet_deadline ? "AVAILABLE" : "OVERLOAD"} />
                </div>

                <div className="mt-3 grid grid-cols-3 gap-2 rounded bg-slate-50 p-2.5 text-[11px] tabular-nums dark:bg-slate-800">
                  <div>Window Net: <strong>{cand.window_net_capacity_hours}h</strong></div>
                  <div>Free Avail: <strong>{cand.window_available_hours}h</strong></div>
                  <div className={cand.capacity_shortage_hours > 0 ? "text-red-600 font-bold" : ""}>
                    Shortage: <strong>{cand.capacity_shortage_hours}h</strong>
                  </div>
                  <div>Earliest Slot: <strong>{cand.earliest_slot_date || "-"}</strong></div>
                  <div>Est. Finish: <strong>{cand.estimated_completion_date || "Beyond +60d"}</strong></div>
                  <div>Util Impact: <strong>{cand.current_utilization_pct ?? 0}% → {cand.projected_utilization_pct ?? 0}%</strong></div>
                </div>

                {cand.proposed_allocations.length > 0 && (
                  <div className="mt-2.5 max-h-28 overflow-y-auto rounded border border-slate-100 p-2 text-[11px] dark:border-slate-800">
                    <div className="mb-1 font-semibold text-slate-600 dark:text-slate-400">Proposed Daily Slot Impact:</div>
                    {cand.proposed_allocations.map((a: any) => (
                      <div key={a.date} className="flex justify-between tabular-nums">
                        <span>{a.date}</span>
                        <span>+{a.hours}h (free after: {a.day_remaining_after_hours}h)</span>
                      </div>
                    ))}
                  </div>
                )}

                {hasPermission("jobs:create") && hasPermission("planning:edit") && (
                  <div className="mt-3 flex justify-end">
                    <button
                      type="button"
                      disabled={acceptMut.isPending}
                      onClick={() => acceptMut.mutate(cand)}
                      className="rounded bg-emerald-700 px-3 py-1.5 font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
                    >
                      Confirm & Schedule on {cand.machine_code}
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
