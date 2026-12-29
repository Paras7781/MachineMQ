import React, { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, FolderPlus, Layers, Pencil, Search, Trash2, X } from "lucide-react";
import { apiFetch } from "../../services/api";
import { Modal } from "./Modal";

/**
 * Searchable multi-select checkbox dropdown with Select All for a Tool's Item Descriptions.
 */
function ItemDescriptionMultiSelect({
  id,
  options,
  selectedIds,
  onChange,
  disabled = false,
  disabledHint = "Select a Tool above first",
  loading = false,
  emptyText = "No item descriptions configured for this tool",
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const containerRef = useRef(null);
  const searchInputRef = useRef(null);
  const selectAllRef = useRef(null);

  useEffect(() => {
    const onDocClick = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
        setSearch("");
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  useEffect(() => {
    if (disabled && open) {
      setOpen(false);
      setSearch("");
    }
  }, [disabled, open]);

  useEffect(() => {
    if (open) searchInputRef.current?.focus();
  }, [open]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return options;
    return options.filter((o) => String(o.name || "").toLowerCase().includes(q));
  }, [options, search]);

  const selectedSet = useMemo(() => new Set(selectedIds.map(Number)), [selectedIds]);
  const selectedOptions = useMemo(
    () => options.filter((o) => selectedSet.has(Number(o.id))),
    [options, selectedSet]
  );

  const filteredIds = useMemo(() => filtered.map((o) => Number(o.id)), [filtered]);
  const matchedSelectedCount = useMemo(
    () => filteredIds.filter((fid) => selectedSet.has(fid)).length,
    [filteredIds, selectedSet]
  );
  const allFilteredSelected = filteredIds.length > 0 && matchedSelectedCount === filteredIds.length;
  const someFilteredSelected = matchedSelectedCount > 0 && !allFilteredSelected;

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someFilteredSelected;
    }
  }, [someFilteredSelected, open, filteredIds.length]);

  const toggleOne = (descId) => {
    const numId = Number(descId);
    if (selectedSet.has(numId)) {
      onChange(selectedIds.filter((x) => Number(x) !== numId));
    } else {
      onChange([...selectedIds, numId]);
    }
  };

  const toggleSelectAll = () => {
    if (filteredIds.length === 0) return;
    if (allFilteredSelected) {
      const drop = new Set(filteredIds);
      onChange(selectedIds.filter((x) => !drop.has(Number(x))));
    } else {
      const next = new Set(selectedIds.map(Number));
      filteredIds.forEach((fid) => next.add(fid));
      onChange(Array.from(next));
    }
  };

  const triggerLabel = useMemo(() => {
    if (disabled) return disabledHint;
    if (loading) return "Loading item descriptions...";
    if (selectedOptions.length === 0) return "Search and select item descriptions...";
    if (selectedOptions.length <= 2) {
      return selectedOptions.map((o) => o.name).join(", ");
    }
    return `${selectedOptions.length} descriptions selected (${selectedOptions
      .slice(0, 2)
      .map((o) => o.name)
      .join(", ")}, ...)`;
  }, [disabled, disabledHint, loading, selectedOptions]);

  const handleKeyDown = (e) => {
    if (e.key === "Escape" && open) {
      e.preventDefault();
      setOpen(false);
      setSearch("");
    }
  };

  return (
    <div ref={containerRef} className="relative" onKeyDown={handleKeyDown}>
      <button
        id={id}
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label="Select Items to Group"
        onClick={() => {
          if (!disabled) setOpen((prev) => !prev);
        }}
        className="flex w-full items-center justify-between gap-2 rounded border border-slate-300 bg-white px-2.5 py-2 text-left text-xs text-slate-900 focus:border-navy-700 focus:outline-none disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:disabled:bg-slate-800/50 dark:disabled:text-slate-400"
      >
        <span className={selectedOptions.length === 0 || disabled ? "truncate text-slate-500 dark:text-slate-400" : "truncate font-medium"}>
          {triggerLabel}
        </span>
        <ChevronDown className={`h-3.5 w-3.5 shrink-0 text-slate-500 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>

      {open && !disabled && (
        <div className="absolute z-40 mt-1 w-full rounded-md border border-slate-300 bg-white shadow-lg dark:border-slate-700 dark:bg-slate-900">
          <div className="flex items-center gap-1.5 border-b border-slate-200 px-2.5 py-1.5 dark:border-slate-700">
            <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <input
              ref={searchInputRef}
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search item descriptions..."
              aria-label="Search item descriptions to group"
              className="w-full bg-transparent text-xs text-slate-900 focus:outline-none dark:text-slate-100"
            />
            {search && (
              <button
                type="button"
                aria-label="Clear item description search"
                onClick={() => setSearch("")}
                className="text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>

          {filtered.length > 0 && (
            <label className="flex cursor-pointer items-center gap-2 border-b border-slate-100 bg-slate-50/80 px-2.5 py-2 text-[11px] font-semibold text-navy-900 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-800/70 dark:text-blue-300 dark:hover:bg-slate-800">
              <input
                ref={selectAllRef}
                type="checkbox"
                checked={allFilteredSelected}
                onChange={toggleSelectAll}
                aria-label={search.trim() ? `Select All matching (${filtered.length})` : `Select All (${filtered.length})`}
              />
              <span>
                {search.trim() ? `Select All matching (${filtered.length})` : `Select All (${filtered.length})`}
              </span>
            </label>
          )}

          <div
            role="listbox"
            aria-label="Group Item Description options"
            aria-multiselectable="true"
            className="max-h-52 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800"
          >
            {loading ? (
              <div className="px-3 py-2.5 text-[11px] text-slate-500">Loading item descriptions...</div>
            ) : filtered.length === 0 ? (
              <div className="px-3 py-2.5 text-[11px] text-slate-500">
                {options.length === 0 ? emptyText : "No matching item descriptions"}
              </div>
            ) : (
              filtered.map((opt) => {
                const optId = Number(opt.id);
                const checked = selectedSet.has(optId);
                return (
                  <label
                    key={optId}
                    role="option"
                    aria-selected={checked}
                    className={`flex cursor-pointer items-center gap-2 px-2.5 py-2 text-xs hover:bg-slate-50 dark:hover:bg-slate-800/70 ${
                      checked ? "bg-blue-50/60 dark:bg-blue-950/30" : ""
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleOne(optId)}
                    />
                    <span className="truncate font-medium text-slate-900 dark:text-slate-100">{opt.name}</span>
                  </label>
                );
              })
            )}
          </div>
        </div>
      )}

      {selectedOptions.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {selectedOptions.map((opt) => (
            <span
              key={opt.id}
              className="inline-flex items-center gap-1 rounded bg-blue-50 px-2 py-0.5 text-[11px] font-medium text-blue-900 dark:bg-blue-950/60 dark:text-blue-200"
            >
              <span>{opt.name}</span>
              <button
                type="button"
                aria-label={`Remove ${opt.name}`}
                onClick={() => toggleOne(opt.id)}
                className="text-blue-700 hover:text-blue-950 dark:text-blue-300 dark:hover:text-white"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * Manual organizational grouping section for a Job Order inside Capacity Checker.
 * - Selects catalog Item Descriptions for the chosen Tool (available BEFORE creating/scheduling jobs).
 * - Preserves existing job-level group memberships and historical data.
 * - Never auto-generates group names, creates jobs, assigns machines, or allocates hours.
 * - Removing a group NEVER deletes underlying jobs or catalog item descriptions.
 */
export function JobGroupingSection({
  jobOrder,
  selectedGroupId,
  onSelectGroupId,
  catalogTools = [],
  catalogToolId = "",
  toolsLoading = false,
}) {
  const queryClient = useQueryClient();
  const trimmedOrder = (jobOrder || "").trim();
  const [mode, setMode] = useState(null); // null | "create" | "edit"
  const [groupName, setGroupName] = useState("");
  const [checkedDescIds, setCheckedDescIds] = useState([]);
  const [editToolId, setEditToolId] = useState("");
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

  const activeGroup = useMemo(
    () => groups.find((g) => String(g.id) === String(selectedGroupId)) || null,
    [groups, selectedGroupId]
  );

  const effectiveToolId = mode === "edit" ? editToolId : String(catalogToolId || "");
  const effectiveTool = useMemo(
    () => catalogTools.find((t) => String(t.id) === String(effectiveToolId)) || null,
    [catalogTools, effectiveToolId]
  );
  const toolDescriptions = useMemo(
    () => (Array.isArray(effectiveTool?.descriptions) ? effectiveTool.descriptions : []),
    [effectiveTool]
  );

  // Clear incompatible selected descriptions when the Tool changes during Create mode
  const prevCreateToolRef = useRef(String(catalogToolId || ""));
  useEffect(() => {
    const curr = String(catalogToolId || "");
    if (mode === "create" && prevCreateToolRef.current !== curr) {
      setCheckedDescIds([]);
    }
    prevCreateToolRef.current = curr;
  }, [catalogToolId, mode]);

  useEffect(() => {
    if (selectedGroupId && !groups.some((g) => String(g.id) === String(selectedGroupId))) {
      onSelectGroupId("");
    }
  }, [groups, selectedGroupId, onSelectGroupId]);

  useEffect(() => {
    if (!trimmedOrder && mode) {
      setMode(null);
      setGroupName("");
      setCheckedDescIds([]);
      setEditToolId("");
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
          catalog_tool_id: effectiveToolId ? Number(effectiveToolId) : null,
          catalog_item_description_ids: checkedDescIds,
        }),
      }),
    onSuccess: (created) => {
      const descCount = created.descriptions_count ?? created.item_descriptions?.length ?? 0;
      setGroupErr(null);
      setGroupMsg(
        `Created manual group '${created.name}' with ${descCount} item description(s).`
      );
      queryClient.setQueryData(["tools-catalog-groups", trimmedOrder.toLowerCase()], (prev) => {
        const existing = Array.isArray(prev?.groups) ? prev.groups : [];
        if (existing.some((g) => String(g.id) === String(created.id))) return prev;
        return { groups: [...existing, created] };
      });
      onSelectGroupId(String(created.id));
      setMode(null);
      setGroupName("");
      setCheckedDescIds([]);
      setEditToolId("");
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
          catalog_tool_id: effectiveToolId ? Number(effectiveToolId) : null,
          catalog_item_description_ids: checkedDescIds,
        }),
      }),
    onSuccess: (updated) => {
      const descCount = updated.descriptions_count ?? updated.item_descriptions?.length ?? 0;
      setGroupErr(null);
      setGroupMsg(
        `Updated group '${updated.name}' (${descCount} item description(s), ${updated.members_count ?? 0} linked job(s)).`
      );
      queryClient.setQueryData(["tools-catalog-groups", trimmedOrder.toLowerCase()], (prev) => {
        const existing = Array.isArray(prev?.groups) ? prev.groups : [];
        return {
          groups: existing.map((g) => (String(g.id) === String(updated.id) ? updated : g)),
        };
      });
      setMode(null);
      setGroupName("");
      setCheckedDescIds([]);
      setEditToolId("");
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
      setGroupMsg(`Removed group '${res.name}'. All underlying jobs and item descriptions were preserved.`);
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

  const openCreate = () => {
    setGroupErr(null);
    setGroupMsg(null);
    setGroupName("");
    setCheckedDescIds([]);
    setEditToolId("");
    prevCreateToolRef.current = String(catalogToolId || "");
    setMode("create");
  };

  const openEdit = () => {
    if (!activeGroup) return;
    setGroupErr(null);
    setGroupMsg(null);
    setGroupName(activeGroup.name);
    const groupToolId = activeGroup.catalog_tool_id
      ? String(activeGroup.catalog_tool_id)
      : String(catalogToolId || "");
    setEditToolId(groupToolId);
    const existingIds = Array.isArray(activeGroup.item_description_ids)
      ? activeGroup.item_description_ids.map(Number)
      : [];
    setCheckedDescIds(existingIds);
    setMode("edit");
  };

  const formatGroupOption = (g) => {
    const descCount = g.descriptions_count ?? g.item_descriptions?.length ?? 0;
    const jobCount = g.members_count ?? g.members?.length ?? 0;
    const toolSuffix = g.catalog_tool_name ? ` [${g.catalog_tool_name}]` : "";
    return `${g.name}${toolSuffix} — ${descCount} item${descCount === 1 ? "" : "s"}, ${jobCount} job${jobCount === 1 ? "" : "s"}`;
  };

  return (
    <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs dark:border-slate-700 dark:bg-slate-800/40">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-slate-800 dark:text-slate-100">
          <Layers className="h-3.5 w-3.5 text-navy-700 dark:text-blue-400" />
          <span>Group (Optional Manual Organization)</span>
        </div>
        <span className="text-[11px] text-slate-500 dark:text-slate-400">
          Organizational metadata only — creating a group never creates jobs or schedules hours.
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
                    {formatGroupOption(g)}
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
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold text-navy-900 dark:text-blue-300">
                  {mode === "create"
                    ? `Create New Manual Group for ${trimmedOrder}`
                    : `Edit Group — ${activeGroup?.name}`}
                </div>
                {effectiveTool && (
                  <span className="rounded bg-blue-50 px-2 py-0.5 text-[10px] font-semibold text-blue-800 dark:bg-blue-950/60 dark:text-blue-300">
                    Tool: {effectiveTool.name}
                  </span>
                )}
              </div>

              <div>
                <label
                  htmlFor="group-item-descriptions-select"
                  className="mb-1.5 block font-semibold text-slate-700 dark:text-slate-200"
                >
                  A. Select Items to Group
                </label>
                <ItemDescriptionMultiSelect
                  id="group-item-descriptions-select"
                  options={toolDescriptions}
                  selectedIds={checkedDescIds}
                  onChange={setCheckedDescIds}
                  disabled={!effectiveToolId}
                  disabledHint="Select a Tool above first"
                  loading={toolsLoading}
                  emptyText={
                    effectiveTool
                      ? `No item descriptions under Tool "${effectiveTool.name}" yet`
                      : "Select a Tool above first"
                  }
                />
                {!effectiveToolId ? (
                  <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                    Select a Tool in the Tools dropdown above to choose its item descriptions.
                  </p>
                ) : (
                  <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                    Groups can be defined before creating or scheduling any jobs. Newly added Item Descriptions appear here automatically.
                  </p>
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
                    setCheckedDescIds([]);
                    setEditToolId("");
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
            <div className="space-y-2 rounded-md border border-slate-200 bg-white p-2.5 dark:border-slate-700 dark:bg-slate-900">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 font-bold text-navy-900 dark:text-blue-300">
                  <span>Group: {activeGroup.name}</span>
                  {activeGroup.catalog_tool_name && (
                    <span className="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-semibold text-blue-800 dark:bg-blue-950/60 dark:text-blue-300">
                      {activeGroup.catalog_tool_name}
                    </span>
                  )}
                  <span className="text-[10px] font-normal text-slate-500">
                    ({activeGroup.descriptions_count ?? activeGroup.item_descriptions?.length ?? 0} item
                    {(activeGroup.descriptions_count ?? activeGroup.item_descriptions?.length ?? 0) === 1 ? "" : "s"}
                    {" • "}
                    {activeGroup.members_count ?? activeGroup.members?.length ?? 0} linked job
                    {(activeGroup.members_count ?? activeGroup.members?.length ?? 0) === 1 ? "" : "s"})
                  </span>
                </div>
                <span className="text-[10px] text-slate-500">
                  Confirming a new job below attaches it to this group
                </span>
              </div>

              {/* Stored Catalog Item Descriptions */}
              {Array.isArray(activeGroup.item_descriptions) && activeGroup.item_descriptions.length > 0 ? (
                <div>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    Grouped Item Descriptions
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {activeGroup.item_descriptions.map((d) => (
                      <span
                        key={d.id}
                        className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-800 dark:bg-slate-800 dark:text-slate-200"
                      >
                        {d.name}
                      </span>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="text-[11px] text-slate-500">
                  No catalog item descriptions selected for this group yet.
                </div>
              )}

              {/* Preserved Historical / Confirmed Job-Level Memberships */}
              {Array.isArray(activeGroup.members) && activeGroup.members.length > 0 && (
                <div className="border-t border-slate-100 pt-2 dark:border-slate-800">
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    Linked Scheduled Jobs
                  </div>
                  <ul className="grid grid-cols-1 gap-1 sm:grid-cols-2">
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
                </div>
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
        subtitle="Underlying jobs, catalog item descriptions, and machining hours will NOT be deleted."
        maxWidthClass="max-w-sm"
      >
        <div className="space-y-3 text-xs">
          <p className="text-slate-600 dark:text-slate-300">
            Are you sure you want to remove group <strong>{activeGroup?.name}</strong> from Job Order{" "}
            <strong>{activeGroup?.job_order_no}</strong>? All{" "}
            <strong>{activeGroup?.descriptions_count ?? activeGroup?.item_descriptions?.length ?? 0}</strong> item description definition(s) and{" "}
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
