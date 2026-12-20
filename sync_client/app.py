import argparse
import sys
import threading
import tkinter as tk
from typing import Optional

from PIL import Image, ImageDraw
import pystray

from sync_client.config import SyncConfig, default_data_dir, load_config, save_config
from sync_client.gui import SyncControlWindow
from sync_client.local_store import LocalSyncStore
from sync_client.sync_engine import SyncEngine


def _make_tray_icon() -> Image.Image:
    img = Image.new("RGB", (64, 64), color=(15, 39, 68))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 54, 54], outline=(56, 189, 248), width=4)
    draw.text((19, 22), "MQ", fill=(255, 255, 255))
    return img


def run_desktop_app(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="MachinaIQ_Sync Desktop Two-Way Excel Synchronizer")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to Windows system tray")
    parser.add_argument("--sync-once", action="store_true", help="Run a single headless synchronization pass and exit")
    parser.add_argument("--check", action="store_true", help="Verify executable startup cleanly and exit")
    args = parser.parse_args(argv)

    if args.check:
        print("MachinaIQ_Sync OK")
        return 0

    data_dir = default_data_dir()
    cfg: SyncConfig = load_config(data_dir / "config.json")
    store = LocalSyncStore(data_dir / "sync_state.db")

    if args.sync_once:
        engine = SyncEngine(config=cfg, store=store)
        snap = engine.sync_once(force=True)
        print(snap)
        return 0 if snap.get("state") in {"SYNCED", "PAUSED"} else 1

    root = tk.Tk()
    if args.minimized:
        root.withdraw()

    tray_icon_holder: dict[str, pystray.Icon] = {}

    def on_status(snap: dict) -> None:
        try:
            root.after(0, lambda: window.apply_status_snapshot(snap))
        except Exception:
            pass

    engine = SyncEngine(config=cfg, store=store, on_status=on_status)

    def quit_app() -> None:
        engine.stop()
        if "icon" in tray_icon_holder:
            try:
                tray_icon_holder["icon"].stop()
            except Exception:
                pass
        root.after(0, root.quit)

    window = SyncControlWindow(root, engine, on_quit=quit_app)

    def _toggle_pause(_icon, _item) -> None:
        cfg_now = engine.config
        cfg_now.paused = not cfg_now.paused
        save_config(cfg_now)
        engine.update_config(cfg_now)

    menu = pystray.Menu(
        pystray.MenuItem("Open MachinaIQ Sync", lambda _i, _it: root.after(0, window.show), default=True),
        pystray.MenuItem("Sync Now", lambda _i, _it: threading.Thread(target=lambda: engine.sync_once(force=True), daemon=True).start()),
        pystray.MenuItem("Pause / Resume Sync", _toggle_pause),
        pystray.MenuItem("Quit", lambda _i, _it: quit_app()),
    )
    tray = pystray.Icon("MachinaIQ_Sync", _make_tray_icon(), "MachinaIQ Sync", menu)
    tray_icon_holder["icon"] = tray
    threading.Thread(target=tray.run, daemon=True).start()

    engine.start()
    root.mainloop()
    engine.stop()
    return 0


if __name__ == "__main__":
    sys.exit(run_desktop_app())
