import React from "react";
import { AlertTriangle, Ban, LogOut, Mail, ShieldAlert } from "lucide-react";
import { BlockedLicenseInfo } from "../services/api";

interface Props {
  info: BlockedLicenseInfo;
  onSignOut: () => void;
}

export function LicenseBlockedScreen({ info, onSignOut }: Props) {
  const isSuspended = info.access_state === "SUSPENDED";
  const expFormatted = info.expires_at
    ? new Date(info.expires_at).toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : null;

  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-navy-950 via-navy-900 to-slate-900 p-4">
      <div className="w-full max-w-lg rounded-xl border border-slate-700/60 bg-white p-7 text-center shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div
          className={`mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full ${
            isSuspended
              ? "bg-red-100 text-red-700 dark:bg-red-950/60 dark:text-red-300"
              : "bg-amber-100 text-amber-700 dark:bg-amber-950/60 dark:text-amber-300"
          }`}
        >
          {isSuspended ? <Ban className="h-7 w-7" /> : <AlertTriangle className="h-7 w-7" />}
        </div>

        <span
          className={`inline-block rounded-full px-3 py-1 text-[11px] font-bold uppercase tracking-wider ${
            isSuspended
              ? "bg-red-100 text-red-800 dark:bg-red-950/60 dark:text-red-300"
              : "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300"
          }`}
        >
          {isSuspended ? "Access Suspended" : info.license_type === "DEMO" ? "Demo Expired" : "License Expired"}
        </span>

        <h1 className="mt-3 text-xl font-bold text-navy-950 dark:text-white">
          {info.company_name || "Workspace Access Restricted"}
        </h1>

        <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
          {isSuspended
            ? `Your MachinaIQ workspace has been temporarily suspended${info.suspension_reason ? `: ${info.suspension_reason}` : "."}`
            : `Your ${info.license_type === "DEMO" ? "demo access period" : "license validity"} ended${expFormatted ? ` on ${expFormatted} IST` : ""}.`}
        </p>

        <div className="mt-5 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-4 text-left text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-800/60 dark:text-slate-300">
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
            <span>
              <strong>Your data is safe.</strong> All machines, jobs, schedules, and historical records are preserved according to your workspace retention policy
              {info.retention_days ? ` (${info.retention_days} days)` : ""}. Nothing has been deleted.
            </span>
          </div>
          <div className="flex items-start gap-2 pt-1">
            <Mail className="mt-0.5 h-4 w-4 shrink-0 text-navy-700 dark:text-blue-400" />
            <span>
              {info.owner_contact || "Please contact the MachinaIQ application owner to extend your demo, renew, or reactivate your workspace."}
            </span>
          </div>
        </div>

        <button
          type="button"
          onClick={onSignOut}
          className="mt-6 inline-flex items-center justify-center gap-2 rounded-lg bg-navy-800 px-5 py-2.5 text-sm font-semibold text-white hover:bg-navy-700"
        >
          <LogOut className="h-4 w-4" />
          Back to Sign In
        </button>
      </div>
    </div>
  );
}
