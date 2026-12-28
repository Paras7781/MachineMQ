import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Download, Upload } from "lucide-react";
import { apiDownload, apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";
import { formatIstDateTime } from "../utils/time";
export function ExcelImportPage() {
    const queryClient = useQueryClient();
    const [file, setFile] = useState(null);
    const [updateExisting, setUpdateExisting] = useState(true);
    const [overwriteBlanks, setOverwriteBlanks] = useState(false);
    const [preview, setPreview] = useState(null);
    const [err, setErr] = useState(null);
    const { data: batches = [] } = useQuery({
        queryKey: ["import-batches"],
        queryFn: () => apiFetch("/imports/batches"),
    });
    const runMut = useMutation({
        mutationFn: async (commit) => {
            if (!file)
                throw new Error("Please select an .xlsx or .csv file first");
            const form = new FormData();
            form.append("file", file);
            form.append("overwrite_blanks", String(overwriteBlanks));
            if (commit)
                form.append("update_existing", String(updateExisting));
            return apiFetch(commit ? "/imports/commit" : "/imports/preview", {
                method: "POST",
                body: form,
            });
        },
        onSuccess: (res) => {
            setErr(null);
            setPreview(res);
            queryClient.invalidateQueries({ queryKey: ["import-batches"] });
            if (!res.is_dry_run) {
                queryClient.invalidateQueries();
            }
        },
        onError: (e) => setErr(e?.message || "Import failed"),
    });
    return (<div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Excel &amp; CSV Master Schedule Import Wizard</h1>
          <p className="text-xs text-slate-500">
            Supports 9-column Client Schedule (.xlsx/.csv) and Monthly Planning (.xlsx/.csv, Flattened or Multi-Row). Partially filled rows are saved as PENDING; blank cells preserve existing values unless overwrite is checked.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => apiDownload("/reports/templates/client-schedule?format=xlsx", "Master_Schedule_Client_Template.xlsx")} className="inline-flex items-center gap-1 rounded border border-navy-700 px-2.5 py-1.5 text-xs font-semibold text-navy-800 hover:bg-navy-50 dark:text-blue-300">
            <Download className="h-3.5 w-3.5"/> Client Template (.xlsx)
          </button>
          <button type="button" onClick={() => apiDownload("/reports/templates/client-schedule?format=csv", "Master_Schedule_Client_Template.csv")} className="inline-flex items-center gap-1 rounded border border-slate-400 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300">
            <Download className="h-3.5 w-3.5"/> Client Template (.csv)
          </button>
        </div>
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        {err && <div className="mb-3 rounded border border-red-300 bg-red-50 p-2.5 text-xs text-red-800">{err}</div>}

        <div className="flex flex-wrap items-center gap-3 text-xs">
          <input type="file" accept=".xlsx,.csv" onChange={(e) => {
            setFile(e.target.files?.[0] || null);
            setPreview(null);
        }} className="rounded border border-slate-300 p-1.5 dark:border-slate-700"/>
          <label className="flex items-center gap-1.5 font-medium">
            <input type="checkbox" checked={updateExisting} onChange={(e) => setUpdateExisting(e.target.checked)}/>
            Update existing matching job numbers (preserves higher progress)
          </label>
          <label className="flex items-center gap-1.5 font-medium">
            <input type="checkbox" checked={overwriteBlanks} onChange={(e) => setOverwriteBlanks(e.target.checked)}/>
            Overwrite existing values with blank cells
          </label>
          <button type="button" disabled={!file || runMut.isPending} onClick={() => runMut.mutate(false)} className="rounded border border-navy-700 px-3 py-2 font-semibold text-navy-800 hover:bg-navy-50 disabled:cursor-not-allowed disabled:opacity-50 dark:text-blue-300">
            Dry-Run Preview
          </button>
          <button type="button" disabled={!file || runMut.isPending} onClick={() => runMut.mutate(true)} className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3.5 py-2 font-semibold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50">
            <Upload className="h-3.5 w-3.5"/> Commit Import
          </button>
        </div>

        {preview && (<div className="mt-4 space-y-3 border-t border-slate-200 pt-4 text-xs dark:border-slate-800">
            <div className="flex flex-wrap items-center gap-4">
              <span>Sheet: <strong>{preview.sheet_name}</strong></span>
              <span>Mode: <strong>{preview.is_dry_run ? "DRY RUN PREVIEW" : "COMMITTED"}</strong></span>
              <span className="text-emerald-700">Valid: <strong>{preview.valid_rows}</strong></span>
              <span className="text-red-700">Errors: <strong>{preview.error_rows}</strong></span>
              {preview.warnings?.length > 0 && <span className="text-amber-700">Warnings: <strong>{preview.warnings.length}</strong></span>}
              {!preview.is_dry_run && (<span>Created: <strong>{preview.created_jobs_count}</strong> • Updated: <strong>{preview.updated_jobs_count}</strong></span>)}
            </div>

            {preview.warnings?.length > 0 && (<div className="rounded border border-amber-200 bg-amber-50 p-3 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                <div className="mb-1 flex items-center gap-1.5 font-bold">
                  <AlertTriangle className="h-4 w-4"/> Warnings (Non-Blocking)
                </div>
                {preview.warnings.map((w, idx) => (<div key={idx}>Row {w.row_number}: {w.message}</div>))}
              </div>)}

            {preview.errors?.length > 0 && (<div className="rounded border border-red-200 bg-red-50 p-3 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
                <div className="mb-1 flex items-center gap-1.5 font-bold">
                  <AlertTriangle className="h-4 w-4"/> Validation Errors
                </div>
                {preview.errors.map((er, idx) => (<div key={idx}>Row {er.row_number} ({er.column_name}): {er.message}</div>))}
              </div>)}

            {preview.preview_rows?.length > 0 && (<div className="max-h-64 overflow-auto rounded border border-slate-200 dark:border-slate-700">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="bg-slate-50 text-[11px] uppercase dark:bg-slate-800">
                    <tr>
                      <th className="px-2.5 py-2">Row</th>
                      <th className="px-2.5 py-2">Job No.</th>
                      <th className="px-2.5 py-2">Tool Name</th>
                      <th className="px-2.5 py-2 text-right">Req (h)</th>
                      <th className="px-2.5 py-2 text-right">Comp (h)</th>
                      <th className="px-2.5 py-2">Machine</th>
                      <th className="px-2.5 py-2">Mapped Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {preview.preview_rows.map((r) => (<tr key={r.row_number}>
                        <td className="px-2.5 py-1.5">{r.row_number}</td>
                        <td className="px-2.5 py-1.5 font-mono">
                          {r.job_number}
                          {r.auto_generated_id && <span className="ml-1 rounded bg-slate-100 px-1 py-0.5 text-[10px] font-sans text-slate-600">auto</span>}
                        </td>
                        <td className="px-2.5 py-1.5">{r.tool_name || <span className="text-slate-400">—</span>}</td>
                        <td className="px-2.5 py-1.5 text-right tabular-nums">
                          {r.is_incomplete ? <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">Incomplete</span> : r.required_hours}
                        </td>
                        <td className="px-2.5 py-1.5 text-right tabular-nums">{r.completed_hours}</td>
                        <td className="px-2.5 py-1.5">{r.machine_code || "—"}</td>
                        <td className="px-2.5 py-1.5"><StatusBadge status={r.mapped_status}/></td>
                      </tr>))}
                  </tbody>
                </table>
              </div>)}
          </div>)}
      </div>

      {/* Import History */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-2 text-sm font-bold">Import Batch History</h2>
        <div className="space-y-2 text-xs">
          {batches.map((b) => (<div key={b.id} className="flex items-center justify-between rounded border border-slate-200 p-2.5 dark:border-slate-700">
              <div>
                <strong>#{b.id} {b.filename}</strong> ({b.status}) — Valid: {b.valid_rows}, Errors: {b.error_rows}
              </div>
              <span className="text-[11px] text-slate-500">{formatIstDateTime(b.created_at)}</span>
            </div>))}
        </div>
      </div>
    </div>);
}
