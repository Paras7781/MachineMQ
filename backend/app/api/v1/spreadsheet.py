"""In-application 9-column Spreadsheet View API backed directly by ToolJob (single source of truth)."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.job import (
    JobMachineCompatibility,
    JobProgressEntry,
    JobStatusHistory,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine
from app.reporting.client_schedule_codec import (
    CLIENT_STATUS_ALIASES,
    VALID_CLIENT_WORK_STATUSES,
    _clean_item_no,
    canonical_job_number,
    generate_auto_job_number,
    generate_client_schedule_csv,
    generate_client_schedule_excel,
)
from app.scheduling.calculations import compute_remaining_minutes, hours_to_minutes, minutes_to_hours
from app.scheduling.engine import rebalance_machine_schedule
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration

router = APIRouter(prefix="/jobs/spreadsheet", tags=["In-App Spreadsheet View"])


class SpreadsheetRowInput(BaseModel):
    client_row_id: str = Field(..., min_length=1, max_length=120)
    job_id: Optional[int] = None
    base_revision: Optional[int] = None
    force_overwrite: bool = False
    job_order_no: Any = ""
    item_description: Any = ""
    item_no: Any = "1"
    required_hr: Any = None
    completed_hrs: Any = 0
    work_status: Any = ""
    machine_name: Any = ""


class SpreadsheetBatchSaveRequest(BaseModel):
    rows: List[SpreadsheetRowInput] = Field(..., min_length=1, max_length=250)


def _serialize_sheet_row(job: ToolJob, sr_no: int) -> Dict[str, Any]:
    req_h = round(minutes_to_hours(job.required_minutes), 2)
    comp_h = round(minutes_to_hours(job.completed_minutes), 2)
    is_incomplete = job.required_minutes <= 0
    bal_h = round(minutes_to_hours(compute_remaining_minutes(job.required_minutes, job.completed_minutes)), 2) if not is_incomplete else 0.0
    overrun_h = round(minutes_to_hours(max(0, job.completed_minutes - job.required_minutes)), 2) if not is_incomplete else 0.0
    return {
        "sr_no": sr_no,
        "job_id": job.id,
        "job_number": job.job_number,
        "job_order_no": (job.job_order_no or job.job_number or "").strip(),
        "item_description": job.tool_name,
        "item_no": _clean_item_no(job.item_no or job.serial_number, "1"),
        "required_hr": req_h,
        "completed_hrs": comp_h,
        "balance_hrs": bal_h,
        "is_incomplete": is_incomplete,
        "is_overrun": bool(overrun_h > 0),
        "overrun_hours": overrun_h,
        "work_status": job.status,
        "machine_id": job.assigned_machine_id,
        "machine_name": job.assigned_machine.machine_name if job.assigned_machine else "",
        "sync_revision": int(getattr(job, "sync_revision", 1) or 1),
        "priority": job.priority,
        "is_urgent": bool(job.is_urgent),
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


@router.get("")
def get_spreadsheet_data(
    include_cancelled: bool = Query(False),
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    stmt = (
        select(ToolJob)
        .options(joinedload(ToolJob.assigned_machine))
        .where(ToolJob.company_id == actor.company_id, ToolJob.deleted_at.is_(None))
    )
    if not include_cancelled:
        stmt = stmt.where(ToolJob.status != "CANCELLED")
    jobs = db.scalars(stmt.order_by(ToolJob.is_urgent.desc(), ToolJob.id.asc())).unique().all()

    machines = db.scalars(
        select(Machine)
        .where(Machine.company_id == actor.company_id, Machine.is_active.is_(True), Machine.deleted_at.is_(None))
        .order_by(Machine.sort_order, Machine.machine_name)
    ).all()

    return {
        "rows": [_serialize_sheet_row(j, idx) for idx, j in enumerate(jobs, start=1)],
        "machines": [
            {
                "id": m.id,
                "machine_code": m.machine_code,
                "machine_name": m.machine_name,
                "category_id": m.category_id,
                "daily_available_hours": round(minutes_to_hours(m.daily_available_minutes), 2),
            }
            for m in machines
        ],
        "valid_statuses": VALID_CLIENT_WORK_STATUSES,
        "editable_statuses": [s for s in VALID_CLIENT_WORK_STATUSES if s != "RUNNING"],
        "total": len(jobs),
        "server_time": datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).isoformat(),
    }


@router.get("/export")
def export_spreadsheet_file(
    format: str = Query("xlsx"),
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    fmt = format.strip().lower()
    if fmt not in ("xlsx", "csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Format must be xlsx or csv")

    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / f"MachinaIQ_Master_Schedule_{today.isoformat()}.{fmt}"
        if fmt == "xlsx":
            generate_client_schedule_excel(db, output_path=out_path, company_id=actor.company_id, blank_template=False)
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            generate_client_schedule_csv(db, output_path=out_path, company_id=actor.company_id, blank_template=False)
            media_type = "text/csv; charset=utf-8"
        raw = out_path.read_bytes()
    return Response(
        content=raw,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="MachinaIQ_Master_Schedule_{today.isoformat()}.{fmt}"'},
    )


@router.post("/batch-save")
def batch_save_spreadsheet_rows(
    payload: SpreadsheetBatchSaveRequest,
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    """
    Save edited or new rows directly into ToolJob with per-row validation, status transition checks,
    optimistic concurrency (base_revision -> conflict status), scheduling rebalance, audit, and SSE.
    """
    machines = db.scalars(
        select(Machine).where(Machine.company_id == actor.company_id)
    ).all()
    active_by_name = {m.machine_name.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
    active_by_code = {m.machine_code.strip().upper(): m for m in machines if m.is_active and m.deleted_at is None}
    inactive_names = {
        m.machine_name.strip().upper() for m in machines if not m.is_active or m.deleted_at is not None
    } | {
        m.machine_code.strip().upper() for m in machines if not m.is_active or m.deleted_at is not None
    }

    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    results: List[Dict[str, Any]] = []
    affected_machine_ids: set[int] = set()
    touched_job_ids: List[int] = []
    created_count = 0
    updated_count = 0
    seen_batch_keys: set[tuple[str, str]] = set()
    allocated_auto_nums: set[str] = set()

    for idx, row in enumerate(payload.rows, start=1):
        order_raw = _clean_item_no(row.job_order_no, "")
        item_desc = str(row.item_description or "").strip()
        item_no = _clean_item_no(row.item_no, "1")
        raw_req_str = "" if row.required_hr is None else str(row.required_hr).strip()
        raw_comp_str = "" if row.completed_hrs is None else str(row.completed_hrs).strip()
        raw_stat = str(row.work_status or "").strip()
        raw_mach = str(row.machine_name or "").strip()

        # Ignore completely empty draft rows (when creating a new job with zero fields entered)
        if row.job_id is None and not any([order_raw, item_desc, raw_req_str, raw_mach, raw_stat and raw_stat.upper() != "PENDING"]) and (raw_comp_str in ("", "0", "0.0")):
            results.append({
                "client_row_id": row.client_row_id,
                "job_id": None,
                "status": "skipped",
                "message": "Empty row ignored.",
            })
            continue

        if order_raw:
            batch_key = (order_raw.lower(), item_no.lower())
            if batch_key in seen_batch_keys:
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": row.job_id,
                    "status": "error",
                    "column": "job_order_no",
                    "message": f"Duplicate Job order no '{order_raw}' + Item no '{item_no}' in submitted changes.",
                })
                continue
            seen_batch_keys.add(batch_key)

        # Required hr is optional for incomplete/draft jobs; negative or non-numeric rejected
        if raw_req_str == "":
            req_h = 0.0
        else:
            try:
                req_h = float(raw_req_str)
                if req_h < 0:
                    raise ValueError("negative")
            except (TypeError, ValueError):
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": row.job_id,
                    "status": "error",
                    "column": "required_hr",
                    "message": f"Required hr cannot be negative or non-numeric (got '{row.required_hr}').",
                })
                continue

        if raw_comp_str == "":
            comp_h = 0.0
        else:
            try:
                comp_h = float(raw_comp_str)
                if comp_h < 0:
                    raise ValueError("negative")
            except (TypeError, ValueError):
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": row.job_id,
                    "status": "error",
                    "column": "completed_hrs",
                    "message": f"Completed hrs must be 0 or greater (got '{raw_comp_str}').",
                })
                continue

        matched_machine: Optional[Machine] = None
        if raw_mach:
            mk = raw_mach.upper()
            matched_machine = active_by_name.get(mk) or active_by_code.get(mk)
            if not matched_machine:
                hint = " (machine is inactive or deleted)" if mk in inactive_names else ""
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": row.job_id,
                    "status": "error",
                    "column": "machine_name",
                    "message": f"Unknown Machine name '{raw_mach}'{hint}. Select an active machine.",
                })
                continue

        if raw_stat:
            mapped_stat = CLIENT_STATUS_ALIASES.get(raw_stat.upper())
            if not mapped_stat:
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": row.job_id,
                    "status": "error",
                    "column": "work_status",
                    "message": f"Invalid Work status '{raw_stat}'. Allowed: {', '.join(VALID_CLIENT_WORK_STATUSES)}.",
                })
                continue
            requested_running = raw_stat.upper() == "RUNNING"
        else:
            requested_running = False
            mapped_stat = "PENDING"

        req_m = hours_to_minutes(req_h)
        comp_m = hours_to_minutes(comp_h)
        rem_m = compute_remaining_minutes(req_m, comp_m) if req_m > 0 else 0
        overrun_m = max(0, comp_m - req_m) if req_m > 0 else 0

        # Auto-generate unique internal identifier if Job order no is blank
        order_no = order_raw
        if not order_no and row.job_id is None:
            order_no = generate_auto_job_number(
                db, company_id=actor.company_id, allocated_numbers=allocated_auto_nums
            )
            allocated_auto_nums.add(order_no.lower())

        # ---- UPDATE EXISTING JOB ----
        if row.job_id is not None:
            job = db.scalar(
                select(ToolJob)
                .options(joinedload(ToolJob.assigned_machine))
                .where(
                    ToolJob.id == row.job_id,
                    ToolJob.company_id == actor.company_id,
                    ToolJob.deleted_at.is_(None),
                )
            )
            if not job:
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": row.job_id,
                    "status": "conflict",
                    "column": "job_order_no",
                    "message": "This job was deleted or archived by another user.",
                    "server_row": None,
                })
                continue

            server_rev = int(getattr(job, "sync_revision", 1) or 1)
            if not row.force_overwrite and row.base_revision is not None and server_rev != int(row.base_revision):
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": job.id,
                    "status": "conflict",
                    "column": "job_order_no",
                    "message": f"Updated by another user or page (your revision {row.base_revision}, server revision {server_rev}).",
                    "server_row": _serialize_sheet_row(job, idx),
                })
                continue

            # Keep existing job_order_no when editing and blanking isn't intended
            if not order_no:
                order_no = (job.job_order_no or job.job_number or "").strip()

            # Check duplicate (job_order_no, item_no) against OTHER active jobs
            dup_other = db.scalar(
                select(ToolJob.id).where(
                    ToolJob.company_id == actor.company_id,
                    ToolJob.deleted_at.is_(None),
                    ToolJob.id != job.id,
                    func.lower(func.coalesce(ToolJob.job_order_no, ToolJob.job_number)) == order_no.lower(),
                    func.lower(func.coalesce(ToolJob.item_no, ToolJob.serial_number)) == item_no.lower(),
                )
            )
            if dup_other:
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": job.id,
                    "status": "error",
                    "column": "job_order_no",
                    "message": f"Another job already uses Job order no '{order_no}' + Item no '{item_no}'.",
                })
                continue

            # Guard active RUNNING timer state
            changing_timer_fields = (
                abs(job.completed_minutes - comp_m) >= 1
                or (raw_stat and not (requested_running and job.status == "RUNNING") and job.status != mapped_stat)
            )
            if job.status == "RUNNING" and changing_timer_fields:
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": job.id,
                    "status": "conflict",
                    "column": "work_status",
                    "message": "Job is currently RUNNING with an active timer. Pause or complete it in Operator Workspace first.",
                    "server_row": _serialize_sheet_row(job, idx),
                })
                continue

            if requested_running and job.status != "RUNNING":
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": job.id,
                    "status": "error",
                    "column": "work_status",
                    "message": "Work status 'RUNNING' can only be started via the Operator Workspace live timer.",
                })
                continue
            if mapped_stat == "SCHEDULED" and (matched_machine is None or req_m <= 0):
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": job.id,
                    "status": "error",
                    "column": "required_hr" if req_m <= 0 else "machine_name",
                    "message": "Work status 'SCHEDULED' requires Required hr > 0 and an active Machine name.",
                })
                continue
            if job.status == "CANCELLED" and mapped_stat != "CANCELLED":
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": job.id,
                    "status": "error",
                    "column": "work_status",
                    "message": "Cancelled jobs cannot be reopened from Spreadsheet View.",
                })
                continue
            if job.status == "COMPLETED" and mapped_stat in {"PENDING", "SCHEDULED", "PAUSED"} and req_m > 0 and comp_m >= req_m:
                results.append({
                    "client_row_id": row.client_row_id,
                    "job_id": job.id,
                    "status": "error",
                    "column": "work_status",
                    "message": "Job is COMPLETED with 0 Balance Hrs. Increase Required hr above Completed hrs before reopening.",
                })
                continue

            prev_vals = _serialize_sheet_row(job, idx)
            prev_machine_id = job.assigned_machine_id
            incoming_machine_id = matched_machine.id if matched_machine else None

            job.job_order_no = order_no
            job.item_no = item_no
            job.tool_name = item_desc
            job.required_minutes = req_m
            if comp_m != job.completed_minutes:
                delta_m = comp_m - job.completed_minutes
                job.completed_minutes = comp_m
                db.add(
                    JobProgressEntry(
                        job_id=job.id,
                        machine_id=incoming_machine_id or prev_machine_id,
                        recorded_by_id=actor.id,
                        entry_type="SPREADSHEET_EDIT",
                        minutes_delta=delta_m,
                        cumulative_completed_minutes=comp_m,
                        work_date=today,
                        reason="Updated in Tool Jobs Spreadsheet View",
                    )
                )
            job.remaining_minutes = rem_m
            job.is_overrun = overrun_m > 0
            job.overrun_minutes = overrun_m

            if raw_stat and job.status != mapped_stat and not (job.status == "RUNNING" and requested_running):
                db.add(
                    JobStatusHistory(
                        job_id=job.id,
                        from_status=job.status,
                        to_status=mapped_stat,
                        changed_by_id=actor.id,
                        reason="Spreadsheet View edit",
                    )
                )
                job.status = mapped_stat

            if prev_machine_id != incoming_machine_id:
                if prev_machine_id:
                    affected_machine_ids.add(prev_machine_id)
                    for sq in db.scalars(
                        select(MachineJobQueue).where(
                            MachineJobQueue.job_id == job.id,
                            MachineJobQueue.machine_id == prev_machine_id,
                        )
                    ).all():
                        db.delete(sq)
                job.assigned_machine_id = incoming_machine_id
                job.assigned_machine = matched_machine
                if incoming_machine_id:
                    if not db.scalar(
                        select(JobMachineCompatibility).where(
                            JobMachineCompatibility.job_id == job.id,
                            JobMachineCompatibility.machine_id == incoming_machine_id,
                        )
                    ):
                        db.add(JobMachineCompatibility(job_id=job.id, machine_id=incoming_machine_id))
                    if job.status not in ("COMPLETED", "CANCELLED") and req_m > 0:
                        db.add(MachineJobQueue(machine_id=incoming_machine_id, job_id=job.id, queue_position=idx))
            if incoming_machine_id:
                affected_machine_ids.add(incoming_machine_id)

            job.sync_revision = server_rev + 1
            job.updated_at = datetime.now(timezone.utc)
            db.flush()
            updated_count += 1
            touched_job_ids.append(job.id)
            record_audit(
                db,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="SPREADSHEET_JOB_UPDATE",
                entity_type="tool_job",
                entity_id=job.id,
                previous_values=prev_vals,
                updated_values=_serialize_sheet_row(job, idx),
                reason="In-app Spreadsheet View edit",
            )
            results.append({
                "client_row_id": row.client_row_id,
                "job_id": job.id,
                "status": "saved",
                "action": "updated",
                "server_row": _serialize_sheet_row(job, idx),
            })
            continue

        # ---- CREATE NEW JOB ----
        if requested_running:
            results.append({
                "client_row_id": row.client_row_id,
                "job_id": None,
                "status": "error",
                "column": "work_status",
                "message": "Work status 'RUNNING' can only be started via the Operator Workspace live timer.",
            })
            continue
        if mapped_stat == "SCHEDULED" and (matched_machine is None or req_m <= 0):
            results.append({
                "client_row_id": row.client_row_id,
                "job_id": None,
                "status": "error",
                "column": "required_hr" if req_m <= 0 else "machine_name",
                "message": "Work status 'SCHEDULED' requires Required hr > 0 and an active Machine name.",
            })
            continue

        existing_dup, canon_job_no = canonical_job_number(
            db,
            company_id=actor.company_id,
            job_order_no=order_no,
            item_no=item_no,
        )
        if existing_dup is not None:
            results.append({
                "client_row_id": row.client_row_id,
                "job_id": None,
                "status": "error",
                "column": "job_order_no",
                "message": f"Job order no '{order_no}' (Item {item_no}) already exists. Edit the existing row instead of duplicating.",
            })
            continue

        new_job = ToolJob(
            company_id=actor.company_id,
            job_number=canon_job_no,
            serial_number=item_no,
            job_order_no=order_no,
            item_no=item_no,
            tool_name=item_desc,
            required_minutes=req_m,
            completed_minutes=comp_m,
            remaining_minutes=rem_m,
            is_overrun=overrun_m > 0,
            overrun_minutes=overrun_m,
            assigned_machine_id=matched_machine.id if matched_machine else None,
            assigned_machine=matched_machine,
            priority="NORMAL",
            status=mapped_stat,
            sync_revision=1,
            notes="Created in Tool Jobs Spreadsheet View",
        )
        db.add(new_job)
        db.flush()
        if matched_machine:
            db.add(JobMachineCompatibility(job_id=new_job.id, machine_id=matched_machine.id))
            if mapped_stat not in ("COMPLETED", "CANCELLED") and req_m > 0:
                db.add(MachineJobQueue(machine_id=matched_machine.id, job_id=new_job.id, queue_position=idx))
                affected_machine_ids.add(matched_machine.id)
        if comp_m > 0:
            db.add(
                JobProgressEntry(
                    job_id=new_job.id,
                    machine_id=matched_machine.id if matched_machine else None,
                    recorded_by_id=actor.id,
                    entry_type="SPREADSHEET_CREATE",
                    minutes_delta=comp_m,
                    cumulative_completed_minutes=comp_m,
                    work_date=today,
                    reason="Initial progress entered in Spreadsheet View",
                )
            )
        db.add(
            JobStatusHistory(
                job_id=new_job.id,
                from_status=None,
                to_status=mapped_stat,
                changed_by_id=actor.id,
                reason="Created via Spreadsheet View",
            )
        )
        created_count += 1
        touched_job_ids.append(new_job.id)
        record_audit(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="SPREADSHEET_JOB_CREATE",
            entity_type="tool_job",
            entity_id=new_job.id,
            updated_values=_serialize_sheet_row(new_job, idx),
            reason="In-app Spreadsheet View create",
        )
        results.append({
            "client_row_id": row.client_row_id,
            "job_id": new_job.id,
            "status": "saved",
            "action": "created",
            "server_row": _serialize_sheet_row(new_job, idx),
        })

    if created_count or updated_count:
        db.flush()
        for m_id in sorted(affected_machine_ids):
            rebalance_machine_schedule(
                db,
                machine_id=m_id,
                actor=actor,
                trigger_reason="spreadsheet_batch_save",
                account_elapsed_today=True,
                commit=False,
            )
        enqueue_report_regeneration(
            db,
            company_id=actor.company_id,
            planning_year=today.year,
            planning_month=today.month,
            trigger_reason="spreadsheet_batch_save",
            triggered_by_id=actor.id,
        )
        emit_realtime_event(
            db,
            company_id=actor.company_id,
            event_type="job.updated",
            entity_type="tool_job",
            entity_id=touched_job_ids[0] if touched_job_ids else None,
            payload={"source": "spreadsheet_view", "created": created_count, "updated": updated_count},
        )
        db.commit()
    else:
        db.commit()

    return {
        "created_count": created_count,
        "updated_count": updated_count,
        "results": results,
    }
