"""Client & Owner authentication endpoints (Argon2 + server-authoritative AuthSession)."""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import (
    SESSION_COOKIE_NAME,
    create_auth_session,
    extract_session_token,
    hash_password,
    hash_session_token,
    resolve_session_actor,
    verify_password,
)
from app.models.auth import AuthSession, Company, User
from app.services.audit_service import record_audit
from app.services.licensing_service import (
    build_blocked_payload,
    is_company_access_allowed,
    serialize_company_license,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)


def _set_session_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=(settings.APP_ENV.lower() == "production"),
        max_age=max(3600, int(settings.SESSION_TTL_HOURS) * 3600),
        path="/",
    )


def _build_me_payload(user: User, company: Optional[Company]) -> dict:
    settings = get_settings()
    payload = {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "email": user.email,
        "employee_id": user.employee_id,
        "is_super_admin": bool(user.is_super_admin),
        "must_change_password": bool(user.must_change_password),
        "owner_contact": settings.OWNER_CONTACT_INFO,
    }
    if user.is_super_admin:
        payload["company"] = None
        payload["access_state"] = "OWNER_ADMIN"
    elif company is not None:
        lic = serialize_company_license(company)
        payload["company"] = lic
        payload["access_state"] = lic["access_state"]
    return payload


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    uname = payload.username.strip()
    user = db.scalar(select(User).where(User.username == uname))
    if not user or not verify_password(payload.password, user.password_hash):
        if user:
            user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has been deactivated. Please contact the application owner.",
        )

    company: Optional[Company] = None
    now = datetime.now(timezone.utc)
    if not user.is_super_admin:
        company = db.get(Company, user.company_id)
        if not company:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Client workspace not found.")
        if not is_company_access_allowed(company, now):
            blocked = build_blocked_payload(company, now)
            record_audit(
                db,
                company_id=company.id,
                actor_user_id=user.id,
                actor_username=user.username,
                action="LOGIN_BLOCKED_LICENSE",
                entity_type="company",
                entity_id=company.id,
                reason=f"Blocked login ({blocked['access_state']})",
            )
            db.commit()
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=blocked)
        company.last_activity_at = now

    user.failed_login_attempts = 0
    user.last_login_at = now

    ip = request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or (
        request.client.host if request.client else None
    )
    raw_token, _sess = create_auth_session(
        db,
        user=user,
        ip_address=ip,
        user_agent=request.headers.get("User-Agent"),
    )
    record_audit(
        db,
        company_id=None if user.is_super_admin else user.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="OWNER_LOGIN" if user.is_super_admin else "CLIENT_LOGIN",
        entity_type="user",
        entity_id=user.id,
        reason="Signed in successfully",
    )
    db.commit()

    _set_session_cookie(response, raw_token)
    out = _build_me_payload(user, company)
    out["access_token"] = raw_token
    return out


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    raw_token = extract_session_token(request)
    if raw_token:
        t_hash = hash_session_token(raw_token)
        sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == t_hash))
        if sess and sess.revoked_at is None:
            sess.revoked_at = datetime.now(timezone.utc)
            db.commit()
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"logged_out": True}


@router.get("/me")
def get_me(request: Request, db: Session = Depends(get_db)):
    raw_token = extract_session_token(request)
    actor, _sess, user, company = resolve_session_actor(
        db, raw_token, enforce_license=False, touch_activity=False
    )
    if not actor.is_super_admin and company is not None and is_company_access_allowed(company):
        company.last_activity_at = datetime.now(timezone.utc)
        db.commit()
    return _build_me_payload(user, company)


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    raw_token = extract_session_token(request)
    actor, sess, user, company = resolve_session_actor(
        db, raw_token, enforce_license=True, touch_activity=False
    )
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New password must differ from current password.")
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    record_audit(
        db,
        company_id=None if actor.is_super_admin else actor.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="PASSWORD_CHANGED",
        entity_type="user",
        entity_id=user.id,
        reason="User changed own password",
    )
    # Revoke other sessions for security
    others = db.scalars(
        select(AuthSession).where(
            AuthSession.user_id == user.id,
            AuthSession.id != sess.id,
            AuthSession.revoked_at.is_(None),
        )
    ).all()
    now = datetime.now(timezone.utc)
    for o in others:
        o.revoked_at = now
    db.commit()
    return {"updated": True}
