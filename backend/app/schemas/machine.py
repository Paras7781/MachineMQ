from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator


def _clean_optional(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    s = v.strip()
    return s if s else None


class MachineCategoryCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = None
    sort_order: int = 0

    @field_validator("code", "name")
    @classmethod
    def strip_required(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field cannot be empty or whitespace")
        return s


class MachineCategoryOut(BaseModel):
    id: int
    code: str
    name: str
    description: Optional[str] = None
    sort_order: int


class MachineCreate(BaseModel):
    machine_code: str = Field(..., min_length=1, max_length=32)
    machine_name: str = Field(..., min_length=1, max_length=150)
    category_id: Optional[int] = None
    category_name: Optional[str] = Field(None, max_length=120)
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    specifications: Optional[str] = None
    machining_dimensions: Optional[str] = None
    daily_available_hours: float = Field(..., ge=0, le=24)
    default_shift_config: Optional[str] = None
    location: Optional[str] = None
    supported_operations: List[str] = Field(default_factory=list)
    notes: Optional[str] = None
    sort_order: int = 0

    @field_validator("machine_code", "machine_name")
    @classmethod
    def strip_required_machine(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field cannot be empty or whitespace")
        return s

    @field_validator(
        "category_name",
        "manufacturer",
        "model",
        "specifications",
        "machining_dimensions",
        "default_shift_config",
        "location",
        "notes",
    )
    @classmethod
    def strip_optional_machine(cls, v: Optional[str]) -> Optional[str]:
        return _clean_optional(v)


class MachineUpdate(BaseModel):
    machine_name: Optional[str] = Field(None, min_length=1, max_length=150)
    category_id: Optional[int] = None
    category_name: Optional[str] = Field(None, max_length=120)
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    specifications: Optional[str] = None
    machining_dimensions: Optional[str] = None
    daily_available_hours: Optional[float] = Field(None, ge=0, le=24)
    default_shift_config: Optional[str] = None
    location: Optional[str] = None
    operational_status: Optional[str] = None
    is_active: Optional[bool] = None
    supported_operations: Optional[List[str]] = None
    notes: Optional[str] = None
    sort_order: Optional[int] = None

    @field_validator("machine_name")
    @classmethod
    def strip_optional_req_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Machine name cannot be empty or whitespace")
        return s

    @field_validator(
        "category_name",
        "manufacturer",
        "model",
        "specifications",
        "machining_dimensions",
        "default_shift_config",
        "location",
        "notes",
    )
    @classmethod
    def strip_optional_fields(cls, v: Optional[str]) -> Optional[str]:
        return _clean_optional(v)


class MachineOut(BaseModel):
    id: int
    machine_code: str
    machine_name: str
    category_id: int
    category_name: str
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    specifications: Optional[str] = None
    machining_dimensions: Optional[str] = None
    daily_available_hours: float
    default_shift_config: Optional[str] = None
    location: Optional[str] = None
    operational_status: str
    is_active: bool
    supported_operations: List[str]
    notes: Optional[str] = None
    sort_order: int
    created_at: datetime
    updated_at: datetime

