import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List

from sync_client.config import SyncConfig, save_config, set_windows_autostart
from sync_client.sync_engine import SyncEngine

_STATE_META: Dict[str, tuple[str, str, str]] = {
    "SYNCED": ("Up to Date", "#0f766e", "#f0fdfa"),
    "SYNCING": ("Syncing...", "#1d4ed8", "#eff6ff"),
    "EXCEL_LOCKED": ("Waiting on Excel", "#b45309", "#fffbeb"),
    "PARTIAL_ERROR": ("Action Needed — Check Failed Rows", "#b91c1c", "#fef2f2"),
    "VALIDATION_ERROR": ("Action Needed — Check Failed Rows", "#b91c1c", "#fef2f2"),
    "CONFLICT": ("Conflict Detected", "#c2410c", "#fff7ed"),
    "OFFLINE_QUEUED": ("Offline — Changes Saved Locally", "#475569", "#f8fafc"),
    "OFFLINE": ("Offline — Waiting for Connection", "#475569", "#f8fafc"),
    "RETRYING": ("Reconnecting...", "#1d4ed8", "#eff6ff"),
    "RATE_LIMITED": ("Waiting — Server Busy (Backing Off)", "#b45309", "#fffbeb"),
    "PAUSED": ("Sync Paused", "#475569", "#f1f5f9"),
    "UNCONFIGURED": ("Setup Required", "#b91c1c", "#fef2f2"),
    "ERROR": ("Sync Error", "#b91c1c", "#fef2f2"),
    "IDLE": ("Ready", "#334155", "#f8fafc"),
    "CONFIGURED": ("Settings Saved — Starting Sync", "#1d4ed8", "#eff6ff"),
}


