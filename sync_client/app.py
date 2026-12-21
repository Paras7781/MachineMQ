import argparse
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Any, Optional

from PIL import Image, ImageDraw
import pystray

from sync_client.config import SyncConfig, default_data_dir, load_config, save_config
from sync_client.gui import SyncControlWindow
from sync_client.local_store import LocalSyncStore
from sync_client.sync_engine import SyncEngine


def _acquire_named_mutex() -> Optional[Any]:
    """Acquire per-user Windows Named Mutex so two LOCALAPPDATA copies cannot silently race."""
    if os.name != "nt" or os.environ.get("MACHINAIQ_SYNC_TEST_ISOLATION") == "1":
        return True
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        handle = k32.CreateMutexW(None, False, "Local\\MachinaIQ_Sync_SingleInstance_Mutex")
        err = k32.GetLastError()
        if not handle or err == 183:  # ERROR_ALREADY_EXISTS
            if handle:
                k32.CloseHandle(handle)
            return None
        return handle
    except Exception:
        return True


def _release_named_mutex(handle: Optional[Any]) -> None:
    if os.name == "nt" and isinstance(handle, int) and handle:
        try:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def _acquire_single_instance_lock(lock_path: Path) -> Optional[Any]:
    """Acquire an OS non-blocking lockfile so duplicate sync clients cannot corrupt local state."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+", encoding="utf-8")
    try:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        return fh
    except OSError:
        try:
            fh.close()
        except OSError:
            pass
        return None


def _release_single_instance_lock(fh: Optional[Any]) -> None:
    if fh is None:
        return
    try:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fh.close()
    except OSError:
        pass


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
    mutex_handle = _acquire_named_mutex()
    instance_lock = _acquire_single_instance_lock(data_dir / "sync.lock") if mutex_handle else None
    if not mutex_handle or instance_lock is None:
        if mutex_handle:
            _release_named_mutex(mutex_handle)
        msg = "Another MachinaIQ_Sync instance is already running for this data directory."
        print(msg, file=sys.stderr)
        if not args.sync_once:
            try:
                tmp_root = tk.Tk()
                tmp_root.withdraw()
                messagebox.showinfo("MachinaIQ Sync Already Running", msg, parent=tmp_root)
                tmp_root.destroy()
            except Exception:
                pass
        return 1

    try:
        cfg: SyncConfig = load_config(data_dir / "config.json")
        store = LocalSyncStore(data_dir / "sync_state.db")

        if args.sync_once:
            engine = SyncEngine(config=cfg, store=store)
            snap = engine.sync_once(force=True)
            print(snap)
            return 0 if snap.get("state") in {"SYNCED", "PAUSED"} else 1

        import queue

        root = tk.Tk()
        if args.minimized:
            root.withdraw()

        tray_icon_holder: dict[str, pystray.Icon] = {}
        status_queue: "queue.SimpleQueue[dict]" = queue.SimpleQueue()

        def on_status(snap: dict) -> None:
            status_queue.put(snap)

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

        def _drain_status_queue() -> None:
            latest = None
            while not status_queue.empty():
                try:
                    latest = status_queue.get_nowait()
                except Exception:
                    break
            if latest is not None:
                try:
                    window.apply_status_snapshot(latest)
                    if "icon" in tray_icon_holder:
                        st_lbl = latest.get("state", "IDLE")
                        p_cnt = int(latest.get("pending_changes_count") or 0)
                        suffix = f" ({p_cnt} pending)" if p_cnt else ""
                        tray_icon_holder["icon"].title = f"MachinaIQ Sync — {st_lbl}{suffix}"[:63]
                except Exception:
                    pass
            if not engine._stop_event.is_set():
                root.after(250, _drain_status_queue)

        root.after(250, _drain_status_queue)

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
    finally:
        _release_single_instance_lock(instance_lock)
        _release_named_mutex(mutex_handle)


if __name__ == "__main__":
    sys.exit(run_desktop_app())
