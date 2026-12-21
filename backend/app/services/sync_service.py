import hashlib
import json
import secrets
import threading
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import WorkspaceActor
from app.models.job import (
    DailyMachineAllocation,
    JobMachineCompatibility,
    JobProgressEntry,
    JobStatusHistory,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine
from app.models.sync import SyncClient, SyncConflict, SyncDeletedJob, SyncOperationLog
from app.reporting.client_schedule_codec import (
    CLIENT_STATUS_ALIASES,
    VALID_CLIENT_WORK_STATUSES,
    build_client_schedule_rows,
    canonical_job_number,
)
from app.scheduling.calculations import compute_remaining_minutes, hours_to_minutes, minutes_to_hours
from app.scheduling.engine import delete_job_safely, rebalance_machine_schedule
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration

_SYNC_LOCK = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_sync_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def generate_sync_token() -> Tuple[str, str, str]:
    raw = f"miq_sync_{secrets.token_hex(24)}"
    return raw, raw[:16], hash_sync_token(raw)


def sync_key(job_order_no: str, item_no: str) -> str:
    return f"{job_order_no.strip().lower()}::{item_no.strip().lower()}"


def register_sync_client(
    db: Session,
    *,
    company_id: int,
    client_name: str,
    device_name: Optional[str],
    workbook_path_hint: Optional[str],
    actor: WorkspaceActor,
) -> Tuple[SyncClient, str]:
    raw_token, prefix, token_hash = generate_sync_token()
    client = SyncClient(
        company_id=company_id,
        client_name=client_name.strip(),
        device_name=(device_name or "").strip() or None,
        token_prefix=prefix,
        token_hash=token_hash,
        is_active=True,
        workbook_path_hint=(workbook_path_hint or "").strip() or None,
    )
    db.add(client)
    db.flush()
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="SYNC_CLIENT_REGISTER",
        entity_type="sync_client",
        entity_id=client.id,
        updated_values={"client_name": client.client_name, "device_name": client.device_name, "token_prefix": prefix},
    )
    db.commit()
    db.refresh(client)
    return client, raw_token


def revoke_sync_client(db: Session, *, client_id: int, actor: WorkspaceActor) -> SyncClient:
    client = db.get(SyncClient, client_id)
    if not client or client.company_id != actor.company_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sync client not found")
    client.is_active = False
    client.revoked_at = _utcnow()
    record_audit(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="SYNC_CLIENT_REVOKE",
        entity_type="sync_client",
        entity_id=client.id,
        updated_values={"is_active": False},
    )
    db.commit()
    db.refresh(client)
    return client


def authenticate_sync_token(db: Session, raw_token: Optional[str]) -> SyncClient:
    from app.models.auth import Company
    from app.services.licensing_service import build_blocked_payload, is_company_access_allowed

    if not raw_token or not raw_token.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing X-Sync-Token header")
    token_hash = hash_sync_token(raw_token)
    client = db.scalar(
        select(SyncClient).where(SyncClient.token_hash == token_hash, SyncClient.is_active.is_(True))
    )
    if not client:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked sync token")
    company = db.get(Company, client.company_id)
    if not company or not is_company_access_allowed(company):
        detail = build_blocked_payload(company) if company else "Client workspace not found"
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
    return client


def get_sync_state(db: Session, *, company_id: int, sync_client: Optional[SyncClient] = None) -> Dict[str, Any]:
    rows = build_client_schedule_rows(db, company_id=company_id)
    machines = db.scalars(
        select(Machine)
        .where(Machine.company_id == company_id, Machine.is_active.is_(True), Machine.deleted_at.is_(None))
        .order_by(Machine.sort_order, Machine.machine_name)
    ).all()
    tombstones = db.scalars(
        select(SyncDeletedJob)
        .where(SyncDeletedJob.company_id == company_id)
        .order_by(SyncDeletedJob.id.asc())
    ).all()
    pending_conflicts = int(
        db.scalar(
            select(func.count(SyncConflict.id)).where(
                SyncConflict.company_id == company_id,
                SyncConflict.status == "PENDING",
            )
        )
        or 0
    )
    machines_list = [{"id": m.id, "machine_code": m.machine_code, "machine_name": m.machine_name} for m in machines]
    tombstone_list = [
        {
            "job_order_no": t.job_order_no,
            "item_no": t.item_no,
            "deleted_revision": int(t.deleted_revision or 1),
            "deleted_source": t.deleted_source,
        }
        for t in tombstones
    ]
    canonical_digest = json.dumps(
        {"rows": rows, "machines": machines_list, "tombstones": tombstone_list},
        sort_keys=True,
    )
    state_checksum = hashlib.sha256(canonical_digest.encode("utf-8")).hexdigest()
    server_rev = sum(int(r["sync_revision"]) for r in rows) + len(rows) + sum(int(t["deleted_revision"]) for t in tombstone_list)

    if sync_client is not None:
        sync_client.last_seen_at = _utcnow()
        db.flush()

    return {
        "server_time_utc": _utcnow().isoformat(),
        "server_revision": server_rev,
        "state_checksum": state_checksum,
        "pending_conflicts_count": pending_conflicts,
        "machines": machines_list,
        "deleted_tombstones": tombstone_list,
        "valid_statuses": VALID_CLIENT_WORK_STATUSES,
        "rows": rows,
    }


