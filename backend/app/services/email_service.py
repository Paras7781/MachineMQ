"""Transactional email delivery service (stdlib SMTP + TLS/SSL).

Security rules:
- NEVER fakes email delivery when SMTP is not configured.
- NEVER logs activation links, recovery links, or raw tokens.
- NEVER returns raw tokens or links to callers or administrators.
"""
from __future__ import annotations

from email.message import EmailMessage
import logging
import smtplib
import ssl
from typing import Dict, Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def is_email_configured() -> bool:
    s = get_settings()
    return bool((s.SMTP_HOST or "").strip() and (s.SMTP_FROM_EMAIL or "").strip())


def _build_link(path: str, raw_token: str) -> str:
    base = (get_settings().APP_PUBLIC_URL or "").strip().rstrip("/")
    if not base:
        base = "http://localhost:5173"
    return f"{base}{path}?token={raw_token}"


def _send_smtp(to_email: str, subject: str, body_text: str) -> Dict[str, Any]:
    s = get_settings()
    if not is_email_configured():
        return {
            "email_sent": False,
            "delivery_status": "EMAIL_NOT_CONFIGURED",
            "message": (
                "Email delivery is not configured on this server. "
                "Set APP_PUBLIC_URL, SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, "
                "and SMTP_FROM_EMAIL to deliver activation and recovery links securely."
            ),
        }

    msg = EmailMessage()
    from_name = (s.SMTP_FROM_NAME or "MachinaIQ").strip()
    from_addr = s.SMTP_FROM_EMAIL.strip()
    msg["From"] = f"{from_name} <{from_addr}>"
    msg["To"] = to_email.strip()
    msg["Subject"] = subject
    msg.set_content(body_text)

    try:
        ctx = ssl.create_default_context()
        if s.SMTP_USE_SSL:
            with smtplib.SMTP_SSL(s.SMTP_HOST.strip(), int(s.SMTP_PORT), timeout=15, context=ctx) as server:
                if s.SMTP_USERNAME:
                    server.login(s.SMTP_USERNAME, s.SMTP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(s.SMTP_HOST.strip(), int(s.SMTP_PORT), timeout=15) as server:
                if s.SMTP_USE_TLS:
                    server.starttls(context=ctx)
                if s.SMTP_USERNAME:
                    server.login(s.SMTP_USERNAME, s.SMTP_PASSWORD)
                server.send_message(msg)
        return {
            "email_sent": True,
            "delivery_status": "SENT",
            "message": "Email dispatched successfully.",
        }
    except Exception:
        # Intentionally avoid logging email body / token URLs!
        logger.warning("SMTP delivery failed for subject=%s (recipient redacted)", subject)
        return {
            "email_sent": False,
            "delivery_status": "DELIVERY_FAILED",
            "message": "Email delivery failed due to an SMTP server error. Verify SMTP configuration.",
        }


def send_activation_email(
    *,
    to_email: str,
    full_name: str,
    company_name: str,
    username: str,
    raw_token: str,
    ttl_hours: int,
) -> Dict[str, Any]:
    link = _build_link("/activate", raw_token)
    body = (
        f"Hello {full_name},\n\n"
        f"Your MachinaIQ workspace account for {company_name} has been created.\n"
        f"Username: {username}\n\n"
        f"Activate your account and set your private password using the single-use link below "
        f"(expires in {ttl_hours} hours):\n\n"
        f"{link}\n\n"
        f"For your security, neither the platform owner nor any administrator can see your password.\n"
        f"If you did not expect this invitation, ignore this message.\n"
    )
    return _send_smtp(to_email, f"Activate your MachinaIQ account ({company_name})", body)


def send_password_reset_email(
    *,
    to_email: str,
    full_name: str,
    username: str,
    raw_token: str,
    ttl_minutes: int,
) -> Dict[str, Any]:
    link = _build_link("/reset-password", raw_token)
    body = (
        f"Hello {full_name},\n\n"
        f"A password reset was requested for your MachinaIQ account ({username}).\n\n"
        f"Set a new password using the single-use link below (expires in {ttl_minutes} minutes):\n\n"
        f"{link}\n\n"
        f"All active sessions will be signed out after the password is updated.\n"
        f"If you did not request this reset, you can safely ignore this email.\n"
    )
    return _send_smtp(to_email, "MachinaIQ Password Reset Request", body)


def send_email_verification_email(
    *,
    to_email: str,
    full_name: str,
    raw_token: str,
    ttl_hours: int,
) -> Dict[str, Any]:
    link = _build_link("/verify-email", raw_token)
    body = (
        f"Hello {full_name},\n\n"
        f"Confirm your new email address for your MachinaIQ account using the single-use link below "
        f"(expires in {ttl_hours} hours):\n\n"
        f"{link}\n\n"
        f"Your current email stays active until verification is completed.\n"
    )
    return _send_smtp(to_email, "Verify your new MachinaIQ email address", body)
