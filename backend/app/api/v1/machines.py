import re
from datetime import datetime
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
from app.models.job import JobExecutionSession, MachineJobQueue, ToolJob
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
    cats = db.scalars(select(MachineCategory).order_by(MachineCategory.sort_order, MachineCategory.name)).all()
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
    db.commit()
    db.refresh(cat)
    return {"id": cat.id, "code": cat.code, "name": cat.name}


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
        cat = db.get(MachineCategory, category_id)
        if not cat:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid machine category")
        return cat.id

    target_name = (category_name or "").strip() or "General"
    existing = db.scalar(
        select(MachineCategory).where(
            MachineCategory.company_id == company_id,
            MachineCategory.name.ilike(target_name),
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
        enqueue_report_regeneration(db, planning_year=today.year, planning_month=today.month, trigger_reason="machine_created", triggered_by_id=current_user.id)
        emit_realtime_event(db, event_type="machine.created", entity_type="machine", entity_id=m.id, payload={"machine_id": m.id})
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
        .where(Machine.id == machine_id)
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
        fam = db.get(MachineFamily, payload.machine_family_id)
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
    enqueue_report_regeneration(db, planning_year=today.year, planning_month=today.month, trigger_reason="machine_updated", triggered_by_id=current_user.id)
    emit_realtime_event(db, event_type="machine.updated", entity_type="machine", entity_id=m.id, payload={"machine_id": m.id})
    db.commit()
    m = db.scalar(
        select(Machine)
        .options(joinedload(Machine.category), joinedload(Machine.family), joinedload(Machine.capabilities))
        .where(Machine.id == machine_id)
    )
    return _serialize_machine(m)


@router.get("/{machine_id}/queue")
def get_machine_queue(
    machine_id: int,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    m = db.get(Machine, machine_id)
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
    sessions = db.scalars(
        select(JobExecutionSession)
        .options(joinedload(JobExecutionSession.job), joinedload(JobExecutionSession.operator))
        .where(JobExecutionSession.machine_id == machine_id)
        .order_by(JobExecutionSession.started_at.desc())
        .limit(100)
    ).unique().all()

    return [
        {
            "session_id": s.id,
            "job_id": s.job_id,
            "job_number": s.job.job_number if s.job else None,
            "tool_name": s.job.tool_name if s.job else None,
            "operator_name": s.operator.full_name if s.operator else None,
            "started_at": s.started_at,
            "stopped_at": s.stopped_at,
            "actual_machining_hours": minutes_to_hours(s.actual_machining_minutes),
            "elapsed_seconds": s.elapsed_seconds,
            "setup_hours": minutes_to_hours(s.setup_minutes),
            "session_status": s.session_status,
            "pause_reason": s.pause_reason,
        }
        for s in sessions
    ]