def _build_server_snapshot(job: ToolJob) -> Dict[str, Any]:
    return {
        "job_id": job.id,
        "job_order_no": job.job_order_no or job.job_number,
        "item_no": job.item_no or job.serial_number,
        "item_description": job.tool_name,
        "required_hr": round(minutes_to_hours(job.required_minutes), 2),
        "completed_hrs": round(minutes_to_hours(job.completed_minutes), 2),
        "balance_hrs": round(minutes_to_hours(compute_remaining_minutes(job.required_minutes, job.completed_minutes)), 2),
        "work_status": job.status,
        "machine_name": job.assigned_machine.machine_name if job.assigned_machine else "",
        "sync_revision": int(job.sync_revision or 1),
    }


def _upsert_conflict(
    db: Session,
    *,
    company_id: int,
    sync_client_id: int,
    job: ToolJob,
    order_no: str,
    item_no: str,
    local_payload: Dict[str, Any],
    conflicting_fields: List[str],
    note: Optional[str] = None,
) -> SyncConflict:
    existing_pending = db.scalar(
        select(SyncConflict).where(
            SyncConflict.company_id == company_id,
            SyncConflict.job_id == job.id,
            SyncConflict.status == "PENDING",
        )
    )
    server_snap = _build_server_snapshot(job)
    if existing_pending:
        existing_pending.sync_client_id = sync_client_id
        existing_pending.local_payload_json = json.dumps(local_payload)
        existing_pending.server_payload_json = json.dumps(server_snap)
        existing_pending.conflicting_fields_json = json.dumps(conflicting_fields)
        if note:
            existing_pending.resolution_note = note
        return existing_pending

    conflict = SyncConflict(
        company_id=company_id,
        sync_client_id=sync_client_id,
        job_id=job.id,
        job_order_no=order_no,
        item_no=item_no,
        local_payload_json=json.dumps(local_payload),
        server_payload_json=json.dumps(server_snap),
        conflicting_fields_json=json.dumps(conflicting_fields),
        status="PENDING",
        resolution_note=note,
    )
    db.add(conflict)
    db.flush()
    return conflict


