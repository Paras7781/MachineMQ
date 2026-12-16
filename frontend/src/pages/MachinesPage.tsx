import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit2, Plus, Power } from "lucide-react";
import { apiFetch } from "../services/api";
import { useAuth } from "../hooks/useAuth";
import { StatusBadge } from "../components/ui/Badges";
import { Modal } from "../components/ui/Modal";
import type { Machine, MachineCategory } from "../types";

export function MachinesPage() {
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();
  const [includeInactive, setIncludeInactive] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Machine | null>(null);
  const [formErr, setFormErr] = useState<string | null>(null);

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [categoryId, setCategoryId] = useState<number | "">("");
  const [newCategoryName, setNewCategoryName] = useState("");
  const [useNewCategory, setUseNewCategory] = useState(false);
  const [manufacturer, setManufacturer] = useState("");
  const [model, setModel] = useState("");
  const [specs, setSpecs] = useState("");
  const [dimensions, setDimensions] = useState("");
  const [dailyHours, setDailyHours] = useState("");
  const [location, setLocation] = useState("");
  const [ops, setOps] = useState("");

  const { data: machines = [], isLoading } = useQuery({
    queryKey: ["machines", includeInactive],
    queryFn: () => apiFetch<Machine[]>(`/machines?include_inactive=${includeInactive}`),
  });

  const { data: categories = [] } = useQuery({
    queryKey: ["machine-categories"],
    queryFn: () => apiFetch<MachineCategory[]>("/machines/categories"),
  });

  const saveMut = useMutation({
    mutationFn: () => {
      const payload: Record<string, any> = {
        machine_code: code,
        machine_name: name,
        manufacturer: manufacturer || null,
        model: model || null,
        specifications: specs || null,
        machining_dimensions: dimensions || null,
        daily_available_hours: Number(dailyHours),
        location: location || null,
        supported_operations: ops.split(",").map((s) => s.trim()).filter(Boolean),
      };
      if (useNewCategory || categories.length === 0) {
        payload.category_name = newCategoryName.trim() || "General";
      } else if (categoryId) {
        payload.category_id = Number(categoryId);
      }
      if (editing) {
        return apiFetch(`/machines/${editing.id}`, { method: "PATCH", body: JSON.stringify(payload) });
      }
      return apiFetch("/machines", { method: "POST", body: JSON.stringify(payload) });
    },
    onSuccess: () => {
      setFormErr(null);
      setModalOpen(false);
      setNewCategoryName("");
      setUseNewCategory(false);
      queryClient.invalidateQueries({ queryKey: ["machines"] });
      queryClient.invalidateQueries({ queryKey: ["machine-categories"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e: any) => setFormErr(e?.message || "Failed to save machine"),
  });

  const toggleActiveMut = useMutation({
    mutationFn: (m: Machine) =>
      apiFetch(`/machines/${m.id}`, { method: "PATCH", body: JSON.stringify({ is_active: !m.is_active }) }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["machines"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });

  const openCreate = () => {
    setEditing(null);
    setCode("");
    setName("");
    setCategoryId(categories[0]?.id ?? "");
    setNewCategoryName("");
    setUseNewCategory(categories.length === 0);
    setManufacturer("");
    setModel("");
    setSpecs("");
    setDimensions("");
    setDailyHours("");
    setLocation("");
    setOps("");
    setFormErr(null);
    setModalOpen(true);
  };

  const openEdit = (m: Machine) => {
    setEditing(m);
    setCode(m.machine_code);
    setName(m.machine_name);
    setCategoryId(m.category_id);
    setManufacturer(m.manufacturer || "");
    setModel(m.model || "");
    setSpecs(m.specifications || "");
    setDimensions(m.machining_dimensions || "");
    setDailyHours(String(m.daily_available_hours));
    setLocation(m.location || "");
    setOps(m.supported_operations.join(", "));
    setFormErr(null);
    setModalOpen(true);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-navy-950 dark:text-white">Machine Master</h1>
          <p className="text-xs text-slate-500">Configure machining centers, daily capacities, specifications, and operational status.</p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-1.5 text-xs">
            <input type="checkbox" checked={includeInactive} onChange={(e) => setIncludeInactive(e.target.checked)} />
            Show deactivated
          </label>
          <button
            type="button"
            disabled={!hasPermission("machines:write")}
            title={!hasPermission("machines:write") ? "Requires machines:write permission" : undefined}
            onClick={openCreate}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-navy-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" /> Add Machine
          </button>
        </div>
      </div>

      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-600 dark:border-slate-800 dark:bg-slate-800/80 dark:text-slate-300">
            <tr>
              <th className="px-3 py-2.5">Code</th>
              <th className="px-3 py-2.5">Machine Name</th>
              <th className="px-3 py-2.5">Category</th>
              <th className="px-3 py-2.5">Make / Model</th>
              <th className="px-3 py-2.5">Dimensions / Specs</th>
              <th className="px-3 py-2.5 text-right">Daily Cap (Hrs)</th>
              <th className="px-3 py-2.5">Location</th>
              <th className="px-3 py-2.5">Status</th>
              <th className="px-3 py-2.5">Active</th>
              <th className="px-3 py-2.5 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {isLoading ? (
              <tr><td colSpan={10} className="p-4 text-center text-slate-500">Loading machines...</td></tr>
            ) : machines.length === 0 ? (
              <tr>
                <td colSpan={10} className="p-6 text-center text-slate-500">
                  No machines configured yet. Click <strong>Add Machine</strong> above to configure your first machining center.
                </td>
              </tr>
            ) : machines.map((m) => (
              <tr key={m.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                <td className="px-3 py-2.5 font-mono font-bold text-navy-800 dark:text-blue-400">{m.machine_code}</td>
                <td className="px-3 py-2.5 font-semibold">{m.machine_name}</td>
                <td className="px-3 py-2.5">{m.category_name}</td>
                <td className="px-3 py-2.5 text-slate-600 dark:text-slate-400">{[m.manufacturer, m.model].filter(Boolean).join(" ") || "-"}</td>
                <td className="px-3 py-2.5 text-slate-600 dark:text-slate-400">{m.machining_dimensions || m.specifications || "-"}</td>
                <td className="px-3 py-2.5 text-right tabular-nums font-semibold">{m.daily_available_hours}h</td>
                <td className="px-3 py-2.5">{m.location || "-"}</td>
                <td className="px-3 py-2.5"><StatusBadge status={m.operational_status} /></td>
                <td className="px-3 py-2.5">{m.is_active ? "Active" : "Inactive"}</td>
                <td className="px-3 py-2.5 text-right">
                  <div className="inline-flex gap-1.5">
                    <button
                      type="button"
                      disabled={!hasPermission("machines:write")}
                      onClick={() => openEdit(m)}
                      className="rounded border p-1 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 dark:border-slate-700"
                      title={hasPermission("machines:write") ? "Edit" : "Requires machines:write permission"}
                    >
                      <Edit2 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={!hasPermission("machines:write")}
                      onClick={() => toggleActiveMut.mutate(m)}
                      className="rounded border p-1 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 dark:border-slate-700"
                      title={!hasPermission("machines:write") ? "Requires machines:write permission" : m.is_active ? "Deactivate" : "Reactivate"}
                    >
                      <Power className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Modal open={modalOpen} onClose={() => setModalOpen(false)} title={editing ? `Edit ${editing.machine_code}` : "Add New Machine"}>
        <div className="space-y-3 text-xs">
          {formErr && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{formErr}</div>}
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Machine Code *</label>
              <input disabled={Boolean(editing)} value={code} onChange={(e) => setCode(e.target.value)} placeholder="e.g., CNC-01" className="w-full rounded border px-2.5 py-2 disabled:bg-slate-100 dark:border-slate-700 dark:bg-slate-800" />
            </div>
            <div className="col-span-2">
              <label className="mb-1 block font-semibold">Machine Name *</label>
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Mazak VCN-530C" className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <div className="mb-1 flex items-center justify-between">
                <label className="font-semibold">Category *</label>
                {categories.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setUseNewCategory((v) => !v)}
                    className="text-[11px] font-semibold text-navy-700 hover:underline dark:text-blue-400"
                  >
                    {useNewCategory ? "Choose Existing" : "+ New Category"}
                  </button>
                )}
              </div>
              {useNewCategory || categories.length === 0 ? (
                <input
                  value={newCategoryName}
                  onChange={(e) => setNewCategoryName(e.target.value)}
                  placeholder="e.g., 5-Axis VMC, Turning, General"
                  className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
                />
              ) : (
                <select value={categoryId} onChange={(e) => setCategoryId(Number(e.target.value))} className="w-full rounded border bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800">
                  {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              )}
            </div>
            <div>
              <label htmlFor="daily-available-hours" className="mb-1 block font-semibold">Daily Available Hours</label>
              <input id="daily-available-hours" type="number" required step="0.5" min="0" max="24" value={dailyHours} onChange={(e) => setDailyHours(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Manufacturer</label>
              <input value={manufacturer} onChange={(e) => setManufacturer(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Model</label>
              <input value={model} onChange={(e) => setModel(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Machining Dimensions</label>
              <input value={dimensions} onChange={(e) => setDimensions(e.target.value)} placeholder="1500 x 660 x 560 mm" className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
            <div>
              <label className="mb-1 block font-semibold">Shop Location</label>
              <input value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Bay A2" className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
            </div>
          </div>
          <div>
            <label className="mb-1 block font-semibold">Specifications</label>
            <input value={specs} onChange={(e) => setSpecs(e.target.value)} className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
          </div>
          <div>
            <label className="mb-1 block font-semibold">Supported Operations (comma-separated)</label>
            <input value={ops} onChange={(e) => setOps(e.target.value)} placeholder="e.g., Milling, Turning, Contouring" className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800" />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={() => setModalOpen(false)} className="rounded border px-3 py-1.5">Cancel</button>
            <button type="button" disabled={saveMut.isPending || !dailyHours.trim()} onClick={() => saveMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white">
              Save Machine
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}

