import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Cpu, Save, ShieldCheck, Users } from "lucide-react";
import { apiFetch } from "../services/api";
import { useAuth } from "../hooks/useAuth";

type Setting = { key: string; value: string; description: string };
const EMPTY_SETTINGS: Setting[] = [];

export function SettingsPage() {
  const { hasPermission } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const canManage = hasPermission("settings:manage");

  const { data: settings = EMPTY_SETTINGS } = useQuery({
    queryKey: ["settings"],
    queryFn: () => apiFetch<Setting[]>("/settings"),
  });

  const [values, setValues] = useState<Record<string, string>>({});
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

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

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Application & Report Policy Settings</h1>
          <p className="text-xs text-slate-500">Configure automatic report regeneration policies, rescheduling rules, and backup retention.</p>
        </div>
        <button
          type="button"
          disabled={!canManage || saveMut.isPending}
          title={!canManage ? "Requires settings:manage permission" : undefined}
          onClick={() => saveMut.mutate()}
          className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3.5 py-2 text-xs font-semibold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Save className="h-3.5 w-3.5" /> Save Settings
        </button>
      </div>

      {!canManage && (
        <div className="rounded border border-amber-300 bg-amber-50 p-2.5 text-xs font-medium text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
          View-only company policy settings: modifying system policies requires settings:manage permission.
        </div>
      )}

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
        {hasPermission("users:view") && (
          <button
            type="button"
            onClick={() => navigate("/users")}
            className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900"
          >
            <Users className="h-3.5 w-3.5" /> Users & Roles
          </button>
        )}
        {hasPermission("audit:view") && (
          <button
            type="button"
            onClick={() => navigate("/audit")}
            className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900"
          >
            <ShieldCheck className="h-3.5 w-3.5" /> Audit Logs
          </button>
        )}
      </div>

      <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        {settings.map((s) => (
          <div key={s.key} className="grid grid-cols-1 gap-2 border-b border-slate-100 pb-3 text-xs last:border-0 sm:grid-cols-3 dark:border-slate-800">
            <div className="sm:col-span-2">
              <div className="font-mono font-semibold text-navy-900 dark:text-blue-400">{s.key}</div>
              <div className="text-[11px] text-slate-500">{s.description}</div>
            </div>
            <div>
              <input
                disabled={!canManage}
                value={values[s.key] ?? ""}
                onChange={(e) => setValues((prev) => ({ ...prev, [s.key]: e.target.value }))}
                className="w-full rounded border border-slate-300 px-2.5 py-1.5 disabled:bg-slate-100 dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

