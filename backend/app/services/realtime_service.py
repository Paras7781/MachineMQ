import asyncio
import json
from threading import Lock
from typing import Any, Dict, Optional
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.system import RealtimeEvent


class RealtimeBroker:
    def __init__(self) -> None:
        self._subscribers: Dict[asyncio.Queue, asyncio.AbstractEventLoop] = {}
        self._lock = Lock()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        loop = asyncio.get_running_loop()
        with self._lock:
            self._subscribers[q] = loop
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.pop(q, None)

    def publish_local(self, event_dict: Dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers.items())
        for q, loop in subscribers:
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
) -> RealtimeEvent:
    row = RealtimeEvent(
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
            "event_type": event_type,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "payload": payload,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
    )
    return row

