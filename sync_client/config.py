import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

APP_DIR_NAME = "MachinaIQ_Sync"


def default_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    d = base / APP_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class SyncConfig:
    server_url: str = "https://machinemq.onrender.com"
    sync_token: str = ""
    workbook_path: str = ""
    sync_interval_seconds: int = 15
    paused: bool = False
    start_with_windows: bool = False
    device_name: str = ""

    def __post_init__(self) -> None:
        if not self.device_name:
            self.device_name = os.environ.get("COMPUTERNAME") or "Windows-PC"
        self.server_url = self.server_url.strip().rstrip("/")
        self.sync_interval_seconds = max(5, min(3600, int(self.sync_interval_seconds or 15)))


def load_config(config_path: Optional[Path] = None) -> SyncConfig:
    path = config_path or (default_data_dir() / "config.json")
    bak = path.with_suffix(".json.bak")
    for candidate in (path, bak):
        if candidate.exists():
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return SyncConfig(**{k: v for k, v in raw.items() if k in SyncConfig.__dataclass_fields__})
            except Exception:
                continue
    return SyncConfig()


def save_config(cfg: SyncConfig, config_path: Optional[Path] = None) -> Path:
    import shutil
    import time

    path = config_path or (default_data_dir() / "config.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            shutil.copy2(path, path.with_suffix(".json.bak"))
        except OSError:
            pass
    tmp = path.with_suffix(".tmp.json")
    tmp.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    last_err: Optional[OSError] = None
    for _ in range(5):
        try:
            os.replace(tmp, path)
            return path
        except OSError as exc:
            last_err = exc
            time.sleep(0.1)
    if tmp.exists():
        try:
            tmp.unlink()
        except OSError:
            pass
    raise last_err or OSError("Could not save config file")


def set_windows_autostart(enabled: bool, executable_path: Optional[str] = None) -> tuple[bool, str]:
    """Configure Windows HKCU Run registry entry for MachinaIQ_Sync startup."""
    if sys.platform != "win32":
        return False, "Windows startup registry is only supported on Windows."
    try:
        import winreg

        exe = executable_path or (sys.executable if getattr(sys, "frozen", False) else f'"{sys.executable}" -m sync_client.app')
        cmd = f'"{exe}" --minimized' if getattr(sys, "frozen", False) else f"{exe} --minimized"
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_DIR_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_DIR_NAME)
                except FileNotFoundError:
                    pass
        return True, "Updated Windows startup setting."
    except Exception as exc:
        return False, f"Could not update startup registry: {exc}"
