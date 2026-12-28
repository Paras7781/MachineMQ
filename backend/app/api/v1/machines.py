import re
from datetime import datetime, timezone
from threading import Lock
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.calendar import CapacityException, MachineDowntime, MachineShiftAssignment
from app.models.job import (
    DailyMachineAllocation,
    JobExecutionSession,
    JobInterruption,
    JobMachineCompatibility,
    JobProgressEntry,
    JobScheduleSegment,
    MachineJobQueue,
    ToolJob,
)
from app.models.machine import Machine, MachineCapability, MachineCategory, MachineFamily
from app.scheduling.calculations import get_machine_day_summary, hours_to_minutes, minutes_to_hours
from app.scheduling.engine import rebalance_machine_schedule
from app.schemas.machine import (
    MachineCategoryCreate,
    MachineCreate,
    MachineFamilyCreate,
    MachineOut,
    MachineUpdate,
)
from app.services.audit_service import record_audit
from app.services.machine_family_service import (
    ensure_families_for_existing_machines,
    format_machine_code,
    format_machine_name,
    list_machine_families_with_suggestions,
    next_available_sequence,
    resolve_or_create_family,
    suggest_next_machine_identity,
)
from app.services.realtime_service import emit_realtime_event
from app.services.report_queue_service import enqueue_report_regeneration

router = APIRouter(prefix="/machines", tags=["Machines"])
_machine_create_lock = Lock()


