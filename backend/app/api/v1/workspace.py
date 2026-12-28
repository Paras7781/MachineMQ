"""Client Admin workspace management: employee/operator accounts & self-service company data export."""
from __future__ import annotations

from datetime import datetime, timezone
import io
import json
from typing import Optional
import zipfile

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import WorkspaceActor, hash_password, require_client_admin
from app.models.auth import AuthSession, Company, User
from app.models.calendar import Holiday, Shift
from app.models.job import DailyMachineAllocation, ToolJob
from app.models.machine import Machine, MachineCategory, MachineFamily
from app.models.system import ApplicationSetting, Notification
from app.reporting.client_schedule_codec import generate_client_schedule_csv, generate_client_schedule_excel
from app.services.account_token_service import PURPOSE_ACTIVATION, issue_account_token
from app.services.audit_service import record_audit
from app.services.email_service import send_activation_email
from app.services.licensing_service import generate_secure_password, serialize_company_license

router = APIRouter(prefix="/workspace", tags=["Client Workspace Administration"])


class CreateEmployeeRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    full_name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=5, max_length=200)
    role: str = Field("OPERATOR", max_length=32)  # CLIENT_ADMIN | OPERATOR only


class UpdateEmployeeRequest(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=150)
    role: Optional[str] = Field(None, max_length=32)
    is_active: Optional[bool] = None


def _normalize_workspace_role(raw: str) -> str:
    r = (raw or "").strip().upper()
    if r not in ("CLIENT_ADMIN", "OPERATOR"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role must be CLIENT_ADMIN or OPERATOR. Platform roles cannot be assigned here.",
        )
    return r


