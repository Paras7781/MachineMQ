import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.models.sync import SyncClient, SyncConflict, SyncOperationLog
from app.services.sync_service import (
    authenticate_sync_token,
    confirm_delete_missing_jobs,
    get_sync_state,
    push_sync_rows,
    register_sync_client,
    resolve_sync_conflict,
    revoke_sync_client,
)

router = APIRouter(prefix="/sync", tags=["Two-Way Desktop Excel Sync"])


class SyncClientCreateRequest(BaseModel):
    client_name: str = Field(..., min_length=1, max_length=120)
    device_name: Optional[str] = Field(None, max_length=120)
    workbook_path_hint: Optional[str] = Field(None, max_length=500)


class SyncPushRow(BaseModel):
    row_number: Optional[int] = None
    sr_no: Optional[Any] = None
    job_order_no: Optional[Any] = None
    item_description: Optional[Any] = None
    item_no: Optional[Any] = None
    required_hr: Optional[Any] = None
    completed_hrs: Optional[Any] = None
    balance_hrs: Optional[Any] = None
    work_status: Optional[Any] = None
    machine_name: Optional[Any] = None


class SyncPushRequest(BaseModel):
    idempotency_key: str = Field(..., min_length=4, max_length=128)
    file_checksum: Optional[str] = Field(None, max_length=64)
    device_name: Optional[str] = Field(None, max_length=120)
    workbook_path: Optional[str] = Field(None, max_length=500)
    base_revisions: Dict[str, int] = Field(default_factory=dict)
    known_keys: Optional[List[str]] = None
    rows: List[SyncPushRow] = Field(default_factory=list)


class SyncConfirmDeleteRequest(BaseModel):
    job_ids: List[int] = Field(..., min_length=1)
    reason: str = Field("Confirmed removal of deleted spreadsheet row(s)", min_length=2, max_length=500)


class SyncConflictResolveRequest(BaseModel):
    resolution: str = Field(..., description="KEEP_SERVER, APPLY_LOCAL, or MERGED")
    resolution_note: Optional[str] = Field(None, max_length=500)
    merged_values: Optional[Dict[str, Any]] = None


