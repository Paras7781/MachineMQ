from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import AuthenticatedUser, hash_password, load_user_permissions, require_permission
from app.models.auth import Permission, Role, RolePermission, User, UserRole
from app.schemas.auth import (
    AdminResetPasswordRequest,
    RoleUpdatePermissionsRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from app.services.audit_service import record_audit

router = APIRouter(tags=["Users & Roles"])


@router.get("/users")
def list_users(
    current_user: AuthenticatedUser = Depends(require_permission("users:view")),
    db: Session = Depends(get_db),
):
    users = db.scalars(select(User).order_by(User.employee_id)).all()
    out = []
    for u in users:
        roles, perms = load_user_permissions(db, u.id)
        out.append(
            {
                "id": u.id,
                "employee_id": u.employee_id,
                "username": u.username,
                "full_name": u.full_name,
                "email": u.email,
                "is_active": u.is_active,
                "must_change_password": u.must_change_password,
                "roles": roles,
                "permissions_count": len(perms),
                "last_login_at": u.last_login_at,
                "created_at": u.created_at,
            }
        )
    return out


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreateRequest,
    current_user: AuthenticatedUser = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    if db.scalar(select(User).where((User.username == payload.username) | (User.employee_id == payload.employee_id))):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username or employee ID already exists")

    roles = db.scalars(select(Role).where(Role.code.in_(payload.role_codes))).all()
    if len(roles) != len(set(payload.role_codes)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more invalid role codes")

    user = User(
        company_id=current_user.company_id,
        employee_id=payload.employee_id,
        username=payload.username,
        full_name=payload.full_name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        is_active=payload.is_active,
        must_change_password=False,
    )
    db.add(user)
    db.flush()

    for r in roles:
        db.add(UserRole(user_id=user.id, role_id=r.id))

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="USER_CREATE",
        entity_type="user",
        entity_id=user.id,
        updated_values={"username": user.username, "employee_id": user.employee_id, "roles": payload.role_codes},
    )
    db.commit()
    return {"id": user.id, "username": user.username, "employee_id": user.employee_id}


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    current_user: AuthenticatedUser = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    prev_roles, _ = load_user_permissions(db, user.id)
    prev = {"full_name": user.full_name, "email": user.email, "is_active": user.is_active, "roles": prev_roles}

    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.email is not None:
        user.email = payload.email
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.role_codes is not None:
        roles = db.scalars(select(Role).where(Role.code.in_(payload.role_codes))).all()
        if len(roles) != len(set(payload.role_codes)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid role codes")
        for ur in db.scalars(select(UserRole).where(UserRole.user_id == user.id)).all():
            db.delete(ur)
        db.flush()
        for r in roles:
            db.add(UserRole(user_id=user.id, role_id=r.id))

    new_roles, _ = load_user_permissions(db, user.id)
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="USER_UPDATE",
        entity_type="user",
        entity_id=user.id,
        previous_values=prev,
        updated_values={"full_name": user.full_name, "email": user.email, "is_active": user.is_active, "roles": new_roles},
    )
    db.commit()
    return {"id": user.id, "roles": new_roles, "is_active": user.is_active}


@router.post("/users/{user_id}/reset-password")
def admin_reset_password(
    user_id: int,
    payload: AdminResetPasswordRequest,
    current_user: AuthenticatedUser = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = payload.must_change_password
    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="USER_ADMIN_PASSWORD_RESET",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()
    return {"message": f"Password reset for {user.username}"}


@router.get("/roles")
def list_roles(
    current_user: AuthenticatedUser = Depends(require_permission("roles:view")),
    db: Session = Depends(get_db),
):
    roles = db.scalars(select(Role).order_by(Role.id)).all()
    out = []
    for r in roles:
        perm_codes = [
            db.get(Permission, rp.permission_id).code
            for rp in db.scalars(select(RolePermission).where(RolePermission.role_id == r.id)).all()
        ]
        out.append(
            {
                "id": r.id,
                "code": r.code,
                "name": r.name,
                "description": r.description,
                "permissions": sorted(perm_codes),
            }
        )
    return out


@router.get("/permissions")
def list_permissions(
    current_user: AuthenticatedUser = Depends(require_permission("roles:view")),
    db: Session = Depends(get_db),
):
    perms = db.scalars(select(Permission).order_by(Permission.module, Permission.code)).all()
    return [{"id": p.id, "code": p.code, "module": p.module, "description": p.description} for p in perms]


@router.put("/roles/{role_id}/permissions")
def update_role_permissions(
    role_id: int,
    payload: RoleUpdatePermissionsRequest,
    current_user: AuthenticatedUser = Depends(require_permission("roles:manage")),
    db: Session = Depends(get_db),
):
    role = db.get(Role, role_id)
    if not role:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")

    perms = db.scalars(select(Permission).where(Permission.code.in_(payload.permission_codes))).all()
    if len(perms) != len(set(payload.permission_codes)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid permission code included")

    old_codes = [
        db.get(Permission, rp.permission_id).code
        for rp in db.scalars(select(RolePermission).where(RolePermission.role_id == role.id)).all()
    ]
    for rp in db.scalars(select(RolePermission).where(RolePermission.role_id == role.id)).all():
        db.delete(rp)
    db.flush()
    for p in perms:
        db.add(RolePermission(role_id=role.id, permission_id=p.id))

    record_audit(
        db,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="ROLE_PERMISSIONS_UPDATE",
        entity_type="role",
        entity_id=role.id,
        previous_values={"permissions": sorted(old_codes)},
        updated_values={"permissions": sorted(payload.permission_codes)},
    )
    db.commit()
    return {"id": role.id, "code": role.code, "permissions": sorted(payload.permission_codes)}

