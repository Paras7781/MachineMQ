import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertOctagon, CheckCircle2, Clock, PauseCircle, Play, Wrench, Zap } from "lucide-react";
import { apiFetch } from "../services/api";
import { PriorityBadge, ProgressBar, StatusBadge } from "../components/ui/Badges";
import { LiveTimer, formatHms } from "../components/ui/LiveTimer";
import { Modal } from "../components/ui/Modal";
import { formatIstTime } from "../utils/time";
import type { DashboardOverview } from "../types";

export function OperatorWorkspacePage({
  planningYear,
  planningMonth,
}: {
  planningYear: number;
  planningMonth: number;
}) {
  const queryClient = useQueryClient();
  const { data: overview, isLoading } = useQuery({
    queryKey: ["dashboard", planningYear, planningMonth],
    queryFn: () => apiFetch<DashboardOverview>(`/dashboard/overview?year=${planningYear}&month=${planningMonth}`),
    refetchInterval: 5000,
  });

  const [selectedMachineId, setSelectedMachineId] = useState<number | null>(null);
  const [modal, setModal] = useState<"hours" | "pause" | "resume" | "complete" | "breakdown" | null>(null);
  const [hoursVal, setHoursVal] = useState(1);
  const [workDateMode, setWorkDateMode] = useState<"single" | "range">("single");
  const [workDate, setWorkDate] = useState("");
  const [workDateStart, setWorkDateStart] = useState("");
  const [workDateEnd, setWorkDateEnd] = useState("");
  const [pauseReason, setPauseReason] = useState("");
  const [safeStop, setSafeStop] = useState(false);
  const [resumeConfirm, setResumeConfirm] = useState(false);
  const [physicalReadinessConfirmed, setPhysicalReadinessConfirmed] = useState(false);
  const [breakdownReason, setBreakdownReason] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const cards = overview?.machine_cards || [];
  const activeCard =
    cards.find((c) => c.machine_id === selectedMachineId) ||
    cards.find((c) => c.current_job) ||
    cards.find((c) => c.awaiting_resume_job) ||
    cards.find((c) => c.paused_job) ||
    cards[0];

  const { data: queueData } = useQuery({
    queryKey: ["machine-queue", activeCard?.machine_id],
    queryFn: () => apiFetch<any>(`/machines/${activeCard!.machine_id}/queue`),
    enabled: Boolean(activeCard),
  });

  const { data: historyData = [] } = useQuery({
    queryKey: ["machine-history", activeCard?.machine_id],
    queryFn: () => apiFetch<any[]>(`/machines/${activeCard!.machine_id}/history`),
    enabled: Boolean(activeCard),
  });

  const actionMut = useMutation({
    mutationFn: async (action: { kind: string; jobId?: number }) => {
      if (!activeCard) return;
      if (action.kind === "start" && action.jobId) {
        return apiFetch(`/jobs/${action.jobId}/start`, {
          method: "POST",
          body: JSON.stringify({ machine_id: activeCard.machine_id }),
        });
      }
      if (action.kind === "hours" && activeCard.current_job) {
        return apiFetch(`/jobs/${activeCard.current_job.id}/progress`, {
          method: "POST",
          body: JSON.stringify({
            hours_delta: Number(hoursVal),
            work_date: workDateMode === "single" && workDate ? workDate : undefined,
            work_date_start: workDateMode === "range" && workDateStart ? workDateStart : undefined,
            work_date_end: workDateMode === "range" && workDateEnd ? workDateEnd : undefined,
          }),
        });
      }
      if (action.kind === "pause" && activeCard.current_job) {
        return apiFetch(`/jobs/${activeCard.current_job.id}/pause`, {
          method: "POST",
          body: JSON.stringify({
            pause_reason: pauseReason,
            safe_stop_confirmed: safeStop,
            hours_completed_delta: Number(hoursVal) || 0,
            work_date: workDateMode === "single" && workDate ? workDate : undefined,
            work_date_start: workDateMode === "range" && workDateStart ? workDateStart : undefined,
            work_date_end: workDateMode === "range" && workDateEnd ? workDateEnd : undefined,
          }),
        });
      }
      if (action.kind === "resume" && action.jobId) {
        return apiFetch(`/jobs/${action.jobId}/resume`, {
          method: "POST",
          body: JSON.stringify({ operator_confirmed: resumeConfirm }),
        });
      }
      if (action.kind === "complete") {
        const targetJobId = action.jobId || activeCard.current_job?.id;
        if (!targetJobId) return;
        return apiFetch(`/jobs/${targetJobId}/complete`, {
          method: "POST",
          body: JSON.stringify({
            final_hours_delta: Number(hoursVal) || 0,
            work_date: workDateMode === "single" && workDate ? workDate : undefined,
            work_date_start: workDateMode === "range" && workDateStart ? workDateStart : undefined,
            work_date_end: workDateMode === "range" && workDateEnd ? workDateEnd : undefined,
            physical_readiness_confirmed: physicalReadinessConfirmed,
          }),
        });
      }
      if (action.kind === "breakdown") {
        return apiFetch("/jobs/breakdown", {
          method: "POST",
          body: JSON.stringify({
            machine_id: activeCard.machine_id,
            downtime_type: "BREAKDOWN",
            reason: breakdownReason,
          }),
        });
      }
    },
    onSuccess: async () => {
      setErr(null);
      setModal(null);
      setPauseReason("");
      setSafeStop(false);
      setResumeConfirm(false);
      setPhysicalReadinessConfirmed(false);
      setBreakdownReason("");
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["dashboard", planningYear, planningMonth] }),
        queryClient.invalidateQueries({ queryKey: ["machine-queue", activeCard?.machine_id] }),
        queryClient.invalidateQueries({ queryKey: ["machine-history", activeCard?.machine_id] }),
      ]);
    },
    onError: (e: any) => setErr(e?.message || "Operation failed"),
  });

  if (isLoading) {
    return <div className="p-6 text-sm text-slate-500">Loading operator workspace...</div>;
  }

  if (!activeCard) {
    return (
      <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-xs dark:border-slate-700 dark:bg-slate-900">
        <Wrench className="mx-auto h-7 w-7 text-slate-400" />
        <div className="mt-2 text-sm font-bold text-slate-800 dark:text-slate-100">No Active Machines Configured</div>
        <p className="mt-1 text-slate-500">Add machines in Machine Master before tracking shop-floor execution.</p>
        <div className="mt-4 flex justify-center gap-2">
          <Link to="/machines" className="rounded bg-navy-800 px-3.5 py-2 font-semibold text-white hover:bg-navy-700">
            Open Machine Master
          </Link>
          <Link to="/" className="rounded border border-slate-300 px-3.5 py-2 font-semibold hover:bg-slate-50 dark:border-slate-700">
            Capacity Dashboard
          </Link>
        </div>
      </div>
    );
  }

  const pausedQueue = (queueData?.queue || []).filter((q: any) => q.status === "PAUSED");
  const resumeTarget = activeCard.awaiting_resume_job || pausedQueue[0];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Live Production</h1>
          <p className="text-xs text-slate-500">
            Company-wide machine execution status, synchronized HH:MM:SS live timers, queues, paused jobs, and history.
          </p>
        </div>
      </div>

      {/* Large Machine Selector Tabs */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-5">
        {cards.map((mc) => {
          const selected = mc.machine_id === activeCard.machine_id;
          return (
            <button
              key={mc.machine_id}
              type="button"
              onClick={() => setSelectedMachineId(mc.machine_id)}
              className={`rounded-lg border p-3 text-left transition ${
                selected
                  ? "border-navy-800 bg-navy-900 text-white shadow-md"
                  : "border-slate-200 bg-white hover:border-navy-600 dark:border-slate-800 dark:bg-slate-900"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-sm font-bold">{mc.machine_code}</span>
                <StatusBadge status={mc.operational_status} />
              </div>
              <div className="mt-1 truncate text-xs font-medium">{mc.machine_name}</div>
            </button>
          );
        })}
      </div>

      {/* Active Machine Panel */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2 rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between border-b border-slate-200 pb-3 dark:border-slate-800">
            <div>
              <div className="text-base font-bold">
                {activeCard.machine_code} — {activeCard.machine_name}
              </div>
              <div className="text-xs text-slate-500">
                {activeCard.category_name} • Operator-Reported Manual Tracking (No Hardware/PLC Telemetry)
              </div>
            </div>
            <StatusBadge status={activeCard.operational_status} />
          </div>

          {activeCard.current_job ? (
            <div className="mt-4 space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-xs text-slate-500">CURRENTLY RUNNING JOB</div>
                  <div className="text-xl font-bold text-navy-900 dark:text-white">
                    {activeCard.current_job.job_number} — {activeCard.current_job.tool_name}
                  </div>
                </div>
                <PriorityBadge priority={activeCard.current_job.priority} />
              </div>

              <div className="rounded-lg border border-emerald-300 bg-emerald-50/70 p-3.5 dark:border-emerald-800 dark:bg-emerald-950/30">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-[11px] font-semibold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
                      Server-Synchronized Session Timer (HH:MM:SS)
                    </div>
                    <LiveTimer
                      startedAtIso={activeCard.current_job.started_at}
                      serverUtcNowIso={overview?.server_utc_now}
                      priorElapsedSeconds={activeCard.current_job.prior_elapsed_seconds}
                      showTotalElapsed={true}
                      className="text-2xl font-bold text-emerald-950 dark:text-emerald-200"
                    />
                  </div>
                  <div className="text-right text-[11px] text-slate-600 dark:text-slate-400">
                    <div>Started: {formatIstTime(activeCard.current_job.started_at)}</div>
                    <div>Last Updated: {formatIstTime(activeCard.current_job.last_updated_at)}</div>
                    <div>Today Planned: {activeCard.today_allocated_hours}h / {activeCard.today_available_hours}h</div>
                  </div>
                </div>
              </div>

              {activeCard.current_job.is_unplanned_execution && (
                <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                  <strong>Unplanned / Extra Machining:</strong> Today has 0.0h planned allocation on {activeCard.machine_code} while machining is active ({activeCard.current_job.is_overrun ? "overrun continuation" : "recalculate schedule on Production Planning if capacity should be reserved"}).
                </div>
              )}

              {activeCard.current_job.completed_hours >= activeCard.current_job.required_hours && (
                <div className="rounded border border-blue-300 bg-blue-50 px-3 py-2 text-xs text-blue-900 dark:border-blue-800 dark:bg-blue-950/40 dark:text-blue-200">
                  Estimated machining hours exhausted ({activeCard.current_job.is_overrun ? `+${activeCard.current_job.overrun_hours}h overrun` : "100%"}). Job stays <strong>RUNNING</strong> until explicitly completed, or revise the estimate in Tool Jobs if more hours are needed.
                </div>
              )}

              <div className="grid grid-cols-3 gap-3 rounded-lg bg-slate-50 p-4 text-center dark:bg-slate-800">
                <div>
                  <div className="text-xs text-slate-500">Required Hours</div>
                  <div className="text-2xl font-bold tabular-nums">{activeCard.current_job.required_hours}h</div>
                </div>
                <div>
                  <div className="text-xs text-slate-500">Confirmed Completed</div>
                  <div className="text-2xl font-bold tabular-nums text-emerald-700 dark:text-emerald-400">
                    {activeCard.current_job.completed_hours}h
                  </div>
                </div>
                <div>
                  <div className="text-xs text-slate-500">Est. Remaining Hours</div>
                  <div className="text-2xl font-bold tabular-nums text-navy-800 dark:text-blue-400">
                    {activeCard.current_job.remaining_hours}h
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-3">
                <ProgressBar pct={activeCard.current_job.progress_pct} />
                <span className="font-bold tabular-nums">{activeCard.current_job.progress_pct}%</span>
              </div>

              {/* Large Operator-Friendly Buttons */}
              <div className="grid grid-cols-2 gap-3 pt-2 sm:grid-cols-4">
                <button
                  type="button"
                  disabled={actionMut.isPending}
                  onClick={() => {
                    setHoursVal(1);
                    setErr(null);
                    setModal("hours");
                  }}
                  className="flex flex-col items-center justify-center gap-1.5 rounded-lg bg-navy-800 px-3 py-4 text-xs font-bold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <Clock className="h-5 w-5" />
                  Update Completed Hours
                </button>
                <button
                  type="button"
                  disabled={actionMut.isPending}
                  onClick={() => {
                    setHoursVal(0);
                    setErr(null);
                    setModal("pause");
                  }}
                  className="flex flex-col items-center justify-center gap-1.5 rounded-lg bg-amber-600 px-3 py-4 text-xs font-bold text-white hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <PauseCircle className="h-5 w-5" />
                  Pause Job
                </button>
                <button
                  type="button"
                  disabled={actionMut.isPending}
                  onClick={() => {
                    setHoursVal(0);
                    setErr(null);
                    setModal("complete");
                  }}
                  className="flex flex-col items-center justify-center gap-1.5 rounded-lg bg-teal-600 px-3 py-4 text-xs font-bold text-white hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <CheckCircle2 className="h-5 w-5" />
                  Complete Job
                </button>
                <button
                  type="button"
                  disabled={actionMut.isPending}
                  onClick={() => {
                    setErr(null);
                    setModal("breakdown");
                  }}
                  className="flex flex-col items-center justify-center gap-1.5 rounded-lg bg-red-600 px-3 py-4 text-xs font-bold text-white hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <AlertOctagon className="h-5 w-5" />
                  Report Breakdown
                </button>
              </div>
            </div>
          ) : (
            <div className="mt-4 space-y-4">
              {activeCard.pending_urgent_job && (
                <div className="rounded-lg border-2 border-orange-400 bg-orange-50 p-4 dark:border-orange-700 dark:bg-orange-950/40">
                  <div className="flex items-center gap-1.5 text-xs font-bold uppercase text-orange-800 dark:text-orange-300">
                    <Zap className="h-4 w-4" /> Urgent Job Ready (Priority #1)
                  </div>
                  <div className="mt-1 text-base font-bold text-orange-950 dark:text-white">
                    {activeCard.pending_urgent_job.job_number} — {activeCard.pending_urgent_job.tool_name} ({activeCard.pending_urgent_job.remaining_hours}h remaining)
                  </div>
                  <button
                    type="button"
                    disabled={actionMut.isPending}
                    onClick={() => actionMut.mutate({ kind: "start", jobId: activeCard.pending_urgent_job!.id })}
                    className="mt-3 inline-flex items-center gap-2 rounded-lg bg-orange-600 px-5 py-3 text-sm font-bold text-white hover:bg-orange-700 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <Zap className="h-4 w-4" /> Start Urgent Job
                  </button>
                </div>
              )}

              {resumeTarget && (
                <div className="rounded-lg border border-amber-300 bg-amber-50 p-4 dark:border-amber-800 dark:bg-amber-950/40">
                  <div className="text-xs font-bold uppercase text-amber-800 dark:text-amber-300">
                    Paused Job Awaiting Action
                  </div>
                  <div className="mt-1 text-base font-bold">
                    {resumeTarget.job_number} — {resumeTarget.tool_name} ({resumeTarget.remaining_hours}h remaining
                    {resumeTarget.is_overrun ? `, +${resumeTarget.overrun_hours}h overrun` : ""})
                  </div>
                  {activeCard.resume_blocked_by_urgent && (
                    <div className="mt-2 rounded border border-orange-300 bg-white/80 px-3 py-1.5 text-xs text-orange-900 dark:border-orange-800 dark:bg-slate-900 dark:text-orange-200">
                      Resume is locked until urgent job <strong>{activeCard.resume_blocked_by_urgent.job_number}</strong> ({activeCard.resume_blocked_by_urgent.status}) is completed or cancelled.
                    </div>
                  )}
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={actionMut.isPending || Boolean(activeCard.resume_blocked_by_urgent)}
                      onClick={() => {
                        setErr(null);
                        setModal("resume");
                      }}
                      className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-5 py-3 text-sm font-bold text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <Play className="h-4 w-4" /> Resume Job
                    </button>
                    <button
                      type="button"
                      disabled={actionMut.isPending}
                      onClick={() => {
                        setHoursVal(0);
                        setErr(null);
                        setModal("complete");
                      }}
                      className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-5 py-3 text-sm font-bold text-white hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <CheckCircle2 className="h-4 w-4" /> Complete Job
                    </button>
                  </div>
                </div>
              )}

              {activeCard.next_scheduled_job &&
                activeCard.next_scheduled_job.id !== activeCard.pending_urgent_job?.id &&
                activeCard.next_scheduled_job.status !== "PAUSED" && (
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 dark:border-slate-700 dark:bg-slate-800">
                  <div className="text-xs font-semibold text-slate-500">NEXT SCHEDULED JOB</div>
                  <div className="mt-1 text-base font-bold">
                    {activeCard.next_scheduled_job.job_number} — {activeCard.next_scheduled_job.tool_name} (
                    {activeCard.next_scheduled_job.remaining_hours}h)
                  </div>
                  <button
                    type="button"
                    disabled={actionMut.isPending}
                    onClick={() => actionMut.mutate({ kind: "start", jobId: activeCard.next_scheduled_job!.id })}
                    className="mt-3 inline-flex items-center gap-2 rounded-lg bg-navy-800 px-5 py-3 text-sm font-bold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <Play className="h-4 w-4" /> Start Job
                  </button>
                </div>
              )}

              {!resumeTarget && !activeCard.next_scheduled_job && (
                <div className="rounded-lg bg-slate-50 p-6 text-center text-sm text-slate-500 dark:bg-slate-800">
                  No jobs currently queued for {activeCard.machine_code}.
                </div>
              )}

              <button
                type="button"
                disabled={actionMut.isPending}
                onClick={() => {
                  setErr(null);
                  setModal("breakdown");
                }}
                className="inline-flex items-center gap-2 rounded-lg border border-red-300 px-4 py-2.5 text-xs font-bold text-red-700 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-red-800 dark:text-red-300"
              >
                <AlertOctagon className="h-4 w-4" /> Report Machine Breakdown
              </button>
            </div>
          )}
        </div>

        {/* Machine Queue & Execution History Column */}
        <div className="space-y-4">
          <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h3 className="mb-3 flex items-center gap-2 text-sm font-bold">
              <Wrench className="h-4 w-4 text-navy-700 dark:text-blue-400" />
              {activeCard.machine_code} Queue
            </h3>
            <div className="space-y-2 text-xs">
              {(queueData?.queue || []).length === 0 ? (
                <div className="text-slate-500">No queued jobs.</div>
              ) : (
                queueData.queue.map((q: any) => (
                  <div key={q.queue_id} className="rounded border border-slate-200 p-2.5 dark:border-slate-700">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-bold">#{q.position} {q.job_number}</span>
                      <StatusBadge status={q.status} />
                    </div>
                    <div className="mt-1 font-medium">{q.tool_name}</div>
                    <div className="mt-1 flex justify-between text-[11px] text-slate-500 tabular-nums">
                      <span>Done: {q.completed_hours}h</span>
                      <span>Rem: {q.remaining_hours}h</span>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h3 className="mb-3 flex items-center gap-2 text-sm font-bold">
              <Clock className="h-4 w-4 text-navy-700 dark:text-blue-400" />
              {activeCard.machine_code} Execution History
            </h3>
            <div className="max-h-72 space-y-2 overflow-y-auto text-xs">
              {historyData.length === 0 ? (
                <div className="text-slate-500">No execution sessions recorded yet.</div>
              ) : (
                historyData.slice(0, 15).map((h: any) => (
                  <div key={h.id} className="rounded border border-slate-200 p-2.5 dark:border-slate-700">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold">{h.job_number}</span>
                      <StatusBadge status={h.session_status} />
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-slate-600 dark:text-slate-400">
                      {h.tool_name}
                    </div>
                    <div className="mt-1 flex justify-between text-[11px] text-slate-500 tabular-nums">
                      <span>Op: {h.operator_name || "-"}</span>
                      <span>Timer: {h.elapsed_hms || "00:00:00"} • {h.actual_machining_hours}h</span>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Operator Modals */}
      {modal && (
        <Modal
          open={true}
          onClose={() => setModal(null)}
          title={
            modal === "hours"
              ? "Update Completed Machining Hours"
              : modal === "pause"
              ? "Pause Running Job"
              : modal === "resume"
              ? "Confirm Resume Job"
              : modal === "complete"
              ? "Complete Job Confirmation"
              : "Report Machine Breakdown"
          }
        >
          <div className="space-y-3 text-xs">
            {err && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{err}</div>}

            {(modal === "hours" || modal === "pause" || modal === "complete") && (
              <div className="space-y-2.5">
                <div>
                  <label className="mb-1 block font-semibold">
                    {modal === "hours" ? "Hours Completed to Add" : "Additional Completed Hours Since Last Entry"}
                  </label>
                  <input
                    type="number"
                    step="0.25"
                    min={modal === "hours" ? "0.25" : "0"}
                    value={hoursVal}
                    onChange={(e) => setHoursVal(Number(e.target.value))}
                    className="w-full rounded border px-3 py-2 text-base dark:border-slate-700 dark:bg-slate-800"
                  />
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 p-2.5 dark:border-slate-700 dark:bg-slate-800/60">
                  <div className="mb-1.5 flex items-center justify-between text-[11px] font-semibold">
                    <span>Machining Date Attribution (optional)</span>
                    <div className="flex gap-2">
                      <label className="inline-flex items-center gap-1">
                        <input type="radio" checked={workDateMode === "single"} onChange={() => setWorkDateMode("single")} />
                        Single Date
                      </label>
                      <label className="inline-flex items-center gap-1">
                        <input type="radio" checked={workDateMode === "range"} onChange={() => setWorkDateMode("range")} />
                        Multi-Day Range
                      </label>
                    </div>
                  </div>
                  {workDateMode === "single" ? (
                    <input
                      type="date"
                      value={workDate}
                      onChange={(e) => setWorkDate(e.target.value)}
                      className="w-full rounded border px-2 py-1 dark:border-slate-700 dark:bg-slate-900"
                    />
                  ) : (
                    <div className="grid grid-cols-2 gap-2">
                      <input type="date" value={workDateStart} onChange={(e) => setWorkDateStart(e.target.value)} placeholder="Start Date" className="rounded border px-2 py-1 dark:border-slate-700 dark:bg-slate-900" />
                      <input type="date" value={workDateEnd} onChange={(e) => setWorkDateEnd(e.target.value)} placeholder="End Date" className="rounded border px-2 py-1 dark:border-slate-700 dark:bg-slate-900" />
                    </div>
                  )}
                </div>
              </div>
            )}

            {modal === "pause" && (
              <>
                <div>
                  <label className="mb-1 block font-semibold">Pause Reason *</label>
                  <input
                    value={pauseReason}
                    onChange={(e) => setPauseReason(e.target.value)}
                    placeholder="Reason for pausing..."
                    className="w-full rounded border px-3 py-2 dark:border-slate-700 dark:bg-slate-800"
                  />
                </div>
                <label className="flex items-center gap-2 rounded bg-amber-50 p-2.5 font-medium text-amber-900">
                  <input type="checkbox" checked={safeStop} onChange={(e) => setSafeStop(e.target.checked)} />
                  I confirm the machining operation has reached a safe stopping point.
                </label>
              </>
            )}

            {modal === "resume" && resumeTarget && (
              <>
                <div className="rounded bg-slate-50 p-3 dark:bg-slate-800">
                  Resuming <strong>{resumeTarget.job_number} — {resumeTarget.tool_name}</strong> with{" "}
                  <strong>{resumeTarget.remaining_hours}h remaining</strong>.
                </div>
                <label className="flex items-center gap-2 rounded bg-emerald-50 p-2.5 font-medium text-emerald-900">
                  <input type="checkbox" checked={resumeConfirm} onChange={(e) => setResumeConfirm(e.target.checked)} />
                  I confirm tool setup is verified and machine is ready to resume.
                </label>
              </>
            )}

            {modal === "complete" && (activeCard.current_job || resumeTarget) && (() => {
              const target = activeCard.current_job || resumeTarget!;
              const interruptedWaiting = activeCard.paused_job || activeCard.awaiting_resume_job;
              const isCompletingUrgent = target.priority === "URGENT";
              return (
                <div className="space-y-2.5">
                  <div className="rounded bg-teal-50 p-3 text-teal-900 dark:bg-teal-950/40 dark:text-teal-200">
                    <div><strong>Job:</strong> {target.job_number} — {target.tool_name}</div>
                    <div><strong>Recorded so far:</strong> {target.completed_hours}h + {hoursVal}h final = {(target.completed_hours + Number(hoursVal || 0)).toFixed(2)}h</div>
                  </div>
                  {isCompletingUrgent && interruptedWaiting && (
                    <label className="flex items-start gap-2 rounded border border-emerald-300 bg-emerald-50 p-2.5 font-medium text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200">
                      <input
                        type="checkbox"
                        className="mt-0.5"
                        checked={physicalReadinessConfirmed}
                        onChange={(e) => setPhysicalReadinessConfirmed(e.target.checked)}
                      />
                      <span>
                        Confirm physical machine readiness to automatically resume{" "}
                        <strong>{interruptedWaiting.job_number} — {interruptedWaiting.tool_name}</strong> ({interruptedWaiting.remaining_hours}h rem) immediately on completion.
                        (If unchecked, it will be placed next in queue as ready-to-resume without starting the timer.)
                      </span>
                    </label>
                  )}
                </div>
              );
            })()}

            {modal === "breakdown" && (
              <div>
                <label className="mb-1 block font-semibold">Breakdown / Issue Description *</label>
                <textarea
                  rows={3}
                  value={breakdownReason}
                  onChange={(e) => setBreakdownReason(e.target.value)}
                  placeholder="Describe alarm code, mechanical issue, or tooling failure..."
                  className="w-full rounded border px-3 py-2 dark:border-slate-700 dark:bg-slate-800"
                />
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setModal(null)} className="rounded border px-3 py-1.5">
                Cancel
              </button>
              <button
                type="button"
                disabled={actionMut.isPending}
                onClick={() =>
                  actionMut.mutate({
                    kind: modal,
                    jobId: modal === "resume" ? resumeTarget?.id : (activeCard.current_job?.id ?? resumeTarget?.id),
                  })
                }
                className="rounded bg-navy-800 px-4 py-1.5 font-semibold text-white hover:bg-navy-700"
              >
                Confirm
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}

