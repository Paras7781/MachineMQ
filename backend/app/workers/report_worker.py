import logging
import time
from datetime import datetime, timezone
from threading import Event, Thread
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.models.reporting import ReportGenerationJob
from app.models.system import ApplicationSetting
from app.reporting.report_runner import run_report_generation

logger = logging.getLogger(__name__)


def reconcile_if_date_rolled_over() -> int:
    """Reconcile overdue allocations if local date rolled past last_reconciled_local_date."""
    from app.scheduling.engine import reconcile_overdue_schedules

    tz_name = get_settings().COMPANY_TIMEZONE
    today_str = datetime.now(ZoneInfo(tz_name)).date().isoformat()
    SessionFactory = get_session_factory()
    with SessionFactory() as db:
        setting = db.scalar(select(ApplicationSetting).where(ApplicationSetting.key == "last_reconciled_local_date"))
        if setting and setting.value == today_str:
            return 0
        res = reconcile_overdue_schedules(
            db,
            account_elapsed_today=False,
            trigger_reason="daily_rollover_reconciliation",
            commit=True,
        )
        return int(res.get("machines_reconciled", 0))


def recover_interrupted_report_jobs() -> int:
    """Re-queue any jobs left in RUNNING state if the web service restarted/slept mid-run."""
    SessionFactory = get_session_factory()
    recovered = 0
    with SessionFactory() as db:
        stale_jobs = db.scalars(
            select(ReportGenerationJob).where(ReportGenerationJob.status == "RUNNING")
        ).all()
        for job in stale_jobs:
            job.status = "PENDING"
            recovered += 1
        if recovered:
            db.commit()
            logger.info("Recovered %s interrupted report generation job(s)", recovered)
    return recovered


def process_pending_report_jobs_once(ignore_debounce: bool = False) -> int:
    SessionFactory = get_session_factory()
    processed = 0
    with SessionFactory() as db:
        now = datetime.now(timezone.utc)
        stmt = (
            select(ReportGenerationJob)
            .where(ReportGenerationJob.status == "PENDING")
            .order_by(ReportGenerationJob.created_at)
        )
        jobs = db.scalars(stmt).all()
        for job in jobs:
            deb = job.debounce_until
            if deb.tzinfo is None:
                deb = deb.replace(tzinfo=timezone.utc)
            if not ignore_debounce and deb > now:
                continue
            job.status = "RUNNING"
            job.started_at = now
            job.attempts += 1
            db.commit()
            try:
                run_report_generation(
                    db,
                    company_id=job.company_id,
                    planning_year=job.planning_year,
                    planning_month=job.planning_month,
                    trigger_reason=job.trigger_reason,
                    triggered_by_id=job.triggered_by_id,
                    generation_job=job,
                )
                processed += 1
            except Exception as exc:
                logger.exception("Report generation failed for job %s: %s", job.id, exc)
                if job.attempts < 3:
                    job.status = "PENDING"
                    db.commit()
    return processed


class ReportWorkerThread:
    def __init__(self, poll_interval_seconds: float = 2.0) -> None:
        self._stop_event = Event()
        self._poll_interval = poll_interval_seconds
        self._thread: Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        try:
            recover_interrupted_report_jobs()
        except Exception as exc:
            logger.warning("Could not check interrupted report jobs on startup: %s", exc)
        self._stop_event.clear()
        self._thread = Thread(target=self._run, daemon=True, name="machinaiq-report-worker")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                reconcile_if_date_rolled_over()
            except Exception as exc:
                logger.error("Schedule rollover reconciliation error: %s", exc)
            try:
                process_pending_report_jobs_once()
            except Exception as exc:
                logger.error("Report worker loop error: %s", exc)
            time.sleep(self._poll_interval)

