"""Client & Owner authentication, independent activation, password recovery, email change & session management."""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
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
    write_rate_limiter,
)
from app.models.auth import AuthSession, Company, User
from app.services.account_token_service import (
    PURPOSE_ACTIVATION,
    PURPOSE_EMAIL_VERIFICATION,
    PURPOSE_PASSWORD_RESET,
    consume_account_token,
    issue_account_token,
)
from app.services.audit_service import record_audit
from app.services.email_service import (
    is_email_configured,
    send_email_verification_email,
    send_password_reset_email,
)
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
    confirm_password: Optional[str] = Field(None, min_length=8, max_length=256)


class ActivateAccountRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)
    confirm_password: Optional[str] = Field(None, min_length=8, max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)
    confirm_password: Optional[str] = Field(None, min_length=8, max_length=256)


class RequestEmailChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_email: str = Field(..., min_length=5, max_length=200)


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=256)


def _client_ip(request: Request) -> str:
    return request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )


def _validate_password_strength(new_password: str, confirm_password: Optional[str]) -> None:
    if confirm_password is not None and new_password != confirm_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password and confirmation do not match.",
        )
    if len(new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long.",
        )
    has_letter = any(c.isalpha() for c in new_password)
    has_digit = any(c.isdigit() for c in new_password)
    if not (has_letter and has_digit):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must contain at least one letter and one number.",
        )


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


