import React, { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Zap } from "lucide-react";
import { apiFetch } from "../../services/api";
import { Modal } from "./Modal";
import type { Machine, ToolJob } from "../../types";
import { formatIstDateTime } from "../../utils/time";

interface UrgentInsertModalProps {
  open: boolean;
  onClose: () => void;
  machines: Machine[];
  jobs: ToolJob[];
  defaultMachineId?: number;
}

export function UrgentInsertModal({
  open,
  onClose,
  machines,
  jobs,
  defaultMachineId,
}: UrgentInsertModalProps) {
  const queryClient = useQueryClient();
  const [machineId, setMachineId] = useState<number>(defaultMachineId || machines[0]?.id || 0);
  const [mode, setMode] = useState<"new" | "existing">("new");
  const [existingJobId, setExistingJobId] = useState<number>(0);
  const [jobNumber, setJobNumber] = useState("");
  const [toolName, setToolName] = useState("");
  const [requiredHours, setRequiredHours] = useState(5);
  const [setupHours, setSetupHours] = useState(0.5);
  const [reason, setReason] = useState("");
  const [safeStop, setSafeStop] = useState(false);
  const [runningDelta, setRunningDelta] = useState(0);
  const [autoStart, setAutoStart] = useState(false);
  const [preview, setPreview] = useState<any | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const previewMut = useMutation({
    mutationFn: (previewOnly: boolean) =>
      apiFetch<any>("/jobs/urgent/insert", {
        method: "POST",
        body: JSON.stringify({
          machine_id: machineId,
          existing_job_id: mode === "existing" && existingJobId ? existingJobId : null,
          job_number: mode === "new" && jobNumber ? jobNumber : null,
          tool_name: mode === "new" ? toolName : null,
          required_hours: mode === "new" ? Number(requiredHours) : null,
          setup_hours: Number(setupHours),
          reason,
          safe_stop_confirmed: safeStop,
          running_job_completed_delta_hours: Number(runningDelta),
          preview_only: previewOnly,
          auto_start_urgent: autoStart,
        }),
      }),
    onSuccess: (data, previewOnly) => {
      setErr(null);
      if (previewOnly) {
        setPreview(data.reschedule_preview);
      } else {
        queryClient.invalidateQueries();
        setPreview(null);
        onClose();
      }
    },
    onError: (e: any) => setErr(e?.message || "Failed to process urgent insertion"),
  });

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Insert Urgent Job"
      subtitle="Safely pauses any active job, preserves completed hours, previews downstream schedule impacts, and commits atomically."
      maxWidthClass="max-w-2xl"
    >
      <div className="space-y-4 text-xs">
        {err && (
          <div className="rounded border border-red-300 bg-red-50 p-2.5 text-red-800 dark:border-red-800 dark:bg-red-950/60 dark:text-red-300">
            {err}
          </div>
        )}

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block font-semibold">Target Machine</label>
            <select
              value={machineId}
              onChange={(e) => {
                setMachineId(Number(e.target.value));
                setPreview(null);
              }}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            >
              {machines.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.machine_code} — {m.machine_name} ({m.operational_status})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block font-semibold">Urgent Job Source</label>
            <select
              value={mode}
              onChange={(e) => setMode(e.target.value as "new" | "existing")}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            >
              <option value="new">Create New Urgent Job</option>
              <option value="existing">Select Existing Pending/Scheduled Job</option>
            </select>
          </div>
        </div>

        {mode === "new" ? (
          <div className="grid grid-cols-4 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Job No. (optional)</label>
              <input
                value={jobNumber}
                onChange={(e) => setJobNumber(e.target.value)}
                placeholder="Auto URG-..."
                className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
            <div className="col-span-2">
              <label className="mb-1 block font-semibold">Tool Name *</label>
              <input
                value={toolName}
                onChange={(e) => setToolName(e.target.value)}
                placeholder="e.g., Urgent Die Insert"
                className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Req. Hours *</label>
              <input
                type="number"
                step="0.25"
                min="0.25"
                value={requiredHours}
                onChange={(e) => setRequiredHours(Number(e.target.value))}
                className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
          </div>
        ) : (
          <div>
            <label className="mb-1 block font-semibold">Select Existing Job</label>
            <select
              value={existingJobId}
              onChange={(e) => setExistingJobId(Number(e.target.value))}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            >
              <option value={0}>-- Select job --</option>
              {jobs
                .filter((j) => ["PENDING", "SCHEDULED", "PAUSED"].includes(j.status))
                .map((j) => (
                  <option key={j.id} value={j.id}>
                    {j.job_number} — {j.tool_name} ({j.remaining_hours}h remaining)
                  </option>
                ))}
            </select>
          </div>
        )}

        <div className="grid grid-cols-3 gap-3">
          <div>
            <label className="mb-1 block font-semibold">Setup / Changeover (Hrs)</label>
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
            <label className="mb-1 block font-semibold">Running Job Progress Before Pause (Hrs)</label>
            <input
              type="number"
              step="0.25"
              min="0"
              value={runningDelta}
              onChange={(e) => setRunningDelta(Number(e.target.value))}
              className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <div className="flex items-end pb-2">
            <label className="flex items-center gap-2 font-medium">
              <input
                type="checkbox"
                checked={autoStart}
                onChange={(e) => setAutoStart(e.target.checked)}
              />
              Start Urgent Job Immediately
            </label>
          </div>
        </div>

        <div>
          <label className="mb-1 block font-semibold">Interruption Reason *</label>
          <input
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="e.g., Customer breakdown urgent replacement"
            className="w-full rounded border border-slate-300 px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
          />
        </div>

        <label className="flex items-center gap-2 rounded border border-amber-300 bg-amber-50 p-2.5 font-medium text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
          <input
            type="checkbox"
            checked={safeStop}
            onChange={(e) => setSafeStop(e.target.checked)}
          />
          Operator confirms any currently running machining operation has reached a safe stopping point.
        </label>

        {preview && (
          <div className="space-y-2.5 rounded border border-slate-300 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-800/70">
            <div className="flex items-center justify-between font-semibold">
              <span>Capacity & Schedule Impact — {preview.machine_code}</span>
              <span>
                Addl. Capacity: {preview.additional_capacity_required_hours ?? (preview.urgent_setup_hours + preview.urgent_duration_hours)}h (Setup {preview.urgent_setup_hours}h + Run {preview.urgent_duration_hours}h)
              </span>
            </div>
            {preview.warnings?.length > 0 && (
              <div className="space-y-1 rounded border border-red-200 bg-red-50 p-2 text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
                {preview.warnings.map((w: string, i: number) => (
                  <div key={i} className="flex items-center gap-1.5">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                    <span>{w}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="space-y-1">
              {preview.impacted_jobs?.length === 0 ? (
                <div className="text-slate-500">No active or queued jobs impacted on this machine.</div>
              ) : (
                preview.impacted_jobs.map((imp: any) => (
                  <div key={imp.job_id} className="flex items-center justify-between rounded bg-white px-2.5 py-1.5 dark:bg-slate-900">
                    <span>
                      <strong>{imp.job_number}</strong> ({imp.tool_name}) — {imp.action}
                    </span>
                    <span className="tabular-nums text-slate-600 dark:text-slate-400">
                      {imp.remaining_hours}h rem • New Est: {formatIstDateTime(imp.new_estimated_completion)}
                    </span>
                  </div>
                ))
              )}
            </div>

            {preview.date_wise_impact?.length > 0 && (
              <div className="rounded border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
                <div className="mb-1 text-[11px] font-semibold">Recalculated Date-Wise Capacity ({preview.machine_code})</div>
                <div className="grid grid-cols-7 gap-1 text-center text-[10px] tabular-nums">
                  {preview.date_wise_impact.map((d: any) => (
                    <div
                      key={d.date}
                      className={`rounded p-1 ${d.is_overload ? "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300" : "bg-slate-50 dark:bg-slate-800"}`}
                    >
                      <div className="font-semibold">{d.date.slice(5)}</div>
                      <div>{d.after_allocated_hours}/{d.net_capacity_hours}h</div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {preview.alternative_compatible_machines?.length > 0 && (
              <div className="rounded border border-blue-200 bg-blue-50/70 p-2 dark:border-blue-900 dark:bg-blue-950/30">
                <div className="mb-1 text-[11px] font-semibold text-navy-900 dark:text-blue-300">
                  Alternative Compatible Machines
                </div>
                <div className="space-y-1">
                  {preview.alternative_compatible_machines.map((alt: any) => (
                    <div key={alt.machine_id} className="flex items-center justify-between text-[11px]">
                      <span>
                        <strong>{alt.machine_code}</strong> ({alt.machine_name}) • {alt.operational_status} • Free today:{" "}
                        <strong className="tabular-nums">{alt.today_unallocated_hours}h</strong>
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          setMachineId(alt.machine_id);
                          setPreview(null);
                        }}
                        className="rounded border border-navy-700 px-2 py-0.5 text-[10px] font-semibold text-navy-800 hover:bg-white dark:text-blue-300"
                      >
                        Switch to {alt.machine_code}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        <div className="flex justify-end gap-2 border-t border-slate-200 pt-3 dark:border-slate-700">
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-slate-300 px-3 py-1.5 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={!reason.trim() || previewMut.isPending}
            onClick={() => previewMut.mutate(true)}
            className="rounded border border-navy-700 px-3 py-1.5 font-semibold text-navy-800 hover:bg-navy-50 disabled:opacity-50 dark:text-blue-300"
          >
            Preview Schedule Impact
          </button>
          <button
            type="button"
            disabled={!reason.trim() || previewMut.isPending}
            onClick={() => previewMut.mutate(false)}
            className="inline-flex items-center gap-1.5 rounded bg-orange-600 px-3.5 py-1.5 font-semibold text-white hover:bg-orange-700 disabled:opacity-50"
          >
            <Zap className="h-3.5 w-3.5" />
            Commit Urgent Insertion
          </button>
        </div>
      </div>
    </Modal>
  );
}
