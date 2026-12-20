import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  PauseCircle,
  Play,
  PlusCircle,
  Zap,
} from "lucide-react";
import { apiFetch } from "../services/api";
import { PriorityBadge, ProgressBar, StatusBadge } from "../components/ui/Badges";
import { LiveTimer, formatHms } from "../components/ui/LiveTimer";
import { Modal } from "../components/ui/Modal";
import { UrgentInsertModal } from "../components/ui/UrgentInsertModal";
import { formatIstDateTime, formatIstTime } from "../utils/time";
import type { DashboardOverview, Machine, ToolJob } from "../types";

const PIE_COLORS = ["#64748B", "#2563EB", "#10B981", "#F59E0B", "#0D9488"];

export function DashboardPage({
  planningYear,
  planningMonth,
}: {
  planningYear: number;
  planningMonth: number;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const { data: overview, isLoading } = useQuery({
    queryKey: ["dashboard", planningYear, planningMonth],
    queryFn: () => apiFetch<DashboardOverview>(`/dashboard/overview?year=${planningYear}&month=${planningMonth}`),
  });

  const { data: machines = [] } = useQuery({
    queryKey: ["machines"],
    queryFn: () => apiFetch<Machine[]>("/machines"),
  });

  const { data: jobsPage } = useQuery({
    queryKey: ["jobs", "all-short"],
    queryFn: () => apiFetch<{ items: ToolJob[] }>("/jobs?page_size=200"),
  });

  const [urgentOpen, setUrgentOpen] = useState(false);
  const [urgentMachineId, setUrgentMachineId] = useState<number | undefined>();
  const [actionModal, setActionModal] = useState<{
    type: "progress" | "pause" | "resume" | "complete" | "queue" | "history";
    machineId: number;
    jobId?: number;
    jobNumber?: string;
    toolName?: string;
  } | null>(null);

  const [hoursInput, setHoursInput] = useState(1);
  const [pauseReason, setPauseReason] = useState("");
  const [safeStop, setSafeStop] = useState(false);
  const [resumeConfirm, setResumeConfirm] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: modalDetail } = useQuery({
    queryKey: ["machine-modal", actionModal?.type, actionModal?.machineId],
    queryFn: () =>
      actionModal?.type === "queue"
        ? apiFetch<any>(`/machines/${actionModal.machineId}/queue`)
        : apiFetch<any[]>(`/machines/${actionModal!.machineId}/history`),
    enabled: Boolean(actionModal && (actionModal.type === "queue" || actionModal.type === "history")),
  });

  const execMut = useMutation({
    mutationFn: async () => {
      if (!actionModal?.jobId) return;
      if (actionModal.type === "progress") {
        return apiFetch(`/jobs/${actionModal.jobId}/progress`, {
          method: "POST",
          body: JSON.stringify({ hours_delta: Number(hoursInput) }),
        });
      }
      if (actionModal.type === "pause") {
        return apiFetch(`/jobs/${actionModal.jobId}/pause`, {
          method: "POST",
          body: JSON.stringify({
            pause_reason: pauseReason,
            safe_stop_confirmed: safeStop,
            hours_completed_delta: Number(hoursInput) || 0,
          }),
        });
      }
      if (actionModal.type === "resume") {
        return apiFetch(`/jobs/${actionModal.jobId}/resume`, {
          method: "POST",
          body: JSON.stringify({ operator_confirmed: resumeConfirm }),
        });
      }
      if (actionModal.type === "complete") {
        return apiFetch(`/jobs/${actionModal.jobId}/complete`, {
          method: "POST",
          body: JSON.stringify({ final_hours_delta: Number(hoursInput) || 0 }),
        });
      }
    },
    onSuccess: () => {
      setActionError(null);
      setActionModal(null);
      setPauseReason("");
      setSafeStop(false);
      setResumeConfirm(false);
      queryClient.invalidateQueries();
    },
    onError: (e: any) => setActionError(e?.message || "Action failed"),
  });

  const startNextMut = useMutation({
    mutationFn: ({ jobId, machineId }: { jobId: number; machineId: number }) =>
      apiFetch(`/jobs/${jobId}/start`, { method: "POST", body: JSON.stringify({ machine_id: machineId }) }),
    onSuccess: () => {
      setActionError(null);
      queryClient.invalidateQueries();
    },
    onError: (e: any) => setActionError(e?.message || "Failed to start next job"),
  });

  if (isLoading || !overview) {
    return <div className="p-6 text-sm text-slate-500">Loading real-time shop floor overview...</div>;
  }

  const k = overview.kpis;
  const kpiCards = [
    { label: "Total Machines", value: k.total_machines, to: "/machines" },
    { label: "Running Machines", value: k.running_machines, to: "/machines", accent: "text-emerald-700 dark:text-emerald-400" },
    { label: "Available Machines", value: k.available_machines, to: "/machines", accent: "text-blue-700 dark:text-blue-400" },
    { label: "Maintenance", value: k.maintenance_machines, to: "/calendar", accent: k.maintenance_machines > 0 ? "text-amber-600" : "" },
    { label: "Breakdowns", value: k.breakdown_machines, to: "/calendar", accent: k.breakdown_machines > 0 ? "text-red-600" : "" },
    { label: "Offline Machines", value: k.offline_machines, to: "/machines", accent: k.offline_machines > 0 ? "text-slate-500" : "" },
    { label: "Total Tool Jobs", value: k.total_jobs, to: "/jobs" },
    { label: "Pending / Sched.", value: k.pending_jobs, to: "/jobs?status=PENDING" },
    { label: "Running Jobs", value: k.running_jobs, to: "/jobs?status=RUNNING", accent: "text-emerald-700 dark:text-emerald-400" },
    { label: "Paused Jobs", value: k.paused_jobs, to: "/paused", accent: k.paused_jobs > 0 ? "text-amber-700 dark:text-amber-400" : "" },
    { label: "Urgent Jobs", value: k.urgent_jobs, to: "/urgent", accent: k.urgent_jobs > 0 ? "text-orange-600" : "" },
    { label: "Completed Jobs", value: k.completed_jobs, to: "/jobs?status=COMPLETED", accent: "text-teal-700 dark:text-teal-400" },
    { label: "Total Req. Hours", value: `${k.total_required_hours}h`, to: "/jobs" },
    { label: "Completed Hours", value: `${k.completed_hours}h`, to: "/utilization" },
    { label: "Remaining Hours", value: `${k.remaining_hours}h`, to: "/planning" },
    { label: "Planned Util.", value: k.planned_utilization_pct !== null ? `${k.planned_utilization_pct}%` : "N/A", to: "/utilization" },
    { label: "Actual Util.", value: k.actual_utilization_pct !== null ? `${k.actual_utilization_pct}%` : "N/A", to: "/utilization" },
  ];

  return (
    <div className="space-y-4">
      {/* Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Production Control Dashboard</h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Live database metrics for {new Date(planningYear, planningMonth - 1, 1).toLocaleString("en-US", { month: "long", year: "numeric" })}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setUrgentMachineId(machines[0]?.id);
              setUrgentOpen(true);
            }}
            className="inline-flex items-center gap-1.5 rounded bg-orange-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-orange-700"
          >
            <Zap className="h-3.5 w-3.5" />
            Insert Urgent Job
          </button>
          <button
            type="button"
            onClick={() => navigate("/jobs")}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-navy-700"
          >
            <PlusCircle className="h-3.5 w-3.5" />
            Manage Tool Jobs
          </button>
        </div>
      </div>

      {/* 15 Real Database KPI Cards */}
      <div className="grid grid-cols-3 gap-2 sm:grid-cols-5 lg:grid-cols-5 xl:grid-cols-8">
        {kpiCards.map((card) => (
          <button
            key={card.label}
            type="button"
            onClick={() => navigate(card.to)}
            className="rounded border border-slate-200 bg-white p-2.5 text-left transition hover:border-navy-600 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-blue-500"
          >
            <div className="truncate text-[11px] font-medium text-slate-500 dark:text-slate-400">{card.label}</div>
            <div className={`mt-1 text-base font-bold tabular-nums ${card.accent || "text-slate-900 dark:text-white"}`}>
              {card.value}
            </div>
          </button>
        ))}
      </div>

      {/* Machine Monitoring Cards */}
      <div>
        <h2 className="mb-2 text-sm font-semibold text-navy-900 dark:text-slate-200">
          Machine Floor Monitoring ({overview.machine_cards.length} Active Machines)
        </h2>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {overview.machine_cards.map((mc) => (
            <div
              key={mc.machine_id}
              className="flex flex-col justify-between rounded-lg border border-slate-200 bg-white p-3.5 shadow-xs dark:border-slate-800 dark:bg-slate-900"
            >
              <div>
                <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-2 dark:border-slate-800">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-navy-800 px-1.5 py-0.5 font-mono text-xs font-bold text-white">
                        {mc.machine_code}
                      </span>
                      <span className="text-sm font-bold text-slate-900 dark:text-white">{mc.machine_name}</span>
                    </div>
                    <div className="mt-0.5 text-[11px] text-slate-500">{mc.category_name}</div>
                  </div>
                  <div className="flex flex-col items-end gap-1">
                    <StatusBadge status={mc.operational_status} />
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[9px] font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                      Operator-Reported
                    </span>
                  </div>
                </div>

                {/* Current Job Details */}
                <div className="mt-2.5 space-y-2 text-xs">
                  {mc.current_job ? (
                    <div className="rounded bg-slate-50 p-2.5 dark:bg-slate-800/70">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-navy-900 dark:text-white">
                          {mc.current_job.job_number} — {mc.current_job.tool_name}
                        </span>
                        <PriorityBadge priority={mc.current_job.priority} />
                      </div>
                      <div className="mt-1.5 flex items-center justify-between rounded border border-emerald-200 bg-emerald-50/70 px-2 py-1 text-xs dark:border-emerald-900 dark:bg-emerald-950/40">
                        <span className="inline-flex items-center gap-1 font-medium text-emerald-800 dark:text-emerald-300">
                          <Clock className="h-3.5 w-3.5" /> Live Timer
                        </span>
                        <LiveTimer
                          startedAtIso={mc.current_job.started_at}
                          serverUtcNowIso={overview.server_utc_now}
                          priorElapsedSeconds={mc.current_job.prior_elapsed_seconds}
                          showTotalElapsed={true}
                          className="font-bold text-emerald-900 dark:text-emerald-200"
                        />
                      </div>
                      <div className="mt-1.5 grid grid-cols-3 gap-1 text-[11px] tabular-nums">
                        <div>Req: <strong>{mc.current_job.required_hours}h</strong></div>
                        <div>Confirmed: <strong>{mc.current_job.completed_hours}h</strong></div>
                        <div>Rem: <strong>{mc.current_job.remaining_hours}h</strong></div>
                      </div>
                      <div className="mt-1.5 flex items-center gap-2">
                        <ProgressBar pct={mc.current_job.progress_pct} />
                        <span className="w-10 text-right text-[11px] font-semibold tabular-nums">
                          {mc.current_job.progress_pct}%
                        </span>
                      </div>
                      <div className="mt-1.5 flex justify-between text-[11px] text-slate-500">
                        <span>Op: {mc.current_job.assigned_operator_name || "Assigned"}</span>
                        <span>
                          Updated: {formatIstTime(mc.current_job.last_updated_at)}
                        </span>
                      </div>
                      {mc.current_job.is_unplanned_execution && (
                        <div className="mt-1 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-900 dark:bg-amber-950/60 dark:text-amber-300">
                          Unplanned Execution (0h planned today)
                        </div>
                      )}
                      {mc.current_job.is_overrun && (
                        <div className="mt-1 rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-semibold text-red-800 dark:bg-red-950/60 dark:text-red-300">
                          Overrun: +{mc.current_job.overrun_hours}h over estimate
                        </div>
                      )}
                    </div>
                  ) : mc.awaiting_resume_job ? (
                    <div className="rounded border border-amber-300 bg-amber-50 p-2.5 text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                      <div className="font-semibold">Awaiting Resume Confirmation</div>
                      <div className="mt-0.5 text-[11px]">
                        {mc.awaiting_resume_job.job_number} — {mc.awaiting_resume_job.tool_name} ({mc.awaiting_resume_job.remaining_hours}h left)
                      </div>
                      {mc.pending_urgent_job && (
                        <div className="mt-1 rounded bg-orange-100 px-1.5 py-0.5 text-[10px] font-semibold text-orange-900 dark:bg-orange-950/60 dark:text-orange-200">
                          Urgent Priority: {mc.pending_urgent_job.job_number} ({mc.pending_urgent_job.remaining_hours}h) ready to start
                        </div>
                      )}
                    </div>
                  ) : mc.paused_job ? (
                    <div className="rounded border border-amber-200 bg-amber-50/70 p-2.5 text-amber-900 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
                      <div className="flex items-center justify-between font-semibold">
                        <span>Paused: {mc.paused_job.job_number}</span>
                        <span className="font-mono text-[11px]">{formatHms(mc.paused_job.prior_elapsed_seconds)}</span>
                      </div>
                      <div className="mt-0.5 text-[11px]">
                        {mc.paused_job.tool_name} • Confirmed: {mc.paused_job.completed_hours}h • Rem: {mc.paused_job.remaining_hours}h
                      </div>
                    </div>
                  ) : (
                    <div className="rounded bg-slate-50 p-2.5 text-slate-500 dark:bg-slate-800/40">
                      No job actively running on this machine.
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-2 text-[11px] text-slate-600 dark:text-slate-400">
                    <div>
                      Today Alloc: <strong className="tabular-nums text-slate-900 dark:text-slate-200">{mc.today_allocated_hours}h</strong> /{" "}
                      <span className="tabular-nums">{mc.today_available_hours}h</span>
                    </div>
                    <div className="truncate text-right">
                      Next:{" "}
                      <strong className="text-slate-900 dark:text-slate-200">
                        {mc.next_scheduled_job ? `${mc.next_scheduled_job.job_number} (${mc.next_scheduled_job.remaining_hours}h)` : "Queue Empty"}
                      </strong>
                    </div>
                  </div>
                  <div className="text-[10px] text-slate-400">
                    Last updated: {formatIstDateTime(mc.last_updated_at)}
                  </div>
                </div>
              </div>

              {/* Machine Actions */}
              <div className="mt-3 flex flex-wrap gap-1.5 border-t border-slate-100 pt-2.5 text-[11px] dark:border-slate-800">
                {mc.current_job && (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setHoursInput(1);
                        setActionError(null);
                        setActionModal({
                          type: "progress",
                          machineId: mc.machine_id,
                          jobId: mc.current_job!.id,
                          jobNumber: mc.current_job!.job_number,
                          toolName: mc.current_job!.tool_name,
                        });
                      }}
                      className="rounded bg-navy-800 px-2 py-1 font-semibold text-white hover:bg-navy-700"
                    >
                      Update Hrs
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setHoursInput(0);
                        setActionError(null);
                        setActionModal({
                          type: "pause",
                          machineId: mc.machine_id,
                          jobId: mc.current_job!.id,
                          jobNumber: mc.current_job!.job_number,
                          toolName: mc.current_job!.tool_name,
                        });
                      }}
                      className="rounded bg-amber-600 px-2 py-1 font-semibold text-white hover:bg-amber-700"
                    >
                      Pause
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setHoursInput(0);
                        setActionError(null);
                        setActionModal({
                          type: "complete",
                          machineId: mc.machine_id,
                          jobId: mc.current_job!.id,
                          jobNumber: mc.current_job!.job_number,
                          toolName: mc.current_job!.tool_name,
                        });
                      }}
                      className="rounded bg-teal-600 px-2 py-1 font-semibold text-white hover:bg-teal-700"
                    >
                      Complete
                    </button>
                  </>
                )}

                {!mc.current_job && mc.pending_urgent_job && (
                  <button
                    type="button"
                    onClick={() => startNextMut.mutate({ jobId: mc.pending_urgent_job!.id, machineId: mc.machine_id })}
                    className="inline-flex items-center gap-1 rounded bg-orange-600 px-2.5 py-1 font-bold text-white hover:bg-orange-700"
                  >
                    <Zap className="h-3 w-3" /> Start Urgent {mc.pending_urgent_job.job_number}
                  </button>
                )}

                {!mc.current_job && mc.awaiting_resume_job && (
                  <button
                    type="button"
                    disabled={Boolean(mc.resume_blocked_by_urgent)}
                    title={mc.resume_blocked_by_urgent ? `Complete urgent job ${mc.resume_blocked_by_urgent.job_number} first` : undefined}
                    onClick={() => {
                      setActionError(null);
                      setActionModal({
                        type: "resume",
                        machineId: mc.machine_id,
                        jobId: mc.awaiting_resume_job!.id,
                        jobNumber: mc.awaiting_resume_job!.job_number,
                        toolName: mc.awaiting_resume_job!.tool_name,
                      });
                    }}
                    className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 font-semibold text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <Play className="h-3 w-3" /> Resume {mc.awaiting_resume_job.job_number}
                  </button>
                )}

                {!mc.current_job && !mc.awaiting_resume_job && mc.paused_job && (
                  <button
                    type="button"
                    onClick={() => {
                      setHoursInput(0);
                      setActionError(null);
                      setActionModal({
                        type: "complete",
                        machineId: mc.machine_id,
                        jobId: mc.paused_job!.id,
                        jobNumber: mc.paused_job!.job_number,
                        toolName: mc.paused_job!.tool_name,
                      });
                    }}
                    className="rounded bg-teal-600 px-2 py-1 font-semibold text-white hover:bg-teal-700"
                  >
                    Complete {mc.paused_job.job_number}
                  </button>
                )}

                {!mc.current_job && !mc.awaiting_resume_job && !mc.pending_urgent_job && mc.next_scheduled_job && (
                  <button
                    type="button"
                    onClick={() =>
                      mc.next_scheduled_job!.status === "PAUSED"
                        ? setActionModal({
                            type: "resume",
                            machineId: mc.machine_id,
                            jobId: mc.next_scheduled_job!.id,
                            jobNumber: mc.next_scheduled_job!.job_number,
                            toolName: mc.next_scheduled_job!.tool_name,
                          })
                        : startNextMut.mutate({ jobId: mc.next_scheduled_job!.id, machineId: mc.machine_id })
                    }
                    className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 font-semibold text-white hover:bg-emerald-700"
                  >
                    <Play className="h-3 w-3" /> Start Next
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => {
                    setUrgentMachineId(mc.machine_id);
                    setUrgentOpen(true);
                  }}
                  className="rounded border border-orange-400 px-2 py-1 font-semibold text-orange-700 hover:bg-orange-50 dark:text-orange-300 dark:hover:bg-orange-950/50"
                >
                  Urgent
                </button>
                <button
                  type="button"
                  onClick={() => setActionModal({ type: "queue", machineId: mc.machine_id })}
                  className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  Queue
                </button>
                <button
                  type="button"
                  onClick={() => setActionModal({ type: "history", machineId: mc.machine_id })}
                  className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  History
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Analytics Charts Grid */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
            Machine-Wise Planned vs Actual Utilization (%)
          </h3>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={overview.charts.machine_utilization}>
                <CartesianGrid strokeDasharray="3 3" stroke="#CBD5E1" />
                <XAxis dataKey="machine_code" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="planned_utilization_pct" name="Planned %" fill="#1E3A5F" radius={[3, 3, 0, 0]} />
                <Bar dataKey="actual_utilization_pct" name="Actual %" fill="#0D9488" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
            Daily Capacity vs Planned Load (Hours)
          </h3>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={overview.charts.daily_capacity_vs_load}>
                <CartesianGrid strokeDasharray="3 3" stroke="#CBD5E1" />
                <XAxis dataKey="day" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Line type="monotone" dataKey="available_hours" name="Available" stroke="#64748B" strokeWidth={2} dot={false} />
                <Line type="monotone" dataKey="planned_hours" name="Planned" stroke="#2563EB" strokeWidth={2} />
                <Line type="monotone" dataKey="actual_hours" name="Actual" stroke="#10B981" strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
            Required vs Completed Hours (Active Jobs)
          </h3>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={overview.charts.required_vs_completed}>
                <CartesianGrid strokeDasharray="3 3" stroke="#CBD5E1" />
                <XAxis dataKey="job_number" tick={{ fontSize: 10 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="required_hours" name="Required Hrs" fill="#1E3A5F" />
                <Bar dataKey="completed_hours" name="Completed Hrs" fill="#10B981" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
              Job Status Distribution
            </h3>
            <div className="h-48">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={overview.charts.job_status_distribution.filter((d) => d.count > 0)}
                    dataKey="count"
                    nameKey="status"
                    innerRadius={38}
                    outerRadius={66}
                  >
                    {overview.charts.job_status_distribution.map((_, idx) => (
                      <Cell key={idx} fill={PIE_COLORS[idx % PIE_COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 10 }} />
                </PieChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
              Weekly Production Progress (7 Days)
            </h3>
            <div className="h-48">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={overview.charts.weekly_progress}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#CBD5E1" />
                  <XAxis dataKey="date" tick={{ fontSize: 9 }} tickFormatter={(v) => v.slice(5)} />
                  <YAxis tick={{ fontSize: 10 }} />
                  <Tooltip />
                  <Bar dataKey="actual_hours" name="Actual Hrs" fill="#0D9488" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>
      </div>

      {/* Machine Loading Heatmap + Exceptions Panels */}
      <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
          Monthly Machine Loading Heatmap
        </h3>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[10px]">
            <thead>
              <tr>
                <th className="border border-slate-200 bg-slate-50 px-2 py-1 text-left dark:border-slate-700 dark:bg-slate-800">
                  Machine
                </th>
                {overview.charts.machine_heatmap[0]?.days.map((d) => (
                  <th
                    key={d.day}
                    className="border border-slate-200 bg-slate-50 px-1 py-1 text-center tabular-nums dark:border-slate-700 dark:bg-slate-800"
                  >
                    {d.day}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {overview.charts.machine_heatmap.map((row) => (
                <tr key={row.machine_code}>
                  <td className="border border-slate-200 px-2 py-1 font-semibold dark:border-slate-700">
                    {row.machine_code}
                  </td>
                  {row.days.map((d) => {
                    const bg =
                      d.capacity_status === "HOLIDAY"
                        ? "bg-amber-100 text-amber-900 dark:bg-amber-950/60 dark:text-amber-300"
                        : d.capacity_status === "OVERLOAD"
                        ? "bg-red-200 text-red-900 font-bold dark:bg-red-950 dark:text-red-300"
                        : (d.utilization_pct || 0) >= 85
                        ? "bg-blue-200 text-navy-950 dark:bg-blue-900 dark:text-white"
                        : (d.utilization_pct || 0) > 0
                        ? "bg-blue-50 text-navy-900 dark:bg-navy-900/60 dark:text-slate-200"
                        : "bg-white text-slate-400 dark:bg-slate-900";
                    return (
                      <td
                        key={d.day}
                        title={`${row.machine_code} (${d.date}): ${d.utilization_pct ?? "N/A"}% - ${d.capacity_status}`}
                        className={`border border-slate-200 px-1 py-1 text-center tabular-nums dark:border-slate-700 ${bg}`}
                      >
                        {d.capacity_status === "HOLIDAY" ? "H" : d.utilization_pct !== null ? Math.round(d.utilization_pct) : "-"}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Bottom Operational Lists: Deadlines, Overloaded Machines, Recently Interrupted Jobs */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
            Upcoming Deadlines
          </h3>
          <div className="space-y-1.5 text-xs">
            {overview.upcoming_deadlines.length === 0 ? (
              <div className="text-slate-500">No active deadlines.</div>
            ) : (
              overview.upcoming_deadlines.map((d) => (
                <div key={d.id} className="flex items-center justify-between rounded bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800/60">
                  <div>
                    <span className="font-semibold">{d.job_number}</span> — {d.tool_name}
                  </div>
                  <span className={`tabular-nums ${d.is_overdue ? "font-bold text-red-600" : "text-slate-500"}`}>
                    {d.delivery_deadline.slice(0, 10)} ({d.remaining_hours}h)
                  </span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
            Overloaded Machines (Today)
          </h3>
          <div className="space-y-1.5 text-xs">
            {overview.overloaded_machines.length === 0 ? (
              <div className="text-emerald-700 dark:text-emerald-400">No overloaded machines in selected period.</div>
            ) : (
              overview.overloaded_machines.map((o) => (
                <div key={o.machine_id} className="flex items-center justify-between rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-red-900 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200">
                  <span className="font-semibold">
                    {o.machine_code} — {o.machine_name}
                  </span>
                  <span className="tabular-nums font-bold">+{o.overload_hours}h over ({o.planned_hours}/{o.available_hours}h)</span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-400">
            Recently Interrupted Jobs
          </h3>
          <div className="space-y-1.5 text-xs">
            {overview.recently_interrupted_jobs.length === 0 ? (
              <div className="text-slate-500">No interruptions recorded.</div>
            ) : (
              overview.recently_interrupted_jobs.map((i) => (
                <div key={i.id} className="rounded bg-slate-50 px-2.5 py-1.5 dark:bg-slate-800/60">
                  <div className="flex justify-between font-semibold">
                    <span>{i.interrupted_job_number}</span>
                    <span className="text-amber-700 dark:text-amber-400">{i.interruption_type}</span>
                  </div>
                  <div className="text-[11px] text-slate-500">
                    Preserved: {i.pre_pause_completed_hours}h done / {i.pre_pause_remaining_hours}h rem • {i.reason}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* Urgent Modal */}
      {urgentOpen && (
        <UrgentInsertModal
          open={urgentOpen}
          onClose={() => setUrgentOpen(false)}
          machines={machines}
          jobs={jobsPage?.items || []}
          defaultMachineId={urgentMachineId}
        />
      )}

      {/* Quick Action Modal */}
      {actionModal && (
        <Modal
          open={true}
          onClose={() => setActionModal(null)}
          title={
            actionModal.type === "progress"
              ? `Update Completed Hours — ${actionModal.jobNumber}`
              : actionModal.type === "pause"
              ? `Pause Job — ${actionModal.jobNumber}`
              : actionModal.type === "resume"
              ? `Resume Job — ${actionModal.jobNumber}`
              : actionModal.type === "complete"
              ? `Complete Job — ${actionModal.jobNumber}`
              : actionModal.type === "queue"
              ? "Machine Job Queue"
              : "Machine Execution History"
          }
          subtitle={actionModal.toolName}
        >
          {actionError && (
            <div className="mb-3 rounded border border-red-300 bg-red-50 p-2 text-xs text-red-800">{actionError}</div>
          )}

          {(actionModal.type === "progress" || actionModal.type === "pause" || actionModal.type === "complete") && (
            <div className="space-y-3 text-xs">
              <div>
                <label className="mb-1 block font-semibold">
                  {actionModal.type === "progress" ? "Hours Completed to Add" : "Additional Completed Hours (optional)"}
                </label>
                <input
                  type="number"
                  step="0.25"
                  min={actionModal.type === "progress" ? "0.25" : "0"}
                  value={hoursInput}
                  onChange={(e) => setHoursInput(Number(e.target.value))}
                  className="w-full rounded border border-slate-300 px-3 py-2 dark:border-slate-700 dark:bg-slate-800"
                />
              </div>

              {actionModal.type === "pause" && (
                <>
                  <div>
                    <label className="mb-1 block font-semibold">Pause Reason *</label>
                    <input
                      value={pauseReason}
                      onChange={(e) => setPauseReason(e.target.value)}
                      placeholder="e.g., Shift handover / Tool inspection / Urgent priority"
                      className="w-full rounded border border-slate-300 px-3 py-2 dark:border-slate-700 dark:bg-slate-800"
                    />
                  </div>
                  <label className="flex items-center gap-2 rounded bg-amber-50 p-2.5 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                    <input type="checkbox" checked={safeStop} onChange={(e) => setSafeStop(e.target.checked)} />
                    Confirm machining operation reached a safe stopping point.
                  </label>
                </>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setActionModal(null)} className="rounded border px-3 py-1.5">
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={execMut.isPending}
                  onClick={() => execMut.mutate()}
                  className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white hover:bg-navy-700"
                >
                  Confirm
                </button>
              </div>
            </div>
          )}

          {actionModal.type === "resume" && (
            <div className="space-y-3 text-xs">
              <p className="text-slate-600 dark:text-slate-300">
                Resuming will preserve all previously completed hours and continue from the remaining balance.
              </p>
              <label className="flex items-center gap-2 rounded bg-emerald-50 p-2.5 text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
                <input type="checkbox" checked={resumeConfirm} onChange={(e) => setResumeConfirm(e.target.checked)} />
                Operator confirms machine setup and readiness to resume {actionModal.jobNumber}.
              </label>
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setActionModal(null)} className="rounded border px-3 py-1.5">
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={!resumeConfirm || execMut.isPending}
                  onClick={() => execMut.mutate()}
                  className="rounded bg-emerald-600 px-3.5 py-1.5 font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                >
                  Resume Job
                </button>
              </div>
            </div>
          )}

          {actionModal.type === "queue" && (
            <div className="space-y-2 text-xs">
              {modalDetail?.queue?.length ? (
                modalDetail.queue.map((q: any) => (
                  <div key={q.queue_id} className="flex items-center justify-between rounded border border-slate-200 p-2 dark:border-slate-700">
                    <div>
                      <span className="mr-2 font-mono font-bold">#{q.position}</span>
                      <strong>{q.job_number}</strong> — {q.tool_name}
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="tabular-nums">{q.remaining_hours}h rem</span>
                      <StatusBadge status={q.status} />
                    </div>
                  </div>
                ))
              ) : (
                <div className="text-slate-500">Queue is empty.</div>
              )}
            </div>
          )}

          {actionModal.type === "history" && (
            <div className="space-y-2 text-xs">
              {Array.isArray(modalDetail) && modalDetail.length ? (
                modalDetail.map((s: any) => (
                  <div key={s.session_id} className="rounded border border-slate-200 p-2 dark:border-slate-700">
                    <div className="flex justify-between font-semibold">
                      <span>{s.job_number} — {s.tool_name}</span>
                      <StatusBadge status={s.session_status} />
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500">
                      Operator: {s.operator_name || "-"} • Machining: {s.actual_machining_hours}h • Setup: {s.setup_hours}h
                      {s.pause_reason ? ` • Pause: ${s.pause_reason}` : ""}
                    </div>
                  </div>
                ))
              ) : (
                <div className="text-slate-500">No execution sessions recorded yet.</div>
              )}
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}

