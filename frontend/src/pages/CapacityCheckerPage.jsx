import React, { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertTriangle, Calculator, CheckCircle2, Info, Sparkles } from "lucide-react";
import { apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";
import { SearchableSelect } from "../components/ui/SearchableSelect";
import { NestedClassificationSelect } from "../components/ui/NestedClassificationSelect";
import { JobGroupingSection } from "../components/ui/JobGroupingSection";
export function CapacityCheckerPage() {
    const queryClient = useQueryClient();
    const todayStr = new Date().toISOString().slice(0, 10);
    const weekAhead = (() => {
        const d = new Date();
        d.setDate(d.getDate() + 7);
        return d.toISOString().slice(0, 10);
    })();
    const [jobOrder, setJobOrder] = useState("");
    const [jobNumber, setJobNumber] = useState("");
    const [catalogToolId, setCatalogToolId] = useState("");
    const [catalogDescId, setCatalogDescId] = useState("");
    const [selectedGroupId, setSelectedGroupId] = useState("");
    const [requiredHours, setRequiredHours] = useState(24);
    const [setupHours, setSetupHours] = useState(0.5);
    const [categoryId, setCategoryId] = useState("");
    const [selectedMachineId, setSelectedMachineId] = useState("");
    const [earliestStart, setEarliestStart] = useState(todayStr);
    const [deadline, setDeadline] = useState(weekAhead);
    const [priority, setPriority] = useState("NORMAL");
    const [result, setResult] = useState(null);
    const [lateConfirmedMap, setLateConfirmedMap] = useState({});
    const [acceptedMsg, setAcceptedMsg] = useState(null);
    const [err, setErr] = useState(null);
    const { data: categories = [] } = useQuery({
        queryKey: ["machine-categories"],
        queryFn: () => apiFetch("/machines/categories"),
    });
    const { data: machines = [] } = useQuery({
        queryKey: ["machines", false],
        queryFn: () => apiFetch("/machines?include_inactive=false"),
    });
    const { data: toolsTree, isLoading: toolsLoading } = useQuery({
        queryKey: ["tools-catalog-tree"],
        queryFn: () => apiFetch("/tools-catalog/tree"),
    });
    const catalogTools = useMemo(() => (Array.isArray(toolsTree?.tools) ? toolsTree.tools : []), [toolsTree]);
    const selectedTool = useMemo(() => catalogTools.find((t) => String(t.id) === String(catalogToolId)) || null, [catalogTools, catalogToolId]);
    const availableDescriptions = useMemo(() => selectedTool?.descriptions || [], [selectedTool]);
    const toolOptions = useMemo(() => catalogTools.map((t) => ({ value: String(t.id), label: t.name })), [catalogTools]);
    const descriptionOptions = useMemo(() => availableDescriptions.map((d) => ({ value: String(d.id), label: d.name })), [availableDescriptions]);
    useEffect(() => {
        if (catalogToolId && !selectedTool && catalogTools.length > 0) {
            setCatalogToolId("");
            setCatalogDescId("");
        }
        else if (catalogDescId && !availableDescriptions.some((d) => String(d.id) === String(catalogDescId)) && availableDescriptions.length > 0) {
            setCatalogDescId("");
        }
    }, [catalogTools, selectedTool, availableDescriptions, catalogToolId, catalogDescId]);
    const addToolMut = useMutation({
        mutationFn: (name) => apiFetch("/tools-catalog/tools", {
            method: "POST",
            body: JSON.stringify({ name }),
        }),
        onSuccess: (created) => {
            queryClient.setQueryData(["tools-catalog-tree"], (prev) => {
                const existing = Array.isArray(prev?.tools) ? prev.tools : [];
                if (existing.some((t) => String(t.id) === String(created.id)))
                    return prev;
                return { tools: [...existing, { id: created.id, name: created.name, descriptions: [] }] };
            });
            queryClient.invalidateQueries({ queryKey: ["tools-catalog-tree"] });
        },
    });
    const addDescMut = useMutation({
        mutationFn: ({ tool_id, name }) => apiFetch("/tools-catalog/descriptions", {
            method: "POST",
            body: JSON.stringify({ tool_id: Number(tool_id), name }),
        }),
        onSuccess: (created) => {
            queryClient.setQueryData(["tools-catalog-tree"], (prev) => {
                const existing = Array.isArray(prev?.tools) ? prev.tools : [];
                return {
                    tools: existing.map((t) => String(t.id) !== String(created.tool_id)
                        ? t
                        : {
                            ...t,
                            descriptions: t.descriptions.some((d) => String(d.id) === String(created.id))
                                ? t.descriptions
                                : [...t.descriptions, { id: created.id, tool_id: created.tool_id, name: created.name }],
                        }),
                };
            });
            queryClient.invalidateQueries({ queryKey: ["tools-catalog-tree"] });
        },
    });
    const categoryOptions = useMemo(() => [
        { value: "", label: "All Categories", sublabel: "Compare across all machine categories" },
        ...categories.map((c) => ({
            value: String(c.id),
            label: c.name,
            sublabel: c.code,
            keywords: `${c.name} ${c.code} ${c.description || ""}`,
        })),
    ], [categories]);
    const eligibleMachines = useMemo(() => {
        if (!categoryId)
            return machines;
        return machines.filter((m) => String(m.category_id) === categoryId);
    }, [machines, categoryId]);
    const machineOptions = useMemo(() => [
        {
            value: "",
            label: "All Eligible Machines",
            sublabel: categoryId
                ? `${eligibleMachines.length} active machine(s) in selected category`
                : `${eligibleMachines.length} active machine(s) shop-wide`,
        },
        ...eligibleMachines.map((m) => ({
            value: String(m.id),
            label: `${m.machine_code} — ${m.machine_name}`,
            sublabel: `${m.category_name} • ${m.daily_available_hours}h/day • ${m.operational_status}`,
            keywords: `${m.machine_code} ${m.machine_name} ${m.category_name} ${m.specifications || ""}`,
        })),
    ], [eligibleMachines, categoryId]);
    // Reset invalid machine selection automatically whenever category changes or machine is removed
    useEffect(() => {
        if (selectedMachineId && !eligibleMachines.some((m) => String(m.id) === selectedMachineId)) {
            setSelectedMachineId("");
        }
    }, [eligibleMachines, selectedMachineId]);
    // Reset stale category selection if deleted elsewhere
    useEffect(() => {
        if (categoryId && !categories.some((c) => String(c.id) === categoryId)) {
            setCategoryId("");
            setSelectedMachineId("");
        }
    }, [categories, categoryId]);
    const evalMut = useMutation({
        mutationFn: () => {
            if (!jobOrder.trim()) {
                throw new Error("Job Order is required.");
            }
            if (!Number.isFinite(Number(requiredHours)) || Number(requiredHours) <= 0) {
                throw new Error("Required Machining Hours must be greater than 0.");
            }
            return apiFetch("/capacity/checker/evaluate", {
                method: "POST",
                body: JSON.stringify({
                    job_order: jobOrder.trim(),
                    tool_name: jobOrder.trim(),
                    required_hours: Number(requiredHours),
                    setup_hours: Number(setupHours),
                    category_id: categoryId ? Number(categoryId) : null,
                    selected_machine_id: selectedMachineId ? Number(selectedMachineId) : null,
                    earliest_start_date: earliestStart,
                    delivery_deadline: deadline,
                    priority,
                }),
            });
        },
        onSuccess: (res) => {
            setErr(null);
            setAcceptedMsg(null);
            setLateConfirmedMap({});
            setResult(res);
        },
        onError: (e) => setErr(e?.message || "Capacity evaluation failed"),
    });
    const acceptMut = useMutation({
        mutationFn: (cand) => apiFetch("/capacity/checker/accept", {
            method: "POST",
            body: JSON.stringify({
                job_number: jobNumber || null,
                job_order: jobOrder.trim(),
                tool_name: jobOrder.trim(),
                operation_type: cand.category_name || "General machining",
                catalog_tool_id: catalogToolId ? Number(catalogToolId) : null,
                catalog_item_description_id: catalogDescId ? Number(catalogDescId) : null,
                group_id: selectedGroupId ? Number(selectedGroupId) : null,
                required_hours: Number(requiredHours),
                setup_hours: Number(setupHours),
                machine_id: cand.machine_id,
                compatible_machine_ids: (result?.candidates || []).map((c) => c.machine_id),
                delivery_deadline: deadline,
                priority,
                confirm_late_delivery: Boolean(cand.can_meet_deadline || lateConfirmedMap[cand.machine_id]),
                allocations: cand.proposed_allocations.map((a) => ({
                    allocation_date: a.date,
                    hours: a.hours,
                })),
            }),
        }),
        onSuccess: (res) => {
            setErr(null);
            setAcceptedMsg(`Confirmed and scheduled Job Order '${jobOrder.trim()}' (${res.job_number}) on ${res.machine_code} (${res.allocations_created} daily slots created).`);
            queryClient.invalidateQueries();
        },
        onError: (e) => {
            setAcceptedMsg(null);
            setErr(e?.message || "Failed to accept and schedule job order");
        },
    });
    return (<div className="space-y-4">
      <div>
        <h1 className="text-lg font-bold text-navy-950 dark:text-white">New Job Capacity Checker</h1>
        <p className="text-xs text-slate-500">
          Simulate capacity for a Job Order before committing: compares eligible machines, planned loads, free capacity, earliest feasible start, completion dates, shortfalls, and downtime impact.
        </p>
      </div>

      {/* Input Form */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        {err && <div className="mb-3 rounded border border-red-300 bg-red-50 p-2.5 text-xs text-red-800">{err}</div>}
        {acceptedMsg && (<div className="mb-3 flex items-center gap-2 rounded border border-emerald-300 bg-emerald-50 p-2.5 text-xs font-semibold text-emerald-900">
            <CheckCircle2 className="h-4 w-4 shrink-0"/>
            <span>{acceptedMsg}</span>
          </div>)}

        <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="checker-job-order" className="mb-1 block font-semibold">Job Order *</label>
            <input id="checker-job-order" value={jobOrder} onChange={(e) => setJobOrder(e.target.value)} placeholder="e.g., JO-2026-104 (Lower Die Block)" className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          <div>
            <label htmlFor="checker-required-hours" className="mb-1 block font-semibold">Required Machining Hours *</label>
            <input id="checker-required-hours" type="number" step="0.5" min="0.5" value={requiredHours} onChange={(e) => setRequiredHours(Number(e.target.value))} className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          <div>
            <label htmlFor="checker-setup-hours" className="mb-1 block font-semibold">Setup Hours</label>
            <input id="checker-setup-hours" type="number" step="0.25" min="0" value={setupHours} onChange={(e) => setSetupHours(Number(e.target.value))} className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          <div>
            <label htmlFor="checker-category-select" className="mb-1 block font-semibold">Required Specifications (Category)</label>
            <SearchableSelect id="checker-category-select" ariaLabel="Required Specifications" value={categoryId} onChange={(val) => setCategoryId(val)} options={categoryOptions} placeholder="All Categories" emptyText="No active machine categories"/>
          </div>
          <div>
            <label htmlFor="checker-machine-select" className="mb-1 block font-semibold">Available Machines</label>
            <SearchableSelect id="checker-machine-select" ariaLabel="Available Machines" value={selectedMachineId} onChange={(val) => setSelectedMachineId(val)} options={machineOptions} placeholder="All Eligible Machines" emptyText="No active machines match selected category"/>
          </div>
          <div>
            <label htmlFor="checker-earliest-start" className="mb-1 block font-semibold">Earliest Start Date *</label>
            <input id="checker-earliest-start" type="date" value={earliestStart} onChange={(e) => setEarliestStart(e.target.value)} className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          <div>
            <label htmlFor="checker-deadline" className="mb-1 block font-semibold">Delivery Deadline *</label>
            <input id="checker-deadline" type="date" value={deadline} onChange={(e) => setDeadline(e.target.value)} className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          <div>
            <label htmlFor="checker-priority" className="mb-1 block font-semibold">Priority</label>
            <select id="checker-priority" value={priority} onChange={(e) => setPriority(e.target.value)} className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800">
              {["LOW", "NORMAL", "HIGH", "URGENT"].map((p) => (<option key={p} value={p}>{p}</option>))}
            </select>
          </div>
        </div>

        <div className="mt-3 grid grid-cols-1 gap-3 border-t border-slate-100 pt-3 text-xs sm:grid-cols-2 dark:border-slate-800">
          <NestedClassificationSelect id="checker-tools-select" label="Tools" addLabel="Add New Tool" value={catalogToolId} onChange={(val) => {
            setCatalogToolId(val);
            setCatalogDescId("");
        }} options={toolOptions} loading={toolsLoading} placeholder="Optional — select tool" emptyText="No tools configured yet" onAddNew={(name) => addToolMut.mutateAsync(name)} adding={addToolMut.isPending}/>
          <NestedClassificationSelect id="checker-item-desc-select" label="Item Description" addLabel="Add New Item Description" value={catalogDescId} onChange={(val) => setCatalogDescId(val)} options={descriptionOptions} disabled={!catalogToolId} disabledHint="Select Tool first" loading={toolsLoading} placeholder="Optional — select item description" emptyText="No descriptions under selected tool" onAddNew={(name) => addDescMut.mutateAsync({ tool_id: catalogToolId, name })} adding={addDescMut.isPending}/>
        </div>

        <JobGroupingSection jobOrder={jobOrder} selectedGroupId={selectedGroupId} onSelectGroupId={setSelectedGroupId} catalogTools={catalogTools} catalogToolId={catalogToolId} toolsLoading={toolsLoading}/>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3 dark:border-slate-800">
          <div className="text-xs text-slate-500">
            Optional Internal Job Code if confirming:{" "}
            <input value={jobNumber} onChange={(e) => setJobNumber(e.target.value)} placeholder="Auto JOB-..." className="ml-1 rounded border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          <button type="button" disabled={!jobOrder.trim() || evalMut.isPending} onClick={() => evalMut.mutate()} className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-4 py-2 text-xs font-semibold text-white hover:bg-navy-700 disabled:opacity-50">
            <Calculator className="h-4 w-4"/> Check Capacity &amp; Feasibility
          </button>
        </div>
      </div>

      {/* Results */}
      {result && (<div className="space-y-3">
          <div className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3.5 text-xs ${result.can_accept_within_deadline
                ? "border-emerald-300 bg-emerald-50 text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/30 dark:text-emerald-200"
                : result.best_available_machine?.estimated_completion_date
                    ? "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200"
                    : "border-red-300 bg-red-50 text-red-950 dark:border-red-800 dark:bg-red-950/30 dark:text-red-200"}`}>
            <div className="flex items-center gap-2 font-semibold">
              {result.can_accept_within_deadline ? <CheckCircle2 className="h-4 w-4 shrink-0"/> : <AlertTriangle className="h-4 w-4 shrink-0"/>}
              <span>
                Job Order <strong>{result.job_order || result.tool_name}</strong> ({result.total_required_hours}h):{" "}
                {result.can_accept_within_deadline
                ? `Feasible — ${result.recommended_machine?.machine_code} (${result.recommended_machine?.machine_name}) can complete by ${result.recommended_machine?.estimated_completion_date}.`
                : result.best_available_machine?.estimated_completion_date
                    ? `Deadline Not Met — Best Available is ${result.best_available_machine.machine_code} (Est. Finish ${result.best_available_machine.estimated_completion_date}, Expected Delay: +${result.best_available_machine.expected_delay_days ?? 0} day(s) past ${result.delivery_deadline}). Explicit confirmation required.`
                    : `Capacity Shortage — None of the evaluated machines can finish within horizon before ${result.delivery_deadline}.`}
              </span>
            </div>
            <span className="font-medium">{result.compatible_machines_count} machine(s) evaluated</span>
          </div>

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {result.compatible_machines_count === 0 && (<div className="lg:col-span-2 rounded-lg border border-dashed border-slate-300 bg-white p-6 text-center text-xs dark:border-slate-700 dark:bg-slate-900">
                <div className="font-semibold text-slate-800 dark:text-slate-100">No Active Eligible Machines Found</div>
                <p className="mt-1 text-slate-500">
                  Add machining centers or adjust machine category filters in Machine Master before evaluating capacity.
                </p>
                <Link to="/machines" className="mt-3 inline-block rounded bg-navy-800 px-3.5 py-2 font-semibold text-white hover:bg-navy-700">
                  Open Machine Master
                </Link>
              </div>)}
            {result.candidates.map((cand) => (<div key={cand.machine_id} className={`rounded-lg border bg-white p-4 text-xs dark:bg-slate-900 ${cand.is_recommended && cand.can_meet_deadline
                    ? "border-navy-700 ring-1 ring-navy-700/30 dark:border-blue-500"
                    : cand.is_best_available_late
                        ? "border-amber-500 ring-1 ring-amber-400/40 dark:border-amber-600"
                        : "border-slate-200 dark:border-slate-800"}`}>
                <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-2 dark:border-slate-800">
                  <div>
                    <div className="flex flex-wrap items-center gap-2 text-sm font-bold">
                      <span className="font-mono text-navy-800 dark:text-blue-400">{cand.machine_code}</span>
                      <span>{cand.machine_name}</span>
                      {cand.is_recommended && cand.can_meet_deadline && (<span className="inline-flex items-center gap-1 rounded bg-navy-800 px-2 py-0.5 text-[10px] text-white">
                          <Sparkles className="h-3 w-3"/> Recommended
                        </span>)}
                      {cand.is_best_available_late && !cand.can_meet_deadline && (<span className="inline-flex items-center gap-1 rounded bg-amber-600 px-2 py-0.5 text-[10px] text-white">
                          <AlertTriangle className="h-3 w-3"/> Best Available — Deadline Not Met
                        </span>)}
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {cand.category_name || "Uncategorized"} • Status: {cand.operational_status} {cand.specifications ? `• ${cand.specifications}` : ""}
                    </div>
                  </div>
                  <StatusBadge status={cand.can_meet_deadline ? "AVAILABLE" : "OVERLOAD"}/>
                </div>

                {Array.isArray(cand.unavailability_reasons) && cand.unavailability_reasons.length > 0 && (<div className="mt-2.5 flex flex-wrap gap-1.5">
                    {cand.unavailability_reasons.map((r, idx) => (<span key={idx} className="inline-flex items-center gap-1 rounded bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-900 dark:bg-amber-950/60 dark:text-amber-200">
                        <Info className="h-3 w-3 shrink-0"/> {r}
                      </span>))}
                  </div>)}

                <div className="mt-3 grid grid-cols-2 gap-2 rounded bg-slate-50 p-2.5 text-[11px] tabular-nums dark:bg-slate-800 sm:grid-cols-4">
                  <div>Avail Hours: <strong>{cand.window_net_capacity_hours}h</strong></div>
                  <div>Planned Load: <strong>{cand.window_allocated_hours}h</strong></div>
                  <div>Remaining Cap: <strong>{cand.window_available_hours}h</strong></div>
                  <div className={cand.capacity_shortage_hours > 0 ? "font-bold text-red-600" : ""}>
                    Shortfall: <strong>{cand.capacity_shortage_hours}h</strong>
                  </div>
                  <div>Earliest Start: <strong>{cand.earliest_slot_date || "-"}</strong></div>
                  <div className={!cand.can_meet_deadline && cand.estimated_completion_date ? "font-bold text-amber-700 dark:text-amber-300" : ""}>
                    Est. Finish: <strong>{cand.estimated_completion_date || "Beyond +60d"}</strong>
                  </div>
                  <div>
                    Expected Delay: <strong className={cand.expected_delay_days > 0 ? "text-red-600" : ""}>
                      {cand.expected_delay_days === null || cand.expected_delay_days === undefined
                    ? "Horizon Exceeded"
                    : cand.expected_delay_days > 0
                        ? `+${cand.expected_delay_days}d`
                        : "On Time"}
                    </strong>
                  </div>
                  <div>
                    Utilization: <strong>{cand.current_utilization_pct ?? 0}% → {cand.projected_utilization_pct ?? 0}%</strong>
                  </div>
                </div>

                {cand.proposed_allocations.length > 0 && (<div className="mt-2.5 max-h-28 overflow-y-auto rounded border border-slate-100 p-2 text-[11px] dark:border-slate-800">
                    <div className="mb-1 font-semibold text-slate-600 dark:text-slate-400">Proposed Daily Slot Impact (Read-only Preview):</div>
                    {cand.proposed_allocations.map((a) => (<div key={a.date} className="flex justify-between tabular-nums">
                        <span>{a.date}</span>
                        <span>+{a.hours}h (free after: {a.day_remaining_after_hours}h)</span>
                      </div>))}
                  </div>)}

                {!cand.can_meet_deadline && (<label className="mt-3 flex items-start gap-2 rounded border border-amber-300 bg-amber-50 p-2 text-[11px] text-amber-950 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
                    <input type="checkbox" checked={Boolean(lateConfirmedMap[cand.machine_id])} onChange={(e) => setLateConfirmedMap((prev) => ({ ...prev, [cand.machine_id]: e.target.checked }))} className="mt-0.5"/>
                    <span>
                      I acknowledge that scheduling on <strong>{cand.machine_code}</strong>{" "}
                      {cand.expected_delay_days > 0
                        ? `misses deadline ${result.delivery_deadline} by +${cand.expected_delay_days} day(s) (${cand.capacity_shortage_hours}h shortfall in window)`
                        : "cannot finish within the evaluation horizon"}{" "}
                      and confirm proceeding anyway.
                    </span>
                  </label>)}

                <div className="mt-3 flex justify-end">
                  <button type="button" disabled={acceptMut.isPending || (!cand.can_meet_deadline && !lateConfirmedMap[cand.machine_id])} onClick={() => acceptMut.mutate(cand)} className={`rounded px-3 py-1.5 font-semibold text-white disabled:opacity-50 ${cand.can_meet_deadline
                    ? "bg-emerald-700 hover:bg-emerald-800"
                    : "bg-amber-700 hover:bg-amber-800"}`}>
                    Confirm &amp; Schedule on {cand.machine_code}
                  </button>
                </div>
              </div>))}
          </div>
        </div>)}
    </div>);
}