def _revoke_user_sessions(db: Session, user_id: int, *, exclude_session_id: Optional[int] = None) -> int:
    now = datetime.now(timezone.utc)
    stmt = select(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    if exclude_session_id is not None:
        stmt = stmt.where(AuthSession.id != exclude_session_id)
    rows = db.scalars(stmt).all()
    for r in rows:
        r.revoked_at = now
    return len(rows)


def _build_me_payload(user: User, company: Optional[Company]) -> dict:
    settings = get_settings()
    eff_role = "SUPER_ADMIN" if user.is_super_admin else ((getattr(user, "role", None) or "CLIENT_ADMIN").upper())
    payload = {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "email": user.email,
        "pending_email": getattr(user, "pending_email", None),
        "email_verified": bool(getattr(user, "email_verified_at", None)),
        "employee_id": user.employee_id,
        "role": eff_role,
        "activation_status": getattr(user, "activation_status", "ACTIVE") or "ACTIVE",
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "is_super_admin": bool(user.is_super_admin),
        "must_change_password": bool(user.must_change_password),
        "owner_contact": settings.OWNER_CONTACT_INFO,
        "email_delivery_configured": is_email_configured(),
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
    if get_settings().APP_ENV.lower() != "testing":
        write_rate_limiter.check(f"login:{_client_ip(request)}")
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
    if (getattr(user, "activation_status", "ACTIVE") or "ACTIVE") == "PENDING_ACTIVATION":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is pending activation. Open the activation link sent to your email to create your password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has been deactivated. Please contact your administrator.",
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
                audit_scope="PLATFORM",
            )
            db.commit()
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=blocked)
        company.last_activity_at = now

    user.failed_login_attempts = 0
    user.last_login_at = now

    raw_token, _sess = create_auth_session(
        db,
        user=user,
        ip_address=_client_ip(request),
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
        audit_scope="PLATFORM" if user.is_super_admin else "CLIENT",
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


@router.post("/activate")
def activate_account(payload: ActivateAccountRequest, request: Request, db: Session = Depends(get_db)):
    """Public single-use activation endpoint allowing new clients/employees to set their private password."""
    if get_settings().APP_ENV.lower() != "testing":
        write_rate_limiter.check(f"activate:{_client_ip(request)}")
    _validate_password_strength(payload.new_password, payload.confirm_password)
    tok, user = consume_account_token(db, raw_token=payload.token, expected_purpose=PURPOSE_ACTIVATION)
    now = datetime.now(timezone.utc)
    user.password_hash = hash_password(payload.new_password)
    user.activation_status = "ACTIVE"
    user.activated_at = now
    user.is_active = True
    user.must_change_password = False
    user.failed_login_attempts = 0
    if tok.target_email and not user.email:
        user.email = tok.target_email
    if tok.target_email and user.email and tok.target_email.lower() == user.email.lower():
        user.email_verified_at = now
    _revoke_user_sessions(db, user.id)
    record_audit(
        db,
        company_id=None if user.is_super_admin else user.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="ACCOUNT_ACTIVATED",
        entity_type="user",
        entity_id=user.id,
        reason="Account activated privately via single-use email link",
        audit_scope="PLATFORM",
    )
    db.commit()
    return {
        "activated": True,
        "username": user.username,
        "message": "Your account is now active. Please sign in with your new password.",
    }


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    """Rate-limited generic recovery endpoint (avoids revealing whether an email exists)."""
    if get_settings().APP_ENV.lower() != "testing":
        write_rate_limiter.check(f"forgot:{_client_ip(request)}")
    email_clean = payload.email.strip().lower()
    if "@" not in email_clean:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please enter a valid email address.")

    generic_resp = {
        "accepted": True,
        "email_delivery_configured": is_email_configured(),
        "message": (
            "If an active account matches that email address, a single-use password reset link will be sent."
            if is_email_configured()
            else "Password recovery email delivery is not configured on this server. Contact your administrator to configure SMTP."
        ),
    }

    user = db.scalar(
        select(User).where(
            func.lower(User.email) == email_clean,
            User.is_active.is_(True),
        )
    )
    if user and (getattr(user, "activation_status", "ACTIVE") or "ACTIVE") == "ACTIVE":
        settings = get_settings()
        raw_token, _tok = issue_account_token(
            db,
            user=user,
            purpose=PURPOSE_PASSWORD_RESET,
            target_email=user.email,
        )
        send_password_reset_email(
            to_email=user.email or email_clean,
            full_name=user.full_name,
            username=user.username,
            raw_token=raw_token,
            ttl_minutes=int(settings.PASSWORD_RESET_TOKEN_TTL_MINUTES),
        )
        record_audit(
            db,
            company_id=None if user.is_super_admin else user.company_id,
            actor_user_id=user.id,
            actor_username=user.username,
            action="PASSWORD_RESET_REQUESTED",
            entity_type="user",
            entity_id=user.id,
            reason="Self-service password recovery link requested",
            audit_scope="PLATFORM",
        )
        db.commit()
    return generic_resp


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, request: Request, db: Session = Depends(get_db)):
    """Consume single-use recovery link, update password, and revoke ALL active sessions."""
    if get_settings().APP_ENV.lower() != "testing":
        write_rate_limiter.check(f"reset:{_client_ip(request)}")
    _validate_password_strength(payload.new_password, payload.confirm_password)
    _tok, user = consume_account_token(db, raw_token=payload.token, expected_purpose=PURPOSE_PASSWORD_RESET)
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    user.failed_login_attempts = 0
    revoked = _revoke_user_sessions(db, user.id)
    record_audit(
        db,
        company_id=None if user.is_super_admin else user.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="PASSWORD_RESET_COMPLETED",
        entity_type="user",
        entity_id=user.id,
        updated_values={"revoked_sessions": revoked},
        reason="Password reset privately via single-use recovery link",
        audit_scope="PLATFORM",
    )
    db.commit()
    return {
        "reset": True,
        "revoked_sessions": revoked,
        "message": "Your password has been updated and all previous sessions were signed out.",
    }


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    raw_token = extract_session_token(request)
    actor, sess, user, _company = resolve_session_actor(
        db, raw_token, enforce_license=True, touch_activity=False
    )
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New password must differ from current password.")
    _validate_password_strength(payload.new_password, payload.confirm_password)
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    revoked = _revoke_user_sessions(db, user.id, exclude_session_id=sess.id)
    record_audit(
        db,
        company_id=None if actor.is_super_admin else actor.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="PASSWORD_CHANGED",
        entity_type="user",
        entity_id=user.id,
        updated_values={"revoked_other_sessions": revoked},
        reason="User changed own password",
        audit_scope="PLATFORM" if actor.is_super_admin else "CLIENT",
    )
    db.commit()
    return {"updated": True, "revoked_other_sessions": revoked}


