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
) -> Notification:
    notif = Notification(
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

