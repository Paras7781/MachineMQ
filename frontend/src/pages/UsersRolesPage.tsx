import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Plus, Shield } from "lucide-react";
import { apiFetch } from "../services/api";
import { useAuth } from "../hooks/useAuth";
import { Modal } from "../components/ui/Modal";

export function UsersRolesPage() {
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();
  const canManage = hasPermission("users:manage");

  const [createOpen, setCreateOpen] = useState(false);
  const [empId, setEmpId] = useState("");
  const [username, setUsername] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [roleCode, setRoleCode] = useState("OPERATOR");
  const [err, setErr] = useState<string | null>(null);

  const [resetUser, setResetUser] = useState<any | null>(null);
  const [newPwd, setNewPwd] = useState("");

  const { data: users = [] } = useQuery({
    queryKey: ["users"],
    queryFn: () => apiFetch<any[]>("/users"),
  });

  const { data: roles = [] } = useQuery({
    queryKey: ["roles"],
    queryFn: () => apiFetch<any[]>("/roles"),
    enabled: hasPermission("roles:view"),
  });

  const createMut = useMutation({
    mutationFn: () =>
      apiFetch("/users", {
        method: "POST",
        body: JSON.stringify({
          employee_id: empId,
          username,
          full_name: fullName,
          password,
          role_codes: [roleCode],
        }),
      }),
    onSuccess: () => {
      setErr(null);
      setCreateOpen(false);
      setEmpId("");
      setUsername("");
      setFullName("");
      setPassword("");
      queryClient.invalidateQueries({ queryKey: ["users"] });
    },
    onError: (e: any) => setErr(e?.message || "Failed to create user"),
  });

  const toggleMut = useMutation({
    mutationFn: (u: any) =>
      apiFetch(`/users/${u.id}`, { method: "PATCH", body: JSON.stringify({ is_active: !u.is_active }) }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["users"] }),
  });

  const resetMut = useMutation({
    mutationFn: () =>
      apiFetch(`/users/${resetUser.id}/reset-password`, {
        method: "POST",
        body: JSON.stringify({ new_password: newPwd, must_change_password: true }),
      }),
    onSuccess: () => {
      setResetUser(null);
      setNewPwd("");
    },
  });

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Users & Role-Based Access Control</h1>
          <p className="text-xs text-slate-500">Manage employee accounts, role assignments, and password resets.</p>
        </div>
        {canManage && (
          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-navy-700"
          >
            <Plus className="h-3.5 w-3.5" /> Add User
          </button>
        )}
      </div>

      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800 dark:text-slate-300">
            <tr>
              <th className="px-3 py-2.5">Emp ID</th>
              <th className="px-3 py-2.5">Username</th>
              <th className="px-3 py-2.5">Full Name</th>
              <th className="px-3 py-2.5">Roles</th>
              <th className="px-3 py-2.5">Status</th>
              <th className="px-3 py-2.5">Last Login</th>
              {canManage && <th className="px-3 py-2.5 text-right">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {users.map((u) => (
              <tr key={u.id}>
                <td className="px-3 py-2 font-mono font-semibold">{u.employee_id}</td>
                <td className="px-3 py-2 font-medium">{u.username}</td>
                <td className="px-3 py-2">{u.full_name}</td>
                <td className="px-3 py-2">
                  <span className="rounded bg-navy-100 px-2 py-0.5 text-[11px] font-semibold text-navy-900 dark:bg-navy-900 dark:text-blue-300">
                    {u.roles.join(", ")}
                  </span>
                </td>
                <td className="px-3 py-2">{u.is_active ? "Active" : "Disabled"}</td>
                <td className="px-3 py-2 tabular-nums text-slate-500">{u.last_login_at?.slice(0, 16).replace("T", " ") || "Never"}</td>
                {canManage && (
                  <td className="px-3 py-2 text-right">
                    <div className="inline-flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => setResetUser(u)}
                        className="rounded border px-2 py-1 text-[11px] hover:bg-slate-100 dark:border-slate-700"
                        title="Reset Password"
                      >
                        <KeyRound className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => toggleMut.mutate(u)}
                        className="rounded border px-2 py-1 text-[11px] hover:bg-slate-100 dark:border-slate-700"
                      >
                        {u.is_active ? "Disable" : "Enable"}
                      </button>
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Roles Summary */}
      <div className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="mb-3 flex items-center gap-2 text-sm font-bold">
          <Shield className="h-4 w-4 text-navy-700 dark:text-blue-400" /> System Roles & Permissions
        </h2>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
          {roles.map((r) => (
            <div key={r.id} className="rounded border border-slate-200 p-3 text-xs dark:border-slate-700">
              <div className="flex items-center justify-between font-bold">
                <span>{r.name} ({r.code})</span>
                <span className="text-[11px] text-slate-500">{r.permissions.length} perms</span>
              </div>
              <p className="mt-1 text-[11px] text-slate-500">{r.description}</p>
            </div>
          ))}
        </div>
      </div>

      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="Create Employee Account">
        <div className="space-y-3 text-xs">
          {err && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{err}</div>}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Employee ID *</label>
              <input value={empId} onChange={(e) => setEmpId(e.target.value)} placeholder="EMP-010" className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Username *</label>
              <input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="op_mahesh" className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
          </div>
          <div>
            <label className="mb-1 block font-semibold">Full Name *</label>
            <input value={fullName} onChange={(e) => setFullName(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Role *</label>
              <select value={roleCode} onChange={(e) => setRoleCode(e.target.value)} className="w-full rounded border bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800">
                {["ADMIN", "PLANNER", "OPERATOR", "SUPERVISOR", "VIEWER"].map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </div>
            <div>
              <label className="mb-1 block font-semibold">Initial Password (min 8) *</label>
              <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={() => setCreateOpen(false)} className="rounded border px-3 py-1.5">Cancel</button>
            <button type="button" disabled={createMut.isPending} onClick={() => createMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">Create User</button>
          </div>
        </div>
      </Modal>

      <Modal open={Boolean(resetUser)} onClose={() => setResetUser(null)} title={`Reset Password — ${resetUser?.username || ""}`}>
        <div className="space-y-3 text-xs">
          <div>
            <label className="mb-1 block font-semibold">New Password (min 8 characters)</label>
            <input type="password" value={newPwd} onChange={(e) => setNewPwd(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setResetUser(null)} className="rounded border px-3 py-1.5">Cancel</button>
            <button type="button" disabled={newPwd.length < 8 || resetMut.isPending} onClick={() => resetMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">Reset Password</button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

