import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Edit2, FolderCog, Plus, Power, Trash2 } from "lucide-react";
import { apiFetch } from "../services/api";
import { StatusBadge } from "../components/ui/Badges";
import { DeleteConfirmModal } from "../components/ui/DeleteConfirmModal";
import { Modal } from "../components/ui/Modal";
import type { Machine, MachineCategory, MachineFamily } from "../types";

function derivePrefixPreview(name: string): string {
  const cleaned = name.trim().toUpperCase().replace(/[^A-Z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return cleaned ? cleaned.slice(0, 16) : "";
}

export function MachinesPage() {
  const queryClient = useQueryClient();
  const [includeInactive, setIncludeInactive] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Machine | null>(null);
  const [formErr, setFormErr] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);
  const [showTaxonomy, setShowTaxonomy] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<{
    kind: "machine" | "category" | "family";
    id: number;
    label: string;
    consequences: string;
  } | null>(null);
  const [deleteErr, setDeleteErr] = useState<string | null>(null);

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [familyId, setFamilyId] = useState<number | "">("");
  const [useNewFamily, setUseNewFamily] = useState(false);
  const [newFamilyName, setNewFamilyName] = useState("");
  const [newFamilyPrefix, setNewFamilyPrefix] = useState("");
  const [codeManuallyEdited, setCodeManuallyEdited] = useState(false);
  const [suggestedCode, setSuggestedCode] = useState("");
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

  const { data: familiesRaw = [] } = useQuery({
    queryKey: ["machine-families"],
    queryFn: () => apiFetch<MachineFamily[]>("/machines/families"),
  });
  const families = Array.isArray(familiesRaw) ? familiesRaw : [];

  const applyFamilySelection = (fam: MachineFamily | undefined) => {
    if (!fam) return;
    setFamilyId(fam.id);
    setUseNewFamily(false);
    setSuggestedCode(fam.suggested_code);
    setCode(fam.suggested_code);
    setName(fam.suggested_name);
    setCodeManuallyEdited(false);
  };

  useEffect(() => {
    if (modalOpen && !editing && !useNewFamily && !codeManuallyEdited && familyId === "" && families.length > 0) {
      applyFamilySelection(families[0]);
    }
  }, [modalOpen, editing, useNewFamily, codeManuallyEdited, familyId, families]);

  const applyNewFamilyPreview = (rawTypeName: string, rawPrefix: string) => {
    setNewFamilyName(rawTypeName);
    const derived = rawPrefix.trim().toUpperCase() || derivePrefixPreview(rawTypeName);
    if (!codeManuallyEdited) {
      const cleanName = rawTypeName.trim().replace(/\s+/g, " ");
      const sugCode = derived ? `${derived}-01` : "";
      setSuggestedCode(sugCode);
      setCode(sugCode);
      setName(cleanName ? `${cleanName} 1` : "");
    }
  };

  const saveMut = useMutation({
    mutationFn: () => {
      const cleanCode = code.trim();
      const cleanName = name.trim();
      const usingAutoFamily = !editing && (Boolean(familyId) || (useNewFamily && Boolean(newFamilyName.trim()))) && !codeManuallyEdited;
      if (!usingAutoFamily && !cleanCode) throw new Error("Machine Code is required.");
      if (!cleanName && !usingAutoFamily) throw new Error("Machine Name is required.");
      if (!dailyHours.trim()) throw new Error("Daily Available Hours is required (enter a value between 0 and 24).");
      const parsedHours = Number(dailyHours);
      if (!Number.isFinite(parsedHours) || parsedHours < 0 || parsedHours > 24) {
        throw new Error("Daily Available Hours must be between 0 and 24.");
      }

      const payload: Record<string, any> = {
        machine_name: cleanName || undefined,
        manufacturer: manufacturer.trim() || null,
        model: model.trim() || null,
        specifications: specs.trim() || null,
        machining_dimensions: dimensions.trim() || null,
        daily_available_hours: parsedHours,
        location: location.trim() || null,
        supported_operations: ops.split(",").map((s) => s.trim()).filter(Boolean),
      };
      if (!editing) {
        if (useNewFamily && newFamilyName.trim()) {
          payload.new_family_name = newFamilyName.trim();
          if (newFamilyPrefix.trim()) payload.new_family_code_prefix = newFamilyPrefix.trim().toUpperCase();
        } else if (familyId) {
          payload.machine_family_id = Number(familyId);
        }
        payload.auto_generate_code = !codeManuallyEdited && (Boolean(payload.machine_family_id) || Boolean(payload.new_family_name));
        if (!payload.auto_generate_code || codeManuallyEdited || (suggestedCode && cleanCode !== suggestedCode)) {
          payload.machine_code = cleanCode;
        }
      } else {
        if (familyId) payload.machine_family_id = Number(familyId);
      }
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
      setNewFamilyName("");
      setNewFamilyPrefix("");
      setUseNewFamily(false);
      queryClient.invalidateQueries({ queryKey: ["machines"] });
      queryClient.invalidateQueries({ queryKey: ["machine-categories"] });
      queryClient.invalidateQueries({ queryKey: ["machine-families"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["planning"] });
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

  const deleteMut = useMutation({
    mutationFn: (target: { kind: "machine" | "category" | "family"; id: number }) => {
      if (target.kind === "machine") return apiFetch<any>(`/machines/${target.id}`, { method: "DELETE" });
      if (target.kind === "category") return apiFetch<any>(`/machines/categories/${target.id}`, { method: "DELETE" });
      return apiFetch<any>(`/machines/families/${target.id}`, { method: "DELETE" });
    },
    onSuccess: (res, vars) => {
      setDeleteErr(null);
      setDeleteTarget(null);
      const label =
        vars.kind === "machine"
          ? `Machine ${res.machine_code || ""} ${res.mode === "archived" ? "archived (history preserved)" : "deleted"}`
          : vars.kind === "category"
          ? `Category '${res.name || ""}' ${res.mode === "archived" ? "archived" : "deleted"}`
          : `Machine family '${res.name || ""}' deleted`;
      setFeedbackMsg(label);
      queryClient.invalidateQueries({ queryKey: ["machines"] });
      queryClient.invalidateQueries({ queryKey: ["machine-categories"] });
      queryClient.invalidateQueries({ queryKey: ["machine-families"] });
      queryClient.invalidateQueries({ queryKey: ["capacity-dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["machine-capacity"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["planning"] });
      queryClient.invalidateQueries({ queryKey: ["utilization"] });
      queryClient.invalidateQueries({ queryKey: ["reports-history"] });
    },
    onError: (e: any) => setDeleteErr(e?.message || "Failed to delete record"),
  });

  const openCreate = () => {
    setEditing(null);
    setCodeManuallyEdited(false);
    setNewFamilyName("");
    setNewFamilyPrefix("");
    if (families.length > 0) {
      const firstFam = families[0];
      setFamilyId(firstFam.id);
      setUseNewFamily(false);
      setSuggestedCode(firstFam.suggested_code);
      setCode(firstFam.suggested_code);
      setName(firstFam.suggested_name);
    } else {
      setFamilyId("");
      setUseNewFamily(false);
      setSuggestedCode("");
      setCode("");
      setName("");
    }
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
    setCodeManuallyEdited(true);
    setFamilyId(m.machine_family_id ?? "");
    setUseNewFamily(false);
    setNewFamilyName("");
    setNewFamilyPrefix("");
    setSuggestedCode("");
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
        <div className="flex flex-wrap items-center gap-2 sm:gap-3">
          <label className="flex items-center gap-1.5 text-xs">
            <input type="checkbox" checked={includeInactive} onChange={(e) => setIncludeInactive(e.target.checked)} />
            Show deactivated
          </label>
          <button
            type="button"
            onClick={() => setShowTaxonomy((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900"
          >
            <FolderCog className="h-3.5 w-3.5" /> Categories &amp; Families
          </button>
          <button
            type="button"
            onClick={openCreate}
            className="inline-flex items-center gap-1.5 rounded bg-navy-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-navy-700"
          >
            <Plus className="h-3.5 w-3.5" /> Add Machine
          </button>
        </div>
      </div>

      {feedbackMsg && (
        <div className="flex items-center justify-between rounded border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200">
          <span className="inline-flex items-center gap-1.5 font-medium">
            <CheckCircle2 className="h-4 w-4" /> {feedbackMsg}
          </span>
          <button type="button" onClick={() => setFeedbackMsg(null)} className="text-[11px] underline">Dismiss</button>
        </div>
      )}

      {showTaxonomy && (
        <div className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-3.5 text-xs dark:border-slate-800 dark:bg-slate-900 lg:grid-cols-2">
          <div>
            <h2 className="mb-2 font-bold">Machine Categories ({categories.length})</h2>
            {categories.length === 0 ? (
              <p className="text-slate-500">No categories created yet.</p>
            ) : (
              <div className="divide-y divide-slate-100 rounded border border-slate-200 dark:divide-slate-800 dark:border-slate-700">
                {categories.map((cat) => (
                  <div key={cat.id} className="flex items-center justify-between px-2.5 py-2">
                    <div>
                      <span className="font-semibold">{cat.name}</span>
                      <span className="ml-2 font-mono text-[10px] text-slate-500">{cat.code}</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setDeleteErr(null);
                        setDeleteTarget({
                          kind: "category",
                          id: cat.id,
                          label: cat.name,
                          consequences: "Unused categories are deleted permanently. Categories still assigned to active machines cannot be deleted until machines are reassigned.",
                        });
                      }}
                      className="rounded border border-red-200 p-1 text-red-600 hover:bg-red-50 dark:border-red-900/50 dark:hover:bg-red-950/40"
                      title={`Delete category ${cat.name}`}
                      aria-label={`Delete category ${cat.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div>
            <h2 className="mb-2 font-bold">Machine Families ({families.length})</h2>
            {families.length === 0 ? (
              <p className="text-slate-500">No machine families yet.</p>
            ) : (
              <div className="divide-y divide-slate-100 rounded border border-slate-200 dark:divide-slate-800 dark:border-slate-700">
                {families.map((fam) => (
                  <div key={fam.id} className="flex items-center justify-between px-2.5 py-2">
                    <div>
                      <span className="font-semibold">{fam.name}</span>
                      <span className="ml-2 font-mono text-[10px] text-slate-500">{fam.code_prefix} • {fam.machines_count} machine(s)</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setDeleteErr(null);
                        setDeleteTarget({
                          kind: "family",
                          id: fam.id,
                          label: `${fam.name} (${fam.code_prefix})`,
                          consequences: "Families with no remaining active machines are removed safely while preserving retired machine code history.",
                        });
                      }}
                      className="rounded border border-red-200 p-1 text-red-600 hover:bg-red-50 dark:border-red-900/50 dark:hover:bg-red-950/40"
                      title={`Delete family ${fam.name}`}
                      aria-label={`Delete family ${fam.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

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
                      onClick={() => openEdit(m)}
                      className="rounded border p-1 hover:bg-slate-100 dark:border-slate-700"
                      title="Edit"
                    >
                      <Edit2 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => toggleActiveMut.mutate(m)}
                      className="rounded border p-1 hover:bg-slate-100 dark:border-slate-700"
                      title={m.is_active ? "Deactivate" : "Reactivate"}
                    >
                      <Power className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setDeleteErr(null);
                        setDeleteTarget({
                          kind: "machine",
                          id: m.id,
                          label: `${m.machine_code} — ${m.machine_name}`,
                          consequences: "Machines with active/pending jobs cannot be deleted until jobs are reassigned or removed. Unused machines are permanently deleted; machines with historical machining hours are archived safely.",
                        });
                      }}
                      className="rounded border border-red-200 p-1 text-red-600 hover:bg-red-50 dark:border-red-900/50 dark:hover:bg-red-950/40"
                      title={`Delete ${m.machine_code}`}
                      aria-label={`Delete machine ${m.machine_code}`}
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

      <Modal open={modalOpen} onClose={() => setModalOpen(false)} title={editing ? `Edit ${editing.machine_code}` : "Add New Machine"}>
        <div className="space-y-3 text-xs">
          {formErr && <div className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{formErr}</div>}

          {!editing && (
            <div className="rounded border border-slate-200 bg-slate-50/70 p-2.5 dark:border-slate-700 dark:bg-slate-800/40">
              <div className="mb-1 flex items-center justify-between">
                <label htmlFor="machine-family-select" className="font-semibold">
                  Machine Type / Family
                </label>
                <button
                  type="button"
                  onClick={() => {
                    const nextUseNew = !useNewFamily;
                    setUseNewFamily(nextUseNew);
                    setCodeManuallyEdited(false);
                    if (nextUseNew) {
                      setFamilyId("");
                      setSuggestedCode("");
                      setCode("");
                      setName("");
                    } else if (families.length > 0) {
                      applyFamilySelection(families[0]);
                    }
                  }}
                  className="text-[11px] font-semibold text-navy-700 hover:underline dark:text-blue-400"
                >
                  {useNewFamily ? "Select Existing Machine Type" : "+ New Machine Type"}
                </button>
              </div>
              {useNewFamily ? (
                <div className="grid grid-cols-3 gap-2">
                  <input
                    aria-label="New machine type name"
                    value={newFamilyName}
                    onChange={(e) => applyNewFamilyPreview(e.target.value, newFamilyPrefix)}
                    placeholder="e.g., Okuma, SNK, Haas"
                    className="col-span-2 rounded border bg-white px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-900"
                  />
                  <input
                    aria-label="New machine type code prefix"
                    value={newFamilyPrefix}
                    onChange={(e) => {
                      const up = e.target.value.toUpperCase();
                      setNewFamilyPrefix(up);
                      applyNewFamilyPreview(newFamilyName, up);
                    }}
                    placeholder={derivePrefixPreview(newFamilyName) || "Prefix"}
                    className="rounded border bg-white px-2.5 py-1.5 font-mono uppercase dark:border-slate-700 dark:bg-slate-900"
                  />
                </div>
              ) : (
                <select
                  id="machine-family-select"
                  value={familyId}
                  onChange={(e) => {
                    const val = e.target.value;
                    if (!val) {
                      setFamilyId("");
                      setSuggestedCode("");
                      return;
                    }
                    const fam = families.find((f) => f.id === Number(val));
                    applyFamilySelection(fam);
                  }}
                  className="w-full rounded border bg-white px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
                >
                  {families.length === 0 ? (
                    <option value="">No existing machine types — click "+ New Machine Type" or enter code manually</option>
                  ) : (
                    <>
                      <option value="">Select machine type to auto-generate code...</option>
                      {families.map((f) => (
                        <option key={f.id} value={f.id}>
                          {f.name} ({f.code_prefix}) → Next: {f.suggested_code} — {f.suggested_name}
                        </option>
                      ))}
                    </>
                  )}
                </select>
              )}
            </div>
          )}

          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="mb-1 block font-semibold">Machine Code *</label>
              <input
                disabled={Boolean(editing)}
                value={code}
                onChange={(e) => {
                  setCode(e.target.value);
                  setCodeManuallyEdited(true);
                }}
                placeholder="e.g., CNC-01"
                className="w-full rounded border px-2.5 py-2 font-mono disabled:bg-slate-100 dark:border-slate-700 dark:bg-slate-800"
              />
            </div>
            <div className="col-span-2">
              <label className="mb-1 block font-semibold">Machine Name *</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Mazak VCN-530C"
                className="w-full rounded border px-2.5 py-2 dark:border-slate-700 dark:bg-slate-800"
              />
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
            <button type="button" disabled={saveMut.isPending} onClick={() => saveMut.mutate()} className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50">
              {saveMut.isPending ? "Saving..." : "Save Machine"}
            </button>
          </div>
        </div>
      </Modal>

      <DeleteConfirmModal
        open={Boolean(deleteTarget)}
        onClose={() => {
          setDeleteTarget(null);
          setDeleteErr(null);
        }}
        onConfirm={() => {
          if (deleteTarget) deleteMut.mutate({ kind: deleteTarget.kind, id: deleteTarget.id });
        }}
        entityType={
          deleteTarget?.kind === "category"
            ? "Machine Category"
            : deleteTarget?.kind === "family"
            ? "Machine Family"
            : "Machine"
        }
        entityLabel={deleteTarget?.label || ""}
        consequences={deleteTarget?.consequences}
        errorMessage={deleteErr}
        isPending={deleteMut.isPending}
      />
    </div>
  );
}

