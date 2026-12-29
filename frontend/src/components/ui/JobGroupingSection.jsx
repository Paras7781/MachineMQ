import React, { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderPlus, Layers, Pencil, Trash2 } from "lucide-react";
import { apiFetch } from "../../services/api";
import { Modal } from "./Modal";

/**
 * Manual organizational grouping section for a Job Order inside Capacity Checker.
 * - Never auto-generates group names.
 * - Never auto-selects or auto-groups items.
 * - Never combines or recalculates machining hours.
 * - Removing a group NEVER deletes underlying jobs.
 */
export function JobGroupingSection({ jobOrder, selectedGroupId, onSelectGroupId }) {
  const queryClient = useQueryClient();
  const trimmedOrder = (jobOrder || "").trim();
  const [mode, setMode] = useState(null); // null | "create" | "edit"
  const [groupName, setGroupName] = useState("");
  const [checkedJobIds, setCheckedJobIds] = useState([]);
  const [groupErr, setGroupErr] = useState(null);
  const [groupMsg, setGroupMsg] = useState(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  const { data: groupsResp, isLoading: groupsLoading } = useQuery({
    queryKey: ["tools-catalog-groups", trimmedOrder.toLowerCase()],
    queryFn: () =>
      apiFetch(`/tools-catalog/groups?job_order=${encodeURIComponent(trimmedOrder)}`),
    enabled: Boolean(trimmedOrder),
  });
  const groups = useMemo(
    () => (Array.isArray(groupsResp?.groups) ? groupsResp.groups : []),
    [groupsResp]
  );

  const { data: eligibleResp, isLoading: itemsLoading } = useQuery({
    queryKey: ["tools-catalog-eligible-items", trimmedOrder.toLowerCase()],
    queryFn: () =>
      apiFetch(`/tools-catalog/eligible-items?job_order=${encodeURIComponent(trimmedOrder)}`),
    enabled: Boolean(trimmedOrder) && (mode === "create" || mode === "edit"),
  });
  const eligibleItems = useMemo(
    () => (Array.isArray(eligibleResp?.items) ? eligibleResp.items : []),
    [eligibleResp]
  );

  const activeGroup = useMemo(
    () => groups.find((g) => String(g.id) === String(selectedGroupId)) || null,
    [groups, selectedGroupId]
  );

  useEffect(() => {
    if (selectedGroupId && !groups.some((g) => String(g.id) === String(selectedGroupId))) {
      onSelectGroupId("");
    }
  }, [groups, selectedGroupId, onSelectGroupId]);

  useEffect(() => {
    if (!trimmedOrder && mode) {
      setMode(null);
      setGroupName("");
      setCheckedJobIds([]);
      setGroupErr(null);
    }
  }, [trimmedOrder, mode]);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["tools-catalog-groups"] });
    queryClient.invalidateQueries({ queryKey: ["tools-catalog-eligible-items"] });
  };

  const createGroupMut = useMutation({
    mutationFn: () =>
      apiFetch("/tools-catalog/groups", {
        method: "POST",
        body: JSON.stringify({
          job_order_no: trimmedOrder,
          name: groupName.trim(),
          job_ids: checkedJobIds,
        }),
      }),
    onSuccess: (created) => {
      setGroupErr(null);
      setGroupMsg(`Created manual group '${created.name}' with ${created.members_count} item(s).`);
      queryClient.setQueryData(["tools-catalog-groups", trimmedOrder.toLowerCase()], (prev) => {
        const existing = Array.isArray(prev?.groups) ? prev.groups : [];
        if (existing.some((g) => String(g.id) === String(created.id))) return prev;
        return { groups: [...existing, created] };
      });
      onSelectGroupId(String(created.id));
      setMode(null);
      setGroupName("");
      setCheckedJobIds([]);
      invalidate();
    },
    onError: (e) => setGroupErr(e?.message || "Could not create group."),
  });

  const updateGroupMut = useMutation({
    mutationFn: () =>
      apiFetch(`/tools-catalog/groups/${activeGroup.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: groupName.trim(),
          job_ids: checkedJobIds,
        }),
      }),
    onSuccess: (updated) => {
      setGroupErr(null);
      setGroupMsg(`Updated group '${updated.name}' (${updated.members_count} item(s)).`);
      queryClient.setQueryData(["tools-catalog-groups", trimmedOrder.toLowerCase()], (prev) => {
        const existing = Array.isArray(prev?.groups) ? prev.groups : [];
        return {
          groups: existing.map((g) => (String(g.id) === String(updated.id) ? updated : g)),
        };
      });
      setMode(null);
      setGroupName("");
      setCheckedJobIds([]);
      invalidate();
    },
    onError: (e) => setGroupErr(e?.message || "Could not update group."),
  });

  const deleteGroupMut = useMutation({
    mutationFn: () =>
      apiFetch(`/tools-catalog/groups/${activeGroup.id}`, {
        method: "DELETE",
      }),
    onSuccess: (res) => {
      setConfirmDeleteOpen(false);
      setGroupErr(null);
      setGroupMsg(`Removed group '${res.name}'. All underlying jobs were preserved.`);
      queryClient.setQueryData(["tools-catalog-groups", trimmedOrder.toLowerCase()], (prev) => {
        const existing = Array.isArray(prev?.groups) ? prev.groups : [];
        return {
          groups: existing.filter((g) => String(g.id) !== String(res.group_id)),
        };
      });
      onSelectGroupId("");
      setMode(null);
      invalidate();
    },
    onError: (e) => {
      setConfirmDeleteOpen(false);
      setGroupErr(e?.message || "Could not remove group.");
    },
  });

  const toggleJob = (jid) => {
    setCheckedJobIds((prev) =>
      prev.includes(jid) ? prev.filter((x) => x !== jid) : [...prev, jid]
    );
  };

  const openCreate = () => {
    setGroupErr(null);
    setGroupMsg(null);
    setGroupName("");
    setCheckedJobIds([]);
    setMode("create");
  };

  const openEdit = () => {
    if (!activeGroup) return;
    setGroupErr(null);
    setGroupMsg(null);
    setGroupName(activeGroup.name);
    setCheckedJobIds([...(activeGroup.job_ids || [])]);
    setMode("edit");
  };

  return (
    <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs dark:border-slate-700 dark:bg-slate-800/40">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-slate-800 dark:text-slate-100">
          <Layers className="h-3.5 w-3.5 text-navy-700 dark:text-blue-400" />
          <span>Group (Optional Manual Organization)</span>
        </div>
        <span className="text-[11px] text-slate-500 dark:text-slate-400">
          Organizational metadata only — machining hours are not combined or recalculated.
        </span>
      </div>

      {!trimmedOrder ? (
        <p className="mt-2 text-[11px] text-slate-500 dark:text-slate-400">
          Enter a Job Order above to select, create, edit, or remove manual groups for that order.
        </p>
      ) : (
        <div className="mt-2.5 space-y-2.5">
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-[220px] flex-1">
              <label
                htmlFor="checker-existing-group"
                className="mb-1 block text-[11px] font-semibold text-slate-700 dark:text-slate-300"
              >
                Select Existing Group ({trimmedOrder})
              </label>
              <select
                id="checker-existing-group"
                aria-label="Select Existing Group"
                value={selectedGroupId}
                onChange={(e) => {
                  onSelectGroupId(e.target.value);
                  setMode(null);
                  setGroupErr(null);
                }}
                disabled={groupsLoading}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
              >
                <option value="">
                  {groupsLoading
                    ? "Loading groups..."
                    : groups.length
                    ? "None (leave ungrouped)"
                    : "No groups created for this Job Order yet"}
                </option>
                {groups.map((g) => (
                  <option key={g.id} value={String(g.id)}>
                    {g.name} ({g.members_count} item{g.members_count === 1 ? "" : "s"})
                  </option>
                ))}
              </select>
            </div>

            <button
              type="button"
              onClick={openCreate}
              className="inline-flex items-center gap-1 rounded border border-navy-700 bg-white px-3 py-2 font-semibold text-navy-800 hover:bg-blue-50 dark:border-blue-500 dark:bg-slate-900 dark:text-blue-300 dark:hover:bg-slate-800"
            >
              <FolderPlus className="h-3.5 w-3.5" /> Create New Group
            </button>

            <button
              type="button"
              disabled={!activeGroup}
              onClick={openEdit}
              className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-3 py-2 font-semibold text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <Pencil className="h-3.5 w-3.5" /> Edit Group
            </button>

            <button
              type="button"
              disabled={!activeGroup}
              onClick={() => setConfirmDeleteOpen(true)}
              className="inline-flex items-center gap-1 rounded border border-red-300 bg-white px-3 py-2 font-semibold text-red-700 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-red-800 dark:bg-slate-900 dark:text-red-400 dark:hover:bg-red-950/40"
            >
              <Trash2 className="h-3.5 w-3.5" /> Remove Group
            </button>
          </div>

          {groupErr && (
            <div className="rounded border border-red-300 bg-red-50 px-2.5 py-1.5 text-[11px] text-red-800 dark:border-red-800 dark:bg-red-950/50 dark:text-red-200">
              {groupErr}
            </div>
          )}
          {groupMsg && (
            <div className="rounded border border-emerald-300 bg-emerald-50 px-2.5 py-1.5 text-[11px] text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200">
              {groupMsg}
            </div>
          )}

          {/* Create / Edit Group Inline Form */}
          {mode && (
            <div className="space-y-3 rounded-md border border-slate-300 bg-white p-3 dark:border-slate-700 dark:bg-slate-900">
              <div className="font-bold text-navy-900 dark:text-blue-300">
                {mode === "create"
                  ? `Create New Manual Group for ${trimmedOrder}`
                  : `Edit Group — ${activeGroup?.name}`}
              </div>

              <div>
                <div className="mb-1.5 font-semibold text-slate-700 dark:text-slate-200">
                  A. Select Items to Group
                </div>
                {itemsLoading ? (
                  <div className="text-[11px] text-slate-500">Loading eligible job items...</div>
                ) : eligibleItems.length === 0 ? (
                  <div className="rounded border border-dashed border-slate-300 px-3 py-2 text-[11px] text-slate-500 dark:border-slate-700">
                    No saved job items found for Job Order &ldquo;{trimmedOrder}&rdquo; yet. You can create this empty group now and add jobs to it when confirming scheduling.
                  </div>
                ) : (
                  <div className="max-h-48 divide-y divide-slate-100 overflow-y-auto rounded border border-slate-200 dark:divide-slate-800 dark:border-slate-700">
                    {eligibleItems.map((item) => {
                      const checked = checkedJobIds.includes(item.job_id);
                      return (
                        <label
                          key={item.job_id}
                          className="flex cursor-pointer items-start gap-2.5 px-2.5 py-2 hover:bg-slate-50 dark:hover:bg-slate-800/60"
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleJob(item.job_id)}
                            className="mt-0.5"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5 font-semibold text-slate-900 dark:text-slate-100">
                              <span>
                                {item.catalog_item_description_name || item.tool_name}
                              </span>
                              <span className="font-mono text-[10px] font-normal text-slate-500">
                                ({item.job_number} · ID #{item.job_id})
                              </span>
                              {item.catalog_tool_name && (
                                <span className="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-medium text-blue-800 dark:bg-blue-950/60 dark:text-blue-300">
                                  {item.catalog_tool_name}
                                </span>
                              )}
                            </div>
                            <div className="text-[10px] text-slate-500">
                              {item.required_hours}h · {item.status}
                              {item.assigned_machine_code ? ` · ${item.assigned_machine_code}` : ""}
                              {item.groups?.length
                                ? ` · Currently in: ${item.groups.map((g) => g.name).join(", ")}`
                                : ""}
                            </div>
                          </div>
                        </label>
                      );
                    })}
                  </div>
                )}
              </div>

              <div>
                <label
                  htmlFor="manual-group-name-input"
                  className="mb-1 block font-semibold text-slate-700 dark:text-slate-200"
                >
                  B. Group Name *
                </label>
                <input
                  id="manual-group-name-input"
                  value={groupName}
                  onChange={(e) => {
                    setGroupName(e.target.value);
                    if (groupErr) setGroupErr(null);
                  }}
                  placeholder="Enter group name manually (e.g., A1, A2, A3)"
                  maxLength={120}
                  className="w-full rounded border border-slate-300 bg-white px-2.5 py-2 text-xs text-slate-900 focus:border-navy-700 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                />
              </div>

              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setMode(null);
                    setGroupName("");
                    setCheckedJobIds([]);
                    setGroupErr(null);
                  }}
                  className="rounded border border-slate-300 px-3 py-1.5 font-medium hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={
                    !groupName.trim() || createGroupMut.isPending || updateGroupMut.isPending
                  }
                  onClick={() => {
                    if (!groupName.trim()) {
                      setGroupErr("Enter a group name.");
                      return;
                    }
                    if (mode === "create") createGroupMut.mutate();
                    else updateGroupMut.mutate();
                  }}
                  className="rounded bg-navy-800 px-3.5 py-1.5 font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
                >
                  {mode === "create" ? "Create Group" : "Save Group"}
                </button>
              </div>
            </div>
          )}

          {/* Selected Group Display */}
          {activeGroup && !mode && (
            <div className="rounded-md border border-slate-200 bg-white p-2.5 dark:border-slate-700 dark:bg-slate-900">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold text-navy-900 dark:text-blue-300">
                  Group: {activeGroup.name}
                  <span className="ml-2 text-[10px] font-normal text-slate-500">
                    ({activeGroup.members_count} item{activeGroup.members_count === 1 ? "" : "s"})
                  </span>
                </div>
                <span className="text-[10px] text-slate-500">
                  Confirming a new job below attaches it to this group
                </span>
              </div>
              {activeGroup.members.length === 0 ? (
                <div className="mt-1.5 text-[11px] text-slate-500">
                  No job items assigned to this group yet.
                </div>
              ) : (
                <ul className="mt-1.5 grid grid-cols-1 gap-1 sm:grid-cols-2">
                  {activeGroup.members.map((m) => (
                    <li
                      key={m.membership_id}
                      className="flex items-center justify-between rounded bg-slate-50 px-2 py-1 text-[11px] dark:bg-slate-800"
                    >
                      <span className="truncate font-medium">
                        {m.catalog_item_description_name || m.tool_name}
                        <span className="ml-1 font-mono text-[10px] text-slate-500">
                          ({m.job_number})
                        </span>
                      </span>
                      <span className="ml-2 shrink-0 tabular-nums text-slate-500">
                        {m.required_hours}h
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      {/* Confirmation Dialog for Group Removal */}
      <Modal
        open={confirmDeleteOpen && Boolean(activeGroup)}
        onClose={() => setConfirmDeleteOpen(false)}
        title={`Remove Group — ${activeGroup?.name}`}
        subtitle="Underlying jobs and machining hours will NOT be deleted."
        maxWidthClass="max-w-sm"
      >
        <div className="space-y-3 text-xs">
          <p className="text-slate-600 dark:text-slate-300">
            Are you sure you want to remove group <strong>{activeGroup?.name}</strong> from Job Order{" "}
            <strong>{activeGroup?.job_order_no}</strong>? All{" "}
            <strong>{activeGroup?.members_count ?? 0}</strong> linked job record(s) will remain intact.
          </p>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setConfirmDeleteOpen(false)}
              className="rounded border border-slate-300 px-3 py-1.5 dark:border-slate-600"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={deleteGroupMut.isPending}
              onClick={() => deleteGroupMut.mutate()}
              className="rounded bg-red-700 px-3.5 py-1.5 font-semibold text-white hover:bg-red-800 disabled:opacity-50"
            >
              Remove Group
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
