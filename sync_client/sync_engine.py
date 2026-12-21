import json
import random
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

try:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer
except ImportError:  # Fallback to interval polling if watchdog is absent in lightweight test env
    FileSystemEventHandler = object  # type: ignore[assignment,misc]
    Observer = None  # type: ignore[assignment]

from sync_client.api_client import SyncApiClient, SyncApiError
from sync_client.config import SyncConfig
from sync_client.excel_com import inspect_open_excel_workbook, update_open_workbook_via_com
from sync_client.local_store import LocalSyncStore
from sync_client.workbook_io import (
    compute_file_checksum,
    is_excel_locked,
    read_local_workbook_snapshot,
    write_local_workbook_atomic,
)


def _row_key(order_no: str, item_no: str) -> str:
    return f"{str(order_no).strip().lower()}::{str(item_no).strip().lower()}"


def _make_etag(state: Dict[str, Any]) -> str:
    chk = str(state.get("state_checksum") or "")
    pconf = int(state.get("pending_conflicts_count") or 0)
    return f'"{chk}:{pconf}"' if chk else ""


class _WorkbookEventHandler(FileSystemEventHandler):
    def __init__(self, engine: "SyncEngine") -> None:
        self.engine = engine

    def on_any_event(self, event) -> None:  # type: ignore[override]
        if event.is_directory:
            return
        target = self.engine.workbook_path
        if not target:
            return
        src = Path(getattr(event, "src_path", ""))
        dest = Path(getattr(event, "dest_path", "")) if hasattr(event, "dest_path") else None
        lock_name = f"~${target.name}"
        if (
            src.name == target.name
            or (dest and dest.name == target.name)
            or (getattr(event, "event_type", "") == "deleted" and src.name == lock_name)
        ):
            self.engine.notify_file_event()


