from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.reporting import ReportGenerationJob
from app.models.system import ApplicationSetting


def enqueue_report_regeneration(
    db: Session,
    *,
    planning_year: int,
    planning_month: int,
    trigger_reason: str,
    triggered_by_id: Optional[int] = None,
    force: bool = False,
) -> Optional[ReportGenerationJob]:
    auto_setting = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == "auto_regenerate_reports"))
    policy_setting = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == "report_generation_policy"))

    auto_enabled = (auto_setting.value.lower() == "true") if auto_setting else True
    policy = policy_setting.value if policy_setting else "ON_CHANGE"

    if not force and (not auto_enabled or policy != "ON_CHANGE"):
        return None

    settings = get_settings()
    now = datetime.now(timezone.utc)
    debounce_until = now if force else now + timedelta(seconds=settings.REPORT_DEBOUNCE_SECONDS)

    # Deduplicate pending report jobs for the same year/month
    existing = db.scalar(
        select(ReportGenerationJob).where(
            ReportGenerationJob.planning_year == planning_year,
            ReportGenerationJob.planning_month == planning_month,
            ReportGenerationJob.status == "PENDING",
        )
    )
    if existing:
        existing.data_revision += 1
        existing.trigger_reason = trigger_reason
        existing.triggered_by_id = triggered_by_id or existing.triggered_by_id
        existing.debounce_until = debounce_until
        db.flush()
        return existing

    latest_rev = db.scalar(
        select(ReportGenerationJob.data_revision)
        .where(
            ReportGenerationJob.planning_year == planning_year,
            ReportGenerationJob.planning_month == planning_month,
        )
        .order_by(ReportGenerationJob.data_revision.desc())
    )
    job = ReportGenerationJob(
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

