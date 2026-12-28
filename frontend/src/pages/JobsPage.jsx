import React, { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createColumnHelper, flexRender, getCoreRowModel, getSortedRowModel, useReactTable, } from "@tanstack/react-table";
import { CalendarClock, CheckCircle2, FileSpreadsheet, List, Play, Plus, Search, Trash2 } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { SpreadsheetView } from "../components/jobs/SpreadsheetView";
import { apiFetch } from "../services/api";
import { PriorityBadge, ProgressBar, StatusBadge } from "../components/ui/Badges";
import { DeleteConfirmModal } from "../components/ui/DeleteConfirmModal";
import { Modal } from "../components/ui/Modal";
import { formatIstDateTime } from "../utils/time";
const columnHelper = createColumnHelper();
export function JobsPage({ fixedStatus }) {
    const queryClient = useQueryClient();
    const [searchParams, setSearchParams] = useSearchParams();
    const activeTab = !fixedStatus && searchParams.get("tab") === "spreadsheet" ? "spreadsheet" : "master";
    const setActiveTab = (tab) => {
        const next = new URLSearchParams(searchParams);
        if (tab === "spreadsheet")
            next.set("tab", "spreadsheet");
        else
            next.delete("tab");
        setSearchParams(next, { replace: true });
    };
    const [search, setSearch] = useState("");
    const [statusFilter, setStatusFilter] = useState(fixedStatus || "");
    const [priorityFilter, setPriorityFilter] = useState("");
    const [createOpen, setCreateOpen] = useState(false);
    const [editingJob, setEditingJob] = useState(null);
    const [historyJobId, setHistoryJobId] = useState(null);
    const [corrDelta, setCorrDelta] = useState(0);
    const [corrReason, setCorrReason] = useState("");
    const [corrErr, setCorrErr] = useState(null);
    const [reviseAddHours, setReviseAddHours] = useState(5);
    const [reviseReason, setReviseReason] = useState("");
    const [reattribEntryId, setReattribEntryId] = useState(null);
    const [reattribStart, setReattribStart] = useState("");
    const [reattribEnd, setReattribEnd] = useState("");
    const [err, setErr] = useState(null);
    const [deleteJobTarget, setDeleteJobTarget] = useState(null);
    const [deleteJobErr, setDeleteJobErr] = useState(null);
    const [resumeJobTarget, setResumeJobTarget] = useState(null);
    const [resumeConfirm, setResumeConfirm] = useState(false);
    const [resumeErr, setResumeErr] = useState(null);
    const [feedbackMsg, setFeedbackMsg] = useState(null);
    const [jobNumber, setJobNumber] = useState("");
    const [serialNumber, setSerialNumber] = useState("");
    const [toolName, setToolName] = useState("");
    const [operationType, setOperationType] = useState("General Machining");
    const [requiredHours, setRequiredHours] = useState(20);
    const [setupHours, setSetupHours] = useState(0.5);
    const [assignedMachineId, setAssignedMachineId] = useState("");
    const [priority, setPriority] = useState("NORMAL");
    const [customerName, setCustomerName] = useState("");
    const [autoScheduleOnSave, setAutoScheduleOnSave] = useState(false);
    const [scheduleStartDate, setScheduleStartDate] = useState(() => new Date().toISOString().slice(0, 10));
    const [schedJob, setSchedJob] = useState(null);
    const [schedMachineId, setSchedMachineId] = useState("");
    const [schedStartDate, setSchedStartDate] = useState(() => new Date().toISOString().slice(0, 10));
    const [schedPreview, setSchedPreview] = useState(null);
    const [schedErr, setSchedErr] = useState(null);
    const effectiveStatus = fixedStatus || statusFilter;
    const { data: jobsRes, isLoading } = useQuery({
        queryKey: ["jobs", search, effectiveStatus, priorityFilter],
        queryFn: () => {
            const qs = new URLSearchParams({ page_size: "100" });
            if (search)
                qs.set("search", search);
            if (effectiveStatus && effectiveStatus !== "URGENT_ONLY")
                qs.set("status", effectiveStatus);
            if (effectiveStatus === "URGENT_ONLY")
                qs.set("urgent_only", "true");
            if (priorityFilter)
                qs.set("priority", priorityFilter);
            return apiFetch(`/jobs?${qs.toString()}`);
        },
    });
    const { data: machines = [] } = useQuery({
        queryKey: ["machines"],
        queryFn: () => apiFetch("/machines"),
    });
    const { data: jobHistory } = useQuery({
        queryKey: ["job-history", historyJobId],
        queryFn: () => apiFetch(`/jobs/${historyJobId}/history`),
        enabled: Boolean(historyJobId),
    });
    const corrMut = useMutation({
        mutationFn: () => apiFetch(`/jobs/${historyJobId}/progress`, {
            method: "POST",
            body: JSON.stringify({
                hours_delta: Number(corrDelta),
                is_correction: true,
                reason: corrReason,
            }),
        }),
        onSuccess: () => {
            setCorrErr(null);
            setCorrDelta(0);
            setCorrReason("");
            queryClient.invalidateQueries({ queryKey: ["job-history", historyJobId] });
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
        },
        onError: (e) => setCorrErr(e?.message || "Failed to apply correction"),
    });
    const reviseMut = useMutation({
        mutationFn: () => apiFetch(`/jobs/${historyJobId}/revise-estimate`, {
            method: "POST",
            body: JSON.stringify({
                additional_remaining_hours: Number(reviseAddHours),
                reason: reviseReason,
            }),
        }),
        onSuccess: () => {
            setCorrErr(null);
            setReviseReason("");
            queryClient.invalidateQueries({ queryKey: ["job-history", historyJobId] });
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["planning"] });
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
        },
        onError: (e) => setCorrErr(e?.message || "Failed to revise estimate"),
    });
    const reattribMut = useMutation({
        mutationFn: () => apiFetch(`/jobs/${historyJobId}/progress/${reattribEntryId}/reattribute`, {
            method: "PATCH",
            body: JSON.stringify({
                work_date_start: reattribStart,
                work_date_end: reattribEnd || reattribStart,
                reason: "Historical multi-day machining attribution",
            }),
        }),
        onSuccess: () => {
            setCorrErr(null);
            setReattribEntryId(null);
            queryClient.invalidateQueries({ queryKey: ["job-history", historyJobId] });
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["utilization"] });
        },
        onError: (e) => setCorrErr(e?.message || "Failed to split attribution dates"),
    });
    const createMut = useMutation({
        mutationFn: () => {
            const cleanTool = toolName.trim();
            const cleanJobNum = jobNumber.trim();
            if (!editingJob && !cleanJobNum)
                throw new Error("Job Number is required.");
            if (!cleanTool)
                throw new Error("Tool Name is required.");
            if (!Number.isFinite(Number(requiredHours)) || Number(requiredHours) <= 0) {
                throw new Error("Required Hours must be greater than 0.");
            }
            if (!Number.isFinite(Number(setupHours)) || Number(setupHours) < 0) {
                throw new Error("Setup Hours cannot be negative.");
            }
            if (editingJob) {
                return apiFetch(`/jobs/${editingJob.id}`, {
                    method: "PATCH",
                    body: JSON.stringify({
                        tool_name: cleanTool,
                        operation_type: operationType.trim() || "General Machining",
                        required_hours: Number(requiredHours),
                        setup_hours: Number(setupHours),
                        assigned_machine_id: assignedMachineId ? Number(assignedMachineId) : null,
                        priority,
                        customer_name: customerName.trim() || null,
                        auto_schedule: Boolean(assignedMachineId && autoScheduleOnSave),
                        schedule_start_date: assignedMachineId && autoScheduleOnSave ? scheduleStartDate : undefined,
                    }),
                });
            }
            return apiFetch("/jobs", {
                method: "POST",
                body: JSON.stringify({
                    job_number: cleanJobNum,
                    serial_number: serialNumber.trim() || cleanJobNum,
                    tool_name: cleanTool,
                    operation_type: operationType.trim() || "General Machining",
                    required_hours: Number(requiredHours),
                    setup_hours: Number(setupHours),
                    assigned_machine_id: assignedMachineId ? Number(assignedMachineId) : null,
                    priority,
                    customer_name: customerName.trim() || null,
                    auto_schedule: Boolean(assignedMachineId && autoScheduleOnSave),
                    schedule_start_date: assignedMachineId && autoScheduleOnSave ? scheduleStartDate : undefined,
                }),
            });
        },
        onSuccess: () => {
            setErr(null);
            setCreateOpen(false);
            setEditingJob(null);
            setJobNumber("");
            setSerialNumber("");
            setToolName("");
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
            queryClient.invalidateQueries({ queryKey: ["planning"] });
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["utilization"] });
            queryClient.invalidateQueries({ queryKey: ["reports-status"] });
        },
        onError: (e) => setErr(e?.message || "Failed to save job"),
    });
    const autoSchedMut = useMutation({
        mutationFn: (previewOnly) => {
            if (!schedJob)
                throw new Error("No job selected");
            if (!schedMachineId)
                throw new Error("Select a machine before generating a schedule.");
            if (!schedStartDate)
                throw new Error("Select a start date.");
            return apiFetch("/planning/auto-schedule", {
                method: "POST",
                body: JSON.stringify({
                    job_id: schedJob.id,
                    machine_id: Number(schedMachineId),
                    start_date: schedStartDate,
                    preview_only: previewOnly,
                    replace_existing: true,
                }),
            });
        },
        onSuccess: (res, previewOnly) => {
            setSchedErr(null);
            if (previewOnly) {
                setSchedPreview(res);
            }
            else {
                setSchedJob(null);
                setSchedPreview(null);
                queryClient.invalidateQueries({ queryKey: ["jobs"] });
                queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
                queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
                queryClient.invalidateQueries({ queryKey: ["planning"] });
                queryClient.invalidateQueries({ queryKey: ["gantt"] });
                queryClient.invalidateQueries({ queryKey: ["capacity-calendar"] });
                queryClient.invalidateQueries({ queryKey: ["dashboard"] });
                queryClient.invalidateQueries({ queryKey: ["utilization"] });
                queryClient.invalidateQueries({ queryKey: ["reports-status"] });
            }
        },
        onError: (e) => setSchedErr(e?.message || "Auto-schedule failed"),
    });
    const completeMut = useMutation({
        mutationFn: (jobId) => apiFetch(`/jobs/${jobId}/complete`, {
            method: "POST",
            body: JSON.stringify({ final_hours_delta: 0 }),
        }),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["jobs-spreadsheet"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
            queryClient.invalidateQueries({ queryKey: ["planning"] });
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-queue"] });
            queryClient.invalidateQueries({ queryKey: ["machine-history"] });
            queryClient.invalidateQueries({ queryKey: ["utilization"] });
            queryClient.invalidateQueries({ queryKey: ["reports-status"] });
        },
    });
    const resumeMut = useMutation({
        mutationFn: () => {
            if (!resumeJobTarget)
                throw new Error("No job selected.");
            if (!resumeConfirm)
                throw new Error("Please confirm tool setup and machine readiness before resuming.");
            return apiFetch(`/jobs/${resumeJobTarget.id}/resume`, {
                method: "POST",
                body: JSON.stringify({ operator_confirmed: true }),
            });
        },
        onSuccess: (res) => {
            const label = resumeJobTarget ? `${resumeJobTarget.job_number}` : `Job #${res.job_id}`;
            setResumeErr(null);
            setResumeConfirm(false);
            setResumeJobTarget(null);
            setFeedbackMsg(`Resumed ${label} — status is now RUNNING (${res.remaining_hours}h remaining, live timer started).`);
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["jobs-spreadsheet"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
            queryClient.invalidateQueries({ queryKey: ["planning"] });
            queryClient.invalidateQueries({ queryKey: ["gantt"] });
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-queue"] });
            queryClient.invalidateQueries({ queryKey: ["machine-history"] });
            queryClient.invalidateQueries({ queryKey: ["utilization"] });
            queryClient.invalidateQueries({ queryKey: ["reports-status"] });
        },
        onError: (e) => setResumeErr(e?.message || "Failed to resume job"),
    });
    const deleteJobMut = useMutation({
        mutationFn: (jobId) => apiFetch(`/jobs/${jobId}`, { method: "DELETE" }),
        onSuccess: (res) => {
            setDeleteJobErr(null);
            setDeleteJobTarget(null);
            if (historyJobId === res.id)
                setHistoryJobId(null);
            setFeedbackMsg(`Job ${res.job_number} ${res.mode === "archived" ? "safely archived (completed hours & history preserved)" : "deleted"}.`);
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
            queryClient.invalidateQueries({ queryKey: ["planning"] });
            queryClient.invalidateQueries({ queryKey: ["gantt"] });
            queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            queryClient.invalidateQueries({ queryKey: ["utilization"] });
            queryClient.invalidateQueries({ queryKey: ["reports-status"] });
            queryClient.invalidateQueries({ queryKey: ["reports-history"] });
        },
        onError: (e) => setDeleteJobErr(e?.message || "Failed to delete job"),
    });
    const openScheduleModal = (job) => {
        setSchedJob(job);
        setSchedMachineId(job.assigned_machine_id || "");
        setSchedStartDate(new Date().toISOString().slice(0, 10));
        setSchedPreview(null);
        setSchedErr(null);
    };
    const openCreateModal = () => {
        setEditingJob(null);
        setJobNumber("");
        setSerialNumber("");
        setToolName("");
        setOperationType("General Machining");
        setRequiredHours(20);
        setSetupHours(0.5);
        setAssignedMachineId("");
        setPriority("NORMAL");
        setCustomerName("");
        setAutoScheduleOnSave(true);
        setScheduleStartDate(new Date().toISOString().slice(0, 10));
        setErr(null);
        setCreateOpen(true);
    };
    const openEditModal = (job) => {
        setEditingJob(job);
        setJobNumber(job.job_number);
        setSerialNumber(job.serial_number);
        setToolName(job.tool_name);
        setOperationType(job.operation_type || "General Machining");
        setRequiredHours(job.required_hours);
        setSetupHours(job.setup_hours || 0);
        setAssignedMachineId(job.assigned_machine_id || "");
        setPriority(job.priority);
        setCustomerName(job.customer_name || "");
        setAutoScheduleOnSave(true);
        setScheduleStartDate(new Date().toISOString().slice(0, 10));
        setErr(null);
        setCreateOpen(true);
    };
    const columns = useMemo(() => [
        columnHelper.accessor("serial_number", { header: "S.No" }),
        columnHelper.accessor("job_number", {
            header: "Job No.",
            cell: (info) => <span className="font-mono font-semibold text-navy-800 dark:text-blue-400">{info.getValue()}</span>,
        }),
        columnHelper.accessor("tool_name", {
            header: "Tool Name",
            cell: (info) => <span className="font-medium">{info.getValue()}</span>,
        }),
        columnHelper.accessor("assigned_machine_code", {
            header: "Machine",
            cell: (info) => info.getValue() || <span className="text-slate-400">Unassigned</span>,
        }),
        columnHelper.accessor("required_hours", {
            header: "Req (h)",
            cell: (info) => <span className="tabular-nums">{info.getValue()}</span>,
        }),
        columnHelper.accessor("completed_hours", {
            header: "Done (h)",
            cell: ({ row }) => (<div className="tabular-nums">
            <span>{row.original.completed_hours}</span>
            {row.original.is_overrun && (<span className="ml-1 rounded bg-red-100 px-1 py-0.5 text-[10px] font-semibold text-red-700 dark:bg-red-950/60 dark:text-red-300">
                +{row.original.overrun_hours}h over
              </span>)}
          </div>),
        }),
        columnHelper.accessor("remaining_hours", {
            header: "Bal (h)",
            cell: ({ row }) => row.original.required_hours <= 0
                ? <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:bg-amber-950/60 dark:text-amber-300">Incomplete</span>
                : <span className="tabular-nums font-semibold">{row.original.remaining_hours}</span>,
        }),
        columnHelper.accessor("future_planned_hours", {
            header: "Future Plan (h)",
            cell: ({ row }) => {
                const val = row.original.future_planned_hours ?? row.original.allocated_hours ?? 0;
                const rem = row.original.remaining_hours ?? 0;
                return (<span className={`tabular-nums font-medium ${rem > 0 && val === 0 ? "text-amber-700 dark:text-amber-300" : "text-emerald-700 dark:text-emerald-300"}`}>
              {val}
            </span>);
            },
        }),
        columnHelper.display({
            id: "progress",
            header: "Progress",
            cell: ({ row }) => (<div className="flex w-28 items-center gap-2">
            <ProgressBar pct={row.original.progress_pct} isOverrun={row.original.is_overrun}/>
            <span className="text-[10px] tabular-nums">{row.original.progress_pct}%</span>
          </div>),
        }),
        columnHelper.accessor("priority", {
            header: "Priority",
            cell: (info) => <PriorityBadge priority={info.getValue()}/>,
        }),
        columnHelper.accessor("status", {
            header: "Status",
            cell: (info) => <StatusBadge status={info.getValue()}/>,
        }),
        columnHelper.display({
            id: "actions",
            header: "Actions",
            cell: ({ row }) => (<div className="flex gap-1">
            {row.original.status !== "COMPLETED" && row.original.status !== "CANCELLED" && (<button type="button" onClick={() => openScheduleModal(row.original)} className="inline-flex items-center gap-1 rounded bg-navy-800 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-navy-700">
                <CalendarClock className="h-3 w-3"/>
                Schedule
              </button>)}
            {row.original.status === "PAUSED" && (<button type="button" onClick={() => {
                    setResumeErr(null);
                    setResumeConfirm(false);
                    setResumeJobTarget(row.original);
                }} className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-emerald-700">
                <Play className="h-3 w-3"/>
                Resume
              </button>)}
            {row.original.status === "PAUSED" && (<button type="button" disabled={completeMut.isPending} onClick={() => completeMut.mutate(row.original.id)} className="rounded bg-teal-700 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-teal-800 disabled:opacity-50">
                Complete
              </button>)}
            <button type="button" onClick={() => openEditModal(row.original)} className="rounded border border-slate-300 px-2 py-0.5 text-[11px] hover:bg-slate-100 dark:border-slate-700">
              Edit
            </button>
            <button type="button" onClick={() => setHistoryJobId(row.original.id)} className="rounded border border-slate-300 px-2 py-0.5 text-[11px] hover:bg-slate-100 dark:border-slate-700">
              History
            </button>
            <button type="button" onClick={() => {
                    setDeleteJobErr(null);
                    setDeleteJobTarget(row.original);
                }} aria-label={`Delete job ${row.original.job_number}`} title={row.original.status === "RUNNING" ? "Stop/pause running job before deleting" : `Delete ${row.original.job_number}`} className="rounded border border-red-200 p-1 text-red-600 hover:bg-red-50 dark:border-red-900/50 dark:hover:bg-red-950/40">
              <Trash2 className="h-3.5 w-3.5"/>
            </button>
          </div>),
        }),
    ], []);
    const table = useReactTable({
        data: jobsRes?.items || [],
        columns,
        getCoreRowModel: getCoreRowModel(),
        getSortedRowModel: getSortedRowModel(),
    });
    const pageTitle = fixedStatus === "PAUSED"
        ? "Paused Jobs"
        : fixedStatus === "URGENT_ONLY"
            ? "Urgent Jobs"
            : "Tool / Job Master";
    return (<div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">{pageTitle}</h1>
          <p className="text-xs text-slate-500">Manage machining jobs in exact machining-hour precision ({jobsRes?.total ?? 0} total).</p>
        </div>
        <button type="button" onClick={openCreateModal} className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-navy-700">
          <Plus className="h-3.5 w-3.5"/> Create Tool Job
        </button>
      </div>

      {!fixedStatus && (<div className="flex w-fit gap-1 rounded-lg border border-slate-200 bg-white p-1 text-xs dark:border-slate-800 dark:bg-slate-900" role="tablist" aria-label="Tool Jobs view">
          <button type="button" role="tab" aria-selected={activeTab === "master"} onClick={() => setActiveTab("master")} className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold transition-colors ${activeTab === "master"
                ? "bg-navy-800 text-white"
                : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"}`}>
            <List className="h-3.5 w-3.5"/> Job Master
          </button>
          <button type="button" role="tab" aria-selected={activeTab === "spreadsheet"} onClick={() => setActiveTab("spreadsheet")} className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold transition-colors ${activeTab === "spreadsheet"
                ? "bg-navy-800 text-white"
                : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"}`}>
            <FileSpreadsheet className="h-3.5 w-3.5"/> Spreadsheet View
          </button>
        </div>)}

      {activeTab === "spreadsheet" && !fixedStatus ? (<SpreadsheetView />) : (<>

      {feedbackMsg && (<div className="flex items-center justify-between rounded border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200">
          <span className="inline-flex items-center gap-1.5 font-medium">
            <CheckCircle2 className="h-4 w-4"/> {feedbackMsg}
          </span>
          <button type="button" onClick={() => setFeedbackMsg(null)} className="text-[11px] underline">Dismiss</button>
        </div>)}

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white p-2.5 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400"/>
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search job number, tool name, serial, customer..." className="w-full rounded border border-slate-300 py-1.5 pl-8 pr-2.5 dark:border-slate-700 dark:bg-slate-800"/>
        </div>
        {!fixedStatus && (<select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800">
            <option value="">All Statuses</option>
            {["PENDING", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED", "CANCELLED"].map((s) => (<option key={s} value={s}>{s}</option>))}
          </select>)}
        <select value={priorityFilter} onChange={(e) => setPriorityFilter(e.target.value)} className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800">
          <option value="">All Priorities</option>
          {["URGENT", "HIGH", "NORMAL", "LOW"].map((p) => (<option key={p} value={p}>{p}</option>))}
        </select>
      </div>

      {/* Data Table */}
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800/80 dark:text-slate-300">
            {table.getHeaderGroups().map((hg) => (<tr key={hg.id}>
                {hg.headers.map((header) => (<th key={header.id} onClick={header.column.getToggleSortingHandler()} className="cursor-pointer select-none px-3 py-2.5">
                    {flexRender(header.column.columnDef.header, header.getContext())}
                  </th>))}
              </tr>))}
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {isLoading ? (<tr><td colSpan={12} className="p-4 text-center text-slate-500">Loading jobs...</td></tr>) : table.getRowModel().rows.length === 0 ? (<tr><td colSpan={12} className="p-4 text-center text-slate-500">No matching tool jobs found.</td></tr>) : (table.getRowModel().rows.map((row) => (<tr key={row.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                  {row.getVisibleCells().map((cell) => (<td key={cell.id} className="px-3 py-2">
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>))}
                </tr>)))}
          </tbody>
        </table>
      </div>
        </>)}

      {/* Create / Edit Job Modal */}
      <Modal open={createOpen} onClose={() => { setCreateOpen(false); setEditingJob(null); }} title={editingJob ? `Edit Job ${editingJob.job_number}` : "Create New Tool Job"}>
        <div className="space-y-3 text-xs">
          {err && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{err}</div>}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Job Number *</label>
              <input disabled={Boolean(editingJob)} value={jobNumber} onChange={(e) => setJobNumber(e.target.value)} placeholder="JOB-2026-011" className="w-full rounded border px-2.5 py-2 disabled:bg-slate-100 dark:border-slate-700 dark:bg-slate-800"/>
            </div>
            <div>
              <label className="mb-1 block font-semibold">Serial Number</label>
              <input disabled={Boolean(editingJob)} value={serialNumber} onChange={(e) => setSerialNumber(e.target.value)} placeholder="11" className="w-full rounded border px-2.5 py-2 disabled:bg-slate-100 dark:border-slate-700 dark:bg-slate-800"/>
            </div>
          </div>
          <div>
            <label className="mb-1 block font-semibold">Tool Name *</label>
            <input value={toolName} onChange={(e) => setToolName(e.target.value)} placeholder="e.g., B - Lower tool" className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Req. Hours *</label>
              <input type="number" step="0.25" min="0.25" value={requiredHours} onChange={(e) => setRequiredHours(Number(e.target.value))} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
            </div>
            <div>
              <label className="mb-1 block font-semibold">Setup Hours</label>
              <input type="number" step="0.25" min="0" value={setupHours} onChange={(e) => setSetupHours(Number(e.target.value))} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
            </div>
            <div>
              <label className="mb-1 block font-semibold">Priority</label>
              <select value={priority} onChange={(e) => setPriority(e.target.value)} className="w-full rounded border bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800">
                {["LOW", "NORMAL", "HIGH", "URGENT"].map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Assigned Machine</label>
              <select value={assignedMachineId} onChange={(e) => setAssignedMachineId(e.target.value ? Number(e.target.value) : "")} className="w-full rounded border bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800">
                <option value="">Unassigned (Pending)</option>
                {machines.map((m) => <option key={m.id} value={m.id}>{m.machine_code} — {m.machine_name}</option>)}
              </select>
            </div>
            <div>
              <label className="mb-1 block font-semibold">Operation Type</label>
              <input value={operationType} onChange={(e) => setOperationType(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
            </div>
          </div>
          <div>
            <label className="mb-1 block font-semibold">Customer Name (optional)</label>
            <input value={customerName} onChange={(e) => setCustomerName(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
          </div>
          {assignedMachineId && (<div className="rounded border border-slate-200 bg-slate-50 p-2.5 dark:border-slate-700 dark:bg-slate-800/60">
              <label className="flex items-center gap-2 font-semibold text-navy-900 dark:text-slate-100">
                <input type="checkbox" checked={autoScheduleOnSave} onChange={(e) => setAutoScheduleOnSave(e.target.checked)}/>
                Automatically recalculate &amp; distribute remaining hours across working days
              </label>
              {autoScheduleOnSave && (<div className="mt-2">
                  <label className="mb-1 block font-medium text-slate-600 dark:text-slate-300">Schedule Start Date</label>
                  <input type="date" value={scheduleStartDate} onChange={(e) => setScheduleStartDate(e.target.value)} className="rounded border px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"/>
                </div>)}
            </div>)}
          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={() => { setCreateOpen(false); setEditingJob(null); }} className="rounded border px-3 py-1.5">Cancel</button>
            <button type="button" disabled={createMut.isPending} onClick={() => createMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">
              {editingJob ? "Save Changes" : "Create Job"}
            </button>
          </div>
        </div>
      </Modal>

      {/* Auto-Schedule Preview & Confirm Modal */}
      <Modal open={Boolean(schedJob)} onClose={() => { setSchedJob(null); setSchedPreview(null); }} title={`Auto-Schedule Job — ${schedJob?.job_number || ""}`} subtitle={schedJob ? `${schedJob.tool_name} • ${schedJob.remaining_hours}h remaining (${schedJob.setup_hours}h setup)` : ""} maxWidthClass="max-w-2xl">
        {schedJob && (<div className="space-y-3 text-xs">
            {schedErr && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{schedErr}</div>}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block font-semibold">Target Machine</label>
                <select value={schedMachineId} onChange={(e) => { setSchedMachineId(e.target.value ? Number(e.target.value) : ""); setSchedPreview(null); }} className="w-full rounded border bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800">
                  <option value="">Select Machine...</option>
                  {machines.map((m) => (<option key={m.id} value={m.id}>
                      {m.machine_code} — {m.machine_name} ({m.daily_available_hours}h/day)
                    </option>))}
                </select>
              </div>
              <div>
                <label className="mb-1 block font-semibold">Schedule Start Date</label>
                <input type="date" value={schedStartDate} onChange={(e) => { setSchedStartDate(e.target.value); setSchedPreview(null); }} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"/>
              </div>
            </div>

            {schedPreview && (<div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-800/60">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <span className="font-semibold">Scheduled:</span>{" "}
                    <strong className="tabular-nums text-emerald-700 dark:text-emerald-300">{schedPreview.scheduled_hours}h</strong>{" "}
                    across <strong>{schedPreview.working_days_used}</strong> working days
                  </div>
                  <div>
                    <span className="font-semibold">Est. Completion:</span>{" "}
                    <strong>{schedPreview.estimated_completion_date || "N/A"}</strong>
                  </div>
                </div>
                {schedPreview.warnings?.length > 0 && (<div className="rounded border border-amber-300 bg-amber-50 p-2 text-amber-900">
                    {schedPreview.warnings.map((w) => <div key={w}>{w}</div>)}
                  </div>)}
                <div className="max-h-48 overflow-y-auto rounded border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900">
                  <table className="w-full text-left text-[11px]">
                    <thead className="bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                      <tr>
                        <th className="px-2 py-1.5">Date</th>
                        <th className="px-2 py-1.5 text-right">Net Cap</th>
                        <th className="px-2 py-1.5 text-right">Existing</th>
                        <th className="px-2 py-1.5 text-right">Planned</th>
                        <th className="px-2 py-1.5 text-right">Free Left</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {(schedPreview.daily_allocations || []).map((d) => (<tr key={d.date} className={d.is_holiday || d.net_capacity_hours === 0 ? "bg-amber-50/70 text-slate-500 dark:bg-amber-950/20" : ""}>
                          <td className="px-2 py-1 font-mono">
                            {d.date} {d.holiday_name ? `(${d.holiday_name})` : ""}
                          </td>
                          <td className="px-2 py-1 text-right tabular-nums">{d.net_capacity_hours}h</td>
                          <td className="px-2 py-1 text-right tabular-nums">{d.existing_allocated_hours}h</td>
                          <td className="px-2 py-1 text-right font-bold tabular-nums text-navy-800 dark:text-blue-400">{d.allocated_hours}h</td>
                          <td className="px-2 py-1 text-right tabular-nums">{d.unallocated_after_hours}h</td>
                        </tr>))}
                    </tbody>
                  </table>
                </div>
              </div>)}

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => { setSchedJob(null); setSchedPreview(null); }} className="rounded border px-3 py-1.5">
                Cancel
              </button>
              <button type="button" disabled={autoSchedMut.isPending} onClick={() => autoSchedMut.mutate(true)} className="rounded border border-navy-700 px-3 py-1.5 font-semibold text-navy-800 hover:bg-navy-50 dark:text-blue-300">
                Preview Allocation
              </button>
              <button type="button" disabled={!schedPreview || autoSchedMut.isPending || schedPreview.scheduled_hours <= 0} onClick={() => autoSchedMut.mutate(false)} className="rounded bg-emerald-700 px-3.5 py-1.5 font-semibold text-white hover:bg-emerald-800 disabled:opacity-50">
                Confirm Schedule
              </button>
            </div>
          </div>)}
      </Modal>

      {/* Execution History Modal */}
      <Modal open={Boolean(historyJobId)} onClose={() => setHistoryJobId(null)} title={`Execution History — ${jobHistory?.job_number || ""}`} maxWidthClass="max-w-2xl">
        {jobHistory && (<div className="space-y-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-slate-50 px-3 py-2 dark:border-slate-700 dark:bg-slate-800">
              <span>
                Status: <strong>{jobHistory.status}</strong> • Req: <strong>{jobHistory.required_hours}h</strong> • Done: <strong>{jobHistory.completed_hours}h</strong>
              </span>
              {(() => {
                const matched = (jobsRes?.items || []).find((j) => j.id === historyJobId);
                return matched ? (<button type="button" onClick={() => {
                        setDeleteJobErr(null);
                        setDeleteJobTarget(matched);
                    }} className="inline-flex items-center gap-1 rounded border border-red-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-red-600 hover:bg-red-50 dark:border-red-900 dark:bg-slate-900 dark:hover:bg-red-950/40">
                    <Trash2 className="h-3 w-3"/> Delete Job
                  </button>) : null;
            })()}
            </div>
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <h4 className="font-semibold">Execution Sessions</h4>
                <span className="font-mono text-[11px] text-slate-600 dark:text-slate-400">
                  Total Elapsed: <strong>{jobHistory.total_elapsed_hms || "00:00:00"}</strong>
                </span>
              </div>
              {jobHistory.sessions.length === 0 ? <p className="text-slate-500">No execution sessions yet.</p> : (<div className="space-y-1">
                  {jobHistory.sessions.map((s) => (<div key={s.id} className="flex items-center justify-between rounded border p-2 dark:border-slate-700">
                      <span>
                        {s.machine_code} • {s.operator_name || "-"} • Elapsed: <strong className="font-mono">{s.elapsed_hms || "00:00:00"}</strong> • Confirmed: <strong>{s.actual_machining_hours}h</strong>
                      </span>
                      <StatusBadge status={s.session_status}/>
                    </div>))}
                </div>)}
            </div>
            <div className="rounded border border-amber-300 bg-amber-50/70 p-3 dark:border-amber-800 dark:bg-amber-950/30">
              <h4 className="mb-2 font-semibold text-amber-900 dark:text-amber-200">Manual Hour Correction</h4>
              {corrErr && <div className="mb-2 rounded border border-red-300 bg-red-50 p-1.5 text-red-800">{corrErr}</div>}
              <div className="grid grid-cols-3 gap-2">
                <input type="number" step="0.25" value={corrDelta} onChange={(e) => setCorrDelta(Number(e.target.value))} placeholder="Delta hrs (+/-)" className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-900"/>
                <input value={corrReason} onChange={(e) => setCorrReason(e.target.value)} placeholder="Mandatory correction reason..." className="col-span-2 rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-900"/>
              </div>
                <button type="button" disabled={!corrDelta || !corrReason.trim() || corrMut.isPending} onClick={() => corrMut.mutate()} className="mt-2 rounded bg-amber-700 px-3 py-1.5 font-semibold text-white hover:bg-amber-800 disabled:opacity-50">
                  Apply Audited Correction
                </button>
              </div>
              <div className="rounded border border-blue-300 bg-blue-50/70 p-3 dark:border-blue-800 dark:bg-blue-950/30">
                <h4 className="mb-2 font-semibold text-blue-900 dark:text-blue-200">Revise Remaining Work Estimate (Preserves Completed Hours)</h4>
                <div className="grid grid-cols-3 gap-2">
                  <input type="number" step="0.25" min="0.25" value={reviseAddHours} onChange={(e) => setReviseAddHours(Number(e.target.value))} placeholder="Add rem. hrs" className="rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-900"/>
                  <input value={reviseReason} onChange={(e) => setReviseReason(e.target.value)} placeholder="Reason for additional work estimate..." className="col-span-2 rounded border bg-white px-2 py-1.5 dark:border-slate-700 dark:bg-slate-900"/>
                </div>
                <button type="button" disabled={!reviseAddHours || !reviseReason.trim() || reviseMut.isPending} onClick={() => reviseMut.mutate()} className="mt-2 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50">
                  Add Remaining Estimate
                </button>
              </div>
            <div>
              <h4 className="mb-1.5 font-semibold">Progress Entries</h4>
              {jobHistory.progress_entries.length === 0 ? <p className="text-slate-500">No progress entries yet.</p> : (<div className="space-y-1.5">
                  {jobHistory.progress_entries.map((p) => (<div key={p.id} className="rounded bg-slate-50 p-2 dark:bg-slate-800">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span>{p.work_date} • {p.entry_type} ({p.reason || "Work logged"}) • <span className="text-[10px] text-slate-500">{formatIstDateTime(p.recorded_at)}</span></span>
                        <div className="flex items-center gap-2">
                          <strong className="tabular-nums">+{p.hours_delta}h (Total: {p.cumulative_completed_hours}h)</strong>
                          <button type="button" onClick={() => {
                        setReattribEntryId(reattribEntryId === p.id ? null : p.id);
                        setReattribStart(p.work_date);
                        setReattribEnd(p.work_date);
                    }} className="rounded border border-slate-300 px-1.5 py-0.5 text-[10px] hover:bg-slate-100 dark:border-slate-700">
                            Edit Dates
                          </button>
                        </div>
                      </div>
                      {reattribEntryId === p.id && (<div className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-200 pt-2 dark:border-slate-700">
                          <input type="date" value={reattribStart} onChange={(e) => setReattribStart(e.target.value)} className="rounded border px-2 py-1 dark:border-slate-700 dark:bg-slate-900"/>
                          <span>to</span>
                          <input type="date" value={reattribEnd} onChange={(e) => setReattribEnd(e.target.value)} className="rounded border px-2 py-1 dark:border-slate-700 dark:bg-slate-900"/>
                          <button type="button" disabled={reattribMut.isPending} onClick={() => reattribMut.mutate()} className="rounded bg-navy-800 px-2.5 py-1 text-[11px] font-semibold text-white">
                            Split / Attribute Dates
                          </button>
                        </div>)}
                    </div>))}
                </div>)}
            </div>
          </div>)}
      </Modal>

      <Modal open={Boolean(resumeJobTarget)} onClose={() => {
            setResumeJobTarget(null);
            setResumeErr(null);
            setResumeConfirm(false);
        }} title={`Resume Paused Job — ${resumeJobTarget?.job_number || ""}`} subtitle={resumeJobTarget ? `${resumeJobTarget.tool_name || "No description"} • ${resumeJobTarget.assigned_machine_code || "Unassigned"}` : ""}>
        {resumeJobTarget && (() => {
            const noMachine = !resumeJobTarget.assigned_machine_id;
            const incomplete = resumeJobTarget.required_hours <= 0;
            const blockMsg = noMachine
                ? "Assign a machine in Edit before resuming this job."
                : incomplete
                    ? "Job is incomplete. Enter Required Hours (> 0) before resuming."
                    : null;
            return (<div className="space-y-3 text-xs">
              {resumeErr && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{resumeErr}</div>}
              {blockMsg && <div className="rounded border border-amber-300 bg-amber-50 p-2.5 font-medium text-amber-900">{blockMsg}</div>}
              <div className="rounded bg-slate-50 p-3 dark:bg-slate-800">
                <div><strong>Machine:</strong> {resumeJobTarget.assigned_machine_code ? `${resumeJobTarget.assigned_machine_code} — ${resumeJobTarget.assigned_machine_name || ""}` : "Unassigned"}</div>
                <div><strong>Progress Preserved:</strong> {resumeJobTarget.completed_hours}h completed / {resumeJobTarget.remaining_hours}h remaining</div>
                <div className="mt-1 text-[11px] text-slate-500">Resuming restarts a fresh server-synchronized HH:MM:SS timer without losing prior progress.</div>
              </div>
              <label className="flex items-center gap-2 rounded bg-emerald-50 p-2.5 font-medium text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
                <input type="checkbox" checked={resumeConfirm} disabled={Boolean(blockMsg)} onChange={(e) => setResumeConfirm(e.target.checked)}/>
                I confirm tool setup is verified and machine is ready to resume.
              </label>
              <div className="flex justify-end gap-2 pt-1">
                <button type="button" onClick={() => { setResumeJobTarget(null); setResumeErr(null); setResumeConfirm(false); }} className="rounded border px-3 py-1.5">
                  Cancel
                </button>
                <button type="button" disabled={Boolean(blockMsg) || !resumeConfirm || resumeMut.isPending} onClick={() => resumeMut.mutate()} className="inline-flex items-center gap-1.5 rounded bg-emerald-600 px-3.5 py-1.5 font-semibold text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50">
                  <Play className="h-3.5 w-3.5"/> Confirm Resume
                </button>
              </div>
            </div>);
        })()}
      </Modal>

      <DeleteConfirmModal open={Boolean(deleteJobTarget)} onClose={() => {
            setDeleteJobTarget(null);
            setDeleteJobErr(null);
        }} onConfirm={() => {
            if (deleteJobTarget)
                deleteJobMut.mutate(deleteJobTarget.id);
        }} entityType={deleteJobTarget?.is_urgent || deleteJobTarget?.priority === "URGENT" ? "Urgent Job" : "Tool Job"} entityLabel={deleteJobTarget ? `${deleteJobTarget.job_number} — ${deleteJobTarget.tool_name}` : ""} consequences={deleteJobTarget && deleteJobTarget.completed_hours > 0
            ? `This job has ${deleteJobTarget.completed_hours}h of confirmed machining history. Deleting it will cancel future allocations, rebalance machine capacity, update synced Excel workbooks, and safely archive the historical hours.`
            : "This unused job will be permanently deleted, future machine allocations rebalanced, and synced Excel workbooks updated."} errorMessage={deleteJobErr} isPending={deleteJobMut.isPending}/>
    </div>);
}