def push_sync_rows(
    db: Session,
    *,
    sync_client: SyncClient,
    idempotency_key: str,
    rows: List[Dict[str, Any]],
    base_revisions: Dict[str, int],
    known_keys: Optional[List[str]] = None,
    file_checksum: Optional[str] = None,
    device_name: Optional[str] = None,
    workbook_path: Optional[str] = None,
) -> Dict[str, Any]:
    with _SYNC_LOCK:
        # 1. Idempotency check
        existing_op = db.scalar(
            select(SyncOperationLog).where(
                SyncOperationLog.sync_client_id == sync_client.id,
                SyncOperationLog.idempotency_key == idempotency_key.strip(),
            )
        )
        if existing_op and existing_op.response_json:
            cached = json.loads(existing_op.response_json)
            cached["idempotent_replay"] = True
            return cached

        actor = WorkspaceActor(
            company_id=sync_client.company_id,
            username=f"sync:{sync_client.client_name}",
            employee_id=f"SYNC-{sync_client.id}",
            full_name=f"Sync ({sync_client.client_name})",
        )

        if device_name:
            sync_client.device_name = device_name.strip()
        if workbook_path:
            sync_client.workbook_path_hint = workbook_path.strip()

        machines = db.scalars(select(Machine).where(Machine.company_id == sync_client.company_id)).all()
        active_by_name = {m.machine_name.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
        active_by_code = {m.machine_code.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
        deleted_names = {m.machine_name.strip().upper() for m in machines if m.deleted_at is not None} | {
            m.machine_code.strip().upper() for m in machines if m.deleted_at is not None
        }
        inactive_names = {m.machine_name.strip().upper() for m in machines if not m.is_active and m.deleted_at is None} | {
            m.machine_code.strip().upper() for m in machines if not m.is_active and m.deleted_at is None
        }

        tombstones = db.scalars(
            select(SyncDeletedJob).where(SyncDeletedJob.company_id == sync_client.company_id)
        ).all()
        tombstone_by_key = {sync_key(t.job_order_no, t.item_no): t for t in tombstones}

        norm_base_revs = {k.strip().lower(): int(v) for k, v in (base_revisions or {}).items() if v is not None}

        validation_errors: List[Dict[str, Any]] = []
        created_count = 0
        updated_count = 0
        unchanged_count = 0
        conflicts_created: List[Dict[str, Any]] = []
        execution_warnings: List[str] = []
        seen_keys: set[str] = set()
        allocated_job_numbers: set[str] = set()
        affected_machine_ids: set[int] = set()
        touched_job_ids: List[int] = []

        for idx, raw in enumerate(rows, start=1):
            row_num = int(raw.get("row_number") or (idx + 2))
            order_no = str(raw.get("job_order_no") or "").strip()
            item_desc = str(raw.get("item_description") or "").strip()
            item_no = str(raw.get("item_no") or "1").strip() or "1"
            if item_no.endswith(".0") and item_no[:-2].isdigit():
                item_no = item_no[:-2]
            sr_no = str(raw.get("sr_no") or idx).strip() or str(idx)

            if not order_no:
                validation_errors.append(
                    {"row_number": row_num, "column_name": "Job order no", "message": "Job order no is required"}
                )
                continue
            if not item_desc:
                validation_errors.append(
                    {"row_number": row_num, "column_name": "Item description", "message": "Item description is required"}
                )
                continue

            key = sync_key(order_no, item_no)
            if key in seen_keys:
                validation_errors.append(
                    {
                        "row_number": row_num,
                        "column_name": "Job order no / Item no",
                        "message": f"Duplicate Job order no '{order_no}' + Item no '{item_no}' in spreadsheet",
                    }
                )
                continue
            seen_keys.add(key)

            try:
                req_h = float(raw.get("required_hr"))
                if req_h <= 0:
                    raise ValueError("must be positive")
            except (TypeError, ValueError):
                validation_errors.append(
                    {
                        "row_number": row_num,
                        "column_name": "Required hr",
                        "message": f"Required hr must be > 0 (got '{raw.get('required_hr')}')",
                    }
                )
                continue

            raw_comp = raw.get("completed_hrs")
            if raw_comp is None or str(raw_comp).strip() == "":
                comp_h = 0.0
            else:
                try:
                    comp_h = float(raw_comp)
                    if comp_h < 0:
                        raise ValueError("negative")
                except (TypeError, ValueError):
                    validation_errors.append(
                        {
                            "row_number": row_num,
                            "column_name": "Completed hrs",
                            "message": f"Completed hrs cannot be negative or non-numeric (got '{raw_comp}')",
                        }
                    )
                    continue

            raw_mach = str(raw.get("machine_name") or "").strip()
            matched_machine: Optional[Machine] = None
            if raw_mach:
                mk = raw_mach.upper()
                matched_machine = active_by_name.get(mk) or active_by_code.get(mk)
                if not matched_machine:
                    hint = (
                        " (machine was deleted on website)"
                        if mk in deleted_names
                        else (" (machine is deactivated)" if mk in inactive_names else "")
                    )
                    validation_errors.append(
                        {
                            "row_number": row_num,
                            "column_name": "Machine name",
                            "message": f"Unknown Machine name '{raw_mach}'{hint}. Assign an active machine in MachinaIQ first.",
                        }
                    )
                    continue

            raw_stat = str(raw.get("work_status") or "").strip()
            if raw_stat:
                mapped_stat = CLIENT_STATUS_ALIASES.get(raw_stat.upper())
                if not mapped_stat:
                    validation_errors.append(
                        {
                            "row_number": row_num,
                            "column_name": "Work status",
                            "message": f"Invalid Work status '{raw_stat}'. Allowed: {', '.join(VALID_CLIENT_WORK_STATUSES)}.",
                        }
                    )
                    continue
                requested_running = raw_stat.upper() == "RUNNING"
            else:
                requested_running = False
                if comp_h >= req_h:
                    mapped_stat = "COMPLETED"
                elif comp_h > 0:
                    mapped_stat = "PAUSED"
                elif matched_machine:
                    mapped_stat = "SCHEDULED"
                else:
                    mapped_stat = "PENDING"

            existing_job, canon_job_no = canonical_job_number(
                db,
                company_id=sync_client.company_id,
                job_order_no=order_no,
                item_no=item_no,
            )

            req_m = hours_to_minutes(req_h)
            comp_m = hours_to_minutes(comp_h)
            rem_m = compute_remaining_minutes(req_m, comp_m)
            overrun_m = max(0, comp_m - req_m)

            # Enforce explicit production status & machine validation rules
            if mapped_stat == "SCHEDULED" and matched_machine is None:
                validation_errors.append(
                    {
                        "row_number": row_num,
                        "column_name": "Machine name",
                        "message": "Work status 'SCHEDULED' requires a valid active Machine name.",
                    }
                )
                continue
            if requested_running and (not existing_job or existing_job.status != "RUNNING"):
                validation_errors.append(
                    {
                        "row_number": row_num,
                        "column_name": "Work status",
                        "message": "Work status 'RUNNING' can only be started using the MachinaIQ Live Production timer (use PENDING, SCHEDULED, PAUSED, or COMPLETED in Excel).",
                    }
                )
                continue
            if existing_job:
                if existing_job.status == "CANCELLED" and mapped_stat != "CANCELLED":
                    validation_errors.append(
                        {
                            "row_number": row_num,
                            "column_name": "Work status",
                            "message": "Cancelled job cannot be reopened from Excel. Recreate or restore it in MachinaIQ.",
                        }
                    )
                    continue
                if existing_job.status == "COMPLETED" and mapped_stat in {"PENDING", "SCHEDULED", "PAUSED"} and comp_m >= req_m:
                    validation_errors.append(
                        {
                            "row_number": row_num,
                            "column_name": "Work status",
                            "message": "Job is COMPLETED with Balance Hrs = 0. Increase Required hr above Completed hrs before reopening.",
                        }
                    )
                    continue

            local_payload = {
                "job_order_no": order_no,
                "item_no": item_no,
                "item_description": item_desc,
                "required_hr": round(req_h, 2),
                "completed_hrs": round(comp_h, 2),
                "work_status": raw_stat.upper() if raw_stat else mapped_stat,
                "machine_name": matched_machine.machine_name if matched_machine else "",
            }

            if existing_job:
                server_mach_id = existing_job.assigned_machine_id
                incoming_mach_id = matched_machine.id if matched_machine else None
                changed_fields: List[str] = []
                if existing_job.tool_name.strip() != item_desc:
                    changed_fields.append("item_description")
                if abs(existing_job.required_minutes - req_m) >= 1:
                    changed_fields.append("required_hr")
                if abs(existing_job.completed_minutes - comp_m) >= 1:
                    changed_fields.append("completed_hrs")
                if server_mach_id != incoming_mach_id:
                    changed_fields.append("machine_name")

                # For RUNNING jobs: spreadsheet retains "RUNNING" cleanly when untouched; only changes count
                effective_target_status = (
                    "RUNNING" if (requested_running and existing_job.status == "RUNNING") else mapped_stat
                )
                if raw_stat and existing_job.status != effective_target_status:
                    # Wait: if local requested "IN PROGRESS" -> mapped_stat PAUSED while RUNNING is active timer
                    changed_fields.append("work_status")

                if not changed_fields:
                    existing_job.last_synced_at = _utcnow()
                    unchanged_count += 1
                    continue

                # Protect active RUNNING execution state against static Excel overwrite
                if existing_job.status == "RUNNING" and (
                    "completed_hrs" in changed_fields or "work_status" in changed_fields
                ):
                    msg = "Active RUNNING timer session on website is protected; pause or complete timer before applying spreadsheet changes."
                    execution_warnings.append(f"{order_no} (Item {item_no}): {msg}")
                    c_obj = _upsert_conflict(
                        db,
                        company_id=sync_client.company_id,
                        sync_client_id=sync_client.id,
                        job=existing_job,
                        order_no=order_no,
                        item_no=item_no,
                        local_payload=local_payload,
                        conflicting_fields=changed_fields,
                        note=msg,
                    )
                    conflicts_created.append(
                        {
                            "conflict_id": c_obj.id,
                            "job_id": existing_job.id,
                            "job_order_no": order_no,
                            "item_no": item_no,
                            "conflicting_fields": changed_fields,
                            "reason": msg,
                        }
                    )
                    continue

                # Conflict detection when server revision moved ahead or untracked file attempts overwrite
                base_rev = norm_base_revs.get(key)
                server_rev = int(existing_job.sync_revision or 1)
                if base_rev is None or server_rev > base_rev:
                    msg = (
                        f"Concurrent modification detected (file base revision={base_rev}, server revision={server_rev})."
                        if base_rev is not None
                        else "Record already exists on server with no local baseline revision."
                    )
                    c_obj = _upsert_conflict(
                        db,
                        company_id=sync_client.company_id,
                        sync_client_id=sync_client.id,
                        job=existing_job,
                        order_no=order_no,
                        item_no=item_no,
                        local_payload=local_payload,
                        conflicting_fields=changed_fields,
                        note=msg,
                    )
                    conflicts_created.append(
                        {
                            "conflict_id": c_obj.id,
                            "job_id": existing_job.id,
                            "job_order_no": order_no,
                            "item_no": item_no,
                            "conflicting_fields": changed_fields,
                            "reason": msg,
                        }
                    )
                    continue

                # Safe non-conflicting update from local Excel
                prev_vals = _build_server_snapshot(existing_job)
                existing_job.tool_name = item_desc
                existing_job.job_order_no = order_no
                existing_job.item_no = item_no
                existing_job.required_minutes = req_m
                if comp_m != existing_job.completed_minutes:
                    delta_m = comp_m - existing_job.completed_minutes
                    existing_job.completed_minutes = comp_m
                    db.add(
                        JobProgressEntry(
                            job_id=existing_job.id,
                            machine_id=incoming_mach_id or server_mach_id,
                            entry_type="SYNC_CORRECTION",
                            minutes_delta=delta_m,
                            cumulative_completed_minutes=comp_m,
                            work_date=date.today(),
                            reason=f"Two-way Excel sync ({sync_client.client_name})",
                        )
                    )
                existing_job.remaining_minutes = rem_m
                existing_job.is_overrun = overrun_m > 0
                existing_job.overrun_minutes = overrun_m

                if existing_job.status != mapped_stat and not (existing_job.status == "RUNNING" and requested_running):
                    db.add(
                        JobStatusHistory(
                            job_id=existing_job.id,
                            from_status=existing_job.status,
                            to_status=mapped_stat,
                            reason=f"Excel sync ({sync_client.client_name})",
                        )
                    )
                    existing_job.status = mapped_stat

                if server_mach_id != incoming_mach_id:
                    if server_mach_id:
                        affected_machine_ids.add(server_mach_id)
                        for sq in db.scalars(
                            select(MachineJobQueue).where(
                                MachineJobQueue.job_id == existing_job.id,
                                MachineJobQueue.machine_id == server_mach_id,
                            )
                        ).all():
                            db.delete(sq)
                    existing_job.assigned_machine_id = incoming_mach_id
                    existing_job.assigned_machine = matched_machine
                    if incoming_mach_id:
                        if not db.scalar(
                            select(JobMachineCompatibility).where(
                                JobMachineCompatibility.job_id == existing_job.id,
                                JobMachineCompatibility.machine_id == incoming_mach_id,
                            )
                        ):
                            db.add(JobMachineCompatibility(job_id=existing_job.id, machine_id=incoming_mach_id))
                        if existing_job.status not in ("COMPLETED", "CANCELLED"):
                            db.add(MachineJobQueue(machine_id=incoming_mach_id, job_id=existing_job.id, queue_position=idx))
                if incoming_mach_id:
                    affected_machine_ids.add(incoming_mach_id)

                existing_job.last_synced_at = _utcnow()
                existing_job.sync_revision = server_rev + 1
                updated_count += 1
                touched_job_ids.append(existing_job.id)
                record_audit(
                    db,
                    actor_user_id=None,
                    actor_username=actor.username,
                    action="SYNC_JOB_UPDATE",
                    entity_type="tool_job",
                    entity_id=existing_job.id,
                    previous_values=prev_vals,
                    updated_values=_build_server_snapshot(existing_job),
                    reason=f"Sync client {sync_client.client_name}",
                )
            else:
                if key in tombstone_by_key:
                    tomb = tombstone_by_key[key]
                    snap = json.loads(tomb.server_snapshot_json) if tomb.server_snapshot_json else {}
                    changed_vs_tomb: List[str] = []
                    if snap:
                        if str(snap.get("tool_name") or "").strip() != item_desc:
                            changed_vs_tomb.append("item_description")
                        if abs(float(snap.get("required_hours", req_h)) - round(req_h, 2)) >= 0.02:
                            changed_vs_tomb.append("required_hr")
                        if abs(float(snap.get("completed_hours", comp_h)) - round(comp_h, 2)) >= 0.02:
                            changed_vs_tomb.append("completed_hrs")
                    if changed_vs_tomb or not snap:
                        existing_pending_t = db.scalar(
                            select(SyncConflict).where(
                                SyncConflict.company_id == sync_client.company_id,
                                SyncConflict.job_id.is_(None),
                                SyncConflict.job_order_no == order_no,
                                SyncConflict.item_no == item_no,
                                SyncConflict.status == "PENDING",
                            )
                        )
                        server_deleted_snap = {
                            "deleted_on_server": True,
                            "deleted_source": tomb.deleted_source,
                            "deleted_at": tomb.deleted_at.isoformat() if tomb.deleted_at else None,
                            "reason": tomb.reason,
                            "job_order_no": order_no,
                            "item_no": item_no,
                            **snap,
                        }
                        fields = ["deleted_on_server", *changed_vs_tomb]
                        msg = f"Job {order_no} (Item {item_no}) was deleted on the website while modified or present locally."
                        if existing_pending_t:
                            existing_pending_t.local_payload_json = json.dumps(local_payload)
                            existing_pending_t.server_payload_json = json.dumps(server_deleted_snap)
                            existing_pending_t.conflicting_fields_json = json.dumps(fields)
                            existing_pending_t.resolution_note = msg
                            c_obj = existing_pending_t
                        else:
                            c_obj = SyncConflict(
                                company_id=sync_client.company_id,
                                sync_client_id=sync_client.id,
                                job_id=None,
                                job_order_no=order_no,
                                item_no=item_no,
                                local_payload_json=json.dumps(local_payload),
                                server_payload_json=json.dumps(server_deleted_snap),
                                conflicting_fields_json=json.dumps(fields),
                                status="PENDING",
                                resolution_note=msg,
                            )
                            db.add(c_obj)
                            db.flush()
                        conflicts_created.append(
                            {
                                "conflict_id": c_obj.id,
                                "job_id": None,
                                "job_order_no": order_no,
                                "item_no": item_no,
                                "conflicting_fields": fields,
                                "reason": msg,
                            }
                        )
                        execution_warnings.append(f"{order_no} (Item {item_no}): {msg}")
                    else:
                        execution_warnings.append(
                            f"{order_no} (Item {item_no}): Skipped stale row deleted on website ({tomb.deleted_source})."
                        )
                    continue

                if canon_job_no.lower() in allocated_job_numbers:
                    canon_job_no = f"{order_no}-{item_no}"
                allocated_job_numbers.add(canon_job_no.lower())

                safe_status = mapped_stat

                new_job = ToolJob(
                    company_id=sync_client.company_id,
                    job_number=canon_job_no,
                    serial_number=sr_no,
                    job_order_no=order_no,
                    item_no=item_no,
                    tool_name=item_desc,
                    required_minutes=req_m,
                    completed_minutes=comp_m,
                    remaining_minutes=rem_m,
                    is_overrun=overrun_m > 0,
                    overrun_minutes=overrun_m,
                    assigned_machine_id=matched_machine.id if matched_machine else None,
                    priority="NORMAL",
                    status=safe_status,
                    sync_revision=1,
                    last_synced_at=_utcnow(),
                    notes=f"Synced from local workbook ({sync_client.client_name})",
                )
                db.add(new_job)
                db.flush()
                if matched_machine:
                    db.add(JobMachineCompatibility(job_id=new_job.id, machine_id=matched_machine.id))
                    if safe_status not in ("COMPLETED", "CANCELLED"):
                        db.add(MachineJobQueue(machine_id=matched_machine.id, job_id=new_job.id, queue_position=idx))
                    affected_machine_ids.add(matched_machine.id)
                if comp_m > 0:
                    db.add(
                        JobProgressEntry(
                            job_id=new_job.id,
                            machine_id=matched_machine.id if matched_machine else None,
                            entry_type="SYNC_IMPORT",
                            minutes_delta=comp_m,
                            cumulative_completed_minutes=comp_m,
                            work_date=date.today(),
                            reason=f"Initial progress synced from {sync_client.client_name}",
                        )
                    )
                db.add(
                    JobStatusHistory(
                        job_id=new_job.id,
                        from_status=None,
                        to_status=safe_status,
                        reason=f"Created via Excel sync ({sync_client.client_name})",
                    )
                )
                created_count += 1
                touched_job_ids.append(new_job.id)
                record_audit(
                    db,
                    actor_user_id=None,
                    actor_username=actor.username,
                    action="SYNC_JOB_CREATE",
                    entity_type="tool_job",
                    entity_id=new_job.id,
                    updated_values=_build_server_snapshot(new_job),
                    reason=f"Sync client {sync_client.client_name}",
                )

        # Missing row check: NEVER auto-delete DB jobs when deleted from local Excel
        keys_to_check = set(k.strip().lower() for k in (known_keys if known_keys is not None else norm_base_revs.keys()))
        missing_in_file_jobs: List[Dict[str, Any]] = []
        if keys_to_check:
            active_jobs = db.scalars(
                select(ToolJob).where(
                    ToolJob.company_id == sync_client.company_id,
                    ToolJob.status != "CANCELLED",
                    ToolJob.deleted_at.is_(None),
                )
            ).all()
            for aj in active_jobs:
                k = sync_key(aj.job_order_no or aj.job_number, aj.item_no or aj.serial_number)
                if k in keys_to_check and k not in seen_keys:
                    missing_in_file_jobs.append(
                        {
                            "job_id": aj.id,
                            "job_order_no": aj.job_order_no or aj.job_number,
                            "item_no": aj.item_no or aj.serial_number,
                            "tool_name": aj.tool_name,
                            "status": aj.status,
                            "completed_hrs": round(minutes_to_hours(aj.completed_minutes), 2),
                            "sync_revision": int(aj.sync_revision or 1),
                        }
                    )

        if missing_in_file_jobs:
            record_audit(
                db,
                actor_user_id=None,
                actor_username=actor.username,
                action="SYNC_MISSING_ROW_DETECTED",
                entity_type="sync_client",
                entity_id=sync_client.id,
                updated_values={"missing_job_ids": [m["job_id"] for m in missing_in_file_jobs]},
                reason="Rows deleted in spreadsheet were preserved in DB pending confirmation",
            )

        db.flush()
        for m_id in sorted(affected_machine_ids):
            rebalance_machine_schedule(
                db,
                machine_id=m_id,
                actor=actor,
                trigger_reason=f"sync_push_client_{sync_client.id}",
                account_elapsed_today=True,
                commit=False,
            )

        if created_count or updated_count:
            today = date.today()
            enqueue_report_regeneration(
                db,
                planning_year=today.year,
                planning_month=today.month,
                trigger_reason=f"excel_sync_client_{sync_client.id}",
                triggered_by_id=None,
            )
            emit_realtime_event(
                db,
                event_type="job.updated",
                entity_type="tool_job",
                entity_id=touched_job_ids[0] if touched_job_ids else None,
                payload={"source": "desktop_sync", "created": created_count, "updated": updated_count},
            )

        sync_client.last_seen_at = _utcnow()
        sync_client.last_sync_at = _utcnow()
        if conflicts_created:
            sync_client.last_sync_status = "CONFLICT"
            sync_client.last_error = f"{len(conflicts_created)} conflict(s) require manual resolution"
        elif validation_errors:
            sync_client.last_sync_status = "PARTIAL"
            sync_client.last_error = f"{len(validation_errors)} validation error(s)"
        else:
            sync_client.last_sync_status = "SUCCESS"
            sync_client.last_error = None

        db.flush()
        state = get_sync_state(db, company_id=sync_client.company_id, sync_client=sync_client)

        response_payload = {
            "idempotency_key": idempotency_key,
            "idempotent_replay": False,
            "status": sync_client.last_sync_status,
            "created_count": created_count,
            "updated_count": updated_count,
            "unchanged_count": unchanged_count,
            "conflicts_created": conflicts_created,
            "validation_errors": validation_errors,
            "execution_warnings": execution_warnings,
            "missing_in_file_jobs": missing_in_file_jobs,
            "state": state,
        }

        op = SyncOperationLog(
            sync_client_id=sync_client.id,
            idempotency_key=idempotency_key.strip(),
            direction="PUSH",
            file_checksum=file_checksum,
            status=sync_client.last_sync_status,
            summary_json=json.dumps(
                {
                    "created": created_count,
                    "updated": updated_count,
                    "conflicts": len(conflicts_created),
                    "errors": len(validation_errors),
                    "missing": len(missing_in_file_jobs),
                }
            ),
            response_json=json.dumps(response_payload),
        )
        db.add(op)
        db.commit()
        return response_payload


def resolve_sync_conflict(
    db: Session,
    *,
    conflict_id: int,
    resolution: str,
    actor: WorkspaceActor,
    resolution_note: Optional[str] = None,
    merged_values: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    with _SYNC_LOCK:
        conflict = db.get(SyncConflict, conflict_id)
        if not conflict or conflict.company_id != actor.company_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sync conflict not found")
        if conflict.status != "PENDING":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conflict is already resolved")

        res = resolution.strip().upper()
        if res not in {"KEEP_SERVER", "APPLY_LOCAL", "MERGED"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Resolution must be KEEP_SERVER, APPLY_LOCAL, or MERGED")

        job = db.get(ToolJob, conflict.job_id) if conflict.job_id else None
        if res == "KEEP_SERVER":
            if job:
                job.last_synced_at = _utcnow()
                job.sync_revision = int(job.sync_revision or 1) + 1
            conflict.status = "RESOLVED_KEEP_SERVER"
            conflict.resolution_note = resolution_note
            conflict.resolved_at = _utcnow()
            record_audit(
                db,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="SYNC_CONFLICT_RESOLVE",
                entity_type="sync_conflict",
                entity_id=conflict.id,
                updated_values={"resolution": res},
                reason=resolution_note,
            )
            db.commit()
            return {"conflict_id": conflict.id, "status": conflict.status}

        if not job:
            # Handle deleted_on_server conflict recovery if APPLY_LOCAL or MERGED was chosen explicitly
            local_payload = json.loads(conflict.local_payload_json)
            chosen = {**local_payload, **(merged_values or {})} if res == "MERGED" else local_payload
            order_no = conflict.job_order_no
            item_no = conflict.item_no
            tomb = db.scalar(
                select(SyncDeletedJob).where(
                    SyncDeletedJob.company_id == actor.company_id,
                    func.lower(SyncDeletedJob.job_order_no) == order_no.lower(),
                    func.lower(SyncDeletedJob.item_no) == item_no.lower(),
                )
            )
            if tomb:
                db.delete(tomb)
            req_h = float(chosen.get("required_hr", 1.0))
            comp_h = float(chosen.get("completed_hrs", 0.0))
            req_m = hours_to_minutes(req_h)
            comp_m = hours_to_minutes(comp_h)
            rem_m = compute_remaining_minutes(req_m, comp_m)
            mach_name = str(chosen.get("machine_name") or "").strip()
            target_machine = None
            if mach_name:
                machines = db.scalars(
                    select(Machine).where(Machine.company_id == actor.company_id, Machine.is_active.is_(True), Machine.deleted_at.is_(None))
                ).all()
                target_machine = {m.machine_name.strip().upper(): m for m in machines}.get(mach_name.upper()) or {
                    m.machine_code.strip().upper(): m for m in machines
                }.get(mach_name.upper())
                if target_machine is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Unknown or inactive machine '{mach_name}' in conflict resolution.",
                    )
            archived_job = db.scalar(
                select(ToolJob).where(
                    ToolJob.company_id == actor.company_id,
                    ToolJob.deleted_at.is_not(None),
                    func.lower(func.coalesce(ToolJob.job_order_no, ToolJob.job_number)) == order_no.lower(),
                    func.lower(func.coalesce(ToolJob.item_no, ToolJob.serial_number)) == item_no.lower(),
                )
            )
            raw_stat = str(chosen.get("work_status") or "").strip().upper()
            mapped_stat = CLIENT_STATUS_ALIASES.get(raw_stat, "PAUSED" if comp_m > 0 else ("SCHEDULED" if target_machine else "PENDING"))
            if mapped_stat == "RUNNING":
                mapped_stat = "PAUSED" if comp_m > 0 else ("SCHEDULED" if target_machine else "PENDING")
            if archived_job:
                archived_job.deleted_at = None
                archived_job.tool_name = str(chosen.get("item_description") or archived_job.tool_name).strip()
                archived_job.required_minutes = req_m
                archived_job.completed_minutes = comp_m
                archived_job.remaining_minutes = rem_m
                archived_job.is_overrun = comp_m > req_m
                archived_job.overrun_minutes = max(0, comp_m - req_m)
                archived_job.status = mapped_stat
                archived_job.assigned_machine_id = target_machine.id if target_machine else None
                archived_job.sync_revision = int(archived_job.sync_revision or 1) + 1
                restored_job = archived_job
            else:
                _, canon_no = canonical_job_number(db, company_id=actor.company_id, job_order_no=order_no, item_no=item_no)
                restored_job = ToolJob(
                    company_id=actor.company_id,
                    job_number=canon_no,
                    serial_number=item_no,
                    job_order_no=order_no,
                    item_no=item_no,
                    tool_name=str(chosen.get("item_description") or order_no).strip(),
                    required_minutes=req_m,
                    completed_minutes=comp_m,
                    remaining_minutes=rem_m,
                    is_overrun=comp_m > req_m,
                    overrun_minutes=max(0, comp_m - req_m),
                    assigned_machine_id=target_machine.id if target_machine else None,
                    priority="NORMAL",
                    status=mapped_stat,
                    sync_revision=1,
                    last_synced_at=_utcnow(),
                )
                db.add(restored_job)
                db.flush()
            if target_machine:
                if not db.scalar(select(MachineJobQueue).where(MachineJobQueue.machine_id == target_machine.id, MachineJobQueue.job_id == restored_job.id)):
                    db.add(MachineJobQueue(machine_id=target_machine.id, job_id=restored_job.id, queue_position=1))
                rebalance_machine_schedule(db, machine_id=target_machine.id, actor=actor, trigger_reason=f"sync_conflict_{conflict.id}", commit=False)
            conflict.job_id = restored_job.id
            conflict.status = f"RESOLVED_{res}"
            conflict.resolution_note = resolution_note
            conflict.resolved_at = _utcnow()
            record_audit(
                db,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="SYNC_CONFLICT_RESOLVE",
                entity_type="sync_conflict",
                entity_id=conflict.id,
                updated_values={"restored_job": _build_server_snapshot(restored_job)},
                reason=resolution_note,
            )
            emit_realtime_event(db, event_type="job.updated", entity_type="tool_job", entity_id=restored_job.id, payload={"conflict_resolved": conflict.id})
            db.commit()
            return {"conflict_id": conflict.id, "status": conflict.status, "job": _build_server_snapshot(restored_job)}

        local_payload = json.loads(conflict.local_payload_json)
        chosen = {**local_payload, **(merged_values or {})} if res == "MERGED" else local_payload

        # Guard running jobs: require pause/complete if modifying completed hours or work_status away from RUNNING
        if job.status == "RUNNING":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Job has an active RUNNING timer session. Pause or complete the running timer before applying spreadsheet conflict changes.",
            )

        prev_snap = _build_server_snapshot(job)
        req_h = float(chosen.get("required_hr", minutes_to_hours(job.required_minutes)))
        comp_h = float(chosen.get("completed_hrs", minutes_to_hours(job.completed_minutes)))
        if req_h <= 0 or comp_h < 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid hours in conflict resolution")

        mach_name = str(chosen.get("machine_name") or "").strip()
        target_machine: Optional[Machine] = None
        if mach_name:
            machines = db.scalars(select(Machine).where(Machine.company_id == actor.company_id, Machine.is_active.is_(True), Machine.deleted_at.is_(None))).all()
            by_name = {m.machine_name.strip().upper(): m for m in machines}
            by_code = {m.machine_code.strip().upper(): m for m in machines}
            target_machine = by_name.get(mach_name.upper()) or by_code.get(mach_name.upper())
            if not target_machine:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown or inactive machine '{mach_name}'")

        req_m = hours_to_minutes(req_h)
        comp_m = hours_to_minutes(comp_h)
        rem_m = compute_remaining_minutes(req_m, comp_m)
        overrun_m = max(0, comp_m - req_m)

        job.tool_name = str(chosen.get("item_description") or job.tool_name).strip()
        job.required_minutes = req_m
        if comp_m != job.completed_minutes:
            delta_m = comp_m - job.completed_minutes
            job.completed_minutes = comp_m
            db.add(
                JobProgressEntry(
                    job_id=job.id,
                    machine_id=target_machine.id if target_machine else job.assigned_machine_id,
                    recorded_by_id=actor.id,
                    entry_type="SYNC_CONFLICT_RESOLUTION",
                    minutes_delta=delta_m,
                    cumulative_completed_minutes=comp_m,
                    work_date=date.today(),
                    reason=resolution_note or f"Conflict #{conflict.id} resolved ({res})",
                )
            )
        job.remaining_minutes = rem_m
        job.is_overrun = overrun_m > 0
        job.overrun_minutes = overrun_m

        raw_stat = str(chosen.get("work_status") or "").strip().upper()
        mapped_stat = CLIENT_STATUS_ALIASES.get(raw_stat, job.status)
        if mapped_stat == "RUNNING":
            mapped_stat = "PAUSED" if comp_m > 0 else ("SCHEDULED" if target_machine else "PENDING")
        job.status = mapped_stat

        affected_machines = set()
        if job.assigned_machine_id:
            affected_machines.add(job.assigned_machine_id)
        if target_machine:
            affected_machines.add(target_machine.id)
        if "machine_name" in chosen:
            job.assigned_machine_id = target_machine.id if target_machine else None
            job.assigned_machine = target_machine
            if target_machine and not db.scalar(
                select(JobMachineCompatibility).where(
                    JobMachineCompatibility.job_id == job.id,
                    JobMachineCompatibility.machine_id == target_machine.id,
                )
            ):
                db.add(JobMachineCompatibility(job_id=job.id, machine_id=target_machine.id))

        job.last_synced_at = _utcnow()
        job.sync_revision = int(job.sync_revision or 1) + 1
        conflict.status = f"RESOLVED_{res}"
        conflict.resolution_note = resolution_note
        conflict.resolved_at = _utcnow()

        db.flush()
        for m_id in sorted(affected_machines):
            rebalance_machine_schedule(
                db,
                machine_id=m_id,
                actor=actor,
                trigger_reason=f"sync_conflict_{conflict.id}",
                account_elapsed_today=True,
                commit=False,
            )

        today = date.today()
        enqueue_report_regeneration(db, planning_year=today.year, planning_month=today.month, trigger_reason="sync_conflict_resolved", triggered_by_id=actor.id)
        emit_realtime_event(db, event_type="job.updated", entity_type="tool_job", entity_id=job.id, payload={"conflict_resolved": conflict.id})
        record_audit(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="SYNC_CONFLICT_RESOLVE",
            entity_type="sync_conflict",
            entity_id=conflict.id,
            previous_values=prev_snap,
            updated_values=_build_server_snapshot(job),
            reason=resolution_note,
        )
        db.commit()
        return {"conflict_id": conflict.id, "status": conflict.status, "job": _build_server_snapshot(job)}


def confirm_delete_missing_jobs(
    db: Session,
    *,
    sync_client: SyncClient,
    job_ids: List[int],
    reason: str,
) -> Dict[str, Any]:
    actor = WorkspaceActor(company_id=sync_client.company_id, username=f"sync:{sync_client.client_name}")
    cancelled_ids: List[int] = []
    skipped_running_ids: List[int] = []
    for jid in job_ids:
        job = db.get(ToolJob, jid)
        if not job or job.company_id != sync_client.company_id or job.deleted_at is not None:
            continue
        try:
            delete_job_safely(db, job_id=jid, actor=actor, reason=reason, source="EXCEL_SYNC_CONFIRM")
            cancelled_ids.append(jid)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_409_CONFLICT:
                skipped_running_ids.append(jid)
            else:
                raise
    return {"cancelled_ids": cancelled_ids, "skipped_running_ids": skipped_running_ids}
