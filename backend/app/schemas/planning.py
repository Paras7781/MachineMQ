from datetime import date, datetime, time
from typing import List, Optional
from pydantic import BaseModel, Field


class DailyAllocationUpsertRequest(BaseModel):
    machine_id: int
    job_id: int
    allocation_date: date
    planned_hours: float = Field(..., ge=0, le=24)
    is_locked: bool = True
    auto_rebalance: bool = True
    allow_overload: bool = False
    overload_reason: Optional[str] = None


class BulkAllocationItem(BaseModel):
    machine_id: int
    job_id: int
    allocation_date: date
    planned_hours: float = Field(..., ge=0, le=24)
    is_locked: bool = True


class BulkAllocationRequest(BaseModel):
    items: List[BulkAllocationItem]
    allow_overload: bool = False
    overload_reason: Optional[str] = None


class QueueReorderRequest(BaseModel):
    machine_id: int
    ordered_job_ids: List[int]
    approve_reschedule: bool = True
    reason: Optional[str] = None


class SegmentRescheduleRequest(BaseModel):
    segment_id: int
    new_start_at: datetime
    new_machine_id: Optional[int] = None
    confirm_changes: bool = False


class ShiftCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=120)
    start_time: time
    end_time: time
    is_overnight: bool = False
    break_minutes: int = Field(0, ge=0, le=480)
    net_capacity_minutes: Optional[int] = Field(None, ge=0, le=1440)


class ShiftUpdateRequest(BaseModel):
    code: Optional[str] = Field(None, min_length=1, max_length=32)
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    is_overnight: Optional[bool] = None
    break_minutes: Optional[int] = Field(None, ge=0, le=480)
    is_active: Optional[bool] = None


class MachineShiftAssignRequest(BaseModel):
    machine_id: int
    shift_id: int
    day_of_week: int = Field(..., ge=0, le=6)
    is_working: bool = True


class MachineShiftUpdateRequest(BaseModel):
    machine_id: Optional[int] = None
    shift_id: Optional[int] = None
    day_of_week: Optional[int] = Field(None, ge=0, le=6)
    is_working: Optional[bool] = None


class HolidayCreateRequest(BaseModel):
    holiday_date: date
    name: str = Field(..., min_length=1, max_length=150)
    holiday_type: str = "COMPANY"
    is_working_day: bool = False
    machine_id: Optional[int] = None
    notes: Optional[str] = None


class HolidayUpdateRequest(BaseModel):
    holiday_date: Optional[date] = None
    name: Optional[str] = Field(None, min_length=1, max_length=150)
    holiday_type: Optional[str] = None
    is_working_day: Optional[bool] = None
    machine_id: Optional[int] = None
    clear_machine_id: bool = False
    notes: Optional[str] = None


class CapacityExceptionCreateRequest(BaseModel):
    machine_id: int
    exception_date: date
    exception_type: str = "OVERTIME"
    override_minutes: Optional[int] = Field(None, ge=0, le=1440)
    delta_minutes: int = 0
    reason: str = Field(..., min_length=2)


class CapacityExceptionUpdateRequest(BaseModel):
    machine_id: Optional[int] = None
    exception_date: Optional[date] = None
    exception_type: Optional[str] = None
    override_minutes: Optional[int] = Field(None, ge=0, le=1440)
    clear_override: bool = False
    delta_minutes: Optional[int] = None
    reason: Optional[str] = Field(None, min_length=2)


class AutoScheduleRequest(BaseModel):
    job_id: int
    machine_id: Optional[int] = None
    start_date: Optional[date] = None
    preview_only: bool = True
    replace_existing: bool = True
    allow_overload: bool = False
    overload_reason: Optional[str] = None


class BatchAutoScheduleRequest(BaseModel):
    job_ids: Optional[List[int]] = None
    start_date: Optional[date] = None
    preview_only: bool = True
    replace_existing: bool = True


class RebalanceScheduleRequest(BaseModel):
    machine_id: Optional[int] = None
    start_date: Optional[date] = None
    include_locked: bool = False
    account_elapsed_today: bool = False


class ReconcileScheduleRequest(BaseModel):
    machine_id: Optional[int] = None
    account_elapsed_today: bool = True




