"""Company-scoped Tools, Item Descriptions, and Manual Job Item Grouping API (Client Admin only)."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.security import WorkspaceActor, require_client_admin
from app.models.job import ToolJob
from app.models.tools_catalog import (
    CatalogItemDescription,
    CatalogTool,
    JobItemGroup,
    JobItemGroupDescription,
    JobItemGroupMember,
)
from app.scheduling.calculations import minutes_to_hours
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event
from app.services.tools_catalog_service import (
    normalize_label,
    validate_group_catalog_selection,
    validate_group_job_ids,
)

router = APIRouter(prefix="/tools-catalog", tags=["Tools, Item Descriptions & Manual Grouping"])


_UQ_TOOL = "uq_catalog_tool_company_norm"
_UQ_TOOL_SQLITE = "unique constraint failed: catalog_tools.company_id, catalog_tools.normalized_name"
_UQ_DESC = "uq_catalog_item_desc_tool_norm"
_UQ_DESC_SQLITE = (
    "unique constraint failed: catalog_item_descriptions.company_id, "
    "catalog_item_descriptions.tool_id, catalog_item_descriptions.normalized_name"
)
_UQ_GROUP = "uq_job_item_group_order_norm"
_UQ_GROUP_SQLITE = (
    "unique constraint failed: job_item_groups.company_id, "
    "job_item_groups.normalized_job_order_no, job_item_groups.normalized_name"
)


def _is_expected_unique_violation(exc: IntegrityError, constraint_name: str, sqlite_marker: str) -> bool:
    """Return True ONLY when IntegrityError matches the specific expected unique constraint.

    Leaves NOT NULL, FK (23503), CHECK (23514), and unrelated unique constraints untouched so
    they are never misclassified as duplicate-entry HTTP 409 responses.
    """
    orig = getattr(exc, "orig", None)
    # PostgreSQL (psycopg / psycopg2)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate is not None:
        if sqlstate != "23505":
            return False
        diag = getattr(orig, "diag", None)
        cname = getattr(diag, "constraint_name", None)
        return cname == constraint_name
    # SQLite fallback (no sqlstate)
    msg = (str(orig) if orig is not None else str(exc)).lower()
    if "unique constraint failed" not in msg:
        return False
    return constraint_name.lower() in msg or sqlite_marker in msg


class CatalogToolCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)


class CatalogDescriptionCreate(BaseModel):
    tool_id: int
    name: str = Field(..., min_length=1, max_length=120)


class JobGroupCreate(BaseModel):
    job_order_no: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    catalog_tool_id: Optional[int] = None
    catalog_item_description_ids: List[int] = Field(default_factory=list)
    job_ids: List[int] = Field(default_factory=list)


class JobGroupUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    catalog_tool_id: Optional[int] = None
    catalog_item_description_ids: Optional[List[int]] = None
    job_ids: Optional[List[int]] = None


def _group_load_options():
    return (
        joinedload(JobItemGroup.catalog_tool),
        joinedload(JobItemGroup.description_links).joinedload(JobItemGroupDescription.catalog_item_description),
        joinedload(JobItemGroup.members)
        .joinedload(JobItemGroupMember.job)
        .joinedload(ToolJob.assigned_machine),
        joinedload(JobItemGroup.members)
        .joinedload(JobItemGroupMember.job)
        .joinedload(ToolJob.catalog_tool),
        joinedload(JobItemGroup.members)
        .joinedload(JobItemGroupMember.job)
        .joinedload(ToolJob.catalog_item_description),
    )


def _serialize_group(group: JobItemGroup, company_id: int) -> dict:
    item_descriptions = []
    for dl in group.description_links:
        d = dl.catalog_item_description
        if dl.company_id != company_id or d is None or d.company_id != company_id:
            continue
        item_descriptions.append(
            {
                "id": d.id,
                "tool_id": d.tool_id,
                "name": d.name,
            }
        )

    members = []
    for m in group.members:
        j = m.job
        if m.company_id != company_id or j is None or j.deleted_at is not None or j.company_id != company_id:
            continue
        members.append(
            {
                "membership_id": m.id,
                "job_id": j.id,
                "job_number": j.job_number,
                "job_order_no": j.job_order_no or j.job_number,
                "tool_name": j.tool_name,
                "catalog_tool_name": j.catalog_tool.name if j.catalog_tool else None,
                "catalog_item_description_name": (
                    j.catalog_item_description.name if j.catalog_item_description else None
                ),
                "required_hours": minutes_to_hours(j.required_minutes),
                "status": j.status,
                "assigned_machine_code": j.assigned_machine.machine_code if j.assigned_machine else None,
            }
        )
    return {
        "id": group.id,
        "job_order_no": group.job_order_no,
        "name": group.name,
        "catalog_tool_id": group.catalog_tool_id,
        "catalog_tool_name": group.catalog_tool.name if group.catalog_tool else None,
        "descriptions_count": len(item_descriptions),
        "item_description_ids": [x["id"] for x in item_descriptions],
        "item_descriptions": item_descriptions,
        "members_count": len(members),
        "job_ids": [x["job_id"] for x in members],
        "members": members,
        "created_at": group.created_at.isoformat() if group.created_at else None,
        "updated_at": group.updated_at.isoformat() if group.updated_at else None,
    }


@router.get("/tree")
def get_tools_tree(
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    tools = (
        db.scalars(
            select(CatalogTool)
            .options(joinedload(CatalogTool.descriptions))
            .where(CatalogTool.company_id == actor.company_id)
            .order_by(CatalogTool.id)
        )
        .unique()
        .all()
    )
    return {
        "tools": [
            {
                "id": t.id,
                "name": t.name,
                "descriptions": [
                    {"id": d.id, "tool_id": d.tool_id, "name": d.name}
                    for d in t.descriptions
                    if d.company_id == actor.company_id
                ],
            }
            for t in tools
        ]
    }


@router.post("/tools", status_code=status.HTTP_201_CREATED)
def create_tool(
    payload: CatalogToolCreate,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    name, norm = normalize_label(payload.name, field_name="Tool name")
    dup = db.scalar(
        select(CatalogTool.id).where(
            CatalogTool.company_id == actor.company_id,
            CatalogTool.normalized_name == norm,
        )
    )
    if dup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Tool '{name}' already exists in your workspace.",
        )
    row = CatalogTool(
        company_id=actor.company_id,
        name=name,
        normalized_name=norm,
        created_by_id=actor.id,
    )
    try:
        db.add(row)
        db.flush()
        record_audit(
            db,
            company_id=actor.company_id,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="TOOL_CATALOG_CREATED",
            entity_type="catalog_tool",
            entity_id=row.id,
            updated_values={"name": row.name},
            audit_scope="CLIENT",
        )
        emit_realtime_event(
            db,
            company_id=actor.company_id,
            event_type="catalog.updated",
            entity_type="catalog_tool",
            entity_id=row.id,
            payload={"level": "tool", "id": row.id},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_expected_unique_violation(exc, _UQ_TOOL, _UQ_TOOL_SQLITE):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Tool '{name}' already exists in your workspace.",
            ) from None
        raise
    return {"id": row.id, "name": row.name, "descriptions": []}


@router.post("/descriptions", status_code=status.HTTP_201_CREATED)
def create_item_description(
    payload: CatalogDescriptionCreate,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    tool = db.scalar(
        select(CatalogTool).where(
            CatalogTool.id == payload.tool_id,
            CatalogTool.company_id == actor.company_id,
        )
    )
    if not tool:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected Tool was not found in your workspace.",
        )
    name, norm = normalize_label(payload.name, field_name="Item description")
    dup = db.scalar(
        select(CatalogItemDescription.id).where(
            CatalogItemDescription.company_id == actor.company_id,
            CatalogItemDescription.tool_id == tool.id,
            CatalogItemDescription.normalized_name == norm,
        )
    )
    if dup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Item Description '{name}' already exists under Tool '{tool.name}'.",
        )
    tool_id = tool.id
    tool_name = tool.name
    row = CatalogItemDescription(
        company_id=actor.company_id,
        tool_id=tool_id,
        name=name,
        normalized_name=norm,
        created_by_id=actor.id,
    )
    try:
        db.add(row)
        db.flush()
        record_audit(
            db,
            company_id=actor.company_id,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="ITEM_DESCRIPTION_CREATED",
            entity_type="catalog_item_description",
            entity_id=row.id,
            updated_values={"tool_id": tool_id, "name": row.name},
            audit_scope="CLIENT",
        )
        emit_realtime_event(
            db,
            company_id=actor.company_id,
            event_type="catalog.updated",
            entity_type="catalog_item_description",
            entity_id=row.id,
            payload={"level": "description", "id": row.id, "tool_id": tool_id},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_expected_unique_violation(exc, _UQ_DESC, _UQ_DESC_SQLITE):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Item Description '{name}' already exists under Tool '{tool_name}'.",
            ) from None
        raise
    return {"id": row.id, "tool_id": row.tool_id, "name": row.name}


@router.get("/eligible-items")
def list_eligible_items_for_grouping(
    job_order: str = Query(..., min_length=1),
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    """Return active ToolJob items matching the given Job Order for manual checkbox selection."""
    order_clean, order_norm = normalize_label(job_order, field_name="Job Order", max_length=64)
    jobs = (
        db.scalars(
            select(ToolJob)
            .options(
                joinedload(ToolJob.assigned_machine),
                joinedload(ToolJob.catalog_tool),
                joinedload(ToolJob.catalog_item_description),
            )
            .where(
                ToolJob.company_id == actor.company_id,
                ToolJob.deleted_at.is_(None),
                or_(
                    func.lower(func.trim(ToolJob.job_order_no)) == order_norm,
                    func.lower(func.trim(ToolJob.job_number)) == order_norm,
                ),
            )
            .order_by(ToolJob.id)
        )
        .unique()
        .all()
    )
    if not jobs:
        return {"job_order_no": order_clean, "items": []}

    job_ids = [j.id for j in jobs]
    m_rows = db.scalars(
        select(JobItemGroupMember)
        .options(joinedload(JobItemGroupMember.group))
        .where(
            JobItemGroupMember.company_id == actor.company_id,
            JobItemGroupMember.job_id.in_(job_ids),
        )
    ).all()
    groups_by_job: dict[int, list[dict]] = {}
    for mr in m_rows:
        if mr.group:
            groups_by_job.setdefault(mr.job_id, []).append({"id": mr.group.id, "name": mr.group.name})

    return {
        "job_order_no": order_clean,
        "items": [
            {
                "job_id": j.id,
                "job_number": j.job_number,
                "job_order_no": j.job_order_no or j.job_number,
                "tool_name": j.tool_name,
                "catalog_tool_name": j.catalog_tool.name if j.catalog_tool else None,
                "catalog_item_description_name": (
                    j.catalog_item_description.name if j.catalog_item_description else None
                ),
                "required_hours": minutes_to_hours(j.required_minutes),
                "status": j.status,
                "assigned_machine_code": j.assigned_machine.machine_code if j.assigned_machine else None,
                "groups": groups_by_job.get(j.id, []),
            }
            for j in jobs
        ],
    }


@router.get("/groups")
def list_job_groups(
    job_order: Optional[str] = Query(None),
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    stmt = (
        select(JobItemGroup)
        .options(*_group_load_options())
        .where(JobItemGroup.company_id == actor.company_id)
    )
    if job_order and job_order.strip():
        _, order_norm = normalize_label(job_order, field_name="Job Order", max_length=64)
        stmt = stmt.where(JobItemGroup.normalized_job_order_no == order_norm)
    rows = db.scalars(stmt.order_by(JobItemGroup.id)).unique().all()
    return {"groups": [_serialize_group(g, actor.company_id) for g in rows]}


@router.post("/groups", status_code=status.HTTP_201_CREATED)
def create_job_group(
    payload: JobGroupCreate,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    order_clean, order_norm = normalize_label(payload.job_order_no, field_name="Job Order", max_length=64)
    name, name_norm = normalize_label(payload.name, field_name="Group name", max_length=120)
    dup = db.scalar(
        select(JobItemGroup.id).where(
            JobItemGroup.company_id == actor.company_id,
            JobItemGroup.normalized_job_order_no == order_norm,
            JobItemGroup.normalized_name == name_norm,
        )
    )
    if dup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Group '{name}' already exists for Job Order '{order_clean}'.",
        )
    valid_tool_id, valid_desc_ids = validate_group_catalog_selection(
        db,
        company_id=actor.company_id,
        catalog_tool_id=payload.catalog_tool_id,
        catalog_item_description_ids=payload.catalog_item_description_ids,
    )
    valid_job_ids = validate_group_job_ids(db, company_id=actor.company_id, job_ids=payload.job_ids)
    grp = JobItemGroup(
        company_id=actor.company_id,
        catalog_tool_id=valid_tool_id,
        job_order_no=order_clean,
        normalized_job_order_no=order_norm,
        name=name,
        normalized_name=name_norm,
        created_by_id=actor.id,
    )
    try:
        db.add(grp)
        db.flush()
        for desc_id in valid_desc_ids:
            db.add(
                JobItemGroupDescription(
                    company_id=actor.company_id,
                    group_id=grp.id,
                    catalog_item_description_id=desc_id,
                )
            )
        for jid in valid_job_ids:
            db.add(JobItemGroupMember(company_id=actor.company_id, group_id=grp.id, job_id=jid))
        record_audit(
            db,
            company_id=actor.company_id,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="JOB_ITEM_GROUP_CREATED",
            entity_type="job_item_group",
            entity_id=grp.id,
            updated_values={
                "job_order_no": order_clean,
                "name": name,
                "catalog_tool_id": valid_tool_id,
                "catalog_item_description_ids": valid_desc_ids,
                "job_ids": valid_job_ids,
            },
            audit_scope="CLIENT",
        )
        emit_realtime_event(
            db,
            company_id=actor.company_id,
            event_type="job_group.updated",
            entity_type="job_item_group",
            entity_id=grp.id,
            payload={"group_id": grp.id, "job_order_no": order_clean},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_expected_unique_violation(exc, _UQ_GROUP, _UQ_GROUP_SQLITE):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Group '{name}' already exists for Job Order '{order_clean}'.",
            ) from None
        raise
    loaded = db.scalar(
        select(JobItemGroup)
        .options(*_group_load_options())
        .where(JobItemGroup.id == grp.id)
    )
    return _serialize_group(loaded, actor.company_id)


@router.patch("/groups/{group_id}")
def update_job_group(
    group_id: int,
    payload: JobGroupUpdate,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    grp = db.scalar(
        select(JobItemGroup)
        .options(
            joinedload(JobItemGroup.description_links).joinedload(JobItemGroupDescription.catalog_item_description),
            joinedload(JobItemGroup.members),
        )
        .where(JobItemGroup.id == group_id, JobItemGroup.company_id == actor.company_id)
    )
    if not grp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found in your workspace.")

    grp_id = grp.id
    grp_order_no = grp.job_order_no
    conflict_name: Optional[str] = None
    updates: dict = {}
    try:
        if payload.name is not None:
            new_name, new_norm = normalize_label(payload.name, field_name="Group name", max_length=120)
            dup = db.scalar(
                select(JobItemGroup.id).where(
                    JobItemGroup.company_id == actor.company_id,
                    JobItemGroup.normalized_job_order_no == grp.normalized_job_order_no,
                    JobItemGroup.normalized_name == new_norm,
                    JobItemGroup.id != grp_id,
                )
            )
            if dup:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Group '{new_name}' already exists for Job Order '{grp_order_no}'.",
                )
            grp.name = new_name
            grp.normalized_name = new_norm
            conflict_name = new_name
            updates["name"] = new_name

        if payload.catalog_tool_id is not None or payload.catalog_item_description_ids is not None:
            effective_tool_id = payload.catalog_tool_id if payload.catalog_tool_id is not None else grp.catalog_tool_id
            effective_desc_ids = (
                payload.catalog_item_description_ids
                if payload.catalog_item_description_ids is not None
                else [dl.catalog_item_description_id for dl in grp.description_links]
            )
            valid_tool_id, valid_desc_ids = validate_group_catalog_selection(
                db,
                company_id=actor.company_id,
                catalog_tool_id=effective_tool_id,
                catalog_item_description_ids=effective_desc_ids,
            )
            grp.catalog_tool_id = valid_tool_id
            updates["catalog_tool_id"] = valid_tool_id
            if payload.catalog_item_description_ids is not None:
                for existing_dl in list(grp.description_links):
                    db.delete(existing_dl)
                grp.description_links.clear()
                db.flush()
                for desc_id in valid_desc_ids:
                    db.add(
                        JobItemGroupDescription(
                            company_id=actor.company_id,
                            group_id=grp_id,
                            catalog_item_description_id=desc_id,
                        )
                    )
                updates["catalog_item_description_ids"] = valid_desc_ids

        if payload.job_ids is not None:
            valid_ids = validate_group_job_ids(db, company_id=actor.company_id, job_ids=payload.job_ids)
            for existing_m in list(grp.members):
                db.delete(existing_m)
            grp.members.clear()
            db.flush()
            for jid in valid_ids:
                db.add(JobItemGroupMember(company_id=actor.company_id, group_id=grp_id, job_id=jid))
            updates["job_ids"] = valid_ids

        record_audit(
            db,
            company_id=actor.company_id,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="JOB_ITEM_GROUP_UPDATED",
            entity_type="job_item_group",
            entity_id=grp_id,
            updated_values=updates,
            audit_scope="CLIENT",
        )
        emit_realtime_event(
            db,
            company_id=actor.company_id,
            event_type="job_group.updated",
            entity_type="job_item_group",
            entity_id=grp_id,
            payload={"group_id": grp_id, "job_order_no": grp_order_no},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if conflict_name is not None and _is_expected_unique_violation(exc, _UQ_GROUP, _UQ_GROUP_SQLITE):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Group '{conflict_name}' already exists for Job Order '{grp_order_no}'.",
            ) from None
        raise
    db.expire_all()
    loaded = db.scalar(
        select(JobItemGroup)
        .options(*_group_load_options())
        .where(JobItemGroup.id == grp_id)
    )
    return _serialize_group(loaded, actor.company_id)


@router.delete("/groups/{group_id}")
def delete_job_group(
    group_id: int,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    """Remove group metadata & membership links ONLY — NEVER deletes underlying ToolJob records."""
    grp = db.scalar(
        select(JobItemGroup).where(
            JobItemGroup.id == group_id,
            JobItemGroup.company_id == actor.company_id,
        )
    )
    if not grp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found in your workspace.")
    g_name = grp.name
    order_no = grp.job_order_no
    db.delete(grp)
    record_audit(
        db,
        company_id=actor.company_id,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="JOB_ITEM_GROUP_DELETED",
        entity_type="job_item_group",
        entity_id=group_id,
        updated_values={"job_order_no": order_no, "name": g_name},
        reason="Deleted manual group metadata only; underlying jobs preserved",
        audit_scope="CLIENT",
    )
    emit_realtime_event(
        db,
        company_id=actor.company_id,
        event_type="job_group.deleted",
        entity_type="job_item_group",
        entity_id=group_id,
        payload={"group_id": group_id, "job_order_no": order_no},
    )
    db.commit()
    return {"deleted": True, "group_id": group_id, "name": g_name, "jobs_preserved": True}
