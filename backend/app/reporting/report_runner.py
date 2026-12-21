import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.reporting import GeneratedReport, ReportGenerationJob, ReportTemplate
from app.models.system import ApplicationSetting
from app.reporting.client_schedule_codec import (
    generate_client_schedule_csv,
    generate_client_schedule_excel,
)
from app.reporting.csv_generator import (
    generate_monthly_planning_csv,
    generate_normalized_allocations_csv,
    generate_utilization_csv,
)
from app.reporting.excel_generator import generate_master_schedule_excel
from app.services.notification_service import create_notification
from app.services.realtime_service import emit_realtime_event


_REPORT_LOCKS_GUARD = threading.Lock()
_REPORT_LOCKS: Dict[tuple[Optional[int], int, int], threading.Lock] = {}


def _get_month_lock(year: int, month: int, company_id: Optional[int] = None) -> threading.Lock:
    key = (company_id, year, month)
    with _REPORT_LOCKS_GUARD:
        lock = _REPORT_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _REPORT_LOCKS[key] = lock
        return lock


def run_report_generation(
    db: Session,
    *,
    planning_year: int,
    planning_month: int,
    trigger_reason: str,
    triggered_by_id: Optional[int] = None,
    generation_job: Optional[ReportGenerationJob] = None,
    company_id: Optional[int] = None,
) -> Dict[str, GeneratedReport]:
    resolved_cid = company_id if company_id is not None else (generation_job.company_id if generation_job else None)
    with _get_month_lock(planning_year, planning_month, resolved_cid):
        return _run_report_generation_locked(
            db,
            planning_year=planning_year,
            planning_month=planning_month,
            trigger_reason=trigger_reason,
            triggered_by_id=triggered_by_id,
            generation_job=generation_job,
            company_id=resolved_cid,
        )


