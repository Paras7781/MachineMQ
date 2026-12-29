from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator


class JobCreate(BaseModel):
    job_number: str = Field(..., min_length=1, max_length=64)
    serial_number: str = Field(..., min_length=1, max_length=64)
    job_order_no: Optional[str] = Field(None, max_length=64)
    item_no: Optional[str] = Field(None, max_length=64)
    tool_name: str = Field(..., min_length=1, max_length=200)
    tool_number: Optional[str] = None
    description: Optional[str] = None
    customer_name: Optional[str] = None
    project_name: Optional[str] = None
    operation_type: str = "General machining"
    catalog_tool_id: Optional[int] = None
    catalog_item_description_id: Optional[int] = None
    required_hours: float = Field(..., gt=0)
    setup_hours: float = Field(0.0, ge=0)
    assigned_machine_id: Optional[int] = None
    compatible_machine_ids: List[int] = Field(default_factory=list)
    priority: str = "NORMAL"
    planned_start_at: Optional[datetime] = None
    planned_completion_at: Optional[datetime] = None
    delivery_deadline: Optional[datetime] = None
    assigned_operator_id: Optional[int] = None
    notes: Optional[str] = None
    auto_schedule: bool = True
    schedule_start_date: Optional[date] = None

    @field_validator("job_number", "serial_number", "tool_name")
    @classmethod
    def strip_req_job(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Field cannot be empty or whitespace")
        return s

    @field_validator("tool_number", "description", "customer_name", "project_name", "notes")
    @classmethod
    def strip_opt_job(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        return s if s else None


class JobUpdate(BaseModel):
    tool_name: Optional[str] = None
    tool_number: Optional[str] = None
    description: Optional[str] = None
    customer_name: Optional[str] = None
    project_name: Optional[str] = None
    operation_type: Optional[str] = None
    catalog_tool_id: Optional[int] = None
    catalog_item_description_id: Optional[int] = None
    required_hours: Optional[float] = Field(None, gt=0)
    setup_hours: Optional[float] = Field(None, ge=0)
    assigned_machine_id: Optional[int] = None
    compatible_machine_ids: Optional[List[int]] = None
    priority: Optional[str] = None
    planned_start_at: Optional[datetime] = None
    planned_completion_at: Optional[datetime] = None
    delivery_deadline: Optional[datetime] = None
    assigned_operator_id: Optional[int] = None
    notes: Optional[str] = None
    auto_schedule: bool = True
    schedule_start_date: Optional[date] = None

    @field_validator("tool_name", "tool_number", "description", "customer_name", "project_name", "notes")
    @classmethod
    def strip_opt_update(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        return s if s else None


class JobOut(BaseModel):
    id: int
    job_number: str
    serial_number: str
    job_order_no: Optional[str] = None
    item_no: Optional[str] = None
    sync_revision: int = 1
    tool_name: str
    tool_number: Optional[str] = None
    description: Optional[str] = None
    customer_name: Optional[str] = None
    project_name: Optional[str] = None
    operation_type: str
    catalog_tool_id: Optional[int] = None
    catalog_tool_name: Optional[str] = None
    catalog_item_description_id: Optional[int] = None
    catalog_item_description_name: Optional[str] = None
    required_hours: float
    completed_hours: float
    remaining_hours: float
    allocated_hours: float = 0.0
    future_planned_hours: float = 0.0
    setup_hours: float
    outstanding_setup_hours: float = 0.0
    unallocated_hours: float = 0.0
    is_under_scheduled: bool = False
    progress_pct: float
    is_overrun: bool
    overrun_hours: float
    assigned_machine_id: Optional[int] = None
    assigned_machine_code: Optional[str] = None
    assigned_machine_name: Optional[str] = None
    compatible_machine_ids: List[int]
    assigned_operator_id: Optional[int] = None
    assigned_operator_name: Optional[str] = None
    priority: str
    status: str
    awaiting_resume: bool
    is_urgent: bool
    planned_start_at: Optional[datetime] = None
    planned_completion_at: Optional[datetime] = None
    actual_start_at: Optional[datetime] = None
    actual_completion_at: Optional[datetime] = None
    delivery_deadline: Optional[datetime] = None
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class JobStartRequest(BaseModel):
    machine_id: Optional[int] = None
    setup_hours: float = Field(0.0, ge=0)
    notes: Optional[str] = None


class JobProgressRequest(BaseModel):
    hours_delta: float
    work_date: Optional[date] = None
    work_date_start: Optional[date] = None
    work_date_end: Optional[date] = None
    is_correction: bool = False
    reason: Optional[str] = None


class JobProgressReattributeRequest(BaseModel):
    work_date: Optional[date] = None
    work_date_start: Optional[date] = None
    work_date_end: Optional[date] = None
    reason: Optional[str] = None


class JobReviseEstimateRequest(BaseModel):
    additional_remaining_hours: Optional[float] = Field(None, gt=0)
    revised_required_hours: Optional[float] = Field(None, gt=0)
    reason: str = Field(..., min_length=2)


class JobPauseRequest(BaseModel):
    pause_reason: str = Field(...)
    safe_stop_confirmed: bool
    hours_completed_delta: float = Field(0.0, ge=0)
    work_date: Optional[date] = None
    work_date_start: Optional[date] = None
    work_date_end: Optional[date] = None

    @field_validator("pause_reason")
    @classmethod
    def validate_pause_reason(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if len(cleaned) < 2:
            raise ValueError("Please enter a pause reason (at least 2 characters).")
        return cleaned


class JobResumeRequest(BaseModel):
    operator_confirmed: bool
    notes: Optional[str] = None


class JobCompleteRequest(BaseModel):
    final_hours_delta: float = Field(0.0, ge=0)
    work_date: Optional[date] = None
    work_date_start: Optional[date] = None
    work_date_end: Optional[date] = None
    physical_readiness_confirmed: bool = False
    notes: Optional[str] = None


class JobCancelRequest(BaseModel):
    reason: str = Field(..., min_length=2)


class UrgentJobInsertRequest(BaseModel):
    machine_id: int
    existing_job_id: Optional[int] = None
    job_number: Optional[str] = None
    serial_number: Optional[str] = None
    tool_name: Optional[str] = None
    tool_number: Optional[str] = None
    operation_type: str = "Urgent machining"
    required_hours: Optional[float] = Field(None, gt=0)
    setup_hours: float = Field(0.5, ge=0)
    reason: str = Field(..., min_length=2)
    safe_stop_confirmed: bool = False
    running_job_completed_delta_hours: float = Field(0.0, ge=0)
    delivery_deadline: Optional[datetime] = None
    preview_only: bool = True
    auto_start_urgent: bool = False


class BreakdownReportRequest(BaseModel):
    machine_id: int
    downtime_type: str = "BREAKDOWN"
    reason: str = Field(..., min_length=2)
    estimated_duration_minutes: int = Field(0, ge=0)

