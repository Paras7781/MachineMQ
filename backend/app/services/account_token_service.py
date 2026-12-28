"""Single-use, time-limited, SHA-256 hashed tokens for account activation, recovery & email verification."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from typing import Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth import AccountToken, User

PURPOSE_ACTIVATION = "ACTIVATION"
PURPOSE_PASSWORD_RESET = "PASSWORD_RESET"
PURPOSE_EMAIL_VERIFICATION = "EMAIL_VERIFICATION"


def hash_account_token(raw_token: str) -> str:
    secret = get_settings().SECRET_KEY
    return hashlib.sha256(f"{secret}:acct_tok:{raw_token}".encode("utf-8")).hexdigest()


def revoke_user_tokens(db: Session, user_id: int, purpose: str) -> int:
    now = datetime.now(timezone.utc)
    res = db.execute(
        update(AccountToken)
        .where(
            AccountToken.user_id == user_id,
            AccountToken.purpose == purpose,
            AccountToken.used_at.is_(None),
            AccountToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    return int(res.rowcount or 0)


def issue_account_token(
    db: Session,
    *,
    user: User,
    purpose: str,
    target_email: Optional[str] = None,
    ttl_delta: Optional[timedelta] = None,
    created_by_user_id: Optional[int] = None,
) -> Tuple[str, AccountToken]:
    """Invalidate prior unused tokens for (user, purpose), store SHA-256 hash only, return (raw, row)."""
    revoke_user_tokens(db, user.id, purpose)
    settings = get_settings()
    if ttl_delta is None:
        if purpose == PURPOSE_ACTIVATION:
            ttl_delta = timedelta(hours=max(1, int(settings.ACTIVATION_TOKEN_TTL_HOURS)))
        elif purpose == PURPOSE_PASSWORD_RESET:
            ttl_delta = timedelta(minutes=max(5, int(settings.PASSWORD_RESET_TOKEN_TTL_MINUTES)))
        else:
            ttl_delta = timedelta(hours=max(1, int(settings.EMAIL_VERIFY_TOKEN_TTL_HOURS)))

    now = datetime.now(timezone.utc)
    raw_token = f"miq_{purpose[:3].lower()}_{secrets.token_urlsafe(32)}"
    tok_row = AccountToken(
        user_id=user.id,
        company_id=None if user.is_super_admin else user.company_id,
        purpose=purpose,
        token_hash=hash_account_token(raw_token),
        target_email=(target_email or user.email or "").strip() or None,
        expires_at=now + ttl_delta,
        created_by_user_id=created_by_user_id,
        created_at=now,
    )
    db.add(tok_row)
    db.flush()
    return raw_token, tok_row


def consume_account_token(
    db: Session,
    *,
    raw_token: str,
    expected_purpose: str,
) -> Tuple[AccountToken, User]:
    """Validate and atomically mark a single-use token as used."""
    clean = (raw_token or "").strip()
    if not clean:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or missing link token.")
    t_hash = hash_account_token(clean)
    tok = db.scalar(
        select(AccountToken).where(
            AccountToken.token_hash == t_hash,
            AccountToken.purpose == expected_purpose,
        )
    )
    if not tok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link is invalid or has been replaced.")
    if tok.used_at is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link has already been used.")
    if tok.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link is no longer valid (superseded or revoked).")
    now = datetime.now(timezone.utc)
    exp = tok.expires_at if tok.expires_at.tzinfo else tok.expires_at.replace(tzinfo=timezone.utc)
    if exp <= now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link has expired. Request a new link.")
    user = db.get(User, tok.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Account associated with this link was not found.")
    tok.used_at = now
    db.flush()
    return tok, user
