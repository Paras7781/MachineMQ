from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
from threading import Lock
from typing import Deque, Dict, Optional

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.models.auth import Company
from app.models.system import ApplicationSetting


def hash_workspace_passcode(passcode: str) -> str:
    secret = get_settings().SECRET_KEY
    return hashlib.sha256(f"{secret}:{passcode}".encode("utf-8")).hexdigest()


def make_workspace_access_token(passcode_hash: str) -> str:
    secret = get_settings().SECRET_KEY.encode("utf-8")
    return hmac.new(secret, passcode_hash.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_workspace_access(db: Session, provided_token: Optional[str]) -> bool:
    enabled = db.scalar(
        select(ApplicationSetting.value).where(ApplicationSetting.key == "workspace_passcode_enabled")
    )
    if (enabled or "false").strip().lower() != "true":
        return True
    p_hash = db.scalar(
        select(ApplicationSetting.value).where(ApplicationSetting.key == "workspace_passcode_hash")
    )
    if not p_hash:
        return True
    if not provided_token:
        return False
    expected = make_workspace_access_token(p_hash)
    return hmac.compare_digest(provided_token.strip(), expected)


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
                retry_after = max(1, int(window - (now - q[0])) + 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please wait briefly before retrying.",
                    headers={"Retry-After": str(retry_after)},
                )
            q.append(now)


write_rate_limiter = WriteRateLimiter()


def get_workspace_actor(db: Session = Depends(get_db)) -> WorkspaceActor:
    from app.services.bootstrap_service import ensure_system_baseline

    company = db.scalar(select(Company).where(Company.code == "DEFAULT"))
    if not company:
        company = ensure_system_baseline(db)
        db.commit()
    return WorkspaceActor(company_id=company.id)
