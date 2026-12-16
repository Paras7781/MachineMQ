from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username_or_employee_id: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class UserSummary(BaseModel):
    id: int
    employee_id: str
    username: str
    full_name: str
    email: Optional[str] = None
    is_active: bool
    must_change_password: bool
    roles: List[str]
    permissions: List[str]
    last_login_at: Optional[datetime] = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user: UserSummary


class RefreshRequest(BaseModel):
    refresh_token: str


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=128)


class AdminResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=128)
    must_change_password: bool = True


class UserCreateRequest(BaseModel):
    employee_id: str = Field(..., min_length=1, max_length=32)
    username: str = Field(..., min_length=2, max_length=64)
    full_name: str = Field(..., min_length=1, max_length=150)
    email: Optional[str] = None
    password: str = Field(..., min_length=8, max_length=128)
    role_codes: List[str] = Field(..., min_length=1)
    is_active: bool = True


class UserUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(None, min_length=1, max_length=150)
    email: Optional[str] = None
    is_active: Optional[bool] = None
    role_codes: Optional[List[str]] = None


class RoleUpdatePermissionsRequest(BaseModel):
    permission_codes: List[str]

