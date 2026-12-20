import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List

from sync_client.config import SyncConfig, save_config, set_windows_autostart
from sync_client.sync_engine import SyncEngine


class SyncControlWindow:
    def __init__(self, root: tk.Tk, engine: SyncEngine, on_quit) -> None:
        self.root = root
        self.engine = engine
        self.on_quit = on_quit

        self.root.title("MachinaIQ Sync — Desktop Two-Way Excel Synchronizer")
        self.root.geometry("680x520")
        self.root.protocol("WM_DELETE_WINDOW", self.hide)

        cfg = engine.config
        self.server_var = tk.StringVar(value=cfg.server_url)
        self.token_var = tk.StringVar(value=cfg.sync_token)
        self.file_var = tk.StringVar(value=cfg.workbook_path)
        self.interval_var = tk.IntVar(value=cfg.sync_interval_seconds)
        self.autostart_var = tk.BooleanVar(value=cfg.start_with_windows)

        self.status_var = tk.StringVar(value=f"Status: {engine.status_snapshot.get('state', 'IDLE')}")
        self.last_sync_var = tk.StringVar(value=f"Last Sync: {engine.status_snapshot.get('last_sync_at', 'Never')}")
        self.queue_var = tk.StringVar(value=f"Offline Queue: {engine.status_snapshot.get('offline_queue_count', 0)}")
        self.pause_btn_text = tk.StringVar(value="Resume Sync" if cfg.paused else "Pause Sync")

        self._build_ui()

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 6}
        frm = ttk.Frame(self.root, padding=12)
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text="MachinaIQ Local Excel <-> Cloud Synchronization", font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", **pad
        )

        ttk.Label(frm, text="Server URL:").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.server_var, width=54).grid(row=1, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Label(frm, text="Sync Token:").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.token_var, width=54, show="*").grid(row=2, column=1, columnspan=2, sticky="ew", **pad)

        ttk.Label(frm, text="Local Excel/CSV:").grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.file_var, width=44).grid(row=3, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="Browse...", command=self._browse_file).grid(row=3, column=2, sticky="e", **pad)

        ttk.Label(frm, text="Sync Interval (sec):").grid(row=4, column=0, sticky="w", **pad)
        ttk.Spinbox(frm, from_=5, to=3600, textvariable=self.interval_var, width=10).grid(row=4, column=1, sticky="w", **pad)
        ttk.Checkbutton(frm, text="Start automatically with Windows", variable=self.autostart_var).grid(
            row=4, column=2, sticky="w", **pad
        )

        btn_row = ttk.Frame(frm)
        btn_row.grid(row=5, column=0, columnspan=3, sticky="ew", pady=8)
        ttk.Button(btn_row, text="Save Config", command=self._save).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_row, text="Sync Now", command=self._sync_now).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_row, textvariable=self.pause_btn_text, command=self._toggle_pause).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_row, text="Minimize to Tray", command=self.hide).pack(side=tk.RIGHT, padx=4)

        status_box = ttk.LabelFrame(frm, text="Live Connection & Sync Status", padding=8)
        status_box.grid(row=6, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Label(status_box, textvariable=self.status_var, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        ttk.Label(status_box, textvariable=self.last_sync_var).pack(anchor="w")
        ttk.Label(status_box, textvariable=self.queue_var).pack(anchor="w")

        ttk.Label(frm, text="Errors, Conflicts & Missing Row Alerts:").grid(row=7, column=0, columnspan=3, sticky="w", **pad)
        self.log_text = tk.Text(frm, height=10, wrap="word", state="disabled")
        self.log_text.grid(row=8, column=0, columnspan=3, sticky="nsew", **pad)

        action_row = ttk.Frame(frm)
        action_row.grid(row=9, column=0, columnspan=3, sticky="ew", pady=4)
        self.delete_btn = ttk.Button(
            action_row, text="Confirm Delete Missing DB Rows", command=self._confirm_missing_delete, state="disabled"
        )
        self.delete_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(action_row, text="Exit Completely", command=self.on_quit).pack(side=tk.RIGHT, padx=4)

        frm.columnconfigure(1, weight=1)
        frm.rowconfigure(8, weight=1)

    def _browse_file(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Select Client Master Schedule Workbook",
            filetypes=[("Excel or CSV Schedule", "*.xlsx *.csv"), ("Excel Workbook", "*.xlsx"), ("CSV File", "*.csv")],
        )
        if chosen:
            self.file_var.set(chosen)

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
        messagebox.showinfo("Saved", "MachinaIQ Sync settings saved.")

    def _sync_now(self) -> None:
        import threading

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
            "Confirm Job Cancellation",
            f"The following jobs exist in MachinaIQ but were removed from your spreadsheet:\n\n{names}\n\nCancel these jobs in MachinaIQ?",
        ):
            self.engine.confirm_delete_missing([int(m["job_id"]) for m in missing])

    def apply_status_snapshot(self, snap: Dict[str, Any]) -> None:
        self.status_var.set(f"Status: {snap.get('state', 'IDLE')}")
        self.last_sync_var.set(f"Last Sync: {snap.get('last_sync_at', 'Never')}")
        self.queue_var.set(f"Offline Queue: {snap.get('offline_queue_count', 0)}")
        self.pause_btn_text.set("Resume Sync" if self.engine.config.paused else "Pause Sync")

        missing: List[Dict[str, Any]] = snap.get("missing_in_file_jobs") or []
        self.delete_btn.configure(state="normal" if missing else "disabled")

        lines = []
        if snap.get("last_info"):
            lines.append(f"[INFO] {snap['last_info']}")
        if snap.get("last_error"):
            lines.append(f"[ERROR] {snap['last_error']}")
        for w in snap.get("execution_warnings") or []:
            lines.append(f"[TIMER GUARD] {w}")
        for c in snap.get("conflicts") or []:
            lines.append(f"[CONFLICT] Order {c['job_order_no']} Item {c['item_no']} — resolve in MachinaIQ Settings UI ({c['reason']})")
        for e in snap.get("validation_errors") or []:
            lines.append(f"[VALIDATION] Row {e['row_number']} ({e['column_name']}): {e['message']}")
        for m in missing:
            lines.append(f"[MISSING IN FILE] Order {m['job_order_no']} Item {m['item_no']} ({m['tool_name']}) preserved in DB.")
        if not lines:
            lines.append("All synchronized cleanly with MachinaIQ backend.")

        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", tk.END)
        self.log_text.insert("1.0", "\n".join(lines))
        self.log_text.configure(state="disabled")

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()

    def hide(self) -> None:
        self.root.withdraw()