@router.post("/request-email-change")
def request_email_change(
    payload: RequestEmailChangeRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Client-controlled verified email update (never controllable by Super Admin)."""
    raw_token = extract_session_token(request)
    actor, _sess, user, _company = resolve_session_actor(
        db, raw_token, enforce_license=True, touch_activity=False
    )
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")
    new_email = payload.new_email.strip().lower()
    if "@" not in new_email or "." not in new_email.split("@")[-1]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid email address.")
    if user.email and user.email.lower() == new_email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New email matches your current email.")

    user.pending_email = new_email
    raw_tok, _tok_row = issue_account_token(
        db,
        user=user,
        purpose=PURPOSE_EMAIL_VERIFICATION,
        target_email=new_email,
        created_by_user_id=user.id,
    )
    delivery = send_email_verification_email(
        to_email=new_email,
        full_name=user.full_name,
        raw_token=raw_tok,
        ttl_hours=int(get_settings().EMAIL_VERIFY_TOKEN_TTL_HOURS),
    )
    record_audit(
        db,
        company_id=None if actor.is_super_admin else actor.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="EMAIL_CHANGE_REQUESTED",
        entity_type="user",
        entity_id=user.id,
        updated_values={"delivery_status": delivery["delivery_status"]},
        reason="Verification link requested for updated email address",
        audit_scope="PLATFORM",
    )
    db.commit()
    return {
        "pending_email": new_email,
        **delivery,
    }


@router.post("/verify-email")
def verify_email(payload: VerifyEmailRequest, request: Request, db: Session = Depends(get_db)):
    if get_settings().APP_ENV.lower() != "testing":
        write_rate_limiter.check(f"verify_email:{_client_ip(request)}")
    tok, user = consume_account_token(db, raw_token=payload.token, expected_purpose=PURPOSE_EMAIL_VERIFICATION)
    if not tok.target_email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Verification target email missing.")
    user.email = tok.target_email
    user.pending_email = None
    user.email_verified_at = datetime.now(timezone.utc)
    record_audit(
        db,
        company_id=None if user.is_super_admin else user.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="EMAIL_CHANGE_VERIFIED",
        entity_type="user",
        entity_id=user.id,
        reason="User verified new email address",
        audit_scope="PLATFORM",
    )
    db.commit()
    return {"verified": True, "email": user.email}


@router.get("/sessions")
def list_my_sessions(request: Request, db: Session = Depends(get_db)):
    raw_token = extract_session_token(request)
    _actor, current_sess, user, _company = resolve_session_actor(
        db, raw_token, enforce_license=False, touch_activity=False
    )
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(AuthSession)
        .where(
            AuthSession.user_id == user.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
        .order_by(AuthSession.last_seen_at.desc())
    ).all()
    return [
        {
            "id": s.id,
            "ip_address": s.ip_address,
            "user_agent": s.user_agent,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
            "expires_at": s.expires_at.isoformat() if s.expires_at else None,
            "is_current": s.id == current_sess.id,
        }
        for s in rows
    ]


@router.post("/sessions/revoke-others")
def revoke_other_sessions(request: Request, db: Session = Depends(get_db)):
    raw_token = extract_session_token(request)
    actor, current_sess, user, _company = resolve_session_actor(
        db, raw_token, enforce_license=False, touch_activity=False
    )
    revoked = _revoke_user_sessions(db, user.id, exclude_session_id=current_sess.id)
    record_audit(
        db,
        company_id=None if actor.is_super_admin else actor.company_id,
        actor_user_id=user.id,
        actor_username=user.username,
        action="SESSIONS_REVOKED_OTHERS",
        entity_type="user",
        entity_id=user.id,
        updated_values={"revoked_sessions": revoked},
        audit_scope="PLATFORM" if actor.is_super_admin else "CLIENT",
    )
    db.commit()
    return {"revoked_sessions": revoked}


@router.delete("/sessions/{session_id}")
def revoke_single_session(session_id: int, request: Request, db: Session = Depends(get_db)):
    raw_token = extract_session_token(request)
    _actor, current_sess, user, _company = resolve_session_actor(
        db, raw_token, enforce_license=False, touch_activity=False
    )
    sess = db.scalar(
        select(AuthSession).where(
            AuthSession.id == session_id,
            AuthSession.user_id == user.id,
            AuthSession.revoked_at.is_(None),
        )
    )
    if not sess:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active session not found.")
    sess.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return {"revoked": True, "session_id": session_id, "was_current": session_id == current_sess.id}