class SyncControlWindow:
    def __init__(self, root: tk.Tk, engine: SyncEngine, on_quit) -> None:
        self.root = root
        self.engine = engine
        self.on_quit = on_quit

        self.root.title("MachinaIQ Sync")
        self.root.geometry("680x540")
        self.root.minsize(600, 460)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)

        cfg = engine.config
        self.server_var = tk.StringVar(value=cfg.server_url)
        self.token_var = tk.StringVar(value=cfg.sync_token)
        self.file_var = tk.StringVar(value=cfg.workbook_path)
        self.interval_var = tk.IntVar(value=cfg.sync_interval_seconds)
        self.autostart_var = tk.BooleanVar(value=cfg.start_with_windows)
        self.show_token_var = tk.BooleanVar(value=False)

        self.headline_var = tk.StringVar(value="Ready")
        self.subline_var = tk.StringVar(value="Press Ctrl+S in Excel or edit jobs on the website to sync.")
        self.last_sync_var = tk.StringVar(value=f"Last Synced: {engine.status_snapshot.get('last_sync_at', 'Never')}")
        self.pending_var = tk.StringVar(value="Pending: 0")
        self.conflicts_cnt_var = tk.StringVar(value="Conflicts: 0")
        self.failed_cnt_var = tk.StringVar(value="Failed Rows: 0")
        self.pause_btn_text = tk.StringVar(value="Resume Sync" if cfg.paused else "Pause Sync")

        self._build_ui()
        self.apply_status_snapshot(engine.status_snapshot)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        # Header + Status Banner
        hdr = ttk.Frame(outer)
        hdr.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(hdr, text="MachinaIQ Excel Synchronizer", font=("Segoe UI", 13, "bold")).pack(side=tk.LEFT)
        ttk.Label(hdr, textvariable=self.last_sync_var, foreground="#475569", font=("Segoe UI", 9)).pack(side=tk.RIGHT)

        self.banner_frame = tk.Frame(outer, bg="#f8fafc", highlightbackground="#cbd5e1", highlightthickness=1, padx=12, pady=10)
        self.banner_frame.pack(fill=tk.X, pady=(0, 8))
        self.headline_lbl = tk.Label(
            self.banner_frame, textvariable=self.headline_var, bg="#f8fafc", fg="#0f766e", font=("Segoe UI", 11, "bold"), anchor="w"
        )
        self.headline_lbl.pack(fill=tk.X)
        self.subline_lbl = tk.Label(
            self.banner_frame, textvariable=self.subline_var, bg="#f8fafc", fg="#334155", font=("Segoe UI", 9), anchor="w", justify=tk.LEFT, wraplength=610
        )
        self.subline_lbl.pack(fill=tk.X, pady=(2, 0))

        # Counters Row
        stats = ttk.Frame(outer)
        stats.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(stats, textvariable=self.pending_var, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Label(stats, textvariable=self.conflicts_cnt_var, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Label(stats, textvariable=self.failed_cnt_var, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)

        # Quick Actions
        actions = ttk.Frame(outer)
        actions.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(actions, text="Sync Now", command=self._sync_now).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(actions, textvariable=self.pause_btn_text, command=self._toggle_pause).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(actions, text="Open Schedule File", command=self._open_file).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(actions, text="Hide to Tray", command=self.hide).pack(side=tk.RIGHT)

        # Clean 2-tab Notebook: Status Details vs Connection Settings
        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        tab_status = ttk.Frame(self.notebook, padding=10)
        tab_settings = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab_status, text="Sync Activity & Issues")
        self.notebook.add(tab_settings, text="Connection Settings")

        # Auto-select Connection Settings if unconfigured
        cfg = self.engine.config
        if not cfg.server_url or not cfg.sync_token or not cfg.workbook_path:
            self.notebook.select(tab_settings)

        # Tab 1: Activity & Issues
        ttk.Label(tab_status, text="Failed Rows, Conflicts & Sync Messages:", font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 4))
        self.log_text = tk.Text(tab_status, height=11, wrap="word", state="disabled", font=("Segoe UI", 9), relief=tk.SOLID, borderwidth=1)
        self.log_text.pack(fill=tk.BOTH, expand=True)

        issue_actions = ttk.Frame(tab_status)
        issue_actions.pack(fill=tk.X, pady=(8, 0))
        self.delete_btn = ttk.Button(
            issue_actions, text="Confirm Removed Jobs on Website", command=self._confirm_missing_delete, state="disabled"
        )
        self.delete_btn.pack(side=tk.LEFT)
        ttk.Label(issue_actions, text="Closing window keeps sync running in tray", foreground="#64748b", font=("Segoe UI", 8)).pack(side=tk.RIGHT)

        # Tab 2: Connection Settings
        pad = {"padx": 6, "pady": 6}
        ttk.Label(tab_settings, text="Website URL:").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(tab_settings, textvariable=self.server_var, width=50).grid(row=0, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Label(tab_settings, text="Sync Token:").grid(row=1, column=0, sticky="w", **pad)
        self.token_entry = ttk.Entry(tab_settings, textvariable=self.token_var, width=42, show="*")
        self.token_entry.grid(row=1, column=1, sticky="ew", **pad)
        ttk.Checkbutton(tab_settings, text="Show", variable=self.show_token_var, command=self._toggle_token_vis).grid(row=1, column=2, sticky="w", **pad)

        ttk.Label(tab_settings, text="Excel / CSV File:").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(tab_settings, textvariable=self.file_var, width=42).grid(row=2, column=1, sticky="ew", **pad)
        ttk.Button(tab_settings, text="Browse...", command=self._browse_file).grid(row=2, column=2, sticky="ew", **pad)

        ttk.Label(tab_settings, text="Check Every (sec):").grid(row=3, column=0, sticky="w", **pad)
        ttk.Spinbox(tab_settings, from_=5, to=3600, textvariable=self.interval_var, width=10).grid(row=3, column=1, sticky="w", **pad)
        ttk.Checkbutton(tab_settings, text="Start automatically with Windows", variable=self.autostart_var).grid(row=4, column=1, columnspan=2, sticky="w", **pad)

        cfg_btns = ttk.Frame(tab_settings)
        cfg_btns.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(14, 0))
        ttk.Button(cfg_btns, text="Save Settings", command=self._save).pack(side=tk.LEFT)
        ttk.Button(cfg_btns, text="Quit Synchronizer Completely", command=self.on_quit).pack(side=tk.RIGHT)

        tab_settings.columnconfigure(1, weight=1)

    def _toggle_token_vis(self) -> None:
        self.token_entry.configure(show="" if self.show_token_var.get() else "*")

    def _browse_file(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Select Master Schedule Workbook",
            filetypes=[("Excel or CSV Schedule", "*.xlsx *.csv"), ("Excel Workbook", "*.xlsx"), ("CSV File", "*.csv")],
        )
        if chosen:
            self.file_var.set(chosen)

    def _open_file(self) -> None:
        raw = self.file_var.get().strip() or self.engine.config.workbook_path
        if not raw or not Path(raw).exists():
            messagebox.showwarning("File Not Found", "Please select an existing Excel (.xlsx) or CSV file first.")
            return
        try:
            os.startfile(raw)
        except Exception as exc:
            messagebox.showerror("Open File Failed", str(exc))

    def _build_config(self, paused: bool) -> SyncConfig:
        return SyncConfig(
            server_url=self.server_var.get(),
            sync_token=self.token_var.get(),
            workbook_path=self.file_var.get(),
            sync_interval_seconds=int(self.interval_var.get() or 15),
            paused=paused,
            start_with_windows=bool(self.autostart_var.get()),
        )

    def _save(self) -> None:
        cfg = self._build_config(paused=self.engine.config.paused)
        save_config(cfg)
        set_windows_autostart(cfg.start_with_windows)
        self.engine.update_config(cfg)
        self.notebook.select(0)
        messagebox.showinfo("Saved", "Settings saved. Background sync will continue in the system tray.")

    def _sync_now(self) -> None:
        cfg = self._build_config(paused=self.engine.config.paused)
        save_config(cfg)
        self.engine.update_config(cfg)
        threading.Thread(target=lambda: self.engine.sync_once(force=True), daemon=True).start()

    def _toggle_pause(self) -> None:
        new_paused = not self.engine.config.paused
        cfg = self._build_config(paused=new_paused)
        save_config(cfg)
        self.pause_btn_text.set("Resume Sync" if new_paused else "Pause Sync")
        self.engine.update_config(cfg)

    def _confirm_missing_delete(self) -> None:
        missing = self.engine.status_snapshot.get("missing_in_file_jobs") or []
        if not missing:
            return
        names = "\n".join(f"- {m['job_order_no']} (Item {m['item_no']}): {m['tool_name']}" for m in missing)
        if messagebox.askyesno(
            "Confirm Job Removal",
            f"The following jobs still exist on MachinaIQ website but were removed from your file:\n\n{names}\n\nMark them Cancelled on the website?",
        ):
            self.engine.confirm_delete_missing([int(m["job_id"]) for m in missing])

    def apply_status_snapshot(self, snap: Dict[str, Any]) -> None:
        state_code = str(snap.get("state") or "IDLE")
        title, fg_col, bg_col = _STATE_META.get(state_code, (state_code, "#334155", "#f8fafc"))

        conflicts: List[Dict[str, Any]] = snap.get("conflicts") or []
        v_errs: List[Dict[str, Any]] = snap.get("validation_errors") or []
        missing: List[Dict[str, Any]] = snap.get("missing_in_file_jobs") or []
        warnings: List[str] = snap.get("execution_warnings") or []
        pending_cnt = int(snap.get("pending_changes_count") or 0)
        unsaved = bool(snap.get("unsaved_excel_changes", False))

        if state_code == "EXCEL_LOCKED" and unsaved:
            title = "Waiting — Unsaved Edits in Excel (Press Ctrl+S)"
        elif state_code == "SYNCED" and pending_cnt > 0:
            title = f"Website Updated — {pending_cnt} Local Refresh Waiting for Excel"
            fg_col, bg_col = "#b45309", "#fffbeb"
        elif v_errs:
            title = f"Action Needed — {len(v_errs)} Row(s) Rejected"

        self.headline_var.set(title)
        sub = snap.get("last_error") or snap.get("last_info") or "Excel and MachinaIQ website are in sync."
        self.subline_var.set(sub)
        self.banner_frame.configure(bg=bg_col, highlightbackground=fg_col)
        self.headline_lbl.configure(bg=bg_col, fg=fg_col)
        self.subline_lbl.configure(bg=bg_col)

        self.last_sync_var.set(f"Last Synced: {snap.get('last_sync_at', 'Never')}")
        self.pending_var.set(f"Pending: {pending_cnt}")
        self.conflicts_cnt_var.set(f"Conflicts: {len(conflicts)}")
        self.failed_cnt_var.set(f"Failed Rows: {len(v_errs)}")
        self.pause_btn_text.set("Resume Sync" if self.engine.config.paused else "Pause Sync")
        self.delete_btn.configure(state="normal" if missing else "disabled")

        lines = []
        if snap.get("last_info"):
            lines.append(f"• {snap['last_info']}")
        if snap.get("last_error"):
            lines.append(f"• Issue: {snap['last_error']}")
        for e in v_errs:
            lines.append(f"• Row {e.get('row_number')} ({e.get('column_name')}): {e['message']}")
        for c in conflicts:
            lines.append(f"• Conflict on Order {c['job_order_no']} (Item {c['item_no']}): {c['reason']} Open MachinaIQ Settings -> Sync Conflicts to choose Excel or Website.")
        for w in warnings:
            lines.append(f"• Protection Notice: {w}")
        for m in missing:
            lines.append(f"• Removed locally: Order {m['job_order_no']} (Item {m['item_no']} — {m['tool_name']}). Click 'Confirm Removed Jobs on Website' below if intentional.")
        if not lines:
            lines.append("• All jobs, completed hours, and machine assignments match the MachinaIQ website.")

        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", tk.END)
        self.log_text.insert("1.0", "\n".join(lines))
        self.log_text.configure(state="disabled")

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()

    def hide(self) -> None:
        self.root.withdraw()
