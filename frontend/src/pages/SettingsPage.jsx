import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  Copy,
  Cpu,
  Download,
  KeyRound,
  Laptop,
  LogOut,
  Mail,
  Save,
  ShieldCheck,
  Trash2,
  UserCheck,
  UserPlus,
  Users,
} from "lucide-react";
import { apiDownload, apiFetch } from "../services/api";
import { useAuth } from "../contexts/AuthContext";
import { formatIstDateTime } from "../utils/time";

const EMPTY_SETTINGS = [];

export function SettingsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user, refreshMe } = useAuth();
  const isOperator = user?.role === "OPERATOR";
  const isClientAdmin = !isOperator && !user?.is_super_admin;

  const { data: settingsRaw = EMPTY_SETTINGS } = useQuery({
    queryKey: ["settings"],
    queryFn: () => apiFetch("/settings"),
    enabled: isClientAdmin,
  });
  const settings = Array.isArray(settingsRaw) ? settingsRaw : EMPTY_SETTINGS;

  const { data: sessionsRaw = [] } = useQuery({
    queryKey: ["auth-sessions"],
    queryFn: () => apiFetch("/auth/sessions"),
  });
  const sessions = Array.isArray(sessionsRaw) ? sessionsRaw : [];

  const { data: employeesRaw = [] } = useQuery({
    queryKey: ["workspace-users"],
    queryFn: () => apiFetch("/workspace/users"),
    enabled: isClientAdmin,
  });
  const employees = Array.isArray(employeesRaw) ? employeesRaw : [];

  const { data: syncClientsRaw = [] } = useQuery({
    queryKey: ["sync-clients"],
    queryFn: () => apiFetch("/sync/clients"),
    enabled: isClientAdmin,
  });
  const syncClients = Array.isArray(syncClientsRaw) ? syncClientsRaw : [];

  const { data: syncConflictsRaw = [] } = useQuery({
    queryKey: ["sync-conflicts"],
    queryFn: () => apiFetch("/sync/conflicts?status=PENDING"),
    enabled: isClientAdmin,
  });
  const syncConflicts = Array.isArray(syncConflictsRaw) ? syncConflictsRaw : [];

  const [values, setValues] = useState({});
  const [savedMsg, setSavedMsg] = useState(null);
  const [clientName, setClientName] = useState("Planning Desk PC");
  const [deviceName, setDeviceName] = useState("");
  const [workbookHint, setWorkbookHint] = useState("Master_Schedule_2026_12.xlsx");
  const [newToken, setNewToken] = useState(null);
  const [conflictErr, setConflictErr] = useState(null);

  // Account password & email change state
  const [pwForm, setPwForm] = useState({ current_password: "", new_password: "", confirm_password: "" });
  const [pwMsg, setPwMsg] = useState(null);
  const [emailForm, setEmailForm] = useState({ current_password: "", new_email: "" });
  const [emailMsg, setEmailMsg] = useState(null);
  const [sessionMsg, setSessionMsg] = useState(null);

  // Employee creation state (Client Admin only)
  const [empForm, setEmpForm] = useState({ username: "", full_name: "", email: "", role: "OPERATOR" });
  const [empMsg, setEmpMsg] = useState(null);
  const [exportMsg, setExportMsg] = useState(null);

  useEffect(() => {
    const map = {};
    for (const s of settings) map[s.key] = s.value;
    setValues(map);
  }, [settings]);

  const saveMut = useMutation({
    mutationFn: () =>
      apiFetch("/settings", { method: "PUT", body: JSON.stringify({ settings: values }) }),
    onSuccess: () => {
      setSavedMsg("Settings saved and audited.");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const changePasswordMut = useMutation({
    mutationFn: () =>
      apiFetch("/auth/change-password", {
        method: "POST",
        body: JSON.stringify(pwForm),
      }),
    onSuccess: (res) => {
      setPwForm({ current_password: "", new_password: "", confirm_password: "" });
      setPwMsg({
        type: "ok",
        text: `Password updated successfully. ${res.revoked_other_sessions ?? 0} other active session(s) signed out.`,
      });
      queryClient.invalidateQueries({ queryKey: ["auth-sessions"] });
    },
    onError: (e) => setPwMsg({ type: "err", text: e?.message || "Could not update password" }),
  });

  const requestEmailMut = useMutation({
    mutationFn: () =>
      apiFetch("/auth/request-email-change", {
        method: "POST",
        body: JSON.stringify(emailForm),
      }),
    onSuccess: (res) => {
      setEmailForm({ current_password: "", new_email: "" });
      setEmailMsg({
        type: res.email_sent ? "ok" : "warn",
        text: res.email_sent
          ? `Verification link sent to ${res.pending_email}. Your current email remains active until verified.`
          : res.message || `Email update recorded for ${res.pending_email}, but SMTP email delivery is not configured.`,
      });
      if (typeof refreshMe === "function") refreshMe();
    },
    onError: (e) => setEmailMsg({ type: "err", text: e?.message || "Could not request email change" }),
  });

  const revokeSessionMut = useMutation({
    mutationFn: (id) => apiFetch(`/auth/sessions/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setSessionMsg("Session revoked.");
      queryClient.invalidateQueries({ queryKey: ["auth-sessions"] });
    },
    onError: (e) => setSessionMsg(e?.message || "Failed to revoke session"),
  });

  const revokeOthersMut = useMutation({
    mutationFn: () => apiFetch("/auth/sessions/revoke-others", { method: "POST" }),
    onSuccess: (res) => {
      setSessionMsg(`Signed out ${res.revoked_sessions ?? 0} other device session(s).`);
      queryClient.invalidateQueries({ queryKey: ["auth-sessions"] });
    },
    onError: (e) => setSessionMsg(e?.message || "Failed to revoke other sessions"),
  });

  const createEmployeeMut = useMutation({
    mutationFn: () =>
      apiFetch("/workspace/users", {
        method: "POST",
        body: JSON.stringify(empForm),
      }),
    onSuccess: (res) => {
      const del = res.email_delivery || {};
      setEmpMsg({
        type: del.email_sent ? "ok" : "warn",
        text: del.email_sent
          ? `Created '${res.user?.username}' (${res.user?.role}). Activation link emailed to ${res.user?.email}.`
          : `Created '${res.user?.username}' (${res.user?.role}) as Pending Activation. ${del.message || "Email delivery is not configured (EMAIL_NOT_CONFIGURED)."}`,
      });
      setEmpForm({ username: "", full_name: "", email: "", role: "OPERATOR" });
      queryClient.invalidateQueries({ queryKey: ["workspace-users"] });
    },
    onError: (e) => setEmpMsg({ type: "err", text: e?.message || "Failed to add employee" }),
  });

  const resendEmployeeMut = useMutation({
    mutationFn: (userId) =>
      apiFetch(`/workspace/users/${userId}/resend-activation`, { method: "POST" }),
    onSuccess: (res) => {
      const del = res.email_delivery || {};
      setEmpMsg({
        type: del.email_sent ? "ok" : "warn",
        text: del.email_sent
          ? "Activation email resent successfully."
          : del.message || "Email delivery is not configured (EMAIL_NOT_CONFIGURED).",
      });
    },
    onError: (e) => setEmpMsg({ type: "err", text: e?.message || "Resend failed" }),
  });

  const toggleEmployeeMut = useMutation({
    mutationFn: ({ id, is_active }) =>
      apiFetch(`/workspace/users/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active }),
      }),
    onSuccess: (res) => {
      setEmpMsg({
        type: "ok",
        text: `Employee '${res.username}' is now ${res.is_active ? "Active" : "Deactivated (all sessions revoked)"}.`,
      });
      queryClient.invalidateQueries({ queryKey: ["workspace-users"] });
    },
    onError: (e) => setEmpMsg({ type: "err", text: e?.message || "Status update failed" }),
  });

  const revokeEmployeeSessionsMut = useMutation({
    mutationFn: (id) =>
      apiFetch(`/workspace/users/${id}/revoke-sessions`, { method: "POST" }),
    onSuccess: (res) => {
      setEmpMsg({
        type: "ok",
        text: `Revoked ${res.revoked_sessions ?? 0} active session(s).`,
      });
      queryClient.invalidateQueries({ queryKey: ["workspace-users"] });
    },
    onError: (e) => setEmpMsg({ type: "err", text: e?.message || "Failed to revoke sessions" }),
  });

  const registerSyncMut = useMutation({
    mutationFn: () =>
      apiFetch("/sync/clients", {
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
    mutationFn: (id) => apiFetch(`/sync/clients/${id}/revoke`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sync-clients"] }),
  });

  const resolveConflictMut = useMutation({
    mutationFn: ({ id, resolution }) =>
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
    onError: (e) => setConflictErr(e?.message || "Failed to resolve conflict"),
  });

  const handleExportWorkspace = async () => {
    setExportMsg(null);
    try {
      const code = user?.company?.company_code || "WORKSPACE";
      await apiDownload("/workspace/export", `MachinaIQ_${code}_Export.zip`);
      setExportMsg({ type: "ok", text: "Company data archive downloaded successfully." });
    } catch (e) {
      setExportMsg({ type: "err", text: e?.message || "Export failed" });
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">
            {isOperator ? "My Account & Security" : "Application & Report Policy Settings"}
          </h1>
          <p className="text-xs text-slate-500">
            {isOperator
              ? "Manage your password, verified email address, and active signed-in devices."
              : "Configure report rules, manage employees, export company data, control sessions, and issue desktop sync tokens."}
          </p>
        </div>
        {isClientAdmin && (
          <button
            type="button"
            disabled={saveMut.isPending}
            onClick={() => saveMut.mutate()}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3.5 py-2 text-xs font-semibold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" /> Save Settings
          </button>
        )}
      </div>

      {savedMsg && (
        <div className="rounded border border-emerald-300 bg-emerald-50 p-2.5 text-xs text-emerald-800">
          {savedMsg}
        </div>
      )}

      {/* Quick Administration Links (Client Admin only) */}
      {isClientAdmin && (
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
          <button
            type="button"
            onClick={handleExportWorkspace}
            className="inline-flex items-center gap-1.5 rounded border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-100"
          >
            <Download className="h-3.5 w-3.5" /> Export Company Data (ZIP)
          </button>
        </div>
      )}

      {exportMsg && (
        <div
          className={`rounded border p-2.5 text-xs ${
            exportMsg.type === "ok"
              ? "border-emerald-300 bg-emerald-50 text-emerald-800"
              : "border-red-300 bg-red-50 text-red-700"
          }`}
        >
          {exportMsg.text}
        </div>
      )}

      {/* My Account & Active Sessions (All signed-in roles) */}
      <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <UserCheck className="h-4 w-4 text-navy-700" />
            <h2 className="text-sm font-bold">My Account &amp; Security</h2>
            <span className="rounded bg-blue-100 px-2 py-0.5 text-[10px] font-bold text-blue-800">
              {user?.role === "OPERATOR" ? "OPERATOR" : "CLIENT ADMIN"}
            </span>
          </div>
          <div className="text-[11px] text-slate-500">
            Signed in as <strong>{user?.username}</strong>
            {user?.email ? ` · ${user.email}` : ""}
            {user?.email_verified ? " (verified)" : ""}
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {/* Change Password */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              changePasswordMut.mutate();
            }}
            className="space-y-2 rounded border border-slate-200 bg-slate-50/70 p-3 text-xs dark:border-slate-700 dark:bg-slate-800/50"
          >
            <div className="font-bold text-slate-800 dark:text-slate-100">Change Password</div>
            <p className="text-[11px] text-slate-500">
              Updating your password automatically signs out all your other active devices.
            </p>
            {pwMsg && (
              <div
                className={`rounded border p-2 text-[11px] ${
                  pwMsg.type === "ok"
                    ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                    : "border-red-300 bg-red-50 text-red-700"
                }`}
              >
                {pwMsg.text}
              </div>
            )}
            <input
              required
              type="password"
              placeholder="Current password"
              value={pwForm.current_password}
              onChange={(e) => setPwForm({ ...pwForm, current_password: e.target.value })}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            />
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input
                required
                type="password"
                minLength={8}
                placeholder="New password (min 8 chars)"
                value={pwForm.new_password}
                onChange={(e) => setPwForm({ ...pwForm, new_password: e.target.value })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
              />
              <input
                required
                type="password"
                minLength={8}
                placeholder="Confirm new password"
                value={pwForm.confirm_password}
                onChange={(e) => setPwForm({ ...pwForm, confirm_password: e.target.value })}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
              />
            </div>
            <button
              type="submit"
              disabled={changePasswordMut.isPending}
              className="rounded bg-navy-800 px-3 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
            >
              {changePasswordMut.isPending ? "Updating..." : "Update Password"}
            </button>
          </form>

          {/* Change Verified Email */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              requestEmailMut.mutate();
            }}
            className="space-y-2 rounded border border-slate-200 bg-slate-50/70 p-3 text-xs dark:border-slate-700 dark:bg-slate-800/50"
          >
            <div className="font-bold text-slate-800 dark:text-slate-100">
              Update Recovery Email (Verified)
            </div>
            <p className="text-[11px] text-slate-500">
              Requires your current password. Your old email stays active until you click the verification link sent to the new address.
            </p>
            {user?.pending_email && (
              <div className="rounded border border-amber-300 bg-amber-50 p-2 text-[11px] text-amber-900">
                Pending verification for: <strong>{user.pending_email}</strong>
              </div>
            )}
            {emailMsg && (
              <div
                className={`rounded border p-2 text-[11px] ${
                  emailMsg.type === "ok"
                    ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                    : emailMsg.type === "warn"
                    ? "border-amber-300 bg-amber-50 text-amber-900"
                    : "border-red-300 bg-red-50 text-red-700"
                }`}
              >
                {emailMsg.text}
              </div>
            )}
            <input
              required
              type="password"
              placeholder="Current password"
              value={emailForm.current_password}
              onChange={(e) => setEmailForm({ ...emailForm, current_password: e.target.value })}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            />
            <input
              required
              type="email"
              placeholder="New email address"
              value={emailForm.new_email}
              onChange={(e) => setEmailForm({ ...emailForm, new_email: e.target.value })}
              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            />
            <button
              type="submit"
              disabled={requestEmailMut.isPending}
              className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
            >
              <Mail className="h-3.5 w-3.5" />
              {requestEmailMut.isPending ? "Sending..." : "Send Verification Link"}
            </button>
          </form>
        </div>

        {/* Active Sessions */}
        <div className="space-y-2 border-t border-slate-200 pt-3 dark:border-slate-700">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-bold">Active Signed-In Sessions ({sessions.length})</div>
            <button
              type="button"
              disabled={revokeOthersMut.isPending || sessions.length <= 1}
              onClick={() => revokeOthersMut.mutate()}
              className="inline-flex items-center gap-1 rounded border border-red-300 px-2.5 py-1 text-[11px] font-semibold text-red-700 hover:bg-red-50 disabled:opacity-50"
            >
              <LogOut className="h-3 w-3" /> Sign Out Other Devices
            </button>
          </div>
          {sessionMsg && (
            <div className="rounded border border-slate-200 bg-slate-50 p-2 text-[11px] text-slate-700">
              {sessionMsg}
            </div>
          )}
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
                <tr>
                  <th className="px-2.5 py-1.5">Device / Browser</th>
                  <th className="px-2.5 py-1.5">IP</th>
                  <th className="px-2.5 py-1.5">Last Active</th>
                  <th className="px-2.5 py-1.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {sessions.map((s) => (
                  <tr key={s.id}>
                    <td className="max-w-xs truncate px-2.5 py-1.5">
                      {s.is_current && (
                        <span className="mr-1.5 rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-bold text-emerald-800">
                          THIS DEVICE
                        </span>
                      )}
                      <span className="text-[11px] text-slate-600">{s.user_agent || "Browser session"}</span>
                    </td>
                    <td className="px-2.5 py-1.5 font-mono text-[11px]">{s.ip_address || "—"}</td>
                    <td className="px-2.5 py-1.5 tabular-nums text-[11px]">
                      {s.last_seen_at ? formatIstDateTime(s.last_seen_at) : "—"}
                    </td>
                    <td className="px-2.5 py-1.5 text-right">
                      {!s.is_current ? (
                        <button
                          type="button"
                          onClick={() => revokeSessionMut.mutate(s.id)}
                          className="rounded border border-red-300 px-2 py-0.5 text-[11px] text-red-700 hover:bg-red-50"
                        >
                          Revoke
                        </button>
                      ) : (
                        <span className="text-[10px] text-slate-400">Current</span>
                      )}
                    </td>
                  </tr>
                ))}
                {!sessions.length && (
                  <tr>
                    <td colSpan={4} className="px-2.5 py-2 text-center text-slate-500">
                      No active sessions returned.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Team & Employee Management (Client Admin ONLY) */}
      {isClientAdmin && (
        <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Users className="h-4 w-4 text-navy-700" />
              <h2 className="text-sm font-bold">Team &amp; Employee Accounts</h2>
            </div>
            <span className="text-[11px] text-slate-500">
              Create Client Admin or Shop-Floor Operator accounts (private activation links only).
            </span>
          </div>

          {empMsg && (
            <div
              className={`rounded border p-2 text-xs ${
                empMsg.type === "ok"
                  ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                  : empMsg.type === "warn"
                  ? "border-amber-300 bg-amber-50 text-amber-900"
                  : "border-red-300 bg-red-50 text-red-700"
              }`}
            >
              {empMsg.text}
            </div>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              createEmployeeMut.mutate();
            }}
            className="grid grid-cols-1 gap-2 rounded border border-slate-200 bg-slate-50 p-3 text-xs sm:grid-cols-5 dark:border-slate-700 dark:bg-slate-800/50"
          >
            <input
              required
              placeholder="Username"
              value={empForm.username}
              onChange={(e) => setEmpForm({ ...empForm, username: e.target.value })}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            />
            <input
              required
              placeholder="Full name"
              value={empForm.full_name}
              onChange={(e) => setEmpForm({ ...empForm, full_name: e.target.value })}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            />
            <input
              required
              type="email"
              placeholder="Employee email"
              value={empForm.email}
              onChange={(e) => setEmpForm({ ...empForm, email: e.target.value })}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            />
            <select
              value={empForm.role}
              onChange={(e) => setEmpForm({ ...empForm, role: e.target.value })}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
            >
              <option value="OPERATOR">Operator (Shop-Floor Only)</option>
              <option value="CLIENT_ADMIN">Client Admin (Full Access)</option>
            </select>
            <button
              type="submit"
              disabled={createEmployeeMut.isPending}
              className="inline-flex items-center justify-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
            >
              <UserPlus className="h-3.5 w-3.5" /> Add Employee
            </button>
          </form>

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
                <tr>
                  <th className="px-2.5 py-2">Username</th>
                  <th className="px-2.5 py-2">Name / Email</th>
                  <th className="px-2.5 py-2">Role</th>
                  <th className="px-2.5 py-2">Activation</th>
                  <th className="px-2.5 py-2">Status / Sessions</th>
                  <th className="px-2.5 py-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {employees.map((emp) => (
                  <tr key={emp.id}>
                    <td className="px-2.5 py-1.5 font-mono font-semibold">{emp.username}</td>
                    <td className="px-2.5 py-1.5">
                      <div>{emp.full_name}</div>
                      <div className="text-[10px] text-slate-500">{emp.email || "—"}</div>
                    </td>
                    <td className="px-2.5 py-1.5">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                          emp.role === "OPERATOR"
                            ? "bg-slate-200 text-slate-800"
                            : "bg-blue-100 text-blue-800"
                        }`}
                      >
                        {emp.role}
                      </span>
                    </td>
                    <td className="px-2.5 py-1.5">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          emp.activation_status === "PENDING_ACTIVATION"
                            ? "bg-amber-100 text-amber-800"
                            : "bg-emerald-100 text-emerald-800"
                        }`}
                      >
                        {emp.activation_status === "PENDING_ACTIVATION" ? "PENDING" : "ACTIVE"}
                      </span>
                    </td>
                    <td className="px-2.5 py-1.5 text-[11px]">
                      {emp.is_active ? "Enabled" : "Disabled"} · {emp.active_sessions_count ?? 0} sess
                    </td>
                    <td className="px-2.5 py-1.5">
                      <div className="flex flex-wrap justify-end gap-1">
                        {emp.activation_status === "PENDING_ACTIVATION" && (
                          <button
                            type="button"
                            onClick={() => resendEmployeeMut.mutate(emp.id)}
                            className="rounded border border-blue-300 px-2 py-0.5 text-[10px] font-semibold text-blue-800 hover:bg-blue-50"
                          >
                            Resend Invite
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => revokeEmployeeSessionsMut.mutate(emp.id)}
                          className="rounded border border-slate-300 px-2 py-0.5 text-[10px] hover:bg-slate-100"
                        >
                          Revoke Sessions
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            toggleEmployeeMut.mutate({ id: emp.id, is_active: !emp.is_active })
                          }
                          className={`rounded border px-2 py-0.5 text-[10px] font-semibold ${
                            emp.is_active
                              ? "border-red-300 text-red-700 hover:bg-red-50"
                              : "border-emerald-300 text-emerald-800 hover:bg-emerald-50"
                          }`}
                        >
                          {emp.is_active ? "Deactivate" : "Reactivate"}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
                {!employees.length && (
                  <tr>
                    <td colSpan={6} className="px-2.5 py-3 text-center text-slate-500">
                      No employee accounts found.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* General Application Settings (Client Admin ONLY) */}
      {isClientAdmin && (
        <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="text-sm font-bold">Workspace Report &amp; Planning Settings</h2>
          {settings
            .filter((s) => s.key !== "workspace_passcode_enabled")
            .map((s) => (
              <div
                key={s.key}
                className="grid grid-cols-1 gap-2 border-b border-slate-100 pb-3 text-xs last:border-0 sm:grid-cols-3 dark:border-slate-800"
              >
                <div className="sm:col-span-2">
                  <div className="font-mono font-semibold text-navy-900 dark:text-blue-400">
                    {s.key}
                  </div>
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
      )}

      {/* Desktop Excel Sync Tokens (Client Admin ONLY) */}
      {isClientAdmin && (
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2">
            <Laptop className="h-4 w-4 text-navy-700" />
            <h2 className="text-sm font-bold">
              Windows Desktop Two-Way Sync (MachinaIQ_Sync.exe)
            </h2>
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
                <code className="flex-1 break-all rounded bg-white px-2 py-1 font-mono text-[11px]">
                  {newToken}
                </code>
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
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                          c.is_active ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-600"
                        }`}
                      >
                        {c.is_active ? "ACTIVE" : "REVOKED"}
                      </span>
                    </td>
                    <td className="px-2.5 py-1.5 tabular-nums">
                      {c.last_sync_at ? formatIstDateTime(c.last_sync_at) : "Never"}
                    </td>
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
      )}

      {/* Two-Way Sync Conflicts (Client Admin ONLY) */}
      {isClientAdmin && (
        <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-amber-600" />
            <h2 className="text-sm font-bold">
              Pending Two-Way Sync Conflicts ({syncConflicts.length})
            </h2>
          </div>
          {conflictErr && (
            <div className="mt-2 rounded border border-red-300 bg-red-50 p-2 text-xs text-red-700">
              {conflictErr}
            </div>
          )}
          <div className="mt-2 space-y-2 text-xs">
            {syncConflicts.map((cf) => (
              <div
                key={cf.id}
                className="rounded border border-amber-300 bg-amber-50/50 p-3 dark:border-amber-800 dark:bg-amber-950/20"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-bold">
                    Order {cf.job_order_no} (Item {cf.item_no}) — Fields:{" "}
                    {(cf.conflicting_fields || []).join(", ")}
                  </div>
                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      disabled={resolveConflictMut.isPending}
                      onClick={() =>
                        resolveConflictMut.mutate({ id: cf.id, resolution: "KEEP_SERVER" })
                      }
                      className="rounded border border-navy-700 bg-white px-2.5 py-1 text-[11px] font-semibold text-navy-800 hover:bg-navy-50"
                    >
                      Keep Server
                    </button>
                    <button
                      type="button"
                      disabled={resolveConflictMut.isPending}
                      onClick={() =>
                        resolveConflictMut.mutate({ id: cf.id, resolution: "APPLY_LOCAL" })
                      }
                      className="rounded bg-amber-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-800"
                    >
                      Apply Local Excel
                    </button>
                  </div>
                </div>
                {cf.resolution_note && (
                  <div className="mt-1 text-[11px] text-amber-900">{cf.resolution_note}</div>
                )}
                <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <div className="rounded border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
                    <div className="text-[10px] font-bold uppercase text-slate-500">
                      Local Excel Values
                    </div>
                    <pre className="mt-1 overflow-x-auto text-[11px]">
                      {JSON.stringify(cf.local_payload, null, 2)}
                    </pre>
                  </div>
                  <div className="rounded border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-900">
                    <div className="text-[10px] font-bold uppercase text-slate-500">
                      Canonical Server Values
                    </div>
                    <pre className="mt-1 overflow-x-auto text-[11px]">
                      {JSON.stringify(cf.server_payload, null, 2)}
                    </pre>
                  </div>
                </div>
              </div>
            ))}
            {!syncConflicts.length && (
              <div className="text-slate-500">No pending synchronization conflicts.</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
