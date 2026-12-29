import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Loader2, Plus, Search, X } from "lucide-react";

/**
 * Searchable dropdown with explicit manual entry ("+ Add New ..."),
 * keyboard navigation, loading/disabled states, and light/dark Tailwind styling.
 */
export function NestedClassificationSelect({
  id,
  label,
  addLabel,
  value,
  onChange,
  options,
  disabled = false,
  disabledHint = "Select parent first",
  loading = false,
  placeholder = "Optional — select...",
  emptyText = "No matching entries",
  onAddNew,
  adding = false,
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [addMode, setAddMode] = useState(false);
  const [draftName, setDraftName] = useState("");
  const [addError, setAddError] = useState(null);
  const containerRef = useRef(null);
  const searchInputRef = useRef(null);
  const addInputRef = useRef(null);

  useEffect(() => {
    const onDocClick = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
        setAddMode(false);
        setAddError(null);
        setDraftName("");
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  useEffect(() => {
    if (disabled && open) {
      setOpen(false);
      setAddMode(false);
      setAddError(null);
      setDraftName("");
    }
  }, [disabled, open]);

  useEffect(() => {
    if (open && !addMode) searchInputRef.current?.focus();
    else if (open && addMode) addInputRef.current?.focus();
  }, [open, addMode]);

  const selected = useMemo(
    () => options.find((o) => String(o.value) === String(value)) || null,
    [options, value]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return options;
    return options.filter((o) => String(o.label || "").toLowerCase().includes(q));
  }, [options, search]);

  useEffect(() => {
    setActiveIndex(0);
  }, [search, open]);

  const handleClose = () => {
    setOpen(false);
    setSearch("");
    setAddMode(false);
    setAddError(null);
    setDraftName("");
  };

  const handleSelect = (optValue) => {
    onChange(String(optValue));
    handleClose();
  };

  const handleSaveNew = async () => {
    const cleaned = draftName.trim().replace(/\s+/g, " ");
    if (!cleaned) {
      setAddError(`Enter a ${label.toLowerCase()} name before saving.`);
      return;
    }
    if (cleaned.length > 120) {
      setAddError("Name must be 120 characters or fewer.");
      return;
    }
    setAddError(null);
    try {
      const created = await onAddNew(cleaned);
      if (created && created.id !== undefined) {
        onChange(String(created.id));
      }
      handleClose();
    } catch (err) {
      setAddError(err?.message || `Could not save ${label.toLowerCase()}.`);
    }
  };

  const handleKeyDown = (e) => {
    if (disabled) return;
    if (!open) {
      if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      if (addMode) {
        setAddMode(false);
        setAddError(null);
        setDraftName("");
      } else {
        handleClose();
      }
      return;
    }
    if (addMode) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((idx) => (filtered.length ? (idx + 1) % filtered.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((idx) =>
        filtered.length ? (idx - 1 + filtered.length) % filtered.length : 0
      );
    } else if (e.key === "Enter" && filtered[activeIndex]) {
      e.preventDefault();
      handleSelect(filtered[activeIndex].value);
    }
  };

  return (
    <div ref={containerRef} className="relative" onKeyDown={handleKeyDown}>
      <div className="mb-1 flex items-center justify-between gap-2">
        <label htmlFor={id} className="block font-semibold text-slate-800 dark:text-slate-200">
          {label}
        </label>
        {onAddNew && !disabled && (
          <button
            type="button"
            onClick={() => {
              setOpen(true);
              setAddMode(true);
              setAddError(null);
              setDraftName(search.trim());
            }}
            className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-navy-700 hover:text-navy-900 hover:underline dark:text-blue-400 dark:hover:text-blue-300"
          >
            <Plus className="h-3 w-3" /> {addLabel}
          </button>
        )}
      </div>

      <div className="relative flex items-center">
        <button
          id={id}
          type="button"
          aria-label={label}
          aria-expanded={open}
          disabled={disabled}
          onClick={() => {
            if (disabled) return;
            setOpen((v) => !v);
            setSearch("");
            setAddMode(false);
            setAddError(null);
          }}
          className={`flex w-full items-center justify-between gap-2 rounded border px-2.5 py-2 text-left text-xs focus:outline-none ${
            disabled
              ? "cursor-not-allowed border-slate-200 bg-slate-100 text-slate-400 dark:border-slate-800 dark:bg-slate-800/40 dark:text-slate-500"
              : "border-slate-300 bg-white text-slate-900 hover:border-slate-400 focus:border-navy-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          }`}
        >
          <span className={`truncate ${selected ? "font-medium" : "text-slate-500 dark:text-slate-400"}`}>
            {loading
              ? "Loading..."
              : disabled
              ? disabledHint
              : selected
              ? selected.label
              : placeholder}
          </span>
          <span className="flex shrink-0 items-center gap-1">
            {loading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-400" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
            )}
          </span>
        </button>

        {selected && !disabled && (
          <button
            type="button"
            aria-label={`Clear ${label}`}
            onClick={(e) => {
              e.stopPropagation();
              onChange("");
            }}
            className="absolute right-7 rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-700 dark:hover:text-slate-200"
          >
            <X className="h-3 w-3" />
          </button>
        )}
      </div>

      {open && !disabled && (
        <div
          role="listbox"
          aria-label={`${label} options`}
          className="absolute left-0 right-0 z-40 mt-1 rounded-md border border-slate-300 bg-white shadow-lg dark:border-slate-700 dark:bg-slate-900"
        >
          {!addMode ? (
            <>
              <div className="flex items-center gap-1.5 border-b border-slate-200 px-2 py-1.5 dark:border-slate-700">
                <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                <input
                  ref={searchInputRef}
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder={`Search ${label.toLowerCase()}...`}
                  className="w-full bg-transparent text-xs text-slate-900 focus:outline-none dark:text-slate-100"
                />
                {search && (
                  <button type="button" onClick={() => setSearch("")} aria-label="Clear search">
                    <X className="h-3 w-3 text-slate-400" />
                  </button>
                )}
              </div>

              <div className="max-h-52 overflow-y-auto py-1">
                {loading ? (
                  <div className="flex items-center gap-2 px-3 py-2 text-[11px] text-slate-500">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading options...
                  </div>
                ) : filtered.length === 0 ? (
                  <div className="px-3 py-2 text-[11px] text-slate-500">{emptyText}</div>
                ) : (
                  filtered.map((opt, idx) => {
                    const isSel = String(opt.value) === String(value);
                    const isAct = idx === activeIndex;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        role="option"
                        aria-selected={isSel}
                        onMouseEnter={() => setActiveIndex(idx)}
                        onClick={() => handleSelect(opt.value)}
                        className={`flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs ${
                          isSel
                            ? "bg-blue-50 font-semibold text-navy-900 dark:bg-navy-900/60 dark:text-blue-300"
                            : isAct
                            ? "bg-slate-100 dark:bg-slate-800"
                            : "hover:bg-slate-100 dark:hover:bg-slate-800"
                        }`}
                      >
                        <span className="truncate">{opt.label}</span>
                        {isSel && (
                          <Check className="h-3.5 w-3.5 shrink-0 text-navy-700 dark:text-blue-400" />
                        )}
                      </button>
                    );
                  })
                )}
              </div>

              {onAddNew && (
                <div className="border-t border-slate-200 p-1.5 dark:border-slate-700">
                  <button
                    type="button"
                    onClick={() => {
                      setAddMode(true);
                      setAddError(null);
                      setDraftName(search.trim());
                    }}
                    className="flex w-full items-center gap-1.5 rounded px-2 py-1.5 text-xs font-semibold text-navy-800 hover:bg-blue-50 dark:text-blue-400 dark:hover:bg-slate-800"
                  >
                    <Plus className="h-3.5 w-3.5" /> {addLabel}
                  </button>
                </div>
              )}
            </>
          ) : (
            <div className="space-y-2 p-2.5">
              <div className="text-[11px] font-bold text-slate-700 dark:text-slate-200">
                {addLabel}
              </div>
              <input
                ref={addInputRef}
                value={draftName}
                onChange={(e) => {
                  setDraftName(e.target.value);
                  if (addError) setAddError(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handleSaveNew();
                  }
                }}
                placeholder={`Enter ${label.toLowerCase()} name`}
                maxLength={120}
                disabled={adding}
                className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-navy-700 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
              {addError && (
                <div className="rounded border border-red-300 bg-red-50 px-2 py-1 text-[11px] text-red-700 dark:border-red-800 dark:bg-red-950/50 dark:text-red-300">
                  {addError}
                </div>
              )}
              <div className="flex justify-end gap-1.5">
                <button
                  type="button"
                  disabled={adding}
                  onClick={() => {
                    setAddMode(false);
                    setAddError(null);
                    setDraftName("");
                  }}
                  className="rounded border border-slate-300 px-2.5 py-1 text-[11px] font-medium hover:bg-slate-50 dark:border-slate-600 dark:hover:bg-slate-800"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={adding}
                  onClick={handleSaveNew}
                  className="inline-flex items-center gap-1 rounded bg-navy-800 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
                >
                  {adding && <Loader2 className="h-3 w-3 animate-spin" />}
                  Save
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
