from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import (
    AuthenticatedUser,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    hash_password,
    load_user_permissions,
    login_rate_limiter,
    verify_password,
)
from app.models.auth import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    RefreshRequest,
    TokenResponse,
    UserSummary,
)
from app.services.audit_service import record_audit

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _to_user_summary(user: User, roles: list[str], perms: set[str]) -> UserSummary:
    return UserSummary(
        id=user.id,
        employee_id=user.employee_id,
        username=user.username,
        full_name=user.full_name,
        email=user.email,
        is_active=user.is_active,
        must_change_password=user.must_change_password,
        roles=roles,
        permissions=sorted(perms),
        last_login_at=user.last_login_at,
    )


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    settings = get_settings()
    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{client_ip}:{payload.username_or_employee_id.lower()}"
    login_rate_limiter.check_and_record(rate_key)

    user = db.scalar(
        select(User).where(
            or_(
                User.username == payload.username_or_employee_id,
                User.employee_id == payload.username_or_employee_id,
            )
        )
    )
    if not user or not verify_password(payload.password, user.password_hash):
        if user:
            user.failed_login_attempts += 1
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username/employee ID or password",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is deactivated")

    login_rate_limiter.reset(rate_key)
    user.failed_login_attempts = 0
    user.last_login_at = datetime.now(timezone.utc)
    roles, perms = load_user_permissions(db, user.id)

    access_token = create_access_token(user.id, user.username, roles, sorted(perms))
    refresh_token = create_refresh_token(user.id, user.username)

    record_audit(
        db,
        actor_user_id=user.id,
        actor_username=user.username,
        action="USER_LOGIN",
        entity_type="user",
        entity_id=user.id,
        updated_values={"ip": client_ip},
    )
    db.commit()

    response.set_cookie(
        key="machinaiq_access_token",
        value=access_token,
        httponly=True,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in_minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES,
        user=_to_user_summary(user, roles, perms),
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(payload: RefreshRequest, response: Response, db: Session = Depends(get_db)):
    settings = get_settings()
    decoded = decode_token(payload.refresh_token)
    if decoded.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    user = db.get(User, int(decoded["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive or missing user")

    roles, perms = load_user_permissions(db, user.id)
    access_token = create_access_token(user.id, user.username, roles, sorted(perms))
    new_refresh = create_refresh_token(user.id, user.username)

    response.set_cookie(
        key="machinaiq_access_token",
        value=access_token,
        httponly=True,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh,
        expires_in_minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES,
        user=_to_user_summary(user, roles, perms),
    )


@router.post("/logout")
def logout(response: Response, current_user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="USER_LOGOUT",
        entity_type="user",
        entity_id=current_user.id,
    )
    db.commit()
    response.delete_cookie("machinaiq_access_token")
    return {"message": "Logged out successfully"}


@router.get("/me", response_model=UserSummary)
def get_me(current_user: AuthenticatedUser = Depends(get_current_user)):
    return _to_user_summary(current_user.user, current_user.roles, current_user.permissions)


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, current_user.user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    current_user.user.password_hash = hash_password(payload.new_password)
    current_user.user.must_change_password = False
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="USER_PASSWORD_CHANGE",
        entity_type="user",
        entity_id=current_user.id,
    )
    db.commit()
    return {"message": "Password updated successfully"}

