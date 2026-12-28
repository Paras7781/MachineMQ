"""Transactional email delivery service (Brevo HTTPS API + optional stdlib SMTP).

Render Free blocks outbound SMTP ports 25, 465, and 587.
Use Brevo HTTPS API (`https://api.brevo.com/v3/smtp/email`, port 443) on Render Free,
while preserving SMTP as an optional provider for environments allowing outbound SMTP.

Security rules:
- NEVER fakes email delivery when no provider is configured.
- NEVER logs API keys, SMTP passwords, activation links, recovery links, or raw tokens.
- NEVER returns raw tokens or links to callers or administrators.
"""
from __future__ import annotations

from email.message import EmailMessage
import json
import logging
import smtplib
import ssl
from typing import Any, Dict
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def _sender_identity() -> tuple[str, str]:
    s = get_settings()
    from_addr = (s.EMAIL_FROM_EMAIL or s.SMTP_FROM_EMAIL or "").strip()
    from_name = (s.EMAIL_FROM_NAME or s.SMTP_FROM_NAME or "MachinaIQ").strip()
    return from_name, from_addr


def _is_brevo_configured() -> bool:
    s = get_settings()
    _name, from_addr = _sender_identity()
    return bool((s.BREVO_API_KEY or "").strip() and from_addr)


def _is_smtp_configured() -> bool:
    s = get_settings()
    _name, from_addr = _sender_identity()
    return bool((s.SMTP_HOST or "").strip() and from_addr)


def get_active_email_provider() -> str:
    """Resolve active email provider: 'brevo_api' | 'smtp' | 'none'."""
    mode = (get_settings().EMAIL_PROVIDER or "auto").strip().lower()
    if mode in ("none", "disabled", "off"):
        return "none"
    if mode in ("brevo", "brevo_api", "https"):
        return "brevo_api" if _is_brevo_configured() else "none"
    if mode == "smtp":
        return "smtp" if _is_smtp_configured() else "none"
    # "auto": prefer HTTPS API (works on Render Free), fallback to SMTP
    if _is_brevo_configured():
        return "brevo_api"
    if _is_smtp_configured():
        return "smtp"
    return "none"


def is_email_configured() -> bool:
    return get_active_email_provider() != "none"


def _not_configured_response() -> Dict[str, Any]:
    return {
        "email_sent": False,
        "delivery_status": "EMAIL_NOT_CONFIGURED",
        "message": (
            "Email delivery is not configured on this server. "
            "On Render Free (outbound SMTP ports 25/465/587 blocked), configure "
            "EMAIL_PROVIDER=brevo_api, BREVO_API_KEY, EMAIL_FROM_EMAIL, and APP_PUBLIC_URL. "
            "Optionally configure SMTP_* settings if your host allows outbound SMTP."
        ),
    }


def _build_link(path: str, raw_token: str) -> str:
    base = (get_settings().APP_PUBLIC_URL or "").strip().rstrip("/")
    if not base:
        base = "http://localhost:5173"
    return f"{base}{path}?token={raw_token}"


