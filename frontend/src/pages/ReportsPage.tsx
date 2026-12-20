import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, FileArchive, FileSpreadsheet, RefreshCw, Trash2 } from "lucide-react";
import { apiDownload, apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";
import { DeleteConfirmModal } from "../components/ui/DeleteConfirmModal";
import { formatIstDateTime } from "../utils/time";

const ANALYTICAL_TYPES = [
  { id: "planned_vs_actual", label: "Planned vs Actual" },
  { id: "pending", label: "Pending Jobs" },
  { id: "paused", label: "Paused Jobs" },
  { id: "urgent", label: "Urgent Jobs" },
  { id: "completed", label: "Job Completion" },
  { id: "delays", label: "Job Delays" },
  { id: "interruptions", label: "Job Interruptions" },
  { id: "downtime", label: "Machine Downtime" },
  { id: "operator_activity", label: "Operator Activity" },
];

export function ReportsPage({
  planningYear,
  planningMonth,
}: {
  planningYear: number;
  planningMonth: number;
}) {
  const queryClient = useQueryClient();
  const [analyticsType, setAnalyticsType] = useState("planned_vs_actual");
  const [deleteReportTarget, setDeleteReportTarget] = useState<any | null>(null);
  const [deleteErr, setDeleteErr] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);

  const { data: statusData } = useQuery({
    queryKey: ["reports-status", planningYear, planningMonth],
    queryFn: () => apiFetch<any>(`/reports/status?year=${planningYear}&month=${planningMonth}`),
  });

  const { data: history = [] } = useQuery({
    queryKey: ["reports-history", planningYear, planningMonth],
    queryFn: () => apiFetch<any[]>(`/reports/history?year=${planningYear}&month=${planningMonth}`),
  });

  const { data: analytics } = useQuery({
    queryKey: ["analytics-report", analyticsType],
    queryFn: () => apiFetch<any>(`/analytics/reports?report_type=${analyticsType}`),
  });

  const deleteReportMut = useMutation({
    mutationFn: (reportId: number) => apiFetch<any>(`/reports/${reportId}`, { method: "DELETE" }),
    onSuccess: (res) => {
      setDeleteErr(null);
      setDeleteReportTarget(null);
      setFeedbackMsg(`Deleted report record '${res.file_name || ""}'. Production data remains unchanged.`);
      queryClient.invalidateQueries({ queryKey: ["reports-history"] });
      queryClient.invalidateQueries({ queryKey: ["reports-status"] });
    },
    onError: (e: any) => setDeleteErr(e?.message || "Failed to delete generated report"),
  });

  const regenMut = useMutation({
    mutationFn: () =>
      apiFetch("/reports/generate", {
        method: "POST",
        body: JSON.stringify({ planning_year: planningYear, planning_month: planningMonth, trigger_reason: "Manual regeneration" }),
      }),
    onSuccess: () => {
      setDeleteErr(null);
      setFeedbackMsg("Reports regenerated successfully.");
      queryClient.invalidateQueries({ queryKey: ["reports"] });
      queryClient.invalidateQueries({ queryKey: ["reports-history"] });
      queryClient.invalidateQueries({ queryKey: ["reports-status"] });
    },
    onError: (e: any) => setDeleteErr(e?.message || "Failed to regenerate reports"),
  });

  const ym = `${planningYear}_${String(planningMonth).padStart(2, "0")}`;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Reports & Master Schedule Exports</h1>
          <p className="text-xs text-slate-500">
            Download synchronized Excel (.xlsx) and CSV reports, inspect version history, and view operational analytics.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={regenMut.isPending}
            onClick={() => regenMut.mutate()}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${regenMut.isPending ? "animate-spin" : ""}`} />
            Regenerate Now
          </button>
        </div>
      </div>

      {deleteErr && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">{deleteErr}</div>
      )}
      {feedbackMsg && (
        <div className="rounded border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs font-medium text-emerald-900">{feedbackMsg}</div>
      )}

      {/* Download Cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <div className="rounded-lg border border-navy-200 bg-navy-50/40 p-3.5 dark:border-navy-800 dark:bg-slate-900">
          <div className="flex items-center gap-2 text-xs font-bold text-navy-900 dark:text-white">
            <FileSpreadsheet className="h-4 w-4 text-navy-700" />
            Client Schedule Format
          </div>
          <p className="mt-1 text-[11px] text-slate-500">9-column client layout &amp; blank template</p>
          <div className="mt-3 flex gap-1.5">
            <button
              type="button"
              onClick={() =>
                apiDownload(
                  `/reports/download/latest?year=${planningYear}&month=${planningMonth}&report_format=CLIENT_XLSX`,
                  `Client_Schedule_${ym}.xlsx`
                )
              }
              className="inline-flex flex-1 items-center justify-center gap-1 rounded bg-navy-800 py-1.5 text-[11px] font-semibold text-white hover:bg-navy-700"
            >
              <Download className="h-3 w-3" /> .xlsx
            </button>
            <button
              type="button"
              onClick={() =>
                apiDownload(
                  `/reports/download/latest?year=${planningYear}&month=${planningMonth}&report_format=CLIENT_CSV`,
                  `Client_Schedule_${ym}.csv`
                )
              }
              className="inline-flex flex-1 items-center justify-center gap-1 rounded border border-navy-700 py-1.5 text-[11px] font-semibold text-navy-800 hover:bg-navy-50 dark:text-blue-300"
            >
              <Download className="h-3 w-3" /> .csv
            </button>
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-500">
            <span>Blank Template:</span>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => apiDownload("/reports/templates/client-schedule?format=xlsx", "Master_Schedule_Client_Template.xlsx")}
                className="font-semibold text-navy-700 underline dark:text-blue-300"
              >
                .xlsx
              </button>
              <button
                type="button"
                onClick={() => apiDownload("/reports/templates/client-schedule?format=csv", "Master_Schedule_Client_Template.csv")}
                className="font-semibold text-navy-700 underline dark:text-blue-300"
              >
                .csv
              </button>
            </div>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2 text-xs font-bold text-navy-900 dark:text-white">
            <FileSpreadsheet className="h-4 w-4 text-emerald-700" />
            Master Schedule Excel
          </div>
          <p className="mt-1 text-[11px] text-slate-500">Monthly Planning + UTILIZATION worksheets</p>
          <button
            type="button"
            onClick={() => apiDownload(`/reports/download/latest?year=${planningYear}&month=${planningMonth}&report_format=XLSX`, `Master_Schedule_${ym}.xlsx`)}
            className="mt-3 inline-flex w-full items-center justify-center gap-1.5 rounded bg-emerald-700 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800"
          >
            <Download className="h-3.5 w-3.5" /> Download .xlsx
          </button>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs font-bold">Monthly Planning CSV</div>
          <p className="mt-1 text-[11px] text-slate-500">UTF-8 BOM, flattened or original multi-row headers</p>
          <div className="mt-3 flex gap-1.5">
            <button
              type="button"
              onClick={() => apiDownload(`/reports/download/latest?year=${planningYear}&month=${planningMonth}&report_format=CSV_PLANNING&profile=FLATTENED`, `Monthly_Planning_${ym}.csv`)}
              className="inline-flex flex-1 items-center justify-center gap-1 rounded border border-navy-700 py-1.5 text-[11px] font-semibold text-navy-800 hover:bg-navy-50 dark:text-blue-300"
            >
              <Download className="h-3 w-3" /> Flattened
            </button>
            <button
              type="button"
              onClick={() => apiDownload(`/reports/download/latest?year=${planningYear}&month=${planningMonth}&report_format=CSV_PLANNING&profile=MULTI_ROW`, `Monthly_Planning_${ym}_MultiRow.csv`)}
              className="inline-flex flex-1 items-center justify-center gap-1 rounded border border-slate-400 py-1.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300"
            >
              <Download className="h-3 w-3" /> Multi-Row
            </button>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <div className="text-xs font-bold">Utilization CSV</div>
          <p className="mt-1 text-[11px] text-slate-500">Machine & overall shop capacity summary</p>
          <button
            type="button"
            onClick={() => apiDownload(`/reports/download/latest?year=${planningYear}&month=${planningMonth}&report_format=CSV_UTILIZATION`, `Utilization_${ym}.csv`)}
            className="mt-3 inline-flex w-full items-center justify-center gap-1.5 rounded border border-navy-700 py-1.5 text-xs font-semibold text-navy-800 hover:bg-navy-50 dark:text-blue-300"
          >
            <Download className="h-3.5 w-3.5" /> Download CSV
          </button>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-3.5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2 text-xs font-bold">
            <FileArchive className="h-4 w-4 text-navy-700" /> Complete ZIP Bundle
          </div>
          <p className="mt-1 text-[11px] text-slate-500">All Excel + CSV files for {ym}</p>
          <button
            type="button"
            onClick={() => apiDownload(`/reports/download/zip?year=${planningYear}&month=${planningMonth}`, `MachinaIQ_Reports_${ym}.zip`)}
            className="mt-3 inline-flex w-full items-center justify-center gap-1.5 rounded bg-navy-800 py-1.5 text-xs font-semibold text-white hover:bg-navy-700"
          >
            <Download className="h-3.5 w-3.5" /> Download .zip
          </button>
        </div>
      </div>

      {/* Status Bar */}
      {statusData && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-white px-3.5 py-2 text-xs dark:border-slate-800 dark:bg-slate-900">
          <div>
            Queue Status: <strong>{statusData.queue_status}</strong>
            {statusData.latest_reports?.XLSX && (
              <span className="ml-3 text-slate-500">
                Last Generated: {formatIstDateTime(statusData.latest_reports.XLSX.generated_at)} (Rev{" "}
                {statusData.latest_reports.XLSX.data_revision})
              </span>
            )}
          </div>
          {statusData.last_error && <span className="text-red-600">Last Error: {statusData.last_error}</span>}
        </div>
      )}

      {/* Operational Analytics Explorer */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold">Operational Production Reports</h2>
          <div className="flex flex-wrap gap-1">
            {ANALYTICAL_TYPES.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setAnalyticsType(t.id)}
                className={`rounded px-2.5 py-1 text-[11px] font-medium ${
                  analyticsType === t.id
                    ? "bg-navy-800 text-white"
                    : "bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="overflow-x-auto">
          {analytics?.rows?.length ? (
            <table className="w-full border-collapse text-left text-xs">
              <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
                <tr>
                  {Object.keys(analytics.rows[0]).map((col) => (
                    <th key={col} className="px-2.5 py-2">{col.replace(/_/g, " ")}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {analytics.rows.map((r: any, idx: number) => (
                  <tr key={idx}>
                    {Object.values(r).map((val: any, cIdx: number) => (
                      <td key={cIdx} className="px-2.5 py-1.5 tabular-nums">
                        {typeof val === "boolean" ? (val ? "Yes" : "No") : String(val ?? "-")}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="p-4 text-center text-xs text-slate-500">No records for selected operational report.</div>
          )}
        </div>
      </div>

      {/* Versioned Report History */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-2 flex items-center justify-between gap-2">
          <h2 className="text-sm font-bold">Versioned Report History</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
              <tr>
                <th className="px-2.5 py-2">Format</th>
                <th className="px-2.5 py-2">Rev</th>
                <th className="px-2.5 py-2">Trigger</th>
                <th className="px-2.5 py-2">Size</th>
                <th className="px-2.5 py-2">Status</th>
                <th className="px-2.5 py-2">Generated At</th>
                <th className="px-2.5 py-2 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {history.map((h) => (
                <tr key={h.id}>
                  <td className="px-2.5 py-1.5 font-mono font-semibold">{h.report_format}</td>
                  <td className="px-2.5 py-1.5">v{h.data_revision}</td>
                  <td className="px-2.5 py-1.5">{h.generation_trigger}</td>
                  <td className="px-2.5 py-1.5 tabular-nums">{(h.file_size_bytes / 1024).toFixed(1)} KB</td>
                  <td className="px-2.5 py-1.5"><StatusBadge status={h.status} /></td>
                  <td className="px-2.5 py-1.5 tabular-nums">{formatIstDateTime(h.generated_at)}</td>
                  <td className="px-2.5 py-1.5 text-right">
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => apiDownload(`/reports/download/${h.id}?version=history`, `report_${h.id}_${h.report_format.toLowerCase()}`)}
                        className="rounded border px-2 py-0.5 text-[11px] hover:bg-slate-100 dark:border-slate-700"
                      >
                        Get
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setDeleteErr(null);
                          setDeleteReportTarget(h);
                        }}
                        aria-label={`Delete report ${h.report_format} v${h.data_revision}`}
                        title={`Delete report ${h.report_format} v${h.data_revision}`}
                        className="rounded border border-red-200 p-1 text-red-600 hover:bg-red-50 dark:border-red-900/50 dark:hover:bg-red-950/40"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <DeleteConfirmModal
        open={Boolean(deleteReportTarget)}
        onClose={() => {
          setDeleteReportTarget(null);
          setDeleteErr(null);
        }}
        onConfirm={() => {
          if (deleteReportTarget) deleteReportMut.mutate(deleteReportTarget.id);
        }}
        entityType="Generated Report"
        entityLabel={deleteReportTarget ? `${deleteReportTarget.report_format} (Rev v${deleteReportTarget.data_revision})` : ""}
        consequences="Deletes this generated report artifact from versioned history. Underlying machine, job, and capacity records are not modified."
        errorMessage={deleteErr}
        isPending={deleteReportMut.isPending}
      />
    </div>
  );
}