class SyncEngine:
    """Two-way offline-resilient desktop synchronization engine for MachinaIQ."""

    def __init__(
        self,
        *,
        config: SyncConfig,
        store: LocalSyncStore,
        on_status: Optional[Callable[[Dict[str, Any]], None]] = None,
        api_factory: Optional[Callable[[str, str], Any]] = None,
    ) -> None:
        self.config = config
        self.store = store
        self.on_status = on_status
        self._custom_api_factory = api_factory
        self._api_factory = api_factory or (lambda url, tok: SyncApiClient(url, tok))
        self._api_instance: Optional[Any] = None
        self._api_key: Optional[tuple[str, str]] = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._observer: Optional[Observer] = None
        self._thread: Optional[threading.Thread] = None

        self._fast_retry = False
        self._consecutive_backoffs = 0
        self._backoff_until = 0.0
        self._last_fs_event_at = 0.0
        self._ignore_fs_until = 0.0
        self._pending_debounce = False

        self.status_snapshot: Dict[str, Any] = {
            "state": "PAUSED" if config.paused else "IDLE",
            "last_sync_at": store.get_kv("last_sync_at", "Never"),
            "last_error": "",
            "last_info": "",
            "offline_queue_count": store.count_queue(),
            "pending_pull": store.get_kv("server_pull_pending") == "true",
            "unsaved_excel_changes": False,
            "pending_changes_count": store.count_queue() + (1 if store.get_kv("server_pull_pending") == "true" else 0),
            "retry_in_seconds": 0,
            "conflicts": [],
            "missing_in_file_jobs": [],
            "validation_errors": [],
            "execution_warnings": [],
        }

    @property
    def workbook_path(self) -> Optional[Path]:
        if not self.config.workbook_path.strip():
            return None
        return Path(self.config.workbook_path.strip())

    def _get_api(self) -> Any:
        if self._custom_api_factory is not None:
            return self._custom_api_factory(self.config.server_url, self.config.sync_token)
        key = (self.config.server_url.strip(), self.config.sync_token.strip())
        if self._api_instance is None or self._api_key != key:
            self._api_instance = self._api_factory(self.config.server_url, self.config.sync_token)
            self._api_key = key
        return self._api_instance

    def _fetch_state_with_etag(self, api: Any, etag: Optional[str]) -> Optional[Dict[str, Any]]:
        if etag:
            try:
                return api.fetch_state(etag=etag)
            except TypeError:
                return api.fetch_state()
        return api.fetch_state()

    def _record_backoff(self, exc: SyncApiError) -> float:
        base = max(5, int(self.config.sync_interval_seconds or 15))
        exp = min(300.0, float(base) * (2 ** min(self._consecutive_backoffs, 4)))
        ra = float(exc.retry_after_seconds or 0.0)
        wait = max(ra, exp) + random.uniform(0.2, 1.5)
        self._consecutive_backoffs = min(self._consecutive_backoffs + 1, 8)
        self._backoff_until = time.monotonic() + wait
        return wait

    def _reset_backoff(self) -> None:
        self._consecutive_backoffs = 0
        self._backoff_until = 0.0

    def update_config(self, cfg: SyncConfig) -> None:
        with self._lock:
            self.config = cfg
            self._api_instance = None
            self._reset_backoff()
        self._restart_watcher()
        self._emit_status(state="PAUSED" if cfg.paused else "CONFIGURED")
        self.request_soon()

    def notify_file_event(self) -> None:
        now = time.monotonic()
        if now < self._ignore_fs_until:
            return
        self._last_fs_event_at = now
        self._pending_debounce = True
        self._wake_event.set()

    def request_soon(self) -> None:
        self._wake_event.set()

    def _emit_status(self, **updates: Any) -> None:
        self.status_snapshot.update(updates)
        q_cnt = self.store.count_queue()
        pending_pull = self.store.get_kv("server_pull_pending") == "true"
        unsaved = bool(self.status_snapshot.get("unsaved_excel_changes", False))
        self.status_snapshot["offline_queue_count"] = q_cnt
        self.status_snapshot["pending_pull"] = pending_pull
        self.status_snapshot["pending_changes_count"] = q_cnt + (1 if pending_pull else 0) + (1 if unsaved else 0)
        if self.on_status:
            try:
                self.on_status(dict(self.status_snapshot))
            except Exception:
                pass

    def _restart_watcher(self) -> None:
        if self._observer:
            try:
                self._observer.stop()
                self._observer.join(timeout=2.0)
            except Exception:
                pass
            self._observer = None
        wb_path = self.workbook_path
        if Observer is not None and wb_path and wb_path.parent.exists():
            try:
                obs = Observer()
                obs.schedule(_WorkbookEventHandler(self), str(wb_path.parent), recursive=False)
                obs.start()
                self._observer = obs
            except Exception:
                self._observer = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._restart_watcher()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="machinaiq-sync-loop")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._observer:
            try:
                self._observer.stop()
                self._observer.join(timeout=2.0)
            except Exception:
                pass
            self._observer = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            # Coalesce rapid Excel file-system save bursts (~0.45s settle window)
            if self._pending_debounce:
                elapsed = time.monotonic() - self._last_fs_event_at
                if elapsed < 0.45:
                    self._wake_event.wait(timeout=max(0.05, 0.45 - elapsed))
                    self._wake_event.clear()
                    if self._stop_event.is_set():
                        break
                    continue
                self._pending_debounce = False

            self._fast_retry = False
            if not self.config.paused:
                now = time.monotonic()
                if now < self._backoff_until and not self._pending_debounce:
                    rem = max(1, int(self._backoff_until - now))
                    self._emit_status(retry_in_seconds=rem)
                    self._wake_event.wait(timeout=min(float(rem), 5.0))
                    self._wake_event.clear()
                    continue
                try:
                    self.sync_once(force=False)
                except Exception as exc:
                    self._emit_status(state="ERROR", last_error=f"Sync cycle error (retrying): {exc}")
            base_wait = max(5, int(self.config.sync_interval_seconds or 15))
            rem_backoff = max(0.0, self._backoff_until - time.monotonic())
            if rem_backoff > 0:
                wait_sec = rem_backoff
            elif self._fast_retry:
                wait_sec = 1.5
            else:
                wait_sec = float(base_wait)
            self._wake_event.wait(timeout=wait_sec)
            self._wake_event.clear()

    def _merge_non_conflicted_rows(self, wb_path: Path, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            _, local_rows, parse_errs = read_local_workbook_snapshot(wb_path)
            if parse_errs:
                return None
        except Exception:
            return None

        local_by_key = {_row_key(r["job_order_no"], r["item_no"]): r for r in local_rows}
        protected_keys: set[str] = set()
        try:
            raw_keys = self.store.get_kv("pending_conflict_keys_json", "")
            if raw_keys:
                protected_keys = {str(k).strip().lower() for k in json.loads(raw_keys)}
        except Exception:
            protected_keys = set()

        if not protected_keys:
            # Fallback for conflicts created before pending_conflict_keys_json existed: compare against prior server snapshot
            compare_rows = state.get("rows", [])
            try:
                prev_raw = self.store.get_kv("pending_server_state_json", "")
                if prev_raw:
                    compare_rows = json.loads(prev_raw).get("rows", compare_rows)
            except Exception:
                pass
            prev_by_key = {_row_key(r["job_order_no"], r["item_no"]): r for r in compare_rows}
            for k, lr in local_by_key.items():
                sr = prev_by_key.get(k)
                if not sr:
                    protected_keys.add(k)
                    continue
                if (
                    str(lr.get("item_description") or "").strip() != str(sr.get("item_description") or "").strip()
                    or abs(float(lr.get("required_hr") or 0) - float(sr.get("required_hr") or 0)) >= 0.01
                    or abs(float(lr.get("completed_hrs") or 0) - float(sr.get("completed_hrs") or 0)) >= 0.01
                    or str(lr.get("work_status") or "").strip().upper() != str(sr.get("work_status") or "").strip().upper()
                    or str(lr.get("machine_name") or "").strip() != str(sr.get("machine_name") or "").strip()
                ):
                    protected_keys.add(k)

        merged_rows: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()
        for sr in state.get("rows", []):
            k = _row_key(sr["job_order_no"], sr["item_no"])
            seen_keys.add(k)
            if k in protected_keys and k in local_by_key:
                lr = local_by_key[k]
                req_v = float(lr.get("required_hr") or sr.get("required_hr") or 0)
                comp_v = float(lr.get("completed_hrs") or 0)
                merged_rows.append(
                    {
                        **sr,
                        "sr_no": len(merged_rows) + 1,
                        "item_description": lr.get("item_description") or sr.get("item_description", ""),
                        "required_hr": req_v,
                        "completed_hrs": comp_v,
                        "balance_hrs": round(max(0.0, req_v - comp_v), 2),
                        "work_status": str(lr.get("work_status") or sr.get("work_status") or "").strip().upper(),
                        "machine_name": str(lr.get("machine_name") or "").strip(),
                    }
                )
            else:
                merged_rows.append({**sr, "sr_no": len(merged_rows) + 1})

        for k in sorted(protected_keys):
            if k not in seen_keys and k in local_by_key:
                lr = local_by_key[k]
                req_v = float(lr.get("required_hr") or 0)
                comp_v = float(lr.get("completed_hrs") or 0)
                merged_rows.append(
                    {
                        "sr_no": len(merged_rows) + 1,
                        "job_order_no": lr.get("job_order_no", ""),
                        "item_description": lr.get("item_description", ""),
                        "item_no": lr.get("item_no", "1"),
                        "required_hr": req_v,
                        "completed_hrs": comp_v,
                        "balance_hrs": round(max(0.0, req_v - comp_v), 2),
                        "work_status": str(lr.get("work_status") or "PENDING").strip().upper(),
                        "machine_name": str(lr.get("machine_name") or "").strip(),
                    }
                )

        return {**state, "rows": merged_rows}

    def _apply_server_state_to_local(
        self,
        wb_path: Path,
        state: Dict[str, Any],
        *,
        defer_if_locked: bool = False,
    ) -> bool:
        rows = state.get("rows", [])
        machines = state.get("machines", [])
        server_checksum = str(state.get("state_checksum") or "")

        rev_map = {_row_key(r["job_order_no"], r["item_no"]): int(r.get("sync_revision", 1)) for r in rows}
        self.store.replace_known_revisions(rev_map)
        self.store.set_kv("last_server_checksum", server_checksum)
        etag = _make_etag(state)
        if etag:
            self.store.set_kv("last_server_etag", etag)

        # 1. Inspect open Microsoft Excel via COM first (safe live refresh when Saved==True, queue when unsaved/busy!)
        com_state = inspect_open_excel_workbook(wb_path)
        if com_state.is_open:
            if com_state.has_unsaved_changes:
                self.store.set_kv("server_pull_pending", "true")
                self.store.set_kv("pending_server_state_json", json.dumps(state))
                self._emit_status(unsaved_excel_changes=True)
                if not defer_if_locked:
                    self._emit_status(
                        state="EXCEL_LOCKED",
                        last_error=com_state.reason,
                        last_info=f"Incoming website updates queued ({len(rows)} job(s)); unsaved Excel edits protected.",
                        unsaved_excel_changes=True,
                    )
                return False

            if not com_state.busy:
                self._ignore_fs_until = time.monotonic() + 2.5
                ok, new_sha, com_msg = update_open_workbook_via_com(wb_path, rows=rows, machines=machines)
                if ok and new_sha:
                    self.store.set_kv("last_written_file_checksum", new_sha)
                    self.store.set_kv("last_synced_file_checksum", new_sha)
                    self.store.set_kv("server_pull_pending", "false")
                    self.store.set_kv("pending_server_state_json", "")
                    self._emit_status(unsaved_excel_changes=False)
                    return True

            self.store.set_kv("server_pull_pending", "true")
            self.store.set_kv("pending_server_state_json", json.dumps(state))
            if not defer_if_locked:
                self._emit_status(
                    state="EXCEL_LOCKED",
                    last_error=com_state.reason or "Excel is busy editing; incoming website changes queued safely.",
                    last_info=f"Incoming website updates queued ({len(rows)} job(s)).",
                    unsaved_excel_changes=False,
                )
            return False

        self._emit_status(unsaved_excel_changes=False)

        # 2. Fallback file lock check (~$ lock without COM, or exclusive handle)
        locked, lock_msg = is_excel_locked(wb_path)
        if locked:
            self.store.set_kv("server_pull_pending", "true")
            self.store.set_kv("pending_server_state_json", json.dumps(state))
            if not defer_if_locked:
                self._emit_status(
                    state="EXCEL_LOCKED",
                    last_error=lock_msg,
                    last_info=f"Incoming website updates queued ({len(rows)} job(s)); close Excel to apply safely without overwriting unsaved edits.",
                )
            return False

        # 3. Safe format-preserving atomic write
        self._ignore_fs_until = time.monotonic() + 2.5
        written_sha = write_local_workbook_atomic(wb_path, rows=rows, machines=machines)
        self.store.set_kv("last_written_file_checksum", written_sha)
        self.store.set_kv("last_synced_file_checksum", written_sha)
        self.store.set_kv("server_pull_pending", "false")
        self.store.set_kv("pending_server_state_json", "")
        return True

    def _flush_offline_queue(self, api: Any, wb_path: Path) -> Optional[Dict[str, Any]]:
        latest_state: Optional[Dict[str, Any]] = None
        while True:
            item = self.store.next_due_queue_item()
            if not item:
                break
            payload = json.loads(item["payload_json"])
            try:
                res = api.push_rows(payload)
                self._reset_backoff()
                self.store.mark_queue_done(item["id"])
                latest_state = res.get("state")
                applied = False
                if latest_state:
                    rows = latest_state.get("rows", [])
                    rev_map = {_row_key(r["job_order_no"], r["item_no"]): int(r.get("sync_revision", 1)) for r in rows}
                    self.store.replace_known_revisions(rev_map)
                    if not res.get("conflicts_created") and not res.get("validation_errors") and not res.get("missing_in_file_jobs"):
                        applied = self._apply_server_state_to_local(wb_path, latest_state, defer_if_locked=True)
                if not applied and item.get("file_checksum"):
                    self.store.set_kv("last_synced_file_checksum", item["file_checksum"])
                self._emit_status(
                    conflicts=res.get("conflicts_created", []),
                    missing_in_file_jobs=res.get("missing_in_file_jobs", []),
                    validation_errors=res.get("validation_errors", []),
                    execution_warnings=res.get("execution_warnings", []),
                )
            except SyncApiError as exc:
                if exc.retryable:
                    backoff = self.store.mark_queue_retry(item["id"], str(exc))
                    wait_s = max(backoff, self._record_backoff(exc))
                    st_name = "RATE_LIMITED" if exc.status_code == 429 else "RETRYING"
                    self._emit_status(
                        state=st_name,
                        retry_in_seconds=int(wait_s),
                        last_error=f"{exc} (next retry in {int(wait_s)}s)",
                    )
                    return None
                self.store.mark_queue_done(item["id"])
                self._emit_status(state="ERROR", last_error=str(exc))
                return None
        return latest_state

    def confirm_delete_missing(self, job_ids: List[int]) -> Dict[str, Any]:
        with self._lock:
            api = self._get_api()
            res = api.confirm_delete(job_ids, "Confirmed deletion from local Excel workbook")
            self._emit_status(missing_in_file_jobs=[])
            self.request_soon()
            return res

    def sync_once(self, *, force: bool = False) -> Dict[str, Any]:
        with self._lock:
            if self.config.paused and not force:
                self._emit_status(state="PAUSED", retry_in_seconds=0)
                return self.status_snapshot

            if force:
                self._reset_backoff()

            if not self.config.server_url or not self.config.sync_token:
                self._emit_status(state="UNCONFIGURED", last_error="Server URL and Sync Token are required.")
                return self.status_snapshot

            wb_path = self.workbook_path
            if not wb_path:
                self._emit_status(state="UNCONFIGURED", last_error="Select a local Excel (.xlsx or .csv) file.")
                return self.status_snapshot

            api = self._get_api()
            self._emit_status(state="SYNCING", last_error="", retry_in_seconds=0)

            # Step 1: Flush offline retry queue first
            flushed_state = self._flush_offline_queue(api, wb_path)
            if self._backoff_until > time.monotonic() and flushed_state is None and self.store.count_queue() > 0:
                return self.status_snapshot

            # Step 2: Check if local file exists; if missing, pull server state and create it
            if not wb_path.exists():
                try:
                    state = flushed_state or self._fetch_state_with_etag(api, None)
                    self._reset_backoff()
                    if state:
                        self._apply_server_state_to_local(wb_path, state)
                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self.store.set_kv("last_sync_at", now_str)
                    self._emit_status(state="SYNCED", last_sync_at=now_str, last_error="", unsaved_excel_changes=False)
                except SyncApiError as exc:
                    if exc.retryable:
                        wait_s = self._record_backoff(exc)
                        self._emit_status(
                            state="RATE_LIMITED" if exc.status_code == 429 else "OFFLINE",
                            retry_in_seconds=int(wait_s),
                            last_error=str(exc),
                        )
                    else:
                        self._emit_status(state="ERROR", last_error=str(exc))
                except PermissionError as exc:
                    self._emit_status(state="EXCEL_LOCKED", last_error=str(exc))
                return self.status_snapshot

            # Step 3: Detect local edits FIRST via safe read-only snapshot (allows Ctrl+S while Excel stays open!)
            try:
                current_sha = compute_file_checksum(wb_path)
            except (PermissionError, OSError) as exc:
                self._emit_status(state="EXCEL_LOCKED", last_error=f"File busy (will retry): {exc}", last_info="")
                return self.status_snapshot

            com_check = inspect_open_excel_workbook(wb_path)
            last_written_sha = self.store.get_kv("last_written_file_checksum")
            last_synced_sha = self.store.get_kv("last_synced_file_checksum")
            blocked_sha = self.store.get_kv("blocked_local_checksum")
            blocked_reason = self.store.get_kv("blocked_reason")
            local_modified = bool(current_sha != last_synced_sha and current_sha != last_written_sha)

            if not local_modified:
                if com_check.is_open and com_check.has_unsaved_changes:
                    try:
                        peek_state = flushed_state or self._fetch_state_with_etag(api, None)
                        self._reset_backoff()
                        if peek_state:
                            peek_sha = str(peek_state.get("state_checksum") or "")
                            if peek_sha and (
                                peek_sha != self.store.get_kv("last_server_checksum")
                                or self.store.get_kv("server_pull_pending") == "true"
                            ):
                                self.store.set_kv("server_pull_pending", "true")
                                self.store.set_kv("pending_server_state_json", json.dumps(peek_state))
                    except SyncApiError as exc:
                        if exc.retryable:
                            self._record_backoff(exc)
                    self._emit_status(
                        state="EXCEL_LOCKED",
                        unsaved_excel_changes=True,
                        last_error=com_check.reason,
                        last_info="Unsaved edits in Excel are protected. Press Ctrl+S to sync them safely.",
                    )
                    return self.status_snapshot

                if not com_check.is_open:
                    locked, lock_msg = is_excel_locked(wb_path)
                    if locked:
                        info_q = ""
                        try:
                            peek_state = flushed_state or self._fetch_state_with_etag(api, None)
                            self._reset_backoff()
                            if peek_state:
                                peek_sha = str(peek_state.get("state_checksum") or "")
                                last_srv_sha = self.store.get_kv("last_server_checksum")
                                if peek_sha and (peek_sha != last_srv_sha or self.store.get_kv("server_pull_pending") == "true"):
                                    self.store.set_kv("server_pull_pending", "true")
                                    self.store.set_kv("pending_server_state_json", json.dumps(peek_state))
                                    info_q = f"Incoming website updates queued ({len(peek_state.get('rows', []))} job(s)); close Excel to apply safely without overwriting unsaved edits."
                        except SyncApiError as exc:
                            if exc.retryable:
                                self._record_backoff(exc)
                            if self.store.get_kv("server_pull_pending") == "true":
                                info_q = "Queued website updates waiting; close Excel to apply safely."
                        self._emit_status(state="EXCEL_LOCKED", last_error=lock_msg, last_info=info_q, unsaved_excel_changes=False)
                        return self.status_snapshot

            if local_modified or (force and blocked_sha == current_sha and blocked_reason == "VALIDATION"):
                try:
                    st1 = wb_path.stat()
                    time.sleep(0.15)
                    st2 = wb_path.stat()
                    if st2.st_size == 0 or (st1.st_size, st1.st_mtime_ns) != (st2.st_size, st2.st_mtime_ns):
                        self._fast_retry = True
                        self._emit_status(state="EXCEL_LOCKED", last_error="File write in progress (waiting to settle)...", last_info="")
                        return self.status_snapshot
                    snap_sha, rows, parse_errs = read_local_workbook_snapshot(wb_path)
                    if snap_sha != current_sha:
                        self._fast_retry = True
                        self._emit_status(state="EXCEL_LOCKED", last_error="File updated mid-read (will retry)...", last_info="")
                        return self.status_snapshot
                except (PermissionError, OSError) as exc:
                    self._fast_retry = True
                    self._emit_status(state="EXCEL_LOCKED", last_error=f"File busy while reading (will retry): {exc}", last_info="")
                    return self.status_snapshot
                except Exception as exc:
                    low_msg = str(exc).lower()
                    if "zip" in low_msg or "eof" in low_msg:
                        self._fast_retry = True
                        self._emit_status(state="EXCEL_LOCKED", last_error=f"Save still flushing in Excel (will retry): {exc}", last_info="")
                    else:
                        self.store.set_kv("blocked_local_checksum", current_sha)
                        self.store.set_kv("blocked_reason", "VALIDATION")
                        self.store.set_kv("last_synced_file_checksum", current_sha)
                        self._emit_status(state="VALIDATION_ERROR", last_error=f"Workbook read failed (local edits preserved): {exc}", last_info="")
                    return self.status_snapshot

                if parse_errs:
                    self.store.set_kv("blocked_local_checksum", current_sha)
                    self.store.set_kv("blocked_reason", "VALIDATION")
                    self.store.set_kv("last_synced_file_checksum", current_sha)
                    self._emit_status(state="VALIDATION_ERROR", validation_errors=parse_errs, last_error=parse_errs[0]["message"], last_info="")
                    return self.status_snapshot

                known_revs = self.store.get_known_revisions()
                idem_key = f"push-{uuid.uuid4().hex}"
                push_payload = {
                    "idempotency_key": idem_key,
                    "file_checksum": current_sha,
                    "device_name": self.config.device_name,
                    "workbook_path": str(wb_path),
                    "base_revisions": known_revs,
                    "known_keys": list(known_revs.keys()),
                    "rows": rows,
                }
                try:
                    res = api.push_rows(push_payload)
                    self._reset_backoff()
                    self.store.set_kv("last_synced_file_checksum", current_sha)
                    conflicts = res.get("conflicts_created", [])
                    missing = res.get("missing_in_file_jobs", [])
                    v_errs = res.get("validation_errors", [])
                    warnings = res.get("execution_warnings", [])

                    state = res.get("state")
                    created_c = int(res.get("created_count") or 0)
                    updated_c = int(res.get("updated_count") or 0)
                    info_msg = ""
                    if state and not conflicts and not v_errs and not missing:
                        self.store.set_kv("blocked_local_checksum", "")
                        self.store.set_kv("blocked_reason", "")
                        self.store.set_kv("pending_conflicts_json", "")
                        self.store.set_kv("pending_conflict_keys_json", "")
                        wrote_back = self._apply_server_state_to_local(wb_path, state, defer_if_locked=True)
                        if wrote_back:
                            info_msg = (
                                f"Pushed {created_c} created, {updated_c} updated; open Excel refreshed live."
                                if com_check.is_open
                                else f"Pushed {created_c} created, {updated_c} updated; workbook refreshed."
                            )
                        else:
                            info_msg = f"Pushed {created_c} created, {updated_c} updated to website while Excel is open. Close Excel to refresh formulas & server updates."
                    elif state:
                        reason_code = "CONFLICT" if conflicts else ("VALIDATION" if v_errs else "MISSING")
                        self.store.set_kv("blocked_local_checksum", current_sha)
                        self.store.set_kv("blocked_reason", reason_code)
                        if conflicts:
                            c_keys = [_row_key(c["job_order_no"], c["item_no"]) for c in conflicts]
                            self.store.set_kv("pending_conflicts_json", json.dumps(conflicts))
                            self.store.set_kv("pending_conflict_keys_json", json.dumps(c_keys))
                        rows_srv = state.get("rows", [])
                        rev_map = {_row_key(r["job_order_no"], r["item_no"]): int(r.get("sync_revision", 1)) for r in rows_srv}
                        self.store.replace_known_revisions(rev_map)
                        self.store.set_kv("last_server_checksum", str(state.get("state_checksum") or ""))
                        etag = _make_etag(state)
                        if etag:
                            self.store.set_kv("last_server_etag", etag)
                        if created_c or updated_c:
                            info_msg = f"Partial sync: {created_c} created, {updated_c} updated on website; {len(v_errs)} rejected row(s) preserved locally for correction."

                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self.store.set_kv("last_sync_at", now_str)
                    final_state = "CONFLICT" if conflicts else ("PARTIAL_ERROR" if v_errs else "SYNCED")
                    err_summary = (
                        f"{len(conflicts)} conflict(s) detected."
                        if conflicts
                        else (f"{len(v_errs)} rejected row(s) — first: Row {v_errs[0].get('row_number')}: {v_errs[0]['message']}" if v_errs else "")
                    )
                    self._emit_status(
                        state=final_state,
                        last_sync_at=now_str,
                        last_error=err_summary,
                        last_info=info_msg,
                        conflicts=conflicts,
                        missing_in_file_jobs=missing,
                        validation_errors=v_errs,
                        execution_warnings=warnings,
                    )
                except SyncApiError as exc:
                    if exc.retryable:
                        wait_s = self._record_backoff(exc)
                        self.store.enqueue_push(idem_key, current_sha, push_payload)
                        st_name = "RATE_LIMITED" if exc.status_code == 429 else "OFFLINE_QUEUED"
                        self._emit_status(
                            state=st_name,
                            retry_in_seconds=int(wait_s),
                            last_error=f"Queued safely ({exc}); next retry in {int(wait_s)}s",
                            last_info="",
                        )
                    else:
                        self._emit_status(state="ERROR", last_error=str(exc), last_info="")
                except PermissionError as exc:
                    self._emit_status(state="EXCEL_LOCKED", last_error=str(exc), last_info="")
                return self.status_snapshot

            # Step 4: No local modification -> check server updates with ETag / 304 support
            try:
                use_etag = None
                pull_pending = self.store.get_kv("server_pull_pending") == "true"
                is_blocked = bool(blocked_sha and blocked_sha == current_sha)
                if not force and not pull_pending and not is_blocked:
                    use_etag = self.store.get_kv("last_server_etag", "") or None

                state = flushed_state or self._fetch_state_with_etag(api, use_etag)
                self._reset_backoff()

                if state is None:
                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    self.store.set_kv("last_sync_at", now_str)
                    self._emit_status(
                        state="SYNCED",
                        last_sync_at=now_str,
                        last_error="",
                        conflicts=[],
                        validation_errors=[],
                        unsaved_excel_changes=bool(com_check.is_open and com_check.has_unsaved_changes),
                    )
                    return self.status_snapshot

                server_sha = str(state.get("state_checksum") or "")
                last_srv_sha = self.store.get_kv("last_server_checksum")
                pending_conflicts = int(state.get("pending_conflicts_count") or 0)

                if is_blocked:
                    if blocked_reason == "CONFLICT" and pending_conflicts == 0:
                        self.store.set_kv("blocked_local_checksum", "")
                        self.store.set_kv("blocked_reason", "")
                        self.store.set_kv("pending_conflicts_json", "")
                        self.store.set_kv("pending_conflict_keys_json", "")
                        applied = self._apply_server_state_to_local(wb_path, state)
                        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        self.store.set_kv("last_sync_at", now_str)
                        if applied:
                            self._emit_status(
                                state="SYNCED",
                                last_sync_at=now_str,
                                last_error="",
                                last_info="Conflict resolved on server; local workbook updated.",
                                conflicts=[],
                                validation_errors=[],
                                missing_in_file_jobs=[],
                            )
                    else:
                        saved_conflicts = []
                        try:
                            raw_cf = self.store.get_kv("pending_conflicts_json", "")
                            if raw_cf:
                                saved_conflicts = json.loads(raw_cf)
                        except Exception:
                            saved_conflicts = []

                        merged_info = ""
                        if blocked_reason == "CONFLICT" and pending_conflicts > 0 and server_sha != last_srv_sha:
                            # Pull website updates for NON-conflicted rows safely without losing conflicted local rows
                            merged_state = self._merge_non_conflicted_rows(wb_path, state)
                            if merged_state is not None:
                                applied_partial = self._apply_server_state_to_local(wb_path, merged_state)
                                if applied_partial:
                                    new_sha = compute_file_checksum(wb_path)
                                    self.store.set_kv("blocked_local_checksum", new_sha)
                                    self.store.set_kv("last_server_checksum", server_sha)
                                    etag_srv = _make_etag(state)
                                    if etag_srv:
                                        self.store.set_kv("last_server_etag", etag_srv)
                                    merged_info = "Non-conflicted website updates applied; conflicted row preserved pending resolution."

                        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        self.store.set_kv("last_sync_at", now_str)
                        preserved_state = (
                            "CONFLICT"
                            if (blocked_reason == "CONFLICT" or pending_conflicts > 0)
                            else ("PARTIAL_ERROR" if blocked_reason == "VALIDATION" else self.status_snapshot.get("state", "PARTIAL_ERROR"))
                        )
                        err_txt = self.status_snapshot.get("last_error", "")
                        if preserved_state == "CONFLICT" and not err_txt:
                            err_txt = f"{max(pending_conflicts, len(saved_conflicts))} unresolved conflict(s) — resolve in MachinaIQ Settings -> Sync Conflicts."
                        self._emit_status(
                            state=preserved_state,
                            last_sync_at=now_str,
                            last_error=err_txt,
                            last_info=merged_info or "Local file preserved (fix row error or resolve alert above; will not overwrite).",
                            conflicts=saved_conflicts or self.status_snapshot.get("conflicts", []),
                        )
                    return self.status_snapshot

                needs_pull = (server_sha != last_srv_sha) or pull_pending or (current_sha != last_written_sha)
                info_msg = ""
                if needs_pull and pending_conflicts == 0:
                    if self._apply_server_state_to_local(wb_path, state):
                        info_msg = (
                            "Open Excel live-updated from website."
                            if com_check.is_open
                            else "Workbook updated from website."
                        )
                    else:
                        # Deferred due to COM busy/unsaved or lock
                        return self.status_snapshot
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self.store.set_kv("last_sync_at", now_str)
                final_state = "CONFLICT" if pending_conflicts > 0 else "SYNCED"
                self._emit_status(
                    state=final_state,
                    last_sync_at=now_str,
                    last_error="" if pending_conflicts == 0 else f"{pending_conflicts} pending conflict(s) on server.",
                    last_info=info_msg or self.status_snapshot.get("last_info", ""),
                    conflicts=[] if pending_conflicts == 0 else self.status_snapshot.get("conflicts", []),
                    validation_errors=[],
                    unsaved_excel_changes=False,
                )
            except SyncApiError as exc:
                pending_json = self.store.get_kv("pending_server_state_json")
                if self.store.get_kv("server_pull_pending") == "true" and pending_json and not (blocked_sha and blocked_sha == current_sha):
                    try:
                        queued_state = json.loads(pending_json)
                        if self._apply_server_state_to_local(wb_path, queued_state):
                            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            self.store.set_kv("last_sync_at", now_str)
                            wait_s = self._record_backoff(exc) if exc.retryable else 0
                            self._emit_status(
                                state="OFFLINE",
                                last_sync_at=now_str,
                                retry_in_seconds=int(wait_s),
                                last_error=f"Applied queued website updates locally; offline for new checks ({exc}).",
                                last_info="Previously queued website updates written to Excel cleanly.",
                            )
                            return self.status_snapshot
                    except Exception:
                        pass
                if exc.retryable:
                    wait_s = self._record_backoff(exc)
                    self._emit_status(
                        state="RATE_LIMITED" if exc.status_code == 429 else "OFFLINE",
                        retry_in_seconds=int(wait_s),
                        last_error=f"{exc} (retry in {int(wait_s)}s)",
                        last_info="",
                    )
                else:
                    self._emit_status(state="ERROR", last_error=str(exc), last_info="")
            except PermissionError as exc:
                self._emit_status(state="EXCEL_LOCKED", last_error=str(exc), last_info="")
            return self.status_snapshot