@router.get("/clients")
def list_sync_clients(
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    clients = db.scalars(
        select(SyncClient)
        .where(SyncClient.company_id == actor.company_id)
        .order_by(SyncClient.is_active.desc(), SyncClient.id.desc())
    ).all()
    return [
        {
            "id": c.id,
            "client_name": c.client_name,
            "device_name": c.device_name,
            "token_prefix": c.token_prefix,
            "is_active": c.is_active,
            "workbook_path_hint": c.workbook_path_hint,
            "last_seen_at": c.last_seen_at,
            "last_sync_at": c.last_sync_at,
            "last_sync_status": c.last_sync_status,
            "last_error": c.last_error,
            "revoked_at": c.revoked_at,
            "created_at": c.created_at,
        }
        for c in clients
    ]


@router.post("/clients", status_code=201)
def create_sync_client(
    payload: SyncClientCreateRequest,
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    client_obj, raw_token = register_sync_client(
        db,
        company_id=actor.company_id,
        client_name=payload.client_name,
        device_name=payload.device_name,
        workbook_path_hint=payload.workbook_path_hint,
        actor=actor,
    )
    return {
        "id": client_obj.id,
        "client_name": client_obj.client_name,
        "token_prefix": client_obj.token_prefix,
        "sync_token": raw_token,
        "is_active": client_obj.is_active,
        "created_at": client_obj.created_at,
    }


@router.post("/clients/{client_id}/revoke")
def api_revoke_sync_client(
    client_id: int,
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    c = revoke_sync_client(db, client_id=client_id, actor=actor)
    return {"id": c.id, "is_active": c.is_active, "revoked_at": c.revoked_at}


@router.get("/state")
def api_get_sync_state(
    if_none_match: Optional[str] = Header(None, alias="If-None-Match"),
    x_sync_token: Optional[str] = Header(None, alias="X-Sync-Token"),
    db: Session = Depends(get_db),
):
    sync_client = authenticate_sync_token(db, x_sync_token)
    state = get_sync_state(db, company_id=sync_client.company_id, sync_client=sync_client)
    db.commit()
    etag_raw = f"{state['state_checksum']}:{state['pending_conflicts_count']}"
    etag_hdr = f'"{etag_raw}"'
    if if_none_match:
        client_tag = if_none_match.strip().strip('"').removeprefix("W/").strip('"')
        if client_tag in {etag_raw, state["state_checksum"]}:
            return Response(status_code=304, headers={"ETag": etag_hdr, "Cache-Control": "no-store"})
    return JSONResponse(content=state, headers={"ETag": etag_hdr})


@router.post("/push")
def api_push_sync_rows(
    payload: SyncPushRequest,
    x_sync_token: Optional[str] = Header(None, alias="X-Sync-Token"),
    db: Session = Depends(get_db),
):
    sync_client = authenticate_sync_token(db, x_sync_token)
    return push_sync_rows(
        db,
        sync_client=sync_client,
        idempotency_key=payload.idempotency_key,
        rows=[r.model_dump() for r in payload.rows],
        base_revisions=payload.base_revisions,
        known_keys=payload.known_keys,
        file_checksum=payload.file_checksum,
        device_name=payload.device_name,
        workbook_path=payload.workbook_path,
    )


@router.post("/confirm-delete")
def api_confirm_delete(
    payload: SyncConfirmDeleteRequest,
    x_sync_token: Optional[str] = Header(None, alias="X-Sync-Token"),
    db: Session = Depends(get_db),
):
    sync_client = authenticate_sync_token(db, x_sync_token)
    return confirm_delete_missing_jobs(
        db,
        sync_client=sync_client,
        job_ids=payload.job_ids,
        reason=payload.reason,
    )


@router.get("/conflicts")
def api_list_sync_conflicts(
    status_filter: Optional[str] = Query("PENDING", alias="status"),
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    stmt = (
        select(SyncConflict)
        .options(joinedload(SyncConflict.job))
        .where(SyncConflict.company_id == actor.company_id)
        .order_by(SyncConflict.created_at.desc())
        .limit(100)
    )
    if status_filter and status_filter.upper() != "ALL":
        stmt = stmt.where(SyncConflict.status == status_filter.upper())
    rows = db.scalars(stmt).unique().all()
    return [
        {
            "id": c.id,
            "sync_client_id": c.sync_client_id,
            "job_id": c.job_id,
            "job_order_no": c.job_order_no,
            "item_no": c.item_no,
            "local_payload": json.loads(c.local_payload_json),
            "server_payload": json.loads(c.server_payload_json),
            "conflicting_fields": json.loads(c.conflicting_fields_json),
            "status": c.status,
            "resolution_note": c.resolution_note,
            "resolved_at": c.resolved_at,
            "created_at": c.created_at,
        }
        for c in rows
    ]


@router.post("/conflicts/{conflict_id}/resolve")
def api_resolve_sync_conflict(
    conflict_id: int,
    payload: SyncConflictResolveRequest,
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    return resolve_sync_conflict(
        db,
        conflict_id=conflict_id,
        resolution=payload.resolution,
        actor=actor,
        resolution_note=payload.resolution_note,
        merged_values=payload.merged_values,
    )


@router.get("/logs")
def api_list_sync_logs(
    limit: int = Query(50, ge=1, le=200),
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(SyncOperationLog)
        .join(SyncClient, SyncOperationLog.sync_client_id == SyncClient.id)
        .where(SyncClient.company_id == actor.company_id)
        .order_by(SyncOperationLog.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": r.id,
            "sync_client_id": r.sync_client_id,
            "direction": r.direction,
            "status": r.status,
            "summary": json.loads(r.summary_json) if r.summary_json else {},
            "created_at": r.created_at,
        }
        for r in rows
    ]
