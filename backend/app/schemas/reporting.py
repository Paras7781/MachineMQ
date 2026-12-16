from typing import Dict, Optional
from pydantic import BaseModel, Field


class GenerateReportRequest(BaseModel):
    planning_year: int = Field(..., ge=2020, le=2100)
    planning_month: int = Field(..., ge=1, le=12)
    trigger_reason: str = "Manual generation"


class SettingUpdateRequest(BaseModel):
    value: str


class SettingsBatchUpdateRequest(BaseModel):
    settings: Dict[str, str]


class ImportConfirmRequest(BaseModel):
    batch_id: int
    update_existing: bool = True
    machine_mapping_overrides: Dict[str, str] = Field(default_factory=dict)