def _send_brevo_api(to_email: str, subject: str, body_text: str) -> Dict[str, Any]:
    s = get_settings()
    if not _is_brevo_configured():
        return _not_configured_response()

    api_url = (s.BREVO_API_URL or "https://api.brevo.com/v3/smtp/email").strip()
    parsed = urlparse(api_url)
    is_loopback_http = parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")
    if parsed.scheme != "https" and not is_loopback_http:
        logger.warning("Refused insecure non-HTTPS BREVO_API_URL scheme=%s", parsed.scheme)
        return {
            "email_sent": False,
            "delivery_status": "DELIVERY_FAILED",
            "provider": "brevo_api",
            "message": "Email delivery configuration error: Brevo API URL must use HTTPS.",
        }

    from_name, from_addr = _sender_identity()
    payload = {
        "sender": {"name": from_name, "email": from_addr},
        "to": [{"email": to_email.strip()}],
        "subject": subject,
        "textContent": body_text,
    }
    req = Request(
        api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": s.BREVO_API_KEY.strip(),
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    timeout = max(3, min(60, int(s.EMAIL_TIMEOUT_SECONDS or 15)))
    try:
        with urlopen(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", 200)
            if 200 <= status_code < 300:
                return {
                    "email_sent": True,
                    "delivery_status": "SENT",
                    "provider": "brevo_api",
                    "message": "Email dispatched successfully.",
                }
            logger.warning("Brevo API returned unexpected status=%s subject=%s", status_code, subject)
            return {
                "email_sent": False,
                "delivery_status": "DELIVERY_FAILED",
                "provider": "brevo_api",
                "message": f"Email delivery failed (provider returned HTTP {status_code}).",
            }
    except HTTPError as exc:
        # Never log response body, API key, email address, or token URLs!
        logger.warning("Brevo API HTTP error status=%s subject=%s", exc.code, subject)
        if exc.code in (401, 403):
            msg = "Email delivery failed: email API authentication failed. Verify BREVO_API_KEY."
        elif exc.code == 429:
            msg = "Email delivery failed: email provider rate limit reached. Try again later."
        else:
            msg = f"Email delivery failed: provider returned HTTP {exc.code}."
        return {
            "email_sent": False,
            "delivery_status": "DELIVERY_FAILED",
            "provider": "brevo_api",
            "message": msg,
        }
    except (TimeoutError, URLError) as exc:
        is_timeout = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
        logger.warning(
            "Brevo API %s for subject=%s (recipient and token redacted)",
            "timeout" if is_timeout else "connection error",
            subject,
        )
        return {
            "email_sent": False,
            "delivery_status": "DELIVERY_FAILED",
            "provider": "brevo_api",
            "message": (
                "Email delivery timed out while contacting the email provider. Try again later."
                if is_timeout
                else "Email delivery failed due to a network error contacting the email provider."
            ),
        }
    except Exception:
        logger.warning("Brevo API unexpected error for subject=%s (recipient and token redacted)", subject)
        return {
            "email_sent": False,
            "delivery_status": "DELIVERY_FAILED",
            "provider": "brevo_api",
            "message": "Email delivery failed due to an unexpected email provider error.",
        }


def _send_smtp(to_email: str, subject: str, body_text: str) -> Dict[str, Any]:
    s = get_settings()
    if not _is_smtp_configured():
        return _not_configured_response()

    from_name, from_addr = _sender_identity()
    msg = EmailMessage()
    msg["From"] = f"{from_name} <{from_addr}>"
    msg["To"] = to_email.strip()
    msg["Subject"] = subject
    msg.set_content(body_text)

    timeout = max(3, min(60, int(s.EMAIL_TIMEOUT_SECONDS or 15)))
    try:
        ctx = ssl.create_default_context()
        if s.SMTP_USE_SSL:
            with smtplib.SMTP_SSL(s.SMTP_HOST.strip(), int(s.SMTP_PORT), timeout=timeout, context=ctx) as server:
                if s.SMTP_USERNAME:
                    server.login(s.SMTP_USERNAME, s.SMTP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(s.SMTP_HOST.strip(), int(s.SMTP_PORT), timeout=timeout) as server:
                if s.SMTP_USE_TLS:
                    server.starttls(context=ctx)
                if s.SMTP_USERNAME:
                    server.login(s.SMTP_USERNAME, s.SMTP_PASSWORD)
                server.send_message(msg)
        return {
            "email_sent": True,
            "delivery_status": "SENT",
            "provider": "smtp",
            "message": "Email dispatched successfully.",
        }
    except Exception:
        # Intentionally avoid logging email body, SMTP password, recipient, or token URLs!
        logger.warning("SMTP delivery failed for subject=%s (recipient redacted)", subject)
        return {
            "email_sent": False,
            "delivery_status": "DELIVERY_FAILED",
            "provider": "smtp",
            "message": "Email delivery failed due to an SMTP server error. Verify SMTP configuration.",
        }


def _dispatch_email(to_email: str, subject: str, body_text: str) -> Dict[str, Any]:
    provider = get_active_email_provider()
    if provider == "brevo_api":
        return _send_brevo_api(to_email, subject, body_text)
    if provider == "smtp":
        return _send_smtp(to_email, subject, body_text)
    # Preserve compatibility when tests monkeypatch is_email_configured() + _send_smtp()
    if is_email_configured():
        return _send_smtp(to_email, subject, body_text)
    return _not_configured_response()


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
    return _dispatch_email(to_email, f"Activate your MachinaIQ account ({company_name})", body)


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
    return _dispatch_email(to_email, "MachinaIQ Password Reset Request", body)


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
    return _dispatch_email(to_email, "Verify your new MachinaIQ email address", body)
