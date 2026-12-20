import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  Copy,
  Cpu,
  KeyRound,
  Laptop,
  Lock,
  Save,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { apiFetch, setWorkspaceAccessToken } from "../services/api";
import { formatIstDateTime } from "../utils/time";

type Setting = { key: string; value: string; description: string };
const EMPTY_SETTINGS: Setting[] = [];

export function SettingsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const { data: settingsRaw = EMPTY_SETTINGS } = useQuery({
    queryKey: ["settings"],
    queryFn: () => apiFetch<Setting[]>("/settings"),
  });
  const settings = Array.isArray(settingsRaw) ? settingsRaw : EMPTY_SETTINGS;

  const { data: wsSecurity } = useQuery({
    queryKey: ["workspace-security"],
    queryFn: () => apiFetch<{ passcode_enabled: boolean }>("/workspace/security"),
  });

  const { data: syncClientsRaw = [] } = useQuery({
    queryKey: ["sync-clients"],
    queryFn: () => apiFetch<any[]>("/sync/clients"),
  });
  const syncClients = Array.isArray(syncClientsRaw) ? syncClientsRaw : [];

  const { data: syncConflictsRaw = [] } = useQuery({
    queryKey: ["sync-conflicts"],
    queryFn: () => apiFetch<any[]>("/sync/conflicts?status=PENDING"),
  });
  const syncConflicts = Array.isArray(syncConflictsRaw) ? syncConflictsRaw : [];

  const [values, setValues] = useState<Record<string, string>>({});
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [clientName, setClientName] = useState("Planning Desk PC");
  const [deviceName, setDeviceName] = useState("");
  const [workbookHint, setWorkbookHint] = useState("Master_Schedule_2026_12.xlsx");
  const [newToken, setNewToken] = useState<string | null>(null);
  const [passcodeInput, setPasscodeInput] = useState("");
  const [securityMsg, setSecurityMsg] = useState<string | null>(null);
  const [conflictErr, setConflictErr] = useState<string | null>(null);

  useEffect(() => {
    const map: Record<string, string> = {};
    for (const s of settings) map[s.key] = s.value;
    setValues(map);
  }, [settings]);

  const saveMut = useMutation({
    mutationFn: () => apiFetch("/settings", { method: "PUT", body: JSON.stringify({ settings: values }) }),
    onSuccess: () => {
      setSavedMsg("Settings saved and audited.");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const registerSyncMut = useMutation({
    mutationFn: () =>
      apiFetch<any>("/sync/clients", {
        method: "POST",
        body: JSON.stringify({
          client_name: clientName,
          device_name: deviceName || undefined,
          workbook_path_hint: workbookHint || undefined,
        }),
      }),
    onSuccess: (res) => {
      setNewToken(res.sync_token);
      queryClient.invalidateQueries({ queryKey: ["sync-clients"] });
    },
  });

  const revokeSyncMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/sync/clients/${id}/revoke`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sync-clients"] }),
  });

  const resolveConflictMut = useMutation({
    mutationFn: ({ id, resolution }: { id: number; resolution: string }) =>
      apiFetch(`/sync/conflicts/${id}/resolve`, {
        method: "POST",
        body: JSON.stringify({ resolution }),
      }),
    onSuccess: () => {
      setConflictErr(null);
      queryClient.invalidateQueries({ queryKey: ["sync-conflicts"] });
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["planning"] });
      queryClient.invalidateQueries({ queryKey: ["machines"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e: any) => setConflictErr(e?.message || "Failed to resolve conflict"),
  });

  const updateSecurityMut = useMutation({
    mutationFn: (enabled: boolean) =>
      apiFetch<{ passcode_enabled: boolean; access_token: string }>("/workspace/security", {
        method: "PUT",
        body: JSON.stringify({ enabled, passcode: passcodeInput || undefined }),
      }),
    onSuccess: (res) => {
      setWorkspaceAccessToken(res.access_token || "");
      setPasscodeInput("");
      setSecurityMsg(
        res.passcode_enabled
          ? "Shared workspace passcode enabled. All browser sessions now require this passcode."
          : "Shared workspace passcode disabled (public shared access)."
      );
      queryClient.invalidateQueries({ queryKey: ["workspace-security"] });
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (e: any) => setSecurityMsg(e?.message || "Could not update workspace security"),
  });

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Application &amp; Report Policy Settings</h1>
          <p className="text-xs text-slate-500">
            Configure report generation rules, desktop Excel sync credentials, conflict resolution, and optional shared access protection.
          </p>
        </div>
        <button
          type="button"
          disabled={saveMut.isPending}
          onClick={() => saveMut.mutate()}
          className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3.5 py-2 text-xs font-semibold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Save className="h-3.5 w-3.5" /> Save Settings
        </button>
      </div>

      {savedMsg && <div className="rounded border border-emerald-300 bg-emerald-50 p-2.5 text-xs text-emerald-800">{savedMsg}</div>}

      {/* Quick Administration Links */}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => navigate("/machines")}
          className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900"
        >
          <Cpu className="h-3.5 w-3.5" /> Machine Master
        </button>
        <button
          type="button"
          onClick={() => navigate("/audit")}
          className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900"
        >
          <ShieldCheck className="h-3.5 w-3.5" /> Audit Logs
        </button>
      </div>

      {/* General Application Settings */}
      <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        {settings
          .filter((s) => s.key !== "workspace_passcode_enabled")
          .map((s) => (
            <div key={s.key} className="grid grid-cols-1 gap-2 border-b border-slate-100 pb-3 text-xs last:border-0 sm:grid-cols-3 dark:border-slate-800">
              <div className="sm:col-span-2">
                <div className="font-mono font-semibold text-navy-900 dark:text-blue-400">{s.key}</div>
                <div className="text-[11px] text-slate-500">{s.description}</div>
              </div>
              <div>
                <input
                  value={values[s.key] ?? ""}
                  onChange={(e) => setValues((prev) => ({ ...prev, [s.key]: e.target.value }))}
                  className="w-full rounded border border-slate-300 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
                />
              </div>
            </div>
          ))}
      </div>

      {/* Shared Workspace Access Passcode */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Lock className="h-4 w-4 text-navy-700" />
            <h2 className="text-sm font-bold">Optional Shared Workspace Passcode</h2>
            <span
              className={`rounded px-2 py-0.5 text-[10px] font-bold ${
                wsSecurity?.passcode_enabled ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"
              }`}
            >
              {wsSecurity?.passcode_enabled ? "ENABLED" : "OPEN WORKSPACE"}
            </span>
          </div>
        </div>
        <p className="mt-1 text-[11px] text-slate-500">
          Without a shared passcode, anyone with the URL can read and modify company production data. Set an optional shared company passcode without creating individual accounts or user roles.
        </p>
        {securityMsg && <div className="mt-2 rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-800">{securityMsg}</div>}
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
          <input
            type="password"
            value={passcodeInput}
            onChange={(e) => setPasscodeInput(e.target.value)}
            placeholder={wsSecurity?.passcode_enabled ? "Enter new passcode to rotate" : "Set shared company passcode"}
            className="w-64 rounded border border-slate-300 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
          />
          <button
            type="button"
            disabled={updateSecurityMut.isPending}
            onClick={() => updateSecurityMut.mutate(true)}
            className="rounded bg-navy-800 px-3 py-1.5 font-semibold text-white hover:bg-navy-700"
          >
            {wsSecurity?.passcode_enabled ? "Update Passcode" : "Enable Passcode"}
          </button>
          {wsSecurity?.passcode_enabled && (
            <button
              type="button"
              disabled={updateSecurityMut.isPending}
              onClick={() => updateSecurityMut.mutate(false)}
              className="rounded border border-red-300 px-3 py-1.5 font-semibold text-red-700 hover:bg-red-50"
            >
              Disable Passcode
            </button>
          )}
        </div>
      </div>

      {/* Desktop Excel Sync Tokens */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2">
          <Laptop className="h-4 w-4 text-navy-700" />
          <h2 className="text-sm font-bold">Windows Desktop Two-Way Sync (MachinaIQ_Sync.exe)</h2>
        </div>
        <p className="mt-1 text-[11px] text-slate-500">
          Issue revocable API sync tokens for the Windows MachinaIQ_Sync desktop companion. Database credentials are never shared with desktop apps.
        </p>

        <div className="mt-3 grid grid-cols-1 gap-2 text-xs sm:grid-cols-4">
          <input
            value={clientName}
            onChange={(e) => setClientName(e.target.value)}
            placeholder="Client Name (e.g. Planning PC)"
            className="rounded border border-slate-300 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
          />
          <input
            value={deviceName}
            onChange={(e) => setDeviceName(e.target.value)}
            placeholder="Windows Hostname (optional)"
            className="rounded border border-slate-300 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
          />
          <input
            value={workbookHint}
            onChange={(e) => setWorkbookHint(e.target.value)}
            placeholder="Excel File Name"
            className="rounded border border-slate-300 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800"
          />
          <button
            type="button"
            disabled={!clientName.trim() || registerSyncMut.isPending}
            onClick={() => registerSyncMut.mutate()}
            className="inline-flex items-center justify-center gap-1.5 rounded bg-emerald-700 px-3 py-1.5 font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
          >
            <KeyRound className="h-3.5 w-3.5" /> Generate Sync Token
          </button>
        </div>

        {newToken && (
          <div className="mt-3 rounded border border-emerald-300 bg-emerald-50 p-3 text-xs text-emerald-950">
            <div className="font-bold">Copy your new Sync Token now (shown once for security):</div>
            <div className="mt-1 flex items-center gap-2">
              <code className="flex-1 break-all rounded bg-white px-2 py-1 font-mono text-[11px]">{newToken}</code>
              <button
                type="button"
                onClick={() => navigator.clipboard?.writeText(newToken)}
                className="inline-flex items-center gap-1 rounded border border-emerald-700 px-2 py-1 font-semibold hover:bg-emerald-100"
              >
                <Copy className="h-3 w-3" /> Copy
              </button>
            </div>
          </div>
        )}

        <div className="mt-3 overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
              <tr>
                <th className="px-2.5 py-2">Client</th>
                <th className="px-2.5 py-2">Prefix</th>
                <th className="px-2.5 py-2">Status</th>
                <th className="px-2.5 py-2">Last Sync</th>
                <th className="px-2.5 py-2">Last Result / Error</th>
                <th className="px-2.5 py-2 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {syncClients.map((c) => (
                <tr key={c.id}>
                  <td className="px-2.5 py-1.5 font-medium">{c.client_name}</td>
                  <td className="px-2.5 py-1.5 font-mono text-[11px]">{c.token_prefix}…</td>
                  <td className="px-2.5 py-1.5">
                    <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${c.is_active ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-600"}`}>
                      {c.is_active ? "ACTIVE" : "REVOKED"}
                    </span>
                  </td>
                  <td className="px-2.5 py-1.5 tabular-nums">{c.last_sync_at ? formatIstDateTime(c.last_sync_at) : "Never"}</td>
                  <td className="px-2.5 py-1.5">{c.last_error || c.last_sync_status || "-"}</td>
                  <td className="px-2.5 py-1.5 text-right">
                    {c.is_active && (
                      <button
                        type="button"
                        onClick={() => revokeSyncMut.mutate(c.id)}
                        className="inline-flex items-center gap-1 rounded border border-red-300 px-2 py-0.5 text-[11px] text-red-700 hover:bg-red-50"
                      >
                        <Trash2 className="h-3 w-3" /> Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
              {!syncClients.length && (
                <tr>
                  <td colSpan={6} className="px-2.5 py-3 text-center text-slate-500">
                    No desktop sync clients registered yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Two-Way Sync Conflicts */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-amber-600" />
          <h2 className="text-sm font-bold">Pending Two-Way Sync Conflicts ({syncConflicts.length})</h2>
        </div>
        {conflictErr && <div className="mt-2 rounded border border-red-300 bg-red-50 p-2 text-xs text-red-700">{conflictErr}</div>}
        <div className="mt-2 space-y-2 text-xs">
          {syncConflicts.map((cf) => (
            <div key={cf.id} className="rounded border border-amber-300 bg-amber-50/50 p-3 dark:border-amber-800 dark:bg-amber-950/20">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold">
                  Order {cf.job_order_no} (Item {cf.item_no}) — Fields: {(cf.conflicting_fields || []).join(", ")}
                </div>
                <div className="flex gap-1.5">
                  <button
                    type="button"
                    disabled={resolveConflictMut.isPending}
                    onClick={() => resolveConflictMut.mutate({ id: cf.id, resolution: "KEEP_SERVER" })}
                    className="rounded border border-navy-700 bg-white px-2.5 py-1 text-[11px] font-semibold text-navy-800 hover:bg-navy-50"
                  >
                    Keep Server
                  </button>
                  <button
                    type="button"
                    disabled={resolveConflictMut.isPending}
                    onClick={() => resolveConflictMut.mutate({ id: cf.id, resolution: "APPLY_LOCAL" })}
                    className="rounded bg-amber-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-800"
                  >
                    Apply Local Excel
                  </button>
                </div>
              </div>
              {cf.resolution_note && <div className="mt-1 text-[11px] text-amber-900">{cf.resolution_note}</div>}
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div className="rounded border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
                  <div className="text-[10px] font-bold uppercase text-slate-500">Local Excel Values</div>
                  <pre className="mt-1 overflow-x-auto text-[11px]">{JSON.stringify(cf.local_payload, null, 2)}</pre>
                </div>
                <div className="rounded border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
                  <div className="text-[10px] font-bold uppercase text-slate-500">Canonical Server Values</div>
                  <pre className="mt-1 overflow-x-auto text-[11px]">{JSON.stringify(cf.server_payload, null, 2)}</pre>
                </div>
              </div>
            </div>
          ))}
          {!syncConflicts.length && <div className="text-slate-500">No pending synchronization conflicts.</div>}
        </div>
      </div>
    </div>
  );
}
