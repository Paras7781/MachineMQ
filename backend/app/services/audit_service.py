import json
from typing import Any, Dict, Optional
from sqlalchemy.orm import Session

from app.core.logging import get_correlation_id
from app.models.system import AuditLog

SENSITIVE_KEYS = {
    "password",
    "password_hash",
    "current_password",
    "new_password",
    "confirm_password",
    "temporary_password",
    "token",
    "access_token",
    "refresh_token",
    "sync_token",
    "activation_token",
    "reset_token",
    "email_verification_token",
    "activation_url",
    "reset_url",
    "verification_url",
    "token_hash",
    "secret",
    "secret_key",
}

PLATFORM_AUDIT_ACTIONS = {
    "OWNER_LOGIN",
    "LOGIN_BLOCKED_LICENSE",
    "ACCOUNT_ACTIVATION_SENT",
    "ACCOUNT_ACTIVATION_RESENT",
    "ACCOUNT_ACTIVATED",
    "PASSWORD_RESET_REQUESTED",
    "PASSWORD_RESET_COMPLETED",
    "EMAIL_CHANGE_REQUESTED",
    "EMAIL_CHANGE_VERIFIED",
    "WORKSPACE_SECURITY_UPDATE",
}


def _sanitize(data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if data is None:
        return None
    cleaned: Dict[str, Any] = {}
    for k, v in data.items():
        if k.lower() in SENSITIVE_KEYS:
            cleaned[k] = "[REDACTED]"
        elif isinstance(v, dict):
            cleaned[k] = _sanitize(v)
        elif isinstance(v, list):
            cleaned[k] = [_sanitize(item) if isinstance(item, dict) else item for item in v]
        else:
            cleaned[k] = v
    return cleaned


def _infer_audit_scope(action: str, resolved_company_id: Optional[int], explicit_scope: Optional[str]) -> str:
    if explicit_scope in ("PLATFORM", "CLIENT"):
        return explicit_scope
    if resolved_company_id is None or action.startswith("ADMIN_") or action in PLATFORM_AUDIT_ACTIONS:
        return "PLATFORM"
    return "CLIENT"


def record_audit(
    db: Session,
    *,
    actor_user_id: Optional[int],
    actor_username: str,
    action: str,
    entity_type: str,
    entity_id: Optional[Any] = None,
    previous_values: Optional[Dict[str, Any]] = None,
    updated_values: Optional[Dict[str, Any]] = None,
    reason: Optional[str] = None,
    approved_by_username: Optional[str] = None,
    company_id: Optional[int] = None,
    audit_scope: Optional[str] = None,
) -> AuditLog:
    resolved_cid = company_id
    if resolved_cid is None and actor_user_id is not None:
        from app.models.auth import User
        row = db.get(User, actor_user_id)
        if row is not None and not row.is_super_admin:
            resolved_cid = row.company_id
    scope = _infer_audit_scope(action, resolved_cid, audit_scope)
    entry = AuditLog(
        company_id=resolved_cid,
        audit_scope=scope,
        actor_user_id=actor_user_id,
        actor_username=actor_username,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        previous_values_json=json.dumps(_sanitize(previous_values), default=str) if previous_values is not None else None,
        updated_values_json=json.dumps(_sanitize(updated_values), default=str) if updated_values is not None else None,
        reason=reason,
        approved_by_username=approved_by_username,
        correlation_id=get_correlation_id(),
    )
    db.add(entry)
    return entry
