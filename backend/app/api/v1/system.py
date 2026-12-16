import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db, get_session_factory
from app.core.security import AuthenticatedUser, require_permission
from app.models.system import ApplicationSetting, AuditLog, Notification, RealtimeEvent
from app.schemas.reporting import SettingsBatchUpdateRequest
from app.services.audit_service import record_audit
from app.services.realtime_service import broker

router = APIRouter(tags=["System, Audit, Notifications & Real-time"])


def _read_realtime_events_after(last_id: int) -> list[dict]:
    with get_session_factory()() as db:
        rows = db.scalars(
            select(RealtimeEvent)
            .where(RealtimeEvent.id > last_id)
            .order_by(RealtimeEvent.id)
            .limit(100)
        ).all()
        return [
            {
                "id": row.id,
                "event_type": row.event_type,
                "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "payload": json.loads(row.payload_json),
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]


def _latest_realtime_event_id() -> int:
    with get_session_factory()() as db:
        return int(db.scalar(select(func.max(RealtimeEvent.id))) or 0)


@router.get("/notifications")
def list_notifications(
    unread_only: bool = Query(False),
    current_user: AuthenticatedUser = Depends(require_permission("notifications:view")),
    db: Session = Depends(get_db),
):
    stmt = select(Notification).where(
        or_(
            Notification.user_id == current_user.id,
            Notification.target_role.in_(current_user.roles) if current_user.roles else False,
            (Notification.user_id.is_(None) & Notification.target_role.is_(None)),
        )
    )
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    rows = db.scalars(stmt.order_by(Notification.created_at.desc()).limit(50)).all()
    return [
        {
            "id": n.id,
            "category": n.category,
            "severity": n.severity,
            "title": n.title,
            "message": n.message,
            "entity_type": n.entity_type,
            "entity_id": n.entity_id,
            "is_read": n.is_read,
            "created_at": n.created_at,
        }
        for n in rows
    ]


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    current_user: AuthenticatedUser = Depends(require_permission("notifications:view")),
    db: Session = Depends(get_db),
):
    n = db.get(Notification, notification_id)
    if not n:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found")
    n.is_read = True
    n.read_at = datetime.now(timezone.utc)
    db.commit()
    return {"id": n.id, "is_read": True}


@router.post("/notifications/read-all")
def mark_all_read(
    current_user: AuthenticatedUser = Depends(require_permission("notifications:view")),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(Notification).where(
            Notification.is_read.is_(False),
            or_(
                Notification.user_id == current_user.id,
                Notification.target_role.in_(current_user.roles) if current_user.roles else False,
                (Notification.user_id.is_(None) & Notification.target_role.is_(None)),
            ),
        )
    ).all()
    now = datetime.now(timezone.utc)
    for n in rows:
        n.is_read = True
        n.read_at = now
    db.commit()
    return {"marked_read": len(rows)}


@router.get("/audit-logs")
def search_audit_logs(
    action: Optional[str] = Query(None),
    entity_type: Optional[str] = Query(None),
    actor_username: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: AuthenticatedUser = Depends(require_permission("audit:view")),
    db: Session = Depends(get_db),
):
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"%{action}%"))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if actor_username:
        stmt = stmt.where(AuditLog.actor_username.ilike(f"%{actor_username}%"))

    rows = db.scalars(
        stmt.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return [
        {
            "id": a.id,
            "actor_username": a.actor_username,
            "action": a.action,
            "entity_type": a.entity_type,
            "entity_id": a.entity_id,
            "previous_values": json.loads(a.previous_values_json) if a.previous_values_json else None,
            "updated_values": json.loads(a.updated_values_json) if a.updated_values_json else None,
            "reason": a.reason,
            "approved_by_username": a.approved_by_username,
            "correlation_id": a.correlation_id,
            "created_at": a.created_at,
        }
        for a in rows
    ]


@router.get("/settings")
def get_application_settings(
    current_user: AuthenticatedUser = Depends(require_permission("settings:view")),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(ApplicationSetting).order_by(ApplicationSetting.key)).all()
    return [
        {"key": s.key, "value": s.value, "value_type": s.value_type, "description": s.description}
        for s in rows
    ]


@router.put("/settings")
def update_application_settings(
    payload: SettingsBatchUpdateRequest,
    current_user: AuthenticatedUser = Depends(require_permission("settings:manage")),
    db: Session = Depends(get_db),
):
    prev = {}
    for k, v in payload.settings.items():
        row = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == k))
        if row:
            prev[k] = row.value
            row.value = v
            row.updated_by_id = current_user.id
        else:
            db.add(ApplicationSetting(key=k, value=v, updated_by_id=current_user.id))

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="SETTINGS_UPDATE",
        entity_type="application_setting",
        previous_values=prev,
        updated_values=payload.settings,
    )
    db.commit()
    return {"updated": list(payload.settings.keys())}


@router.get("/events/since")
def get_events_since(
    last_id: int = Query(0, ge=0),
    current_user: AuthenticatedUser = Depends(require_permission("dashboard:view")),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(RealtimeEvent).where(RealtimeEvent.id > last_id).order_by(RealtimeEvent.id).limit(100)
    ).all()
    return [
        {
            "id": r.id,
            "event_type": r.event_type,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "payload": json.loads(r.payload_json),
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/events/stream")
async def stream_realtime_events(
    request: Request,
    current_user: AuthenticatedUser = Depends(require_permission("dashboard:view")),
):
    last_event_header = request.headers.get("last-event-id")
    try:
        last_event_id = int(last_event_header) if last_event_header else await asyncio.to_thread(_latest_realtime_event_id)
    except ValueError:
        last_event_id = 0
    queue = broker.subscribe()

    async def event_generator():
        nonlocal last_event_id
        last_heartbeat_at = time.monotonic()
        try:
            yield f"event: connected\ndata: {json.dumps({'user': current_user.username})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                persisted_events = await asyncio.to_thread(_read_realtime_events_after, last_event_id)
                if persisted_events:
                    for evt in persisted_events:
                        last_event_id = evt["id"]
                        yield f"id: {last_event_id}\nevent: {evt['event_type']}\ndata: {json.dumps(evt)}\n\n"
                    continue
                try:
                    evt = await asyncio.wait_for(queue.get(), timeout=1.0)
                    if evt.get("id", 0) > last_event_id:
                        last_event_id = evt["id"]
                        yield f"id: {last_event_id}\nevent: {evt['event_type']}\ndata: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    if time.monotonic() - last_heartbeat_at >= 5.0:
                        last_heartbeat_at = time.monotonic()
                        yield "event: heartbeat\ndata: {}\n\n"
        finally:
            broker.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )

