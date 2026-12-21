import React, { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Ban,
  Building2,
  CalendarPlus,
  CheckCircle2,
  Copy,
  Download,
  History,
  KeyRound,
  LogOut,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Users,
} from "lucide-react";
import { apiDownload, apiFetch } from "../services/api";
import { useAuth } from "../contexts/AuthContext";
import { Modal } from "../components/ui/Modal";

interface ClientRow {
  company_id: number;
  company_code: string;
  company_name: string;
  timezone: string;
  license_type: "DEMO" | "PURCHASED";
  license_status: "ACTIVE" | "SUSPENDED";
  access_state: "ACTIVE_DEMO" | "ACTIVE_PURCHASED" | "EXPIRED" | "SUSPENDED";
  is_lifetime: boolean;
  trial_started_at: string | null;
  license_starts_at: string | null;
  expires_at: string | null;
  days_remaining: number | null;
  suspended_at: string | null;
  suspension_reason: string | null;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  retention_days: number;
  notes: string | null;
  last_activity_at: string | null;
  machines_count: number;
  jobs_count: number;
  users_count: number;
  active_sessions_count: number;
  sync_tokens_count: number;
}

const STATE_BADGE: Record<string, { label: string; cls: string }> = {
  ACTIVE_DEMO: { label: "Active Demo", cls: "bg-blue-100 text-blue-800 border-blue-200" },
  ACTIVE_PURCHASED: { label: "Active Purchased", cls: "bg-emerald-100 text-emerald-800 border-emerald-200" },
  EXPIRED: { label: "Expired", cls: "bg-amber-100 text-amber-800 border-amber-300" },
  SUSPENDED: { label: "Suspended", cls: "bg-red-100 text-red-800 border-red-200" },
};

function fmtDate(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
}

