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
from sync_client.merge import PushPlan, build_push_plan, compute_file_rows, norm_vals, row_key
from sync_client.workbook_io import (
    compute_file_checksum,
    is_excel_locked,
    read_local_workbook_snapshot,
    write_local_workbook_atomic,
)


_row_key = row_key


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

    # ------------------------------------------------------------------ persisted helpers
    def _kv_json(self, key: str, default: Any) -> Any:
        raw = self.store.get_kv(key, "")
        if not raw:
            return default
        try:
            return json.loads(raw)
        except ValueError:
            return default

    def _clear_conflict_records(self) -> None:
        for k in ("pending_conflicts_json", "pending_conflict_keys_json", "conflict_local_vals_json"):
            self.store.set_kv(k, "")

    def _stored_label(self, server_pending: int = 0) -> tuple[str, str, List[Any], List[Any]]:
        conflicts = self._kv_json("pending_conflicts_json", [])
        verrs = self._kv_json("last_validation_json", [])
        if conflicts or server_pending > 0:
            msg = f"{max(len(conflicts), server_pending)} conflict(s) need a decision â€” open Settings â†’ Sync Conflicts on the website."
            return "CONFLICT", msg, conflicts, verrs
        if verrs:
            first = verrs[0]
            msg = f"{len(verrs)} rejected row(s) â€” first: Row {first.get('row_number')}: {first.get('message')}"
            return "PARTIAL_ERROR", msg, conflicts, verrs
        return "SYNCED", "", conflicts, verrs

    @staticmethod
    def _needs_write(local_rows: Optional[List[Dict[str, Any]]], merged: List[Dict[str, Any]]) -> bool:
        if local_rows is None:
            return True
        a = [(row_key(r.get("job_order_no", ""), r.get("item_no", "1")), tuple(sorted(norm_vals(r).items()))) for r in local_rows]
        b = [(row_key(r["job_order_no"], r["item_no"]), tuple(sorted(norm_vals(r).items()))) for r in merged]
        return a != b

    def _record_pulled(self, state: Dict[str, Any], protected: set, snaps_before: Dict[str, Dict[str, Any]], machines: List[Dict[str, Any]]) -> None:
        new_snaps: Dict[str, Dict[str, Any]] = {}
        for r in state.get("rows", []):
            key = row_key(r["job_order_no"], r["item_no"])
            if key in protected:
                if key in snaps_before:
                    new_snaps[key] = snaps_before[key]
            else:
                new_snaps[key] = {"vals": norm_vals(r), "rev": int(r.get("sync_revision", 1))}
        for key in protected:
            if key in snaps_before and key not in new_snaps:
                new_snaps[key] = snaps_before[key]
        self.store.replace_snapshots(new_snaps)
        self.store.replace_known_revisions({k: int(v["rev"]) for k, v in new_snaps.items()})
        self.store.set_kv("last_server_checksum", str(state.get("state_checksum") or ""))
        etag = _make_etag(state)
        if etag:
            self.store.set_kv("last_server_etag", etag)
        self.store.set_kv("last_machines_json", json.dumps([m.get("machine_name") for m in machines]))
        self.store.set_kv("server_pull_pending", "false")
        self.store.set_kv("pending_server_state_json", "")
        if int(state.get("pending_conflicts_count") or 0) == 0:
            self._clear_conflict_records()

    def _defer_pull(self, state: Dict[str, Any]) -> None:
        self.store.set_kv("server_pull_pending", "true")
        self.store.set_kv("pending_server_state_json", json.dumps(state))

    # ------------------------------------------------------------------ pull (server -> file)
    def _apply_server_state_to_local(
        self,
        wb_path: Path,
        state: Dict[str, Any],
        *,
        defer_if_locked: bool = False,
        always_write: bool = False,
    ) -> bool:
        rows = state.get("rows", [])
        machines = state.get("machines", [])
        pending_cf = int(state.get("pending_conflicts_count") or 0)

        local_rows: Optional[List[Dict[str, Any]]] = None
        if wb_path.exists():
            try:
                _sha, local_rows, perrs = read_local_workbook_snapshot(wb_path)
                if perrs:
                    local_rows = None
            except Exception:
                local_rows = None
            if local_rows is None:
                # never overwrite a file we cannot read safely (mid-save / invalid): retry later
                self._defer_pull(state)
                if not defer_if_locked:
                    self._emit_status(
                        state="EXCEL_LOCKED",
                        last_error="Workbook cannot be read right now (still saving?); website updates queued safely.",
                        last_info=f"Incoming website updates queued ({len(rows)} job(s)).",
                    )
                return False

        snaps = self.store.get_snapshots()
        merged, protected = compute_file_rows(
            local_rows,
            snaps,
            rows,
            server_pending_conflicts=pending_cf,
            conflict_keys=set(self._kv_json("pending_conflict_keys_json", [])),
            conflict_local_vals=self._kv_json("conflict_local_vals_json", {}),
        )
        machines_now = [m.get("machine_name") for m in machines]
        machines_same = machines_now == self._kv_json("last_machines_json", None)

        if not always_write and not self._needs_write(local_rows, merged) and machines_same:
            self._record_pulled(state, protected, snaps, machines)
            return True

        # 1. Inspect open Microsoft Excel via COM first (safe live refresh when Saved==True, queue when unsaved/busy!)
        com_state = inspect_open_excel_workbook(wb_path)
        if com_state.is_open:
            if com_state.has_unsaved_changes:
                self._defer_pull(state)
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
                ok, new_sha, _msg = update_open_workbook_via_com(wb_path, rows=merged, machines=machines)
                if ok and new_sha:
                    self.store.set_kv("last_written_file_checksum", new_sha)
                    self.store.set_kv("last_synced_file_checksum", new_sha)
                    self._record_pulled(state, protected, snaps, machines)
                    self._emit_status(unsaved_excel_changes=False)
                    return True

            self._defer_pull(state)
            if not defer_if_locked:
                self._emit_status(
                    state="EXCEL_LOCKED",
                    last_error=com_state.reason or "Excel is busy editing; incoming website changes queued safely.",
                    last_info=f"Incoming website updates queued ({len(rows)} job(s)).",
                    unsaved_excel_changes=False,
                )
            return False

        self._emit_status(unsaved_excel_changes=False)

        # 2. Fallback file lock check (~$ lock without COM, or exclusive handle e.g. CSV open in Excel)
        locked, lock_msg = is_excel_locked(wb_path)
        if locked:
            self._defer_pull(state)
            if not defer_if_locked:
                self._emit_status(
                    state="EXCEL_LOCKED",
                    last_error=lock_msg,
                    last_info=f"Incoming website updates queued ({len(rows)} job(s)); close Excel to apply safely without overwriting unsaved edits.",
                )
            return False

        # 3. Safe format-preserving atomic write
        self._ignore_fs_until = time.monotonic() + 2.5
        try:
            written_sha = write_local_workbook_atomic(wb_path, rows=merged, machines=machines)
        except PermissionError as exc:
            self._defer_pull(state)
            if not defer_if_locked:
                self._emit_status(state="EXCEL_LOCKED", last_error=str(exc), last_info="Website updates queued; file is busy.")
            return False
        self.store.set_kv("last_written_file_checksum", written_sha)
        self.store.set_kv("last_synced_file_checksum", written_sha)
        self._record_pulled(state, protected, snaps, machines)
        return True

    # ------------------------------------------------------------------ push (file -> server)
    def _payload_from_plan(self, plan: PushPlan, idem_key: str, sha: str, wb_path: Path) -> Dict[str, Any]:
        return {
            "idempotency_key": idem_key,
            "file_checksum": sha,
            "device_name": self.config.device_name,
            "workbook_path": str(wb_path),
            "base_revisions": plan.base_revisions,
            "known_keys": plan.known_keys,
            "rows": plan.rows,
        }

    def _handle_push_result(
        self,
        wb_path: Path,
        res: Dict[str, Any],
        plan: Optional[PushPlan],
        current_sha: str,
        *,
        excel_open: bool,
    ) -> None:
        conflicts = res.get("conflicts_created", []) or []
        missing = res.get("missing_in_file_jobs", []) or []
        v_errs = res.get("validation_errors", []) or []
        warnings = res.get("execution_warnings", []) or []
        state = res.get("state") or {}
        created_c = int(res.get("created_count") or 0)
        updated_c = int(res.get("updated_count") or 0)
        srv_by_key = {row_key(r["job_order_no"], r["item_no"]): r for r in state.get("rows", [])}

        rejected: set = set()
        conflicted = {row_key(c["job_order_no"], c["item_no"]) for c in conflicts}
        if plan is not None:
            for e in v_errs:
                k = plan.row_number_keys.get(str(e.get("row_number")))
                if k:
                    rejected.add(k)
            accepted: Dict[str, Dict[str, Any]] = {}
            for key, lv in plan.edited.items():
                if key in rejected or key in conflicted:
                    continue
                sr = srv_by_key.get(key)
                accepted[key] = {"vals": lv, "rev": int(sr.get("sync_revision", 1)) if sr else 0}
            if accepted:
                self.store.upsert_snapshots(accepted)

        self.store.set_kv("last_synced_file_checksum", current_sha)
        self.store.set_kv("last_validation_json", json.dumps(v_errs) if v_errs else "")
        if conflicts:
            keys = set(self._kv_json("pending_conflict_keys_json", [])) | conflicted
            vals = dict(self._kv_json("conflict_local_vals_json", {}))
            if plan is not None:
                for k in conflicted:
                    if k in plan.edited:
                        vals[k] = plan.edited[k]
            old = {row_key(c["job_order_no"], c["item_no"]): c for c in self._kv_json("pending_conflicts_json", [])}
            for c in conflicts:
                old[row_key(c["job_order_no"], c["item_no"])] = c
            self.store.set_kv("pending_conflicts_json", json.dumps(list(old.values())))
            self.store.set_kv("pending_conflict_keys_json", json.dumps(sorted(keys)))
            self.store.set_kv("conflict_local_vals_json", json.dumps(vals))

        wrote = False
        if state:
            wrote = self._apply_server_state_to_local(
                wb_path,
                state,
                defer_if_locked=True,
                always_write=bool((created_c or updated_c) and not conflicts and not v_errs),
            )

        info_msg = ""
        if conflicts or v_errs:
            if created_c or updated_c:
                info_msg = f"Partial sync: {created_c} created, {updated_c} updated on website; {len(v_errs)} rejected row(s) preserved locally for correction."
        elif wrote:
            info_msg = (
                f"Pushed {created_c} created, {updated_c} updated; open Excel refreshed live."
                if excel_open
                else f"Pushed {created_c} created, {updated_c} updated; workbook refreshed."
            )
        else:
            info_msg = f"Pushed {created_c} created, {updated_c} updated to website while Excel is open. Close Excel to refresh formulas & server updates."

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.store.set_kv("last_sync_at", now_str)
        label, label_msg, stored_conf, stored_verr = self._stored_label(int(state.get("pending_conflicts_count") or 0))
        if conflicts:
            label, label_msg = "CONFLICT", f"{len(conflicts)} conflict(s) detected."
        self._emit_status(
            state=label,
            last_sync_at=now_str,
            last_error=label_msg,
            last_info=info_msg,
            conflicts=stored_conf or conflicts,
            missing_in_file_jobs=missing,
            validation_errors=v_errs or stored_verr,
            execution_warnings=warnings,
            unsaved_excel_changes=False if wrote else self.status_snapshot.get("unsaved_excel_changes", False),
        )

    def _flush_offline_queue(self, api: Any, wb_path: Path, *, ignore_backoff: bool = False) -> Optional[Dict[str, Any]]:
        latest_state: Optional[Dict[str, Any]] = None
        while True:
            item = self.store.next_due_queue_item(ignore_backoff=ignore_backoff)
            if not item:
                break
            payload = json.loads(item["payload_json"])
            try:
                plan: Optional[PushPlan] = None
                if payload.get("v") == 2:
                    fresh = api.fetch_state()
                    plan = build_push_plan(
                        payload["local_rows"],
                        payload.get("snapshots", {}),
                        payload.get("known_revs", {}),
                        (fresh or {}).get("rows", []),
                    )
                    if not plan.edited and not plan.missing_keys:
                        self.store.mark_queue_done(item["id"])
                        continue
                    req = self._payload_from_plan(plan, item["idempotency_key"], item.get("file_checksum") or "", wb_path)
                else:
                    req = payload
                res = api.push_rows(req)
                self._reset_backoff()
                self.store.mark_queue_done(item["id"])
                latest_state = res.get("state") or latest_state
                self._handle_push_result(wb_path, res, plan, item.get("file_checksum") or "", excel_open=False)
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

    # ------------------------------------------------------------------ one sync cycle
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
            self.store.set_kv("last_cycle_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

            # Step 1: flush offline retry queue first
            flushed_state = self._flush_offline_queue(api, wb_path, ignore_backoff=force)
            if self._backoff_until > time.monotonic() and flushed_state is None and self.store.count_queue() > 0:
                return self.status_snapshot

            # Step 2: no local file yet -> pull server state and create it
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

            # Step 3: detect saved local edits (reading the saved bytes works while Excel stays open)
            try:
                current_sha = compute_file_checksum(wb_path)
            except (PermissionError, OSError) as exc:
                self._emit_status(state="EXCEL_LOCKED", last_error=f"File busy (will retry): {exc}", last_info="")
                return self.status_snapshot

            com_check = inspect_open_excel_workbook(wb_path)
            last_written_sha = self.store.get_kv("last_written_file_checksum")
            last_synced_sha = self.store.get_kv("last_synced_file_checksum")
            local_modified = bool(current_sha != last_synced_sha and current_sha != last_written_sha)
            retry_rejected = bool(force and self._kv_json("last_validation_json", []))

            if not local_modified and not retry_rejected:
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
                                self._defer_pull(peek_state)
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
                                    self._defer_pull(peek_state)
                                    info_q = f"Incoming website updates queued ({len(peek_state.get('rows', []))} job(s)); close Excel to apply safely without overwriting unsaved edits."
                        except SyncApiError as exc:
                            if exc.retryable:
                                self._record_backoff(exc)
                            if self.store.get_kv("server_pull_pending") == "true":
                                info_q = "Queued website updates waiting; close Excel to apply safely."
                        self._emit_status(state="EXCEL_LOCKED", last_error=lock_msg, last_info=info_q, unsaved_excel_changes=False)
                        return self.status_snapshot

            pull_state: Optional[Dict[str, Any]] = None
            if local_modified or retry_rejected:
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
                        self.store.set_kv("last_synced_file_checksum", current_sha)
                        self._emit_status(state="VALIDATION_ERROR", last_error=f"Workbook read failed (local edits preserved): {exc}", last_info="")
                    return self.status_snapshot

                if parse_errs:
                    self.store.set_kv("last_synced_file_checksum", current_sha)
                    self._emit_status(state="VALIDATION_ERROR", validation_errors=parse_errs, last_error=parse_errs[0]["message"], last_info="")
                    return self.status_snapshot

                snaps = self.store.get_snapshots()
                known_revs = self.store.get_known_revisions()
                idem_key = f"push-{uuid.uuid4().hex}"
                try:
                    server_state = self._fetch_state_with_etag(api, None) or {}
                    self._reset_backoff()
                    plan = build_push_plan(rows, snaps, known_revs, server_state.get("rows", []))
                    if not plan.edited and not plan.missing_keys:
                        # Excel re-saved the file but nothing the user cares about changed: no push, just refresh.
                        self.store.set_kv("last_synced_file_checksum", current_sha)
                        self.store.set_kv("last_validation_json", "")
                        pull_state = server_state
                    else:
                        res = api.push_rows(self._payload_from_plan(plan, idem_key, current_sha, wb_path))
                        self._reset_backoff()
                        self._handle_push_result(wb_path, res, plan, current_sha, excel_open=com_check.is_open)
                        return self.status_snapshot
                except SyncApiError as exc:
                    if exc.retryable:
                        wait_s = self._record_backoff(exc)
                        self.store.enqueue_push(
                            idem_key,
                            current_sha,
                            {
                                "v": 2,
                                "local_rows": rows,
                                "snapshots": snaps,
                                "known_revs": known_revs,
                            },
                        )
                        self.store.set_kv("last_synced_file_checksum", current_sha)
                        st_name = "RATE_LIMITED" if exc.status_code == 429 else "OFFLINE_QUEUED"
                        self._emit_status(
                            state=st_name,
                            retry_in_seconds=int(wait_s),
                            last_error=f"Queued safely ({exc}); next retry in {int(wait_s)}s",
                            last_info="",
                        )
                    else:
                        self._emit_status(state="ERROR", last_error=str(exc), last_info="")
                    return self.status_snapshot
                except PermissionError as exc:
                    self._emit_status(state="EXCEL_LOCKED", last_error=str(exc), last_info="")
                    return self.status_snapshot

            # Step 4: pull website changes (three-way merge protects every unsent / rejected / conflicting local edit)
            try:
                pull_pending = self.store.get_kv("server_pull_pending") == "true"
                use_etag = None
                if not force and not pull_pending and pull_state is None:
                    use_etag = self.store.get_kv("last_server_etag", "") or None

                state = pull_state or flushed_state or self._fetch_state_with_etag(api, use_etag)
                self._reset_backoff()
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                if state is None:
                    self.store.set_kv("last_sync_at", now_str)
                    label, label_msg, stored_conf, stored_verr = self._stored_label(0)
                    self._emit_status(
                        state=label,
                        last_sync_at=now_str,
                        last_error=label_msg,
                        conflicts=stored_conf,
                        validation_errors=stored_verr,
                        unsaved_excel_changes=bool(com_check.is_open and com_check.has_unsaved_changes),
                    )
                    return self.status_snapshot

                server_sha = str(state.get("state_checksum") or "")
                last_srv_sha = self.store.get_kv("last_server_checksum")
                pending_conflicts = int(state.get("pending_conflicts_count") or 0)
                resolved_since = bool(self._kv_json("pending_conflict_keys_json", [])) and pending_conflicts == 0
                needs_pull = (server_sha != last_srv_sha) or pull_pending or resolved_since or (current_sha != last_written_sha)

                info_msg = ""
                if needs_pull:
                    if self._apply_server_state_to_local(wb_path, state, always_write=resolved_since):
                        info_msg = "Open Excel live-updated from website." if com_check.is_open else "Workbook updated from website."
                        if resolved_since:
                            info_msg = "Conflict resolved on website; workbook updated."
                    else:
                        return self.status_snapshot  # deferred (Excel busy/unsaved/locked): queued safely

                self.store.set_kv("last_sync_at", now_str)
                label, label_msg, stored_conf, stored_verr = self._stored_label(pending_conflicts)
                self._emit_status(
                    state=label,
                    last_sync_at=now_str,
                    last_error=label_msg,
                    last_info=info_msg or self.status_snapshot.get("last_info", ""),
                    conflicts=stored_conf,
                    validation_errors=stored_verr,
                    missing_in_file_jobs=[] if label == "SYNCED" else self.status_snapshot.get("missing_in_file_jobs", []),
                    unsaved_excel_changes=False,
                )
            except SyncApiError as exc:
                pending_json = self.store.get_kv("pending_server_state_json")
                if self.store.get_kv("server_pull_pending") == "true" and pending_json:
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
