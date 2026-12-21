from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth import User
from app.models.reporting import ReportGenerationJob
from app.models.system import ApplicationSetting


def _infer_company_id(db: Session, company_id: Optional[int], triggered_by_id: Optional[int]) -> Optional[int]:
    if company_id is not None:
        return company_id
    if triggered_by_id is not None:
        return db.scalar(select(User.company_id).where(User.id == triggered_by_id))
    return None


def enqueue_report_regeneration(
    db: Session,
    *,
    planning_year: int,
    planning_month: int,
    trigger_reason: str,
    triggered_by_id: Optional[int] = None,
    company_id: Optional[int] = None,
    force: bool = False,
) -> Optional[ReportGenerationJob]:
    resolved_cid = _infer_company_id(db, company_id, triggered_by_id)
    auto_stmt = select(ApplicationSetting).where(ApplicationSetting.key == "auto_regenerate_reports")
    policy_stmt = select(ApplicationSetting).where(ApplicationSetting.key == "report_generation_policy")
    if resolved_cid is not None:
        auto_stmt = auto_stmt.where(ApplicationSetting.company_id == resolved_cid)
        policy_stmt = policy_stmt.where(ApplicationSetting.company_id == resolved_cid)
    auto_setting = db.scalar(auto_stmt)
    policy_setting = db.scalar(policy_stmt)

    auto_enabled = (auto_setting.value.lower() == "true") if auto_setting else True
    policy = policy_setting.value if policy_setting else "ON_CHANGE"

    if not force and (not auto_enabled or policy != "ON_CHANGE"):
        return None

    settings = get_settings()
    now = datetime.now(timezone.utc)
    debounce_until = now if force else now + timedelta(seconds=settings.REPORT_DEBOUNCE_SECONDS)

    existing_stmt = select(ReportGenerationJob).where(
        ReportGenerationJob.planning_year == planning_year,
        ReportGenerationJob.planning_month == planning_month,
        ReportGenerationJob.status == "PENDING",
    )
    if resolved_cid is not None:
        existing_stmt = existing_stmt.where(ReportGenerationJob.company_id == resolved_cid)
    existing = db.scalar(existing_stmt)
    if existing:
        existing.data_revision += 1
        existing.trigger_reason = trigger_reason
        existing.triggered_by_id = triggered_by_id or existing.triggered_by_id
        existing.debounce_until = debounce_until
        db.flush()
        return existing

    rev_stmt = select(ReportGenerationJob.data_revision).where(
        ReportGenerationJob.planning_year == planning_year,
        ReportGenerationJob.planning_month == planning_month,
    )
    if resolved_cid is not None:
        rev_stmt = rev_stmt.where(ReportGenerationJob.company_id == resolved_cid)
    latest_rev = db.scalar(rev_stmt.order_by(ReportGenerationJob.data_revision.desc()))

    job = ReportGenerationJob(
        company_id=resolved_cid,
        planning_year=planning_year,
        planning_month=planning_month,
        trigger_reason=trigger_reason,
        triggered_by_id=triggered_by_id,
        debounce_until=debounce_until,
        status="PENDING",
        data_revision=(latest_rev or 0) + 1,
    )
    db.add(job)
    db.flush()
    return job
