"""Company-isolated real-time SSE broker backed by DB RealtimeEvent persistence."""
import asyncio
import json
from threading import Lock
from typing import Any, Dict, Optional, Tuple
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.system import RealtimeEvent


class RealtimeBroker:
    def __init__(self) -> None:
        self._subscribers: Dict[asyncio.Queue, Tuple[asyncio.AbstractEventLoop, Optional[int]]] = {}
        self._lock = Lock()

    def subscribe(self, company_id: Optional[int] = None) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        loop = asyncio.get_running_loop()
        with self._lock:
            self._subscribers[q] = (loop, company_id)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.pop(q, None)

    def publish_local(self, event_dict: Dict[str, Any]) -> None:
        evt_cid = event_dict.get("company_id")
        with self._lock:
            subscribers = list(self._subscribers.items())
        for q, (loop, sub_cid) in subscribers:
            # Strict tenant isolation: only deliver events matching subscriber's company_id
            if sub_cid is not None and evt_cid != sub_cid:
                continue
            try:
                loop.call_soon_threadsafe(self._deliver, q, event_dict)
            except RuntimeError:
                self.unsubscribe(q)

    def _deliver(self, q: asyncio.Queue, event_dict: Dict[str, Any]) -> None:
        with self._lock:
            if q not in self._subscribers:
                return
            try:
                q.put_nowait(event_dict)
            except asyncio.QueueFull:
                self._subscribers.pop(q, None)


broker = RealtimeBroker()


@event.listens_for(Session, "after_commit")
def _publish_committed_events(session: Session) -> None:
    for event_dict in session.info.pop("realtime_events", []):
        broker.publish_local(event_dict)


@event.listens_for(Session, "after_rollback")
def _discard_rolled_back_events(session: Session) -> None:
    session.info.pop("realtime_events", None)


def emit_realtime_event(
    db: Session,
    *,
    event_type: str,
    entity_type: str,
    entity_id: Optional[int],
    payload: Dict[str, Any],
    company_id: Optional[int] = None,
) -> RealtimeEvent:
    resolved_cid = company_id
    if resolved_cid is None and isinstance(payload, dict) and payload.get("company_id") is not None:
        resolved_cid = int(payload["company_id"])
    if resolved_cid is None:
        from app.models.job import ToolJob
        from app.models.machine import Machine

        if entity_type == "machine" and entity_id is not None:
            m = db.get(Machine, entity_id)
            resolved_cid = m.company_id if m else None
        elif entity_type == "tool_job" and entity_id is not None:
            j = db.get(ToolJob, entity_id)
            resolved_cid = j.company_id if j else None
        elif isinstance(payload, dict) and payload.get("machine_id") is not None:
            m = db.get(Machine, int(payload["machine_id"]))
            resolved_cid = m.company_id if m else None
        elif isinstance(payload, dict) and payload.get("job_id") is not None:
            j = db.get(ToolJob, int(payload["job_id"]))
            resolved_cid = j.company_id if j else None
    row = RealtimeEvent(
        company_id=resolved_cid,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        payload_json=json.dumps(payload, default=str),
    )
    db.add(row)
    db.flush()
    db.info.setdefault("realtime_events", []).append(
        {
            "id": row.id,
            "company_id": resolved_cid,
            "event_type": event_type,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "payload": payload,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
    )
    return row