def _run_report_generation_locked(
    db: Session,
    *,
    planning_year: int,
    planning_month: int,
    trigger_reason: str,
    triggered_by_id: Optional[int] = None,
    generation_job: Optional[ReportGenerationJob] = None,
    company_id: Optional[int] = None,
) -> Dict[str, GeneratedReport]:
    settings = get_settings()
    tenant_folder = f"company_{company_id}" if company_id is not None else "shared"
    base_dir = settings.reports_path / tenant_folder / f"{planning_year:04d}" / f"{planning_month:02d}"
    latest_dir = base_dir / "latest"
    history_dir = base_dir / "history"
    latest_dir.mkdir(parents=True, exist_ok=True)
    history_dir.mkdir(parents=True, exist_ok=True)

    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    data_revision = generation_job.data_revision if generation_job else 1

    tpl_stmt = select(ReportTemplate).where(ReportTemplate.is_active.is_(True))
    if company_id is not None:
        tpl_stmt = tpl_stmt.where(ReportTemplate.company_id == company_id)
    active_tpl = db.scalar(tpl_stmt)
    tpl_path = Path(active_tpl.file_path) if active_tpl and Path(active_tpl.file_path).exists() else None

    excel_latest = latest_dir / f"Master_Schedule_{planning_year:04d}_{planning_month:02d}.xlsx"
    csv_plan_latest = latest_dir / f"Monthly_Planning_{planning_year:04d}_{planning_month:02d}.csv"
    csv_plan_multi_latest = latest_dir / f"Monthly_Planning_{planning_year:04d}_{planning_month:02d}_MultiRow.csv"
    csv_util_latest = latest_dir / f"Utilization_{planning_year:04d}_{planning_month:02d}.csv"
    csv_norm_latest = latest_dir / f"Normalized_Allocations_{planning_year:04d}_{planning_month:02d}.csv"
    client_excel_latest = latest_dir / f"Client_Schedule_{planning_year:04d}_{planning_month:02d}.xlsx"
    client_csv_latest = latest_dir / f"Client_Schedule_{planning_year:04d}_{planning_month:02d}.csv"

    excel_hist = history_dir / f"Master_Schedule_{planning_year:04d}_{planning_month:02d}_v{data_revision}_{ts_tag}.xlsx"
    csv_plan_hist = history_dir / f"Monthly_Planning_{planning_year:04d}_{planning_month:02d}_v{data_revision}_{ts_tag}.csv"
    csv_plan_multi_hist = history_dir / f"Monthly_Planning_{planning_year:04d}_{planning_month:02d}_MultiRow_v{data_revision}_{ts_tag}.csv"
    csv_util_hist = history_dir / f"Utilization_{planning_year:04d}_{planning_month:02d}_v{data_revision}_{ts_tag}.csv"
    csv_norm_hist = history_dir / f"Normalized_Allocations_{planning_year:04d}_{planning_month:02d}_v{data_revision}_{ts_tag}.csv"
    client_excel_hist = history_dir / f"Client_Schedule_{planning_year:04d}_{planning_month:02d}_v{data_revision}_{ts_tag}.xlsx"
    client_csv_hist = history_dir / f"Client_Schedule_{planning_year:04d}_{planning_month:02d}_v{data_revision}_{ts_tag}.csv"

    try:
        generate_master_schedule_excel(
            db,
            company_id=company_id,
            planning_year=planning_year,
            planning_month=planning_month,
            output_path=excel_latest,
            template_path=tpl_path,
        )
        shutil.copy2(excel_latest, excel_hist)

        generate_monthly_planning_csv(db, company_id=company_id, planning_year=planning_year, planning_month=planning_month, output_path=csv_plan_latest)
        shutil.copy2(csv_plan_latest, csv_plan_hist)

        generate_monthly_planning_csv(
            db,
            company_id=company_id,
            planning_year=planning_year,
            planning_month=planning_month,
            output_path=csv_plan_multi_latest,
            profile="MULTI_ROW",
        )
        shutil.copy2(csv_plan_multi_latest, csv_plan_multi_hist)

        generate_utilization_csv(db, company_id=company_id, planning_year=planning_year, planning_month=planning_month, output_path=csv_util_latest)
        shutil.copy2(csv_util_latest, csv_util_hist)

        generate_normalized_allocations_csv(db, company_id=company_id, planning_year=planning_year, planning_month=planning_month, output_path=csv_norm_latest)
        shutil.copy2(csv_norm_latest, csv_norm_hist)

        generate_client_schedule_excel(db, company_id=company_id, output_path=client_excel_latest)
        shutil.copy2(client_excel_latest, client_excel_hist)

        generate_client_schedule_csv(db, company_id=company_id, output_path=client_csv_latest)
        shutil.copy2(client_csv_latest, client_csv_hist)

        # Optional network share mirror (only for default/single tenant share when configured)
        share_stmt = select(ApplicationSetting).where(ApplicationSetting.key == "optional_network_share_path")
        if company_id is not None:
            share_stmt = share_stmt.where(ApplicationSetting.company_id == company_id)
        share_setting = db.scalar(share_stmt)
        share_root = (share_setting.value.strip() if share_setting and share_setting.value else settings.OPTIONAL_NETWORK_SHARE_PATH.strip())
        if share_root:
            try:
                share_dir = Path(share_root) / f"{planning_year:04d}" / f"{planning_month:02d}"
                share_dir.mkdir(parents=True, exist_ok=True)
                for src in (excel_latest, csv_plan_latest, csv_plan_multi_latest, csv_util_latest, client_excel_latest, client_csv_latest):
                    shutil.copy2(src, share_dir / src.name)
            except Exception:
                pass  # Network share failure should not invalidate central server report

        artifacts = {
            "XLSX": (excel_latest, excel_hist),
            "CSV_PLANNING": (csv_plan_latest, csv_plan_hist),
            "CSV_PLANNING_MULTI_ROW": (csv_plan_multi_latest, csv_plan_multi_hist),
            "CSV_UTILIZATION": (csv_util_latest, csv_util_hist),
            "CSV_NORMALIZED": (csv_norm_latest, csv_norm_hist),
            "CLIENT_XLSX": (client_excel_latest, client_excel_hist),
            "CLIENT_CSV": (client_csv_latest, client_csv_hist),
        }
        records: Dict[str, GeneratedReport] = {}
        for fmt, (l_path, h_path) in artifacts.items():
            raw_bytes = l_path.read_bytes()
            rec = GeneratedReport(
                company_id=company_id,
                generation_job_id=generation_job.id if generation_job else None,
                template_id=active_tpl.id if active_tpl else None,
                planning_year=planning_year,
                planning_month=planning_month,
                report_format=fmt,
                file_path=str(l_path),
                history_path=str(h_path),
                file_size_bytes=len(raw_bytes),
                content_bytes=raw_bytes,
                generation_trigger=trigger_reason,
                generated_by_id=triggered_by_id,
                data_revision=data_revision,
                status="SUCCESS",
            )
            db.add(rec)
            records[fmt] = rec

        if generation_job:
            generation_job.status = "COMPLETED"
            generation_job.completed_at = datetime.now(timezone.utc)
            generation_job.error_message = None

        emit_realtime_event(
            db,
            company_id=company_id,
            event_type="report.generated",
            entity_type="report",
            entity_id=None,
            payload={"year": planning_year, "month": planning_month, "revision": data_revision},
        )
        db.commit()
        return records

    except Exception as exc:
        if generation_job:
            generation_job.status = "FAILED"
            generation_job.error_message = str(exc)
            generation_job.completed_at = datetime.now(timezone.utc)
        create_notification(
            db,
            company_id=company_id,
            category="REPORT_FAILED",
            severity="CRITICAL",
            title=f"Report Generation Failed ({planning_year}-{planning_month:02d})",
            message=str(exc),
            target_role=None,
        )
        db.commit()
        raise