def _serialize_employee(db: Session, u: User) -> dict:
    now = datetime.now(timezone.utc)
    active_sess = int(
        db.scalar(
            select(func.count(AuthSession.id)).where(
                AuthSession.user_id == u.id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
        )
        or 0
    )
    return {
        "id": u.id,
        "username": u.username,
        "full_name": u.full_name,
        "email": u.email,
        "employee_id": u.employee_id,
        "role": (getattr(u, "role", None) or "CLIENT_ADMIN").upper(),
        "activation_status": getattr(u, "activation_status", "ACTIVE") or "ACTIVE",
        "email_verified": bool(getattr(u, "email_verified_at", None)),
        "is_active": bool(u.is_active),
        "active_sessions_count": active_sess,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        "activated_at": u.activated_at.isoformat() if getattr(u, "activated_at", None) else None,
        "created_at": u.created_at.isoformat() if u.created_at else None,
    }


@router.get("/users")
def list_workspace_users(
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    users = db.scalars(
        select(User)
        .where(User.company_id == actor.company_id, User.is_super_admin.is_(False))
        .order_by(User.created_at.asc())
    ).all()
    return [_serialize_employee(db, u) for u in users]


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_workspace_user(
    payload: CreateEmployeeRequest,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    role = _normalize_workspace_role(payload.role)
    uname = payload.username.strip()
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Enter a valid employee email address.")
    if db.scalar(select(User.id).where(User.username == uname)):
        raise HTTPException(status_code=409, detail=f"Username '{uname}' is already taken.")

    company = db.get(Company, actor.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Workspace not found.")

    cnt = int(db.scalar(select(func.count(User.id)).where(User.company_id == company.id)) or 0) + 1
    emp_id = f"{company.code}-EMP-{cnt}"[:32]
    while db.scalar(select(User.id).where(User.employee_id == emp_id)):
        cnt += 1
        emp_id = f"{company.code}-EMP-{cnt}"[:32]

    # Unusable random password hash — employee must set their own password via activation link!
    user = User(
        company_id=company.id,
        employee_id=emp_id,
        username=uname,
        full_name=payload.full_name.strip()[:150],
        email=email,
        password_hash=hash_password(generate_secure_password(32)),
        is_super_admin=False,
        role=role,
        activation_status="PENDING_ACTIVATION",
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    db.flush()

    raw_tok, _tok_row = issue_account_token(
        db,
        user=user,
        purpose=PURPOSE_ACTIVATION,
        target_email=email,
        created_by_user_id=actor.id,
    )
    delivery = send_activation_email(
        to_email=email,
        full_name=user.full_name,
        company_name=company.name,
        username=user.username,
        raw_token=raw_tok,
        ttl_hours=int(get_settings().ACTIVATION_TOKEN_TTL_HOURS),
    )
    record_audit(
        db,
        company_id=company.id,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="EMPLOYEE_CREATED",
        entity_type="user",
        entity_id=user.id,
        updated_values={"username": uname, "role": role, "delivery_status": delivery["delivery_status"]},
        audit_scope="CLIENT",
    )
    db.commit()
    return {
        "user": _serialize_employee(db, user),
        "email_delivery": delivery,
    }


@router.post("/users/{user_id}/resend-activation")
def resend_employee_activation(
    user_id: int,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(User).where(
            User.id == user_id,
            User.company_id == actor.company_id,
            User.is_super_admin.is_(False),
        )
    )
    if not user:
        raise HTTPException(status_code=404, detail="Employee not found in your workspace.")
    if (getattr(user, "activation_status", "ACTIVE") or "ACTIVE") != "PENDING_ACTIVATION":
        raise HTTPException(status_code=400, detail="This account is already activated.")
    if not user.email:
        raise HTTPException(status_code=400, detail="Employee has no registered email address.")
    company = db.get(Company, actor.company_id)
    raw_tok, _tok_row = issue_account_token(
        db,
        user=user,
        purpose=PURPOSE_ACTIVATION,
        target_email=user.email,
        created_by_user_id=actor.id,
    )
    delivery = send_activation_email(
        to_email=user.email,
        full_name=user.full_name,
        company_name=company.name if company else "MachinaIQ",
        username=user.username,
        raw_token=raw_tok,
        ttl_hours=int(get_settings().ACTIVATION_TOKEN_TTL_HOURS),
    )
    record_audit(
        db,
        company_id=actor.company_id,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="ACCOUNT_ACTIVATION_RESENT",
        entity_type="user",
        entity_id=user.id,
        updated_values={"delivery_status": delivery["delivery_status"]},
        audit_scope="CLIENT",
    )
    db.commit()
    return {"user_id": user.id, "activation_status": user.activation_status, "email_delivery": delivery}


@router.patch("/users/{user_id}")
def update_workspace_user(
    user_id: int,
    payload: UpdateEmployeeRequest,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(User).where(
            User.id == user_id,
            User.company_id == actor.company_id,
            User.is_super_admin.is_(False),
        )
    )
    if not user:
        raise HTTPException(status_code=404, detail="Employee not found in your workspace.")

    updates = {}
    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()[:150]
        updates["full_name"] = user.full_name

    if payload.role is not None:
        new_role = _normalize_workspace_role(payload.role)
        if user.role == "CLIENT_ADMIN" and new_role != "CLIENT_ADMIN":
            other_admins = int(
                db.scalar(
                    select(func.count(User.id)).where(
                        User.company_id == actor.company_id,
                        User.is_super_admin.is_(False),
                        User.role == "CLIENT_ADMIN",
                        User.is_active.is_(True),
                        User.id != user.id,
                    )
                )
                or 0
            )
            if other_admins == 0:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot demote the last active Client Administrator in your workspace.",
                )
        user.role = new_role
        updates["role"] = new_role

    if payload.is_active is not None:
        new_active = bool(payload.is_active)
        if not new_active and user.role == "CLIENT_ADMIN":
            other_admins = int(
                db.scalar(
                    select(func.count(User.id)).where(
                        User.company_id == actor.company_id,
                        User.is_super_admin.is_(False),
                        User.role == "CLIENT_ADMIN",
                        User.is_active.is_(True),
                        User.id != user.id,
                    )
                )
                or 0
            )
            if other_admins == 0:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot deactivate the last active Client Administrator in your workspace.",
                )
        user.is_active = new_active
        updates["is_active"] = new_active
        if not new_active:
            now = datetime.now(timezone.utc)
            user.deactivated_at = now
            for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))).all():
                s.revoked_at = now
        else:
            user.deactivated_at = None

    record_audit(
        db,
        company_id=actor.company_id,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="EMPLOYEE_UPDATED",
        entity_type="user",
        entity_id=user.id,
        updated_values=updates,
        audit_scope="CLIENT",
    )
    db.commit()
    return _serialize_employee(db, user)


@router.post("/users/{user_id}/revoke-sessions")
def revoke_employee_sessions(
    user_id: int,
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(User).where(
            User.id == user_id,
            User.company_id == actor.company_id,
            User.is_super_admin.is_(False),
        )
    )
    if not user:
        raise HTTPException(status_code=404, detail="Employee not found in your workspace.")
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
    ).all()
    for s in rows:
        s.revoked_at = now
    record_audit(
        db,
        company_id=actor.company_id,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="EMPLOYEE_SESSIONS_REVOKED",
        entity_type="user",
        entity_id=user.id,
        updated_values={"revoked_sessions": len(rows)},
        audit_scope="CLIENT",
    )
    db.commit()
    return {"user_id": user.id, "revoked_sessions": len(rows)}


