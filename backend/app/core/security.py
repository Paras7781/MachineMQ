from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Deque, Dict, Optional

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.models.auth import Company
from app.services.bootstrap_service import ensure_system_baseline


@dataclass(frozen=True)
class WorkspaceActor:
    """Shared company workspace context (no individual user authentication)."""

    company_id: int
    id: Optional[int] = None
    username: str = "workspace"
    employee_id: str = "SHOPFLOOR"
    full_name: str = "Shared Workspace"


class WriteRateLimiter:
    """Sliding-window burst rate limiter for untrusted uploads and state-changing requests."""

    def __init__(self) -> None:
        self._attempts: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, key: str) -> None:
        settings = get_settings()
        now = datetime.now(timezone.utc).timestamp()
        window = settings.WRITE_RATE_LIMIT_WINDOW_SECONDS
        max_requests = settings.WRITE_RATE_LIMIT_MAX_REQUESTS

        with self._lock:
            q = self._attempts[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= max_requests:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please wait briefly before retrying.",
                )
            q.append(now)


write_rate_limiter = WriteRateLimiter()


def get_workspace_actor(db: Session = Depends(get_db)) -> WorkspaceActor:
    company = db.scalar(select(Company).where(Company.code == "DEFAULT"))
    if not company:
        company = ensure_system_baseline(db)
        db.commit()
    return WorkspaceActor(company_id=company.id)
