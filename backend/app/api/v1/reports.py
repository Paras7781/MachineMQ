import io
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import WorkspaceActor, get_workspace_actor
from app.importing.excel_importer import preview_or_import_excel
from app.models.reporting import GeneratedReport, ImportBatch, ImportError, ReportGenerationJob
from app.reporting.client_schedule_codec import (
    generate_client_schedule_csv,
    generate_client_schedule_excel,
)
from app.reporting.report_runner import run_report_generation
from app.schemas.reporting import GenerateReportRequest
from app.services.audit_service import record_audit
from app.services.realtime_service import emit_realtime_event

router = APIRouter(tags=["Reports & Excel Import"])


@router.post("/reports/generate")
def trigger_report_generation(
    payload: GenerateReportRequest,
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    latest_rev = db.scalar(
        select(ReportGenerationJob.data_revision)
        .where(
            ReportGenerationJob.company_id == current_user.company_id,
            ReportGenerationJob.planning_year == payload.planning_year,
            ReportGenerationJob.planning_month == payload.planning_month,
        )
        .order_by(ReportGenerationJob.data_revision.desc())
    )
    job = ReportGenerationJob(
        company_id=current_user.company_id,
        planning_year=payload.planning_year,
        planning_month=payload.planning_month,
        trigger_reason=payload.trigger_reason,
        triggered_by_id=current_user.id,
        status="RUNNING",
        attempts=1,
        data_revision=(latest_rev or 0) + 1,
    )
    db.add(job)
    db.flush()

    records = run_report_generation(
        db,
        company_id=current_user.company_id,
        planning_year=payload.planning_year,
        planning_month=payload.planning_month,
        trigger_reason=payload.trigger_reason,
        triggered_by_id=current_user.id,
        generation_job=job,
    )
    record_audit(
        db,
        company_id=current_user.company_id,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="REPORT_GENERATE",
        entity_type="report",
        entity_id=f"{payload.planning_year}-{payload.planning_month:02d}",
        updated_values={"formats": list(records.keys())},
    )
    db.commit()
    return {
        "status": "COMPLETED",
        "planning_year": payload.planning_year,
        "planning_month": payload.planning_month,
        "reports": [
            {
                "id": r.id,
                "format": r.report_format,
                "file_path": r.file_path,
                "file_size_bytes": r.file_size_bytes,
                "generated_at": r.generated_at,
            }
            for r in records.values()
        ],
    }


@router.get("/reports/status")
def get_report_generation_status(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    latest_job = db.scalar(
        select(ReportGenerationJob)
        .where(
            ReportGenerationJob.company_id == actor.company_id,
            ReportGenerationJob.planning_year == year,
            ReportGenerationJob.planning_month == month,
        )
        .order_by(ReportGenerationJob.id.desc())
    )
    latest_reports = {}
    for fmt in ("XLSX", "CSV_PLANNING", "CSV_UTILIZATION", "CSV_NORMALIZED", "CLIENT_XLSX", "CLIENT_CSV"):
        rec = db.scalar(
            select(GeneratedReport)
            .where(
                GeneratedReport.company_id == actor.company_id,
                GeneratedReport.planning_year == year,
                GeneratedReport.planning_month == month,
                GeneratedReport.report_format == fmt,
                GeneratedReport.status == "SUCCESS",
            )
            .order_by(GeneratedReport.id.desc())
        )
        if rec:
            latest_reports[fmt] = {
                "id": rec.id,
                "file_size_bytes": rec.file_size_bytes,
                "data_revision": rec.data_revision,
                "generation_trigger": rec.generation_trigger,
                "generated_at": rec.generated_at,
            }

    return {
        "year": year,
        "month": month,
        "queue_status": latest_job.status if latest_job else "IDLE",
        "data_revision": latest_job.data_revision if latest_job else None,
        "last_error": latest_job.error_message if latest_job and latest_job.status == "FAILED" else None,
        "latest_reports": latest_reports,
    }


@router.get("/reports/history")
def list_report_history(
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    stmt = (
        select(GeneratedReport)
        .where(GeneratedReport.company_id == actor.company_id)
        .order_by(GeneratedReport.generated_at.desc())
        .limit(100)
    )
    if year is not None:
        stmt = stmt.where(GeneratedReport.planning_year == year)
    if month is not None:
        stmt = stmt.where(GeneratedReport.planning_month == month)
    rows = db.scalars(stmt).all()
    return [
        {
            "id": r.id,
            "planning_year": r.planning_year,
            "planning_month": r.planning_month,
            "report_format": r.report_format,
            "file_size_bytes": r.file_size_bytes,
            "generation_trigger": r.generation_trigger,
            "data_revision": r.data_revision,
            "status": r.status,
            "generated_at": r.generated_at,
        }
        for r in rows
    ]


@router.get("/reports/download/latest")
def download_latest_report(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    report_format: str = Query("XLSX"),
    profile: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    effective_format = report_format
    if report_format == "CSV_PLANNING" and profile and profile.upper() == "MULTI_ROW":
        effective_format = "CSV_PLANNING_MULTI_ROW"

    latest_job = db.scalar(
        select(ReportGenerationJob)
        .where(
            ReportGenerationJob.company_id == current_user.company_id,
            ReportGenerationJob.planning_year == year,
            ReportGenerationJob.planning_month == month,
        )
        .order_by(ReportGenerationJob.id.desc())
    )
    if latest_job and latest_job.status != "COMPLETED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Report revision {latest_job.data_revision} is not ready ({latest_job.status.lower()})",
        )

    rec = db.scalar(
        select(GeneratedReport)
        .where(
            GeneratedReport.company_id == current_user.company_id,
            GeneratedReport.planning_year == year,
            GeneratedReport.planning_month == month,
            GeneratedReport.report_format == effective_format,
            GeneratedReport.status == "SUCCESS",
        )
        .order_by(GeneratedReport.id.desc())
    )
    if latest_job and rec and rec.data_revision < latest_job.data_revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Report revision {latest_job.data_revision} is not ready",
        )
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if report_format in ("XLSX", "CLIENT_XLSX")
        else "text/csv; charset=utf-8"
    )
    if rec:
        file_path = Path(rec.file_path)
        if file_path.exists():
            return FileResponse(path=str(file_path), filename=file_path.name, media_type=media_type)
        if rec.content_bytes:
            return Response(
                content=rec.content_bytes,
                media_type=media_type,
                headers={"Content-Disposition": f'attachment; filename="{file_path.name}"'},
            )
    # Ephemeral container disk restarted or not generated yet -> regenerate deterministically from DB
    records = run_report_generation(
        db,
        company_id=current_user.company_id,
        planning_year=year,
        planning_month=month,
        trigger_reason="on_demand_download",
        triggered_by_id=current_user.id,
    )
    rec = records.get(effective_format)
    if not rec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report file not found")
    file_path = Path(rec.file_path)
    if file_path.exists():
        return FileResponse(path=str(file_path), filename=file_path.name, media_type=media_type)
    if rec.content_bytes:
        return Response(
            content=rec.content_bytes,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{file_path.name}"'},
        )
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report file not found")


@router.get("/reports/download/zip")
def download_reports_zip(
    year: int = Query(..., ge=2020, le=2100),
    month: int = Query(..., ge=1, le=12),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    records = run_report_generation(
        db,
        company_id=current_user.company_id,
        planning_year=year,
        planning_month=month,
        trigger_reason="zip_bundle_download",
        triggered_by_id=current_user.id,
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rec in records.values():
            p = Path(rec.file_path)
            if p.exists():
                zf.write(p, arcname=p.name)
            elif rec.content_bytes:
                zf.writestr(p.name, rec.content_bytes)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="MachinaIQ_Reports_{year}_{month:02d}.zip"'},
    )


@router.get("/reports/download/{report_id}")
def download_report_by_id(
    report_id: int,
    version: str = Query("history"),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    rec = db.scalar(
        select(GeneratedReport).where(
            GeneratedReport.id == report_id,
            GeneratedReport.company_id == current_user.company_id,
        )
    )
    if not rec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report record not found")
    path = Path(rec.history_path) if version == "history" and rec.history_path else Path(rec.file_path)
    if not path.exists():
        path = Path(rec.file_path)
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if rec.report_format in ("XLSX", "CLIENT_XLSX")
        else "text/csv; charset=utf-8"
    )
    if path.exists():
        return FileResponse(path=str(path), filename=path.name, media_type=media_type)
    if rec.content_bytes:
        return Response(
            content=rec.content_bytes,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{path.name}"'},
        )
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report file missing")


@router.delete("/reports/{report_id}")
def delete_generated_report(
    report_id: int,
    reason: Optional[str] = Query(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    rec = db.scalar(
        select(GeneratedReport).where(
            GeneratedReport.id == report_id,
            GeneratedReport.company_id == current_user.company_id,
        )
    )
    if not rec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report record not found")

    file_name = Path(rec.file_path).name
    fmt = rec.report_format
    yr = rec.planning_year
    mo = rec.planning_month
    hist_path = Path(rec.history_path) if rec.history_path else None

    db.delete(rec)
    db.flush()

    if hist_path and hist_path.exists():
        # Only unlink historical snapshot file if no other report row points to it
        still_used = db.scalar(select(GeneratedReport.id).where(GeneratedReport.history_path == str(hist_path)))
        if not still_used:
            try:
                hist_path.unlink(missing_ok=True)
            except OSError:
                pass

    record_audit(
        db,
        company_id=current_user.company_id,
        actor_user_id=current_user.id,
        actor_username=current_user.username,
        action="REPORT_DELETE",
        entity_type="generated_report",
        entity_id=report_id,
        previous_values={"file_name": file_name, "format": fmt, "year": yr, "month": mo},
        reason=reason,
    )
    emit_realtime_event(
        db,
        company_id=current_user.company_id,
        event_type="report.deleted",
        entity_type="generated_report",
        entity_id=report_id,
        payload={"report_id": report_id, "file_name": file_name},
    )
    db.commit()
    return {"id": report_id, "deleted": True, "file_name": file_name}


@router.get("/reports/templates/client-schedule")
def download_client_schedule_template(
    format: str = Query("xlsx"),
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    """Download blank 9-column client schedule template with live active machine/status dropdowns."""
    import tempfile

    fmt = format.strip().lower()
    if fmt not in ("xlsx", "csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Format must be xlsx or csv")

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / f"Client_Schedule_Template.{fmt}"
        if fmt == "xlsx":
            generate_client_schedule_excel(db, company_id=actor.company_id, output_path=out_path, blank_template=True)
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            generate_client_schedule_csv(db, company_id=actor.company_id, output_path=out_path, blank_template=True)
            media_type = "text/csv; charset=utf-8"
        raw = out_path.read_bytes()
    return Response(
        content=raw,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="Master_Schedule_Client_Template.{fmt}"'},
    )


@router.post("/imports/preview")
async def import_preview(
    file: UploadFile = File(...),
    overwrite_blanks: bool = Form(False),
    machine_mapping_json: Optional[str] = Form(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    import json
    overrides = json.loads(machine_mapping_json) if machine_mapping_json else {}
    content = await file.read()
    return preview_or_import_excel(
        db,
        filename=file.filename or "upload.xlsx",
        file_bytes=content,
        actor=current_user,
        dry_run=True,
        overwrite_blanks=overwrite_blanks,
        machine_mapping_overrides=overrides,
    )


@router.post("/imports/commit")
async def import_commit(
    file: UploadFile = File(...),
    update_existing: bool = Form(True),
    overwrite_blanks: bool = Form(False),
    machine_mapping_json: Optional[str] = Form(None),
    current_user: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    import json
    overrides = json.loads(machine_mapping_json) if machine_mapping_json else {}
    content = await file.read()
    return preview_or_import_excel(
        db,
        filename=file.filename or "upload.xlsx",
        file_bytes=content,
        actor=current_user,
        dry_run=False,
        update_existing=update_existing,
        overwrite_blanks=overwrite_blanks,
        machine_mapping_overrides=overrides,
    )


@router.get("/imports/batches")
def list_import_batches(
    actor: WorkspaceActor = Depends(get_workspace_actor),
    db: Session = Depends(get_db),
):
    batches = db.scalars(
        select(ImportBatch)
        .where(ImportBatch.company_id == actor.company_id)
        .order_by(ImportBatch.created_at.desc())
        .limit(50)
    ).all()
    out = []
    for b in batches:
        errs = db.scalars(select(ImportError).where(ImportError.batch_id == b.id)).all()
        out.append(
            {
                "id": b.id,
                "filename": b.filename,
                "is_dry_run": b.is_dry_run,
                "status": b.status,
                "total_rows": b.total_rows,
                "valid_rows": b.valid_rows,
                "error_rows": b.error_rows,
                "created_jobs_count": b.created_jobs_count,
                "updated_jobs_count": b.updated_jobs_count,
                "created_at": b.created_at,
                "errors": [
                    {"row_number": e.row_number, "column_name": e.column_name, "message": e.message}
                    for e in errs[:50]
                ],
            }
        )
    return out