function fmtDateTime(iso: string | null): string {
  if (!iso) return "Never";
  return new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function AdminPanelPage() {
  const { user, logout } = useAuth();
  const qc = useQueryClient();
  const [tab, setTab] = useState<"clients" | "audit">("clients");
  const [search, setSearch] = useState("");
  const [stateFilter, setStateFilter] = useState("");
  const [notice, setNotice] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [issuedCreds, setIssuedCreds] = useState<{ company: string; username: string; password: string } | null>(null);

  const [cForm, setCForm] = useState({
    code: "",
    name: "",
    contact_name: "",
    contact_email: "",
    contact_phone: "",
    license_type: "DEMO" as "DEMO" | "PURCHASED",
    duration_days: 15,
    is_lifetime: false,
    retention_days: 90,
    admin_username: "",
    admin_full_name: "",
    admin_password: "",
  });

  const [selectedClient, setSelectedClient] = useState<ClientRow | null>(null);
  const [extendDays, setExtendDays] = useState(15);
  const [convertLifetime, setConvertLifetime] = useState(true);
  const [convertDays, setConvertDays] = useState(365);
  const [suspendReason, setSuspendReason] = useState("Subscription paused by administrator");
  const [actionModal, setActionModal] = useState<null | "extend" | "convert" | "suspend" | "users" | "retention">(null);
  const [retentionVal, setRetentionVal] = useState(90);
  const [newUserForm, setNewUserForm] = useState({ username: "", full_name: "", password: "" });

  const { data: overview } = useQuery({
    queryKey: ["admin-overview"],
    queryFn: () => apiFetch<any>("/admin/overview"),
    refetchInterval: 30_000,
  });

  const { data: clients = [], isLoading, refetch } = useQuery({
    queryKey: ["admin-clients", search, stateFilter],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (search) qs.set("search", search);
      if (stateFilter) qs.set("state", stateFilter);
      return apiFetch<ClientRow[]>(`/admin/clients?${qs.toString()}`);
    },
    refetchInterval: 30_000,
  });

  const { data: auditLogs = [] } = useQuery({
    queryKey: ["admin-audit-logs"],
    queryFn: () => apiFetch<any[]>("/admin/audit-logs?page_size=120"),
    enabled: tab === "audit",
  });

  const { data: clientDetail } = useQuery({
    queryKey: ["admin-client-detail", selectedClient?.company_id],
    queryFn: () => apiFetch<{ client: ClientRow; users: any[] }>(`/admin/clients/${selectedClient?.company_id}`),
    enabled: Boolean(selectedClient && actionModal === "users"),
  });

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ["admin-overview"] });
    qc.invalidateQueries({ queryKey: ["admin-clients"] });
    qc.invalidateQueries({ queryKey: ["admin-audit-logs"] });
    qc.invalidateQueries({ queryKey: ["admin-client-detail"] });
  };

  const createMut = useMutation({
    mutationFn: () =>
      apiFetch<any>("/admin/clients", {
        method: "POST",
        body: JSON.stringify({
          ...cForm,
          duration_days: cForm.license_type === "PURCHASED" && cForm.is_lifetime ? null : Number(cForm.duration_days),
          admin_password: cForm.admin_password.trim() || null,
          retention_days: Number(cForm.retention_days),
        }),
      }),
    onSuccess: (res) => {
      setCreateOpen(false);
      setIssuedCreds({
        company: `${res.client.company_name} (${res.client.company_code})`,
        username: res.credentials.username,
        password: res.credentials.temporary_password,
      });
      setCForm({
        code: "",
        name: "",
        contact_name: "",
        contact_email: "",
        contact_phone: "",
        license_type: "DEMO",
        duration_days: 15,
        is_lifetime: false,
        retention_days: 90,
        admin_username: "",
        admin_full_name: "",
        admin_password: "",
      });
      setNotice({ type: "ok", text: `Workspace '${res.client.company_code}' created successfully.` });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Failed to create workspace" }),
  });

  const extendMut = useMutation({
    mutationFn: ({ id, days }: { id: number; days: number }) =>
      apiFetch(`/admin/clients/${id}/extend-demo`, { method: "POST", body: JSON.stringify({ days }) }),
    onSuccess: () => {
      setActionModal(null);
      setNotice({ type: "ok", text: `Extended demo access by ${extendDays} day(s).` });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Failed to extend demo" }),
  });

  const convertMut = useMutation({
    mutationFn: (id: number) =>
      apiFetch(`/admin/clients/${id}/convert-purchased`, {
        method: "POST",
        body: JSON.stringify({ is_lifetime: convertLifetime, duration_days: convertLifetime ? null : convertDays }),
      }),
    onSuccess: () => {
      setActionModal(null);
      setNotice({ type: "ok", text: "Converted demo client to Purchased access — all existing data preserved." });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Conversion failed" }),
  });

  const suspendMut = useMutation({
    mutationFn: (id: number) =>
      apiFetch(`/admin/clients/${id}/suspend`, { method: "POST", body: JSON.stringify({ reason: suspendReason }) }),
    onSuccess: (res: any) => {
      setActionModal(null);
      setNotice({ type: "ok", text: `Client suspended. ${res.revoked_sessions ?? 0} active session(s) revoked immediately.` });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Suspend failed" }),
  });

  const reactivateMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/admin/clients/${id}/reactivate`, { method: "POST", body: JSON.stringify({}) }),
    onSuccess: () => {
      setNotice({ type: "ok", text: "Client workspace reactivated." });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Reactivate failed" }),
  });

  const retentionMut = useMutation({
    mutationFn: (id: number) =>
      apiFetch(`/admin/clients/${id}/set-retention`, { method: "POST", body: JSON.stringify({ retention_days: Number(retentionVal) }) }),
    onSuccess: () => {
      setActionModal(null);
      setNotice({ type: "ok", text: `Retention policy updated to ${retentionVal} days.` });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Retention update failed" }),
  });

  const addUserMut = useMutation({
    mutationFn: () =>
      apiFetch<any>(`/admin/clients/${selectedClient?.company_id}/users`, {
        method: "POST",
        body: JSON.stringify({
          username: newUserForm.username.trim(),
          full_name: newUserForm.full_name.trim(),
          password: newUserForm.password.trim() || null,
        }),
      }),
    onSuccess: (res) => {
      setIssuedCreds({
        company: `${selectedClient?.company_name} (${selectedClient?.company_code})`,
        username: res.user.username,
        password: res.temporary_password,
      });
      setNewUserForm({ username: "", full_name: "", password: "" });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Failed to create client user" }),
  });

  const resetPwdMut = useMutation({
    mutationFn: ({ companyId, userId }: { companyId: number; userId: number }) =>
      apiFetch<any>(`/admin/clients/${companyId}/users/${userId}/reset-password`, { method: "POST", body: JSON.stringify({}) }),
    onSuccess: (res) => {
      setIssuedCreds({
        company: selectedClient?.company_name || "",
        username: res.username,
        password: res.temporary_password,
      });
      refreshAll();
    },
    onError: (e: any) => setNotice({ type: "err", text: e?.message || "Password reset failed" }),
  });

  const kpis = useMemo(
    () => [
      { label: "Total Clients", value: overview?.total_clients ?? clients.length, cls: "text-navy-950" },
      { label: "Active Demo", value: overview?.active_demo ?? 0, cls: "text-blue-700" },
      { label: "Active Purchased", value: overview?.active_purchased ?? 0, cls: "text-emerald-700" },
      { label: "Expired", value: overview?.expired ?? 0, cls: "text-amber-700" },
      { label: "Suspended", value: overview?.suspended ?? 0, cls: "text-red-700" },
      { label: "Total Machines", value: overview?.total_machines ?? 0, cls: "text-slate-800" },
      { label: "Total Jobs", value: overview?.total_jobs ?? 0, cls: "text-slate-800" },
    ],
    [overview, clients.length]
  );

  return (
    <div className="min-h-screen bg-slate-100 text-slate-900">
      {/* Top Owner Bar */}
      <header className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 border-b border-navy-800 bg-navy-950 px-5 py-3 text-white shadow">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-600 text-sm font-extrabold">M</div>
          <div>
            <div className="flex items-center gap-2 text-sm font-bold">
              <span>MachinaIQ Owner Administration</span>
              <span className="inline-flex items-center gap-1 rounded bg-blue-500/20 px-2 py-0.5 text-[10px] font-semibold uppercase text-blue-200">
                <ShieldCheck className="h-3 w-3" /> Super Admin
              </span>
            </div>
            <div className="text-[11px] text-slate-300">Signed in as {user?.username} · Multi-Client License Control</div>
          </div>
        </div>
        <button
          type="button"
          onClick={logout}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-600 px-3 py-1.5 text-xs font-semibold text-slate-100 hover:bg-slate-800"
        >
          <LogOut className="h-3.5 w-3.5" /> Sign Out
        </button>
      </header>

      <main className="mx-auto max-w-[1440px] space-y-4 p-5">
        {notice && (
          <div
            className={`flex items-center justify-between rounded-lg border px-4 py-2.5 text-xs font-medium ${
              notice.type === "ok"
                ? "border-emerald-300 bg-emerald-50 text-emerald-900"
                : "border-red-300 bg-red-50 text-red-900"
            }`}
          >
            <span>{notice.text}</span>
            <button type="button" onClick={() => setNotice(null)} className="font-bold opacity-60 hover:opacity-100">×</button>
          </div>
        )}

        {/* KPI Cards */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
          {kpis.map((k) => (
            <div key={k.label} className="rounded-lg border border-slate-200 bg-white p-3 shadow-sm">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">{k.label}</div>
              <div className={`mt-1 text-2xl font-bold tabular-nums ${k.cls}`}>{k.value}</div>
            </div>
          ))}
        </div>

        {/* Navigation & Create CTA */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex gap-1 rounded-lg border border-slate-200 bg-white p-1 text-xs">
            <button
              type="button"
              onClick={() => setTab("clients")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold ${tab === "clients" ? "bg-navy-800 text-white" : "text-slate-600 hover:bg-slate-100"}`}
            >
              <Building2 className="h-3.5 w-3.5" /> Client Workspaces
            </button>
            <button
              type="button"
              onClick={() => setTab("audit")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold ${tab === "audit" ? "bg-navy-800 text-white" : "text-slate-600 hover:bg-slate-100"}`}
            >
              <History className="h-3.5 w-3.5" /> Platform Audit Logs
            </button>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => refetch()}
              className="rounded-lg border border-slate-300 bg-white p-2 text-slate-600 hover:bg-slate-50"
              title="Refresh"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-navy-800 px-3.5 py-2 text-xs font-semibold text-white hover:bg-navy-700"
            >
              <Plus className="h-4 w-4" /> Create Client Workspace
            </button>
          </div>
        </div>

        {tab === "clients" ? (
          <>
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white p-2.5 text-xs">
              <div className="relative min-w-[220px] flex-1">
                <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search company code, name, contact..."
                  className="w-full rounded border border-slate-300 py-1.5 pl-8 pr-2.5"
                />
              </div>
              <select
                value={stateFilter}
                onChange={(e) => setStateFilter(e.target.value)}
                className="rounded border border-slate-300 bg-white px-2.5 py-1.5"
              >
                <option value="">All Access States</option>
                <option value="ACTIVE_DEMO">Active Demo</option>
                <option value="ACTIVE_PURCHASED">Active Purchased</option>
                <option value="EXPIRED">Expired</option>
                <option value="SUSPENDED">Suspended</option>
              </select>
            </div>

            <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white shadow-sm">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="border-b bg-slate-50 text-[11px] font-bold uppercase text-slate-600">
                  <tr>
                    <th className="px-3 py-2.5">Client / Code</th>
                    <th className="px-3 py-2.5">Status</th>
                    <th className="px-3 py-2.5">Trial Start</th>
                    <th className="px-3 py-2.5">Expiry / Validity</th>
                    <th className="px-3 py-2.5">Last Activity</th>
                    <th className="px-3 py-2.5 text-right">Usage</th>
                    <th className="px-3 py-2.5 text-right">Retention</th>
                    <th className="px-3 py-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {isLoading ? (
                    <tr><td colSpan={8} className="p-6 text-center text-slate-500">Loading client workspaces...</td></tr>
                  ) : clients.length === 0 ? (
                    <tr><td colSpan={8} className="p-6 text-center text-slate-500">No client workspaces match the current filter.</td></tr>
                  ) : (
                    clients.map((c) => {
                      const badge = STATE_BADGE[c.access_state] || STATE_BADGE.EXPIRED;
                      return (
                        <tr key={c.company_id} className="hover:bg-slate-50/80">
                          <td className="px-3 py-2.5">
                            <div className="font-bold text-navy-950">{c.company_name}</div>
                            <div className="text-[11px] text-slate-500">{c.company_code}{c.contact_email ? ` · ${c.contact_email}` : ""}</div>
                          </td>
                          <td className="px-3 py-2.5">
                            <span className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${badge.cls}`}>
                              {badge.label}
                            </span>
                            {c.suspension_reason && c.access_state === "SUSPENDED" && (
                              <div className="mt-0.5 text-[10px] text-red-600">{c.suspension_reason}</div>
                            )}
                          </td>
                          <td className="px-3 py-2.5 tabular-nums">{fmtDate(c.trial_started_at)}</td>
                          <td className="px-3 py-2.5 tabular-nums">
                            {c.is_lifetime ? (
                              <span className="font-semibold text-emerald-700">Lifetime</span>
                            ) : (
                              <>
                                <div>{fmtDate(c.expires_at)}</div>
                                {c.days_remaining !== null && (
                                  <div className="text-[10px] text-slate-500">
                                    {c.days_remaining > 0 ? `${c.days_remaining}d left` : "Expired"}
                                  </div>
                                )}
                              </>
                            )}
                          </td>
                          <td className="px-3 py-2.5 text-[11px] text-slate-600">{fmtDateTime(c.last_activity_at)}</td>
                          <td className="px-3 py-2.5 text-right tabular-nums text-[11px]">
                            <div>{c.machines_count} mach · {c.jobs_count} jobs</div>
                            <div className="text-slate-500">{c.users_count} users · {c.active_sessions_count} active</div>
                          </td>
                          <td className="px-3 py-2.5 text-right tabular-nums">{c.retention_days}d</td>
                          <td className="px-3 py-2.5">
                            <div className="flex flex-wrap justify-end gap-1">
                              <button
                                type="button"
                                onClick={() => { setSelectedClient(c); setExtendDays(15); setActionModal("extend"); }}
                                className="inline-flex items-center gap-1 rounded border border-blue-300 px-2 py-1 text-[11px] font-medium text-blue-800 hover:bg-blue-50"
                                title="Extend Demo"
                              >
                                <CalendarPlus className="h-3 w-3" /> Extend
                              </button>
                              {c.license_type === "DEMO" && (
                                <button
                                  type="button"
                                  onClick={() => { setSelectedClient(c); setConvertLifetime(true); setActionModal("convert"); }}
                                  className="inline-flex items-center gap-1 rounded border border-emerald-300 px-2 py-1 text-[11px] font-medium text-emerald-800 hover:bg-emerald-50"
                                  title="Convert to Purchased"
                                >
                                  <Sparkles className="h-3 w-3" /> Convert
                                </button>
                              )}
                              {c.license_status === "SUSPENDED" ? (
                                <button
                                  type="button"
                                  onClick={() => reactivateMut.mutate(c.company_id)}
                                  className="inline-flex items-center gap-1 rounded border border-emerald-400 bg-emerald-50 px-2 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
                                >
                                  <CheckCircle2 className="h-3 w-3" /> Reactivate
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => { setSelectedClient(c); setSuspendReason("Access suspended by owner"); setActionModal("suspend"); }}
                                  className="inline-flex items-center gap-1 rounded border border-red-300 px-2 py-1 text-[11px] font-medium text-red-700 hover:bg-red-50"
                                >
                                  <Ban className="h-3 w-3" /> Suspend
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => { setSelectedClient(c); setActionModal("users"); }}
                                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] hover:bg-slate-100"
                                title="Manage Credentials"
                              >
                                <Users className="h-3 w-3" /> Users
                              </button>
                              <button
                                type="button"
                                onClick={() => { setSelectedClient(c); setRetentionVal(c.retention_days); setActionModal("retention"); }}
                                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] hover:bg-slate-100"
                                title="Retention Policy"
                              >
                                <KeyRound className="h-3 w-3" /> Policy
                              </button>
                              <button
                                type="button"
                                onClick={() => apiDownload(`/admin/clients/${c.company_id}/export`, `MachinaIQ_${c.company_code}_Export.zip`)}
                                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-[11px] hover:bg-slate-100"
                                title="Export Client Data ZIP"
                              >
                                <Download className="h-3 w-3" /> ZIP
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white shadow-sm">
            <table className="w-full border-collapse text-left text-xs">
              <thead className="border-b bg-slate-50 text-[11px] font-bold uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-2.5">Timestamp</th>
                  <th className="px-3 py-2.5">Company</th>
                  <th className="px-3 py-2.5">Actor</th>
                  <th className="px-3 py-2.5">Action</th>
                  <th className="px-3 py-2.5">Reason / Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {auditLogs.map((l: any) => (
                  <tr key={l.id}>
                    <td className="px-3 py-2 tabular-nums whitespace-nowrap">{fmtDateTime(l.created_at)}</td>
                    <td className="px-3 py-2 font-mono font-semibold">{l.company_code}</td>
                    <td className="px-3 py-2">{l.actor_username}</td>
                    <td className="px-3 py-2 font-mono text-navy-800">{l.action}</td>
                    <td className="px-3 py-2 text-slate-600">{l.reason || (l.updated_values ? JSON.stringify(l.updated_values) : "—")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </main>

      {/* Create Client Workspace Modal */}
      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="Create Client Workspace" subtitle="Provision an isolated workspace, license, and initial login credentials." maxWidthClass="max-w-xl">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            createMut.mutate();
          }}
          className="space-y-3 text-xs"
        >
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Company Code *</label>
              <input required value={cForm.code} onChange={(e) => setCForm({ ...cForm, code: e.target.value })} placeholder="e.g., ACME" className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Company Name *</label>
              <input required value={cForm.name} onChange={(e) => setCForm({ ...cForm, name: e.target.value })} placeholder="Acme Precision Tools" className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Contact Name</label>
              <input value={cForm.contact_name} onChange={(e) => setCForm({ ...cForm, contact_name: e.target.value })} className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Contact Email</label>
              <input type="email" value={cForm.contact_email} onChange={(e) => setCForm({ ...cForm, contact_email: e.target.value })} className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-2.5">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block font-semibold">License Type</label>
                <select value={cForm.license_type} onChange={(e) => setCForm({ ...cForm, license_type: e.target.value as "DEMO" | "PURCHASED" })} className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5">
                  <option value="DEMO">Demo Trial</option>
                  <option value="PURCHASED">Purchased License</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block font-semibold">Retention (Days)</label>
                <input type="number" min={7} value={cForm.retention_days} onChange={(e) => setCForm({ ...cForm, retention_days: Number(e.target.value) })} className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5" />
              </div>
            </div>

            {cForm.license_type === "DEMO" ? (
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold">Demo Duration:</span>
                {[7, 15, 30].map((d) => (
                  <button key={d} type="button" onClick={() => setCForm({ ...cForm, duration_days: d })} className={`rounded border px-2.5 py-1 font-semibold ${cForm.duration_days === d ? "border-navy-800 bg-navy-800 text-white" : "border-slate-300 bg-white"}`}>
                    {d} days
                  </button>
                ))}
                <input type="number" min={1} max={3650} value={cForm.duration_days} onChange={(e) => setCForm({ ...cForm, duration_days: Number(e.target.value) })} className="w-20 rounded border border-slate-300 bg-white px-2 py-1" />
                <span className="text-slate-500">days</span>
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-3">
                <label className="inline-flex items-center gap-1.5 font-semibold">
                  <input type="checkbox" checked={cForm.is_lifetime} onChange={(e) => setCForm({ ...cForm, is_lifetime: e.target.checked })} />
                  Lifetime Validity
                </label>
                {!cForm.is_lifetime && (
                  <div className="flex items-center gap-1.5">
                    <span>Valid for</span>
                    <input type="number" min={1} max={3650} value={cForm.duration_days} onChange={(e) => setCForm({ ...cForm, duration_days: Number(e.target.value) })} className="w-24 rounded border border-slate-300 bg-white px-2 py-1" />
                    <span>days</span>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Client Login Username *</label>
              <input required value={cForm.admin_username} onChange={(e) => setCForm({ ...cForm, admin_username: e.target.value })} placeholder="e.g., acme_admin" className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Password (leave blank to auto-generate)</label>
              <input type="text" value={cForm.admin_password} onChange={(e) => setCForm({ ...cForm, admin_password: e.target.value })} placeholder="Auto-generated strong password" className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={() => setCreateOpen(false)} className="rounded border border-slate-300 px-3 py-1.5">Cancel</button>
            <button type="submit" disabled={createMut.isPending} className="rounded bg-navy-800 px-4 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50">
              {createMut.isPending ? "Creating..." : "Create Workspace"}
            </button>
          </div>
        </form>
      </Modal>

      {/* One-Time Issued Credentials Modal */}
      <Modal open={Boolean(issuedCreds)} onClose={() => setIssuedCreds(null)} title="Client Credentials Generated" subtitle="Copy these credentials now. Passwords are stored hashed and cannot be retrieved later." maxWidthClass="max-w-md">
        {issuedCreds && (
          <div className="space-y-3 text-xs">
            <div className="rounded-lg border border-emerald-300 bg-emerald-50 p-3 space-y-1.5 font-mono">
              <div><strong>Workspace:</strong> {issuedCreds.company}</div>
              <div><strong>Username:</strong> {issuedCreds.username}</div>
              <div><strong>Password:</strong> {issuedCreds.password}</div>
            </div>
            <div className="flex justify-between">
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard?.writeText(`Workspace: ${issuedCreds.company}\nUsername: ${issuedCreds.username}\nPassword: ${issuedCreds.password}`);
                }}
                className="inline-flex items-center gap-1.5 rounded border border-slate-300 px-3 py-1.5 font-semibold hover:bg-slate-50"
              >
                <Copy className="h-3.5 w-3.5" /> Copy Credentials
              </button>
              <button type="button" onClick={() => setIssuedCreds(null)} className="rounded bg-navy-800 px-4 py-1.5 font-semibold text-white">Done</button>
            </div>
          </div>
        )}
      </Modal>

      {/* Extend Demo Modal */}
      <Modal open={actionModal === "extend" && Boolean(selectedClient)} onClose={() => setActionModal(null)} title={`Extend Demo — ${selectedClient?.company_name}`} maxWidthClass="max-w-sm">
        <div className="space-y-3 text-xs">
          <div className="flex gap-2">
            {[7, 15, 30].map((d) => (
              <button key={d} type="button" onClick={() => setExtendDays(d)} className={`rounded border px-3 py-1.5 font-semibold ${extendDays === d ? "border-navy-800 bg-navy-800 text-white" : "border-slate-300"}`}>
                +{d}d
              </button>
            ))}
            <input type="number" min={1} max={3650} value={extendDays} onChange={(e) => setExtendDays(Number(e.target.value))} className="w-20 rounded border border-slate-300 px-2 py-1" />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setActionModal(null)} className="rounded border border-slate-300 px-3 py-1.5">Cancel</button>
            <button type="button" disabled={extendMut.isPending} onClick={() => selectedClient && extendMut.mutate({ id: selectedClient.company_id, days: extendDays })} className="rounded bg-blue-700 px-4 py-1.5 font-semibold text-white">
              Apply Extension
            </button>
          </div>
        </div>
      </Modal>

      {/* Convert to Purchased Modal */}
      <Modal open={actionModal === "convert" && Boolean(selectedClient)} onClose={() => setActionModal(null)} title={`Convert to Purchased — ${selectedClient?.company_name}`} subtitle="All existing machines, jobs, schedules, and history will be preserved." maxWidthClass="max-w-md">
        <div className="space-y-3 text-xs">
          <label className="flex items-center gap-2 font-semibold">
            <input type="checkbox" checked={convertLifetime} onChange={(e) => setConvertLifetime(e.target.checked)} />
            Lifetime Purchased License
          </label>
          {!convertLifetime && (
            <div className="flex items-center gap-2">
              <span>Validity duration (days):</span>
              <input type="number" min={1} max={36500} value={convertDays} onChange={(e) => setConvertDays(Number(e.target.value))} className="w-24 rounded border border-slate-300 px-2 py-1" />
            </div>
          )}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setActionModal(null)} className="rounded border border-slate-300 px-3 py-1.5">Cancel</button>
            <button type="button" disabled={convertMut.isPending} onClick={() => selectedClient && convertMut.mutate(selectedClient.company_id)} className="rounded bg-emerald-700 px-4 py-1.5 font-semibold text-white">
              Convert &amp; Preserve Data
            </button>
          </div>
        </div>
      </Modal>

      {/* Suspend Modal */}
      <Modal open={actionModal === "suspend" && Boolean(selectedClient)} onClose={() => setActionModal(null)} title={`Suspend Workspace — ${selectedClient?.company_name}`} subtitle="Immediately blocks active sessions, API calls, SSE streams, and desktop sync tokens. Client data is preserved." maxWidthClass="max-w-md">
        <div className="space-y-3 text-xs">
          <div>
            <label className="mb-1 block font-semibold">Reason</label>
            <input value={suspendReason} onChange={(e) => setSuspendReason(e.target.value)} className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setActionModal(null)} className="rounded border border-slate-300 px-3 py-1.5">Cancel</button>
            <button type="button" disabled={suspendMut.isPending} onClick={() => selectedClient && suspendMut.mutate(selectedClient.company_id)} className="rounded bg-red-700 px-4 py-1.5 font-semibold text-white">
              Confirm Suspend
            </button>
          </div>
        </div>
      </Modal>

      {/* Retention Modal */}
      <Modal open={actionModal === "retention" && Boolean(selectedClient)} onClose={() => setActionModal(null)} title={`Data Retention — ${selectedClient?.company_name}`} maxWidthClass="max-w-sm">
        <div className="space-y-3 text-xs">
          <div>
            <label className="mb-1 block font-semibold">Preserve expired data for (days)</label>
            <input type="number" min={7} max={3650} value={retentionVal} onChange={(e) => setRetentionVal(Number(e.target.value))} className="w-full rounded border border-slate-300 px-2.5 py-1.5" />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setActionModal(null)} className="rounded border border-slate-300 px-3 py-1.5">Cancel</button>
            <button type="button" disabled={retentionMut.isPending} onClick={() => selectedClient && retentionMut.mutate(selectedClient.company_id)} className="rounded bg-navy-800 px-4 py-1.5 font-semibold text-white">
              Save Retention Policy
            </button>
          </div>
        </div>
      </Modal>

      {/* Client Users Modal */}
      <Modal open={actionModal === "users" && Boolean(selectedClient)} onClose={() => setActionModal(null)} title={`Client Credentials — ${selectedClient?.company_name}`} maxWidthClass="max-w-lg">
        <div className="space-y-3 text-xs">
          <div className="max-h-52 overflow-y-auto rounded border border-slate-200">
            <table className="w-full text-left">
              <thead className="bg-slate-50 text-[10px] uppercase text-slate-600">
                <tr>
                  <th className="px-2.5 py-1.5">Username</th>
                  <th className="px-2.5 py-1.5">Name</th>
                  <th className="px-2.5 py-1.5">Status</th>
                  <th className="px-2.5 py-1.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(clientDetail?.users || []).map((u) => (
                  <tr key={u.id}>
                    <td className="px-2.5 py-1.5 font-mono font-semibold">{u.username}</td>
                    <td className="px-2.5 py-1.5">{u.full_name}</td>
                    <td className="px-2.5 py-1.5">{u.is_active ? "Active" : "Disabled"}</td>
                    <td className="px-2.5 py-1.5 text-right">
                      <button
                        type="button"
                        onClick={() => selectedClient && resetPwdMut.mutate({ companyId: selectedClient.company_id, userId: u.id })}
                        className="rounded border border-slate-300 px-2 py-0.5 text-[10px] font-semibold hover:bg-slate-100"
                      >
                        Reset Password
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              addUserMut.mutate();
            }}
            className="grid grid-cols-3 gap-2 rounded border border-slate-200 bg-slate-50 p-2.5"
          >
            <input required placeholder="New username" value={newUserForm.username} onChange={(e) => setNewUserForm({ ...newUserForm, username: e.target.value })} className="rounded border border-slate-300 bg-white px-2 py-1" />
            <input required placeholder="Full name" value={newUserForm.full_name} onChange={(e) => setNewUserForm({ ...newUserForm, full_name: e.target.value })} className="rounded border border-slate-300 bg-white px-2 py-1" />
            <button type="submit" disabled={addUserMut.isPending} className="rounded bg-navy-800 px-2 py-1 font-semibold text-white">Add Login</button>
          </form>
        </div>
      </Modal>
    </div>
  );
}