@router.get("/export")
def export_own_company_data(
    actor: WorkspaceActor = Depends(require_client_admin),
    db: Session = Depends(get_db),
):
    """Self-service ZIP export strictly scoped to the authenticated Client Admin's own company."""
    company = db.get(Company, actor.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Workspace not found.")

    cats = db.scalars(select(MachineCategory).where(MachineCategory.company_id == company.id)).all()
    fams = db.scalars(select(MachineFamily).where(MachineFamily.company_id == company.id)).all()
    machines = db.scalars(select(Machine).where(Machine.company_id == company.id)).all()
    machine_ids = [m.id for m in machines]
    jobs = db.scalars(select(ToolJob).where(ToolJob.company_id == company.id)).all()
    allocs = (
        db.scalars(select(DailyMachineAllocation).where(DailyMachineAllocation.machine_id.in_(machine_ids))).all()
        if machine_ids
        else []
    )
    shifts = db.scalars(select(Shift).where(Shift.company_id == company.id)).all()
    holidays = db.scalars(select(Holiday).where(Holiday.company_id == company.id)).all()
    settings_rows = db.scalars(select(ApplicationSetting).where(ApplicationSetting.company_id == company.id)).all()
    notifs = db.scalars(select(Notification).where(Notification.company_id == company.id).limit(500)).all()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("workspace_metadata.json", json.dumps(serialize_company_license(company), indent=2, default=str))
        zf.writestr(
            "categories.json",
            json.dumps([{"id": c.id, "code": c.code, "name": c.name, "deleted_at": c.deleted_at} for c in cats], indent=2, default=str),
        )
        zf.writestr(
            "families.json",
            json.dumps([{"id": f.id, "name": f.name, "code_prefix": f.code_prefix, "next_sequence": f.next_sequence} for f in fams], indent=2, default=str),
        )
        zf.writestr(
            "machines.json",
            json.dumps(
                [
                    {
                        "id": m.id,
                        "machine_code": m.machine_code,
                        "machine_name": m.machine_name,
                        "daily_available_hours": round(m.daily_available_minutes / 60.0, 2),
                        "is_active": m.is_active,
                        "operational_status": m.operational_status,
                        "deleted_at": m.deleted_at,
                    }
                    for m in machines
                ],
                indent=2,
                default=str,
            ),
        )
        zf.writestr(
            "jobs.json",
            json.dumps(
                [
                    {
                        "id": j.id,
                        "job_number": j.job_number,
                        "job_order_no": j.job_order_no,
                        "item_no": j.item_no,
                        "tool_name": j.tool_name,
                        "required_hours": round(j.required_minutes / 60.0, 2),
                        "completed_hours": round(j.completed_minutes / 60.0, 2),
                        "remaining_hours": round(j.remaining_minutes / 60.0, 2),
                        "status": j.status,
                        "priority": j.priority,
                        "deleted_at": j.deleted_at,
                    }
                    for j in jobs
                ],
                indent=2,
                default=str,
            ),
        )
        zf.writestr(
            "allocations.json",
            json.dumps(
                [
                    {
                        "machine_id": a.machine_id,
                        "job_id": a.job_id,
                        "allocation_date": a.allocation_date.isoformat(),
                        "planned_hours": round(a.planned_minutes / 60.0, 2),
                        "is_locked": a.is_locked,
                    }
                    for a in allocs
                ],
                indent=2,
                default=str,
            ),
        )
        zf.writestr(
            "shifts.json",
            json.dumps([{"code": s.code, "name": s.name, "start": str(s.start_time), "end": str(s.end_time)} for s in shifts], indent=2, default=str),
        )
        zf.writestr(
            "holidays.json",
            json.dumps([{"date": h.holiday_date.isoformat(), "name": h.name, "type": h.holiday_type} for h in holidays], indent=2, default=str),
        )
        zf.writestr(
            "settings.json",
            json.dumps({s.key: s.value for s in settings_rows if "hash" not in s.key.lower() and "passcode" not in s.key.lower()}, indent=2),
        )
        zf.writestr(
            "notifications.json",
            json.dumps([{"title": n.title, "message": n.message, "created_at": n.created_at} for n in notifs], indent=2, default=str),
        )

        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            xp = Path(tmpdir) / f"{company.code}_Master_Schedule.xlsx"
            cp = Path(tmpdir) / f"{company.code}_Master_Schedule.csv"
            generate_client_schedule_excel(db, company_id=company.id, output_path=xp)
            generate_client_schedule_csv(db, company_id=company.id, output_path=cp)
            zf.writestr(xp.name, xp.read_bytes())
            zf.writestr(cp.name, cp.read_bytes())

    record_audit(
        db,
        company_id=company.id,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="WORKSPACE_DATA_EXPORTED",
        entity_type="company",
        entity_id=company.id,
        reason=f"Client Admin exported workspace archive for {company.code}",
        audit_scope="CLIENT",
    )
    db.commit()
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="MachinaIQ_{company.code}_Export.zip"'},
    )
