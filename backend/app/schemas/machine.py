from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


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


class MachineFamilyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    code_prefix: Optional[str] = Field(None, max_length=24)
    description: Optional[str] = None

    @field_validator("name")
    @classmethod
    def strip_family_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Machine family name cannot be empty")
        return s

    @field_validator("code_prefix", "description")
    @classmethod
    def strip_family_opt(cls, v: Optional[str]) -> Optional[str]:
        return _clean_optional(v)


class MachineFamilyOut(BaseModel):
    id: int
    name: str
    code_prefix: str
    name_prefix: str
    next_sequence: int
    suggested_code: str
    suggested_name: str
    machines_count: int = 0


class MachineCreate(BaseModel):
    machine_code: Optional[str] = Field(None, max_length=32)
    machine_name: Optional[str] = Field(None, max_length=150)
    machine_family_id: Optional[int] = None
    new_family_name: Optional[str] = Field(None, max_length=120)
    new_family_code_prefix: Optional[str] = Field(None, max_length=24)
    auto_generate_code: bool = True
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

    @field_validator(
        "machine_code",
        "machine_name",
        "new_family_name",
        "new_family_code_prefix",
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

    @model_validator(mode="after")
    def validate_code_or_family(self) -> "MachineCreate":
        has_family = bool(self.machine_family_id or self.new_family_name)
        if not has_family:
            if not self.machine_code:
                raise ValueError("Machine Code or Machine Type/Family is required")
            if not self.machine_name:
                raise ValueError("Machine Name or Machine Type/Family is required")
        return self


class MachineUpdate(BaseModel):
    machine_name: Optional[str] = Field(None, min_length=1, max_length=150)
    machine_family_id: Optional[int] = None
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
    machine_family_id: Optional[int] = None
    machine_family_name: Optional[str] = None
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

