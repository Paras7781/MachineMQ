from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class MachineCategoryCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=120)
    description: Optional[str] = None
    sort_order: int = 0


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

