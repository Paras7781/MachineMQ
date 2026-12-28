"""Authentication, Argon2 password hashing, server-authoritative sessions, and tenant guards."""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from threading import Lock
from typing import Deque, Dict, Optional

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.models.auth import AuthSession, Company, User
from app.models.system import ApplicationSetting
from app.services.licensing_service import build_blocked_payload, is_company_access_allowed

SESSION_COOKIE_NAME = "machinaiq_session"
_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(plain_password: str, stored_hash: str) -> bool:
    if not plain_password or not stored_hash:
        return False
    try:
        return _ph.verify(stored_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, Exception):
        return False


def hash_session_token(raw_token: str) -> str:
    secret = get_settings().SECRET_KEY
    return hashlib.sha256(f"{secret}:session:{raw_token}".encode("utf-8")).hexdigest()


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
    """Authenticated tenant workspace user context."""

    company_id: int
    id: Optional[int] = None
    username: str = "workspace"
    employee_id: str = "SHOPFLOOR"
    full_name: str = "Workspace User"
    role: str = "CLIENT_ADMIN"
    is_super_admin: bool = False
    session_id: Optional[int] = None


def extract_session_token(request: Request) -> Optional[str]:
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok:
            return tok
    cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok and cookie_tok.strip():
        return cookie_tok.strip()
    return None


def create_auth_session(
    db: Session,
    *,
    user: User,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> tuple[str, AuthSession]:
    raw_token = f"miq_sess_{secrets.token_urlsafe(32)}"
    now = datetime.now(timezone.utc)
    ttl_hours = max(1, int(get_settings().SESSION_TTL_HOURS))
    sess = AuthSession(
        token_hash=hash_session_token(raw_token),
        user_id=user.id,
        company_id=None if user.is_super_admin else user.company_id,
        is_super_admin=bool(user.is_super_admin),
        expires_at=now + timedelta(hours=ttl_hours),
        last_seen_at=now,
        created_at=now,
        ip_address=(ip_address or "")[:64] or None,
        user_agent=(user_agent or "")[:300] or None,
    )
    db.add(sess)
    db.flush()
    return raw_token, sess


def resolve_session_actor(
    db: Session,
    raw_token: Optional[str],
    *,
    enforce_license: bool = True,
    touch_activity: bool = False,
) -> tuple[WorkspaceActor, AuthSession, User, Optional[Company]]:
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    now = datetime.now(timezone.utc)
    t_hash = hash_session_token(raw_token)
    sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == t_hash))
    if not sess or sess.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session invalid or signed out",
        )
    exp = sess.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired — please sign in again",
        )
    user = db.get(User, sess.user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is deactivated",
        )
    if (getattr(user, "activation_status", "ACTIVE") or "ACTIVE") == "PENDING_ACTIVATION":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is pending activation. Complete activation using the email link sent to your address.",
        )

    eff_role = "SUPER_ADMIN" if user.is_super_admin else ((getattr(user, "role", None) or "CLIENT_ADMIN").upper())
    if eff_role not in ("SUPER_ADMIN", "CLIENT_ADMIN", "OPERATOR"):
        eff_role = "OPERATOR"

    company: Optional[Company] = None
    if not user.is_super_admin:
        company = db.get(Company, user.company_id)
        if not company:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace not found")
        if enforce_license and not is_company_access_allowed(company, now):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=build_blocked_payload(company, now),
            )
        if touch_activity:
            last_act = company.last_activity_at
            if last_act is None or (now - (last_act if last_act.tzinfo else last_act.replace(tzinfo=timezone.utc))).total_seconds() > 60:
                company.last_activity_at = now
                sess.last_seen_at = now
                db.flush()

    actor = WorkspaceActor(
        company_id=user.company_id,
        id=user.id,
        username=user.username,
        employee_id=user.employee_id,
        full_name=user.full_name,
        role=eff_role,
        is_super_admin=bool(user.is_super_admin),
        session_id=sess.id,
    )
    return actor, sess, user, company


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


def get_workspace_actor(
    request: Request,
    db: Session = Depends(get_db),
) -> WorkspaceActor:
    """Strict authenticated client workspace dependency (never allows unauthenticated or expired access)."""
    raw_token = extract_session_token(request)
    if raw_token:
        actor, _sess, _user, _company = resolve_session_actor(
            db, raw_token, enforce_license=True, touch_activity=True
        )
        # Keep Super Admin cleanly separated from client operational endpoints unless explicitly impersonating (not enabled)
        if actor.is_super_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Owner administration accounts must use the Super Admin Panel.",
            )
        return actor

    # Also support verified X-Sync-Token on sync endpoints (checked in middleware/route too)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
    )


def require_client_admin(
    actor: WorkspaceActor = Depends(get_workspace_actor),
) -> WorkspaceActor:
    """Strict Client Admin dependency (blocks Super Admin and Operators with 403)."""
    if actor.is_super_admin or actor.role != "CLIENT_ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Client Administrator privileges required for this action.",
        )
    return actor


def require_operator_or_admin(
    actor: WorkspaceActor = Depends(get_workspace_actor),
) -> WorkspaceActor:
    """Allows authorized production floor users (Operator or Client Admin) within their own company."""
    if actor.is_super_admin or actor.role not in ("CLIENT_ADMIN", "OPERATOR"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authorized workspace member privileges required.",
        )
    return actor


import re


_OPERATOR_ALLOWED_ROUTES: list[tuple[str, re.Pattern[str]]] = [
    ("*", re.compile(r"^/api/v1/auth/")),
    ("GET", re.compile(r"^/api/v1/dashboard/overview$")),
    ("GET", re.compile(r"^/api/v1/machines$")),
    ("GET", re.compile(r"^/api/v1/machines/\d+/(queue|history)$")),
    ("GET", re.compile(r"^/api/v1/jobs$")),
    ("GET", re.compile(r"^/api/v1/jobs/\d+$")),
    ("GET", re.compile(r"^/api/v1/jobs/\d+/history$")),
    ("POST", re.compile(r"^/api/v1/jobs/\d+/(start|progress|pause|resume|complete)$")),
    ("POST", re.compile(r"^/api/v1/jobs/breakdown$")),
    ("GET", re.compile(r"^/api/v1/notifications$")),
    ("POST", re.compile(r"^/api/v1/notifications/\d+/read$")),
    ("POST", re.compile(r"^/api/v1/notifications/read-all$")),
    ("GET", re.compile(r"^/api/v1/events/(since|stream)$")),
]


def is_operator_route_allowed(method: str, path: str) -> bool:
    """Fail-closed allowlist for OPERATOR accounts (everything not listed returns 403)."""
    m = method.upper()
    for allowed_method, pattern in _OPERATOR_ALLOWED_ROUTES:
        if (allowed_method == "*" or allowed_method == m) and pattern.match(path):
            return True
    return False


def require_super_admin(
    request: Request,
    db: Session = Depends(get_db),
) -> WorkspaceActor:
    """Strict owner-only dependency. Ordinary client credentials always receive 403."""
    raw_token = extract_session_token(request)
    actor, _sess, user, _company = resolve_session_actor(
        db, raw_token, enforce_license=False, touch_activity=False
    )
    if not actor.is_super_admin or not user.is_super_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner administrator privileges required.",
        )
    return actor
