from typing import Optional
from sqlalchemy.orm import Session

from app.models.system import Notification


def create_notification(
    db: Session,
    *,
    category: str,
    severity: str,
    title: str,
    message: str,
    user_id: Optional[int] = None,
    target_role: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[int] = None,
    company_id: Optional[int] = None,
) -> Notification:
    resolved_cid = company_id
    if resolved_cid is None and entity_id is not None:
        from app.models.job import ToolJob
        from app.models.machine import Machine

        if entity_type == "machine":
            m = db.get(Machine, entity_id)
            resolved_cid = m.company_id if m else None
        elif entity_type == "tool_job":
            j = db.get(ToolJob, entity_id)
            resolved_cid = j.company_id if j else None
    notif = Notification(
        company_id=resolved_cid,
        user_id=user_id,
        target_role=target_role,
        category=category,
        severity=severity,
        title=title,
        message=message,
        entity_type=entity_type,
        entity_id=entity_id,
    )
    db.add(notif)
    return notif