def _serialize_machine(m: Machine) -> MachineOut:
    return MachineOut(
        id=m.id,
        machine_code=m.machine_code,
        machine_name=m.machine_name,
        category_id=m.category_id,
        category_name=m.category.name if m.category else "",
        machine_family_id=m.machine_family_id,
        machine_family_name=m.family.name if m.family else None,
        manufacturer=m.manufacturer,
        model=m.model,
        specifications=m.specifications,
        machining_dimensions=m.machining_dimensions,
        daily_available_hours=minutes_to_hours(m.daily_available_minutes),
        default_shift_config=m.default_shift_config,
        location=m.location,
        operational_status=m.operational_status,
        is_active=m.is_active,
        supported_operations=[c.operation_type for c in m.capabilities],
        notes=m.notes,
        sort_order=m.sort_order,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


@router.get("/families")
def list_machine_families(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    rows = list_machine_families_with_suggestions(db, current_user.company_id)
    db.commit()
    return rows


@router.post("/families", status_code=status.HTTP_201_CREATED)
def create_machine_family(
    payload: MachineFamilyCreate,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    fam = resolve_or_create_family(
        db,
        company_id=current_user.company_id,
        new_family_name=payload.name,
        new_family_code_prefix=payload.code_prefix,
    )
    if fam and payload.description:
        fam.description = payload.description
    db.commit()
    sug = suggest_next_machine_identity(db, company_id=current_user.company_id, family_id=fam.id)
    return {
        "id": fam.id,
        "name": fam.name,
        "code_prefix": fam.code_prefix,
        "name_prefix": fam.name_prefix,
        "next_sequence": fam.next_sequence,
        "suggested_code": sug["suggested_code"],
        "suggested_name": sug["suggested_name"],
        "machines_count": 0,
    }


@router.delete("/families/{family_id}")
def delete_machine_family(
    family_id: int,
    reason: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    fam = db.scalar(
        select(MachineFamily).where(
            MachineFamily.id == family_id,
            MachineFamily.company_id == current_user.company_id,
        )
    )
    if not fam:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine family not found")

    in_use = db.scalars(
        select(Machine).where(
            Machine.company_id == current_user.company_id,
            Machine.machine_family_id == fam.id,
            Machine.deleted_at.is_(None),
        )
    ).all()
    if in_use:
        codes = ", ".join(m.machine_code for m in in_use[:5])
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete machine family '{fam.name}': still used by {len(in_use)} machine(s) ({codes}).",
        )

    # Detach any archived/deleted historical machines before removing the family definition
    archived_refs = db.scalars(
        select(Machine).where(Machine.machine_family_id == fam.id, Machine.deleted_at.is_not(None))
    ).all()
    for am in archived_refs:
        am.machine_family_id = None

    fam_name = fam.name
    fam_prefix = fam.code_prefix
    db.delete(fam)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_FAMILY_DELETE",
        entity_type="machine_family",
        entity_id=family_id,
        previous_values={"name": fam_name, "code_prefix": fam_prefix},
        reason=reason,
    )
    emit_realtime_event(
        db,
        event_type="machine.updated",
        entity_type="machine_family",
        entity_id=family_id,
        payload={"deleted": True, "family_id": family_id},
    )
    db.commit()
    return {"id": family_id, "deleted": True, "name": fam_name}


@router.get("/families/suggest")
def suggest_machine_code_and_name(
    family_id: Optional[int] = Query(None),
    new_family_name: Optional[str] = Query(None),
    new_family_code_prefix: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    res = suggest_next_machine_identity(
        db,
        company_id=current_user.company_id,
        family_id=family_id,
        new_family_name=new_family_name,
        new_family_code_prefix=new_family_code_prefix,
    )
    db.commit()
    return res


@router.get("/categories")
def list_categories(
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    cats = db.scalars(
        select(MachineCategory)
        .where(
            MachineCategory.company_id == current_user.company_id,
            MachineCategory.deleted_at.is_(None),
        )
        .order_by(MachineCategory.sort_order, MachineCategory.name)
    ).all()
    return [
        {"id": c.id, "code": c.code, "name": c.name, "description": c.description, "sort_order": c.sort_order}
        for c in cats
    ]


@router.post("/categories", status_code=status.HTTP_201_CREATED)
def create_category(
    payload: MachineCategoryCreate,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    existing = db.scalar(
        select(MachineCategory).where(
            MachineCategory.company_id == current_user.company_id,
            MachineCategory.code == payload.code,
            MachineCategory.deleted_at.is_(None),
        )
    )
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Category code already exists")
    cat = MachineCategory(
        company_id=current_user.company_id,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        sort_order=payload.sort_order,
    )
    db.add(cat)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_CATEGORY_CREATE",
        entity_type="machine_category",
        entity_id=None,
        updated_values={"code": payload.code, "name": payload.name},
    )
    emit_realtime_event(db, event_type="machine.updated", entity_type="machine_category", entity_id=None, payload={"category_created": payload.name})
    db.commit()
    db.refresh(cat)
    return {"id": cat.id, "code": cat.code, "name": cat.name}


@router.delete("/categories/{category_id}")
def delete_category(
    category_id: int,
    reason: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    cat = db.scalar(
        select(MachineCategory).where(
            MachineCategory.id == category_id,
            MachineCategory.company_id == current_user.company_id,
            MachineCategory.deleted_at.is_(None),
        )
    )
    if not cat:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine category not found")

    active_refs = db.scalars(
        select(Machine).where(
            Machine.company_id == current_user.company_id,
            Machine.category_id == cat.id,
            Machine.deleted_at.is_(None),
        )
    ).all()
    if active_refs:
        codes = ", ".join(m.machine_code for m in active_refs[:5])
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete category '{cat.name}': {len(active_refs)} machine(s) ({codes}) are assigned to it. Reassign those machines first.",
        )

    archived_ref_count = int(
        db.scalar(select(func.count(Machine.id)).where(Machine.category_id == cat.id, Machine.deleted_at.is_not(None)))
        or 0
    )
    cat_name = cat.name
    cat_code = cat.code
    mode = "archived" if archived_ref_count > 0 else "deleted"
    if archived_ref_count > 0:
        cat.deleted_at = datetime.now(timezone.utc)
    else:
        db.delete(cat)

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_CATEGORY_DELETE",
        entity_type="machine_category",
        entity_id=category_id,
        previous_values={"code": cat_code, "name": cat_name},
        updated_values={"mode": mode},
        reason=reason,
    )
    emit_realtime_event(
        db,
        event_type="machine.updated",
        entity_type="machine_category",
        entity_id=category_id,
        payload={"deleted": True, "category_id": category_id},
    )
    db.commit()
    return {"id": category_id, "deleted": True, "mode": mode, "name": cat_name}


@router.get("")
def list_machines(
    include_inactive: bool = Query(False),
    category_id: Optional[int] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Machine)
        .options(joinedload(Machine.category), joinedload(Machine.family), joinedload(Machine.capabilities))
        .where(Machine.company_id == current_user.company_id, Machine.deleted_at.is_(None))
        .order_by(Machine.sort_order, Machine.machine_code)
    )
    if not include_inactive:
        stmt = stmt.where(Machine.is_active.is_(True))
    if category_id is not None:
        stmt = stmt.where(Machine.category_id == category_id)

    machines = db.scalars(stmt).unique().all()
    return [_serialize_machine(m) for m in machines]


def _resolve_or_create_category(
    db: Session,
    *,
    company_id: int,
    category_id: Optional[int],
    category_name: Optional[str],
) -> int:
    if category_id is not None:
        cat = db.scalar(
            select(MachineCategory).where(
                MachineCategory.id == category_id,
                MachineCategory.company_id == company_id,
            )
        )
        if not cat or cat.deleted_at is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or deleted machine category")
        return cat.id

    target_name = (category_name or "").strip() or "General"
    existing = db.scalar(
        select(MachineCategory).where(
            MachineCategory.company_id == company_id,
            MachineCategory.name.ilike(target_name),
            MachineCategory.deleted_at.is_(None),
        )
    )
    if existing:
        return existing.id

    base_code = re.sub(r"[^A-Z0-9]+", "_", target_name.upper()).strip("_")[:24] or "CAT"
    code = base_code
    suffix = 1
    while db.scalar(
        select(MachineCategory).where(MachineCategory.company_id == company_id, MachineCategory.code == code)
    ):
        suffix += 1
        code = f"{base_code[:20]}_{suffix}"

    cat = MachineCategory(company_id=company_id, code=code, name=target_name, sort_order=0)
    db.add(cat)
    try:
        with db.begin_nested():
            db.flush()
        return cat.id
    except IntegrityError:
        existing = db.scalar(
            select(MachineCategory).where(
                MachineCategory.company_id == company_id,
                MachineCategory.name.ilike(target_name),
                MachineCategory.deleted_at.is_(None),
            )
        )
        if existing:
            return existing.id
        raise


@router.post("", response_model=MachineOut, status_code=status.HTTP_201_CREATED)
def create_machine(
    payload: MachineCreate,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    with _machine_create_lock:
        ensure_families_for_existing_machines(db, current_user.company_id)
        resolved_cat_id = _resolve_or_create_category(
            db,
            company_id=current_user.company_id,
            category_id=payload.category_id,
            category_name=payload.category_name,
        )

        is_auto = payload.auto_generate_code and not payload.machine_code and bool(
            payload.machine_family_id or payload.new_family_name
        )

        m: Optional[Machine] = None
        attempts = 5 if is_auto else 1
        for attempt in range(attempts):
            fam = resolve_or_create_family(
                db,
                company_id=current_user.company_id,
                family_id=payload.machine_family_id,
                new_family_name=payload.new_family_name,
                new_family_code_prefix=payload.new_family_code_prefix,
            )

            if is_auto and fam is not None:
                seq = next_available_sequence(db, fam)
                target_code = format_machine_code(fam.code_prefix, seq)
                target_name = payload.machine_name or format_machine_name(fam.name_prefix, seq)
                fam.next_sequence = seq + 1
            else:
                target_code = (payload.machine_code or "").strip()
                if not target_code and fam is not None:
                    seq = next_available_sequence(db, fam)
                    target_code = format_machine_code(fam.code_prefix, seq)
                    target_name = payload.machine_name or format_machine_name(fam.name_prefix, seq)
                    fam.next_sequence = seq + 1
                else:
                    target_name = (payload.machine_name or (format_machine_name(fam.name_prefix, fam.next_sequence) if fam else target_code)).strip()
                    if db.scalar(
                        select(Machine).where(
                            Machine.company_id == current_user.company_id,
                            func.upper(Machine.machine_code) == target_code.upper(),
                        )
                    ):
                        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Machine code already exists")
                    if fam is not None:
                        m_seq = re.match(rf"^{re.escape(fam.code_prefix)}[-_]?(\d+)$", target_code, re.IGNORECASE)
                        if m_seq and int(m_seq.group(1)) >= fam.next_sequence:
                            fam.next_sequence = int(m_seq.group(1)) + 1

            sort_ord = payload.sort_order
            if sort_ord == 0:
                max_ord = db.scalar(
                    select(func.coalesce(func.max(Machine.sort_order), 0)).where(Machine.company_id == current_user.company_id)
                )
                sort_ord = int(max_ord or 0) + 1

            m = Machine(
                company_id=current_user.company_id,
                category_id=resolved_cat_id,
                machine_family_id=fam.id if fam else None,
                machine_code=target_code,
                machine_name=target_name,
                manufacturer=payload.manufacturer,
                model=payload.model,
                specifications=payload.specifications,
                machining_dimensions=payload.machining_dimensions,
                daily_available_minutes=hours_to_minutes(payload.daily_available_hours),
                default_shift_config=payload.default_shift_config,
                location=payload.location,
                notes=payload.notes,
                sort_order=sort_ord,
            )
            db.add(m)
            try:
                db.flush()
                break
            except IntegrityError:
                db.rollback()
                if not is_auto or attempt == attempts - 1:
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Machine code already exists")
                resolved_cat_id = _resolve_or_create_category(
                    db,
                    company_id=current_user.company_id,
                    category_id=payload.category_id,
                    category_name=payload.category_name,
                )

        assert m is not None
        for op in payload.supported_operations:
            db.add(MachineCapability(machine_id=m.id, operation_type=op))

        record_audit(
            db,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            action="MACHINE_CREATE",
            entity_type="machine",
            entity_id=m.id,
            updated_values={
                "machine_code": m.machine_code,
                "machine_name": m.machine_name,
                "machine_family_id": m.machine_family_id,
            },
        )
        today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
        enqueue_report_regeneration(db, company_id=current_user.company_id, planning_year=today.year, planning_month=today.month, trigger_reason="machine_created", triggered_by_id=current_user.id)
        emit_realtime_event(db, company_id=current_user.company_id, event_type="machine.created", entity_type="machine", entity_id=m.id, payload={"machine_id": m.id})
        db.commit()
    db.refresh(m)
    m = db.scalar(
        select(Machine)
        .options(joinedload(Machine.category), joinedload(Machine.family), joinedload(Machine.capabilities))
        .where(Machine.id == m.id)
    )
    return _serialize_machine(m)


@router.patch("/{machine_id}", response_model=MachineOut)
def update_machine(
    machine_id: int,
    payload: MachineUpdate,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m = db.scalar(
        select(Machine)
        .options(joinedload(Machine.category), joinedload(Machine.family), joinedload(Machine.capabilities))
        .where(
            Machine.id == machine_id,
            Machine.company_id == current_user.company_id,
            Machine.deleted_at.is_(None),
        )
    )
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")

    prev = {
        "machine_name": m.machine_name,
        "daily_available_minutes": m.daily_available_minutes,
        "is_active": m.is_active,
        "operational_status": m.operational_status,
    }

    if payload.machine_name is not None:
        m.machine_name = payload.machine_name
    if payload.machine_family_id is not None:
        fam = db.scalar(
            select(MachineFamily).where(
                MachineFamily.id == payload.machine_family_id,
                MachineFamily.company_id == current_user.company_id,
            )
        )
        if not fam:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid machine family")
        m.machine_family_id = fam.id
    if payload.category_id is not None or (payload.category_name and payload.category_name.strip()):
        m.category_id = _resolve_or_create_category(
            db,
            company_id=current_user.company_id,
            category_id=payload.category_id,
            category_name=payload.category_name,
        )
    if payload.manufacturer is not None:
        m.manufacturer = payload.manufacturer
    if payload.model is not None:
        m.model = payload.model
    if payload.specifications is not None:
        m.specifications = payload.specifications
    if payload.machining_dimensions is not None:
        m.machining_dimensions = payload.machining_dimensions
    if payload.daily_available_hours is not None:
        m.daily_available_minutes = hours_to_minutes(payload.daily_available_hours)
    if payload.default_shift_config is not None:
        m.default_shift_config = payload.default_shift_config
    if payload.location is not None:
        m.location = payload.location
    if payload.operational_status is not None:
        m.operational_status = payload.operational_status
    if payload.is_active is not None:
        m.is_active = payload.is_active
    if payload.notes is not None:
        m.notes = payload.notes
    if payload.sort_order is not None:
        m.sort_order = payload.sort_order
    if payload.supported_operations is not None:
        for cap in list(m.capabilities):
            db.delete(cap)
        db.flush()
        for op in payload.supported_operations:
            db.add(MachineCapability(machine_id=m.id, operation_type=op))

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_UPDATE",
        entity_type="machine",
        entity_id=m.id,
        previous_values=prev,
        updated_values={
            "machine_name": m.machine_name,
            "daily_available_minutes": m.daily_available_minutes,
            "is_active": m.is_active,
            "operational_status": m.operational_status,
        },
    )
    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    if payload.daily_available_hours is not None or payload.is_active is not None:
        rebalance_machine_schedule(
            db,
            machine_id=m.id,
            actor=current_user,
            anchor_date=today,
            trigger_reason="machine_updated",
            commit=False,
        )
    enqueue_report_regeneration(db, company_id=current_user.company_id, planning_year=today.year, planning_month=today.month, trigger_reason="machine_updated", triggered_by_id=current_user.id)
    emit_realtime_event(db, company_id=current_user.company_id, event_type="machine.updated", entity_type="machine", entity_id=m.id, payload={"machine_id": m.id})
    db.commit()
    m = db.scalar(
        select(Machine)
        .options(joinedload(Machine.category), joinedload(Machine.family), joinedload(Machine.capabilities))
        .where(Machine.id == machine_id)
    )
    return _serialize_machine(m)


@router.delete("/{machine_id}")
def delete_machine(
    machine_id: int,
    reason: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m = db.scalar(
        select(Machine).where(
            Machine.id == machine_id,
            Machine.company_id == current_user.company_id,
            Machine.deleted_at.is_(None),
        )
    )
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")

    running_sess = db.scalar(
        select(JobExecutionSession).where(
            JobExecutionSession.machine_id == m.id,
            JobExecutionSession.session_status.in_(["ACTIVE", "SETUP"]),
        )
    )
    if running_sess:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete machine {m.machine_code}: an active machining session is currently running on it. Stop or pause the active job first.",
        )

    active_jobs = db.scalars(
        select(ToolJob).where(
            ToolJob.assigned_machine_id == m.id,
            ToolJob.deleted_at.is_(None),
            ToolJob.status.notin_(["COMPLETED", "CANCELLED"]),
        )
    ).all()
    if active_jobs:
        job_refs = ", ".join(j.job_number for j in active_jobs[:5])
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete machine {m.machine_code}: {len(active_jobs)} active or pending job(s) ({job_refs}) are assigned to it. Reassign, complete, or delete those jobs first.",
        )

    has_history = any(
        [
            db.scalar(select(func.count(JobExecutionSession.id)).where(JobExecutionSession.machine_id == m.id)) or 0,
            db.scalar(select(func.count(JobProgressEntry.id)).where(JobProgressEntry.machine_id == m.id)) or 0,
            db.scalar(select(func.count(DailyMachineAllocation.id)).where(DailyMachineAllocation.machine_id == m.id)) or 0,
            db.scalar(select(func.count(MachineDowntime.id)).where(MachineDowntime.machine_id == m.id)) or 0,
            db.scalar(select(func.count(ToolJob.id)).where(ToolJob.assigned_machine_id == m.id)) or 0,
            db.scalar(select(func.count(JobScheduleSegment.id)).where(JobScheduleSegment.machine_id == m.id)) or 0,
            db.scalar(select(func.count(JobInterruption.id)).where(JobInterruption.machine_id == m.id)) or 0,
        ]
    )

    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    machine_code = m.machine_code
    machine_name = m.machine_name

    # Remove active queues & shift assignments cleanly
    for q in db.scalars(select(MachineJobQueue).where(MachineJobQueue.machine_id == m.id)).all():
        db.delete(q)
    for sa in db.scalars(select(MachineShiftAssignment).where(MachineShiftAssignment.machine_id == m.id)).all():
        db.delete(sa)
    for comp in db.scalars(select(JobMachineCompatibility).where(JobMachineCompatibility.machine_id == m.id)).all():
        db.delete(comp)

    if has_history:
        mode = "archived"
        m.is_active = False
        m.operational_status = "OFFLINE"
        m.deleted_at = datetime.now(timezone.utc)
        for alloc in db.scalars(
            select(DailyMachineAllocation).where(
                DailyMachineAllocation.machine_id == m.id,
                DailyMachineAllocation.allocation_date >= today,
            )
        ).all():
            db.delete(alloc)
        for ex in db.scalars(
            select(CapacityException).where(
                CapacityException.machine_id == m.id,
                CapacityException.exception_date >= today,
            )
        ).all():
            db.delete(ex)
    else:
        mode = "deleted"
        for ex in db.scalars(select(CapacityException).where(CapacityException.machine_id == m.id)).all():
            db.delete(ex)
        for cap in db.scalars(select(MachineCapability).where(MachineCapability.machine_id == m.id)).all():
            db.delete(cap)
        db.flush()
        db.delete(m)

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="MACHINE_DELETE",
        entity_type="machine",
        entity_id=machine_id,
        previous_values={"machine_code": machine_code, "machine_name": machine_name},
        updated_values={"mode": mode, "is_active": False},
        reason=reason,
    )
    enqueue_report_regeneration(
        db,
        company_id=current_user.company_id,
        planning_year=today.year,
        planning_month=today.month,
        trigger_reason="machine_deleted",
        triggered_by_id=current_user.id,
    )
    emit_realtime_event(
        db,
        company_id=current_user.company_id,
        event_type="machine.deleted",
        entity_type="machine",
        entity_id=machine_id,
        payload={"machine_id": machine_id, "machine_code": machine_code, "mode": mode},
    )
    db.commit()
    return {"id": machine_id, "deleted": True, "mode": mode, "machine_code": machine_code}


@router.get("/{machine_id}/queue")
def get_machine_queue(
    machine_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m = db.scalar(
        select(Machine).where(
            Machine.id == machine_id,
            Machine.company_id == current_user.company_id,
            Machine.deleted_at.is_(None),
        )
    )
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    q_rows = db.scalars(
        select(MachineJobQueue)
        .options(joinedload(MachineJobQueue.job))
        .where(MachineJobQueue.machine_id == machine_id)
        .order_by(MachineJobQueue.queue_position)
    ).unique().all()

    today = datetime.now(ZoneInfo(get_settings().COMPANY_TIMEZONE)).date()
    day_cap = get_machine_day_summary(db, m, today, get_settings().COMPANY_TIMEZONE)
    prio_rank = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
    valid_q = [
        q for q in q_rows
        if q.job.status not in ("COMPLETED", "CANCELLED") and q.job.assigned_machine_id == m.id
    ]
    valid_q.sort(
        key=lambda q: (
            0 if q.job.status == "RUNNING"
            else 1 if ((q.job.priority == "URGENT" or q.job.is_urgent) and q.job.status in ("PENDING", "SCHEDULED"))
            else 2 if (q.job.priority == "URGENT" or q.job.is_urgent)
            else 3 if q.job.status == "PAUSED"
            else 4,
            prio_rank.get(q.job.priority, 2),
            q.queue_position,
            q.job.id,
        )
    )
    return {
        "machine": {
            "id": m.id,
            "machine_code": m.machine_code,
            "machine_name": m.machine_name,
            "operational_status": m.operational_status,
            "today_capacity_status": day_cap.capacity_status,
            "today_available_hours": minutes_to_hours(day_cap.available_minutes),
            "today_planned_hours": minutes_to_hours(day_cap.planned_minutes),
        },
        "queue": [
            {
                "queue_id": q.id,
                "position": idx,
                "job_id": q.job.id,
                "job_number": q.job.job_number,
                "tool_name": q.job.tool_name,
                "priority": q.job.priority,
                "is_urgent": q.job.is_urgent or q.job.priority == "URGENT",
                "status": q.job.status,
                "awaiting_resume": q.job.awaiting_resume,
                "required_hours": minutes_to_hours(q.job.required_minutes),
                "completed_hours": minutes_to_hours(q.job.completed_minutes),
                "remaining_hours": minutes_to_hours(q.job.remaining_minutes),
                "is_overrun": q.job.is_overrun,
                "overrun_hours": minutes_to_hours(q.job.overrun_minutes),
            }
            for idx, q in enumerate(valid_q, start=1)
        ],
    }


@router.get("/{machine_id}/history")
def get_machine_history(
    machine_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m = db.scalar(
        select(Machine).where(
            Machine.id == machine_id,
            Machine.company_id == current_user.company_id,
            Machine.deleted_at.is_(None),
        )
    )
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Machine not found")
    sessions = db.scalars(
        select(JobExecutionSession)
        .options(joinedload(JobExecutionSession.job), joinedload(JobExecutionSession.operator))
        .where(JobExecutionSession.machine_id == machine_id)
        .order_by(JobExecutionSession.started_at.desc())
        .limit(100)
    ).unique().all()

    now_utc = datetime.now(timezone.utc)
    out = []
    for s in sessions:
        secs = int(s.elapsed_seconds or 0)
        if s.session_status in ("ACTIVE", "SETUP") and s.started_at:
            st = s.started_at if s.started_at.tzinfo else s.started_at.replace(tzinfo=timezone.utc)
            secs = max(secs, int((now_utc - st).total_seconds()))
        hrs = secs // 3600
        mins = (secs % 3600) // 60
        rem_s = secs % 60
        out.append(
            {
                "id": s.id,
                "session_id": s.id,
                "job_id": s.job_id,
                "job_number": s.job.job_number if s.job else None,
                "tool_name": s.job.tool_name if s.job else None,
                "operator_name": s.operator.full_name if s.operator else None,
                "started_at": s.started_at,
                "stopped_at": s.stopped_at,
                "actual_machining_hours": minutes_to_hours(s.actual_machining_minutes),
                "elapsed_seconds": secs,
                "elapsed_hms": f"{hrs:02d}:{mins:02d}:{rem_s:02d}",
                "setup_hours": minutes_to_hours(s.setup_minutes),
                "session_status": s.session_status,
                "pause_reason": s.pause_reason,
            }
        )
    return out

