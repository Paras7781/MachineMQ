from tests.conftest import auth_headers
from datetime import date
from pathlib import Path
import time
import tracemalloc

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_engine, get_session_factory
from app.models.job import ToolJob
from app.models.machine import Machine, MachineCategory
from app.models.reporting import GeneratedReport, ReportGenerationJob
from app.workers.report_worker import recover_interrupted_report_jobs, process_pending_report_jobs_once


def test_db_schema_constraints_indexes_and_rollback():
    engine = get_engine()
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    required_tables = {
        "companies",
        "machines",
        "machine_categories",
        "tool_jobs",
        "daily_machine_allocations",
        "job_execution_sessions",
        "job_interruptions",
        "job_status_history",
        "job_progress_entries",
        "shifts",
        "holidays",
        "capacity_exceptions",
        "machine_downtime",
        "report_generation_jobs",
        "generated_reports",
        "audit_logs",
        "application_settings",
    }
    assert required_tables.issubset(tables)

    # Verify content_bytes column exists on generated_reports
    gr_cols = {c["name"] for c in insp.get_columns("generated_reports")}
    assert "content_bytes" in gr_cols

    # Verify unique constraint & transaction rollback integrity
    SessionFactory = get_session_factory()
    with SessionFactory() as db:
        cat = db.scalar(select(MachineCategory).limit(1))
        assert cat is not None
        try:
            db.add(
                Machine(
                    company_id=cat.company_id,
                    category_id=cat.id,
                    machine_code="M1",  # duplicate existing M1
                    machine_name="Duplicate",
                    daily_available_minutes=600,
                )
            )
            db.commit()
            assert False, "Expected IntegrityError on duplicate machine_code"
        except IntegrityError:
            db.rollback()
        assert db.scalar(select(Machine).where(Machine.machine_name == "Duplicate")) is None


def test_ephemeral_disk_report_recovery_and_interrupted_worker_resume(client):
    auth_headers(client)
    gen = client.post("/api/v1/reports/generate", json={"planning_year": 2026, "planning_month": 12})
    assert gen.status_code == 200
    xlsx_info = next(r for r in gen.json()["reports"] if r["format"] == "XLSX")
    xlsx_path = Path(xlsx_info["file_path"])
    assert xlsx_path.exists()
    expected_bytes = xlsx_path.read_bytes()

    # Simulate Render ephemeral disk wipe: delete all files on local disk for that report
    xlsx_path.unlink()
    with get_session_factory()() as db:
        rec = db.get(GeneratedReport, xlsx_info["id"])
        assert rec is not None and rec.content_bytes == expected_bytes
        if rec.history_path and Path(rec.history_path).exists():
            Path(rec.history_path).unlink()

    dl_latest = client.get("/api/v1/reports/download/latest?year=2026&month=12&report_format=XLSX")
    assert dl_latest.status_code == 200
    assert dl_latest.content == expected_bytes

    dl_hist = client.get(f"/api/v1/reports/download/{xlsx_info['id']}?version=history")
    assert dl_hist.status_code == 200
    assert dl_hist.content == expected_bytes

    # Simulate interrupted RUNNING job left over from container sleep/restart
    with get_session_factory()() as db:
        stale = ReportGenerationJob(
            planning_year=2026,
            planning_month=12,
            trigger_reason="simulated_container_sleep",
            status="RUNNING",
            data_revision=2,
        )
        db.add(stale)
        db.commit()
        stale_id = stale.id

    recovered = recover_interrupted_report_jobs()
    assert recovered >= 1
    processed = process_pending_report_jobs_once(ignore_debounce=True)
    assert processed >= 1

    with get_session_factory()() as db:
        refreshed = db.get(ReportGenerationJob, stale_id)
        assert refreshed is not None and refreshed.status == "COMPLETED"


def test_year_boundary_decimal_hours_cancelled_job_and_spa_routing(client):
    auth_headers(client)
    machines = client.get("/api/v1/machines").json()
    m1 = next(m for m in machines if m["machine_code"] == "M1")

    # Decimal hours & year boundary (Dec 31 2026 -> Jan 1 2027)
    j1 = client.post(
        "/api/v1/jobs",
        json={
            "job_number": "DEC-YB-01",
            "serial_number": "1",
            "tool_name": "Precision Decimal Part",
            "required_hours": 10.25,
            "assigned_machine_id": m1["id"],
        },
    ).json()
    assert client.put(
        "/api/v1/planning/allocations",
        json={"machine_id": m1["id"], "job_id": j1["id"], "allocation_date": "2026-12-31", "planned_hours": 6.25},
    ).status_code == 200
    assert client.put(
        "/api/v1/planning/allocations",
        json={"machine_id": m1["id"], "job_id": j1["id"], "allocation_date": "2027-01-01", "planned_hours": 4.0},
    ).status_code == 200

    # Multiple pause/resume cycles preserve decimal progress
    assert client.post(f"/api/v1/jobs/{j1['id']}/start", json={"machine_id": m1["id"]}).status_code == 200
    assert client.post(
        f"/api/v1/jobs/{j1['id']}/pause",
        json={"pause_reason": "Cycle 1", "safe_stop_confirmed": True, "hours_completed_delta": 2.25},
    ).status_code == 200
    assert client.post(f"/api/v1/jobs/{j1['id']}/resume", json={"operator_confirmed": True}).status_code == 200
    assert client.post(
        f"/api/v1/jobs/{j1['id']}/pause",
        json={"pause_reason": "Cycle 2", "safe_stop_confirmed": True, "hours_completed_delta": 3.0},
    ).status_code == 200
    j_detail = client.get(f"/api/v1/jobs/{j1['id']}").json()
    assert j_detail["completed_hours"] == 5.25
    assert j_detail["remaining_hours"] == 5.0

    # Cancelled job removed from remaining workload
    assert client.post(f"/api/v1/jobs/{j1['id']}/cancel", json={"reason": "Order withdrawn"}).status_code == 200
    cap_dec = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=12").json()
    assert cap_dec["summary"]["remaining_job_workload_hours"] == 0.0

    # SPA routes serve HTML index cleanly when dist exists, and /api/nonexistent returns JSON 404
    assert client.get("/api/does-not-exist").status_code == 404
    r_spa = client.get("/planning")
    if r_spa.status_code == 200:
        assert "<!doctype html" in r_spa.text.lower() or "<div id=\"root\">" in r_spa.text.lower()


def test_free_tier_scale_timing_up_to_50_machines_and_1000_jobs(client):
    """Measure real latency & Python allocation overhead across 50 machines and 1000 jobs."""
    auth_headers(client)
    tracemalloc.start()
    SessionFactory = get_session_factory()
    with SessionFactory() as db:
        cat = db.scalar(select(MachineCategory).limit(1))
        extra_machines = [
            Machine(
                company_id=cat.company_id,
                category_id=cat.id,
                machine_code=f"SCALE-{i:02d}",
                machine_name=f"Scale Mill {i:02d}",
                daily_available_minutes=1200,
                sort_order=10 + i,
            )
            for i in range(6, 51)
        ]
        db.add_all(extra_machines)
        db.flush()

        jobs = [
            ToolJob(
                company_id=cat.company_id,
                job_number=f"JSCALE-{i:04d}",
                serial_number=str(i),
                tool_name=f"Die Block {i}",
                required_minutes=600,
                completed_minutes=0,
                remaining_minutes=600,
                assigned_machine_id=extra_machines[i % len(extra_machines)].id,
                status="PENDING",
                priority="NORMAL",
            )
            for i in range(1, 1001)
        ]
        db.add_all(jobs)
        db.commit()

    t0 = time.perf_counter()
    dash_res = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11")
    t_dash = time.perf_counter() - t0
    assert dash_res.status_code == 200
    assert len(dash_res.json()["machine_capacity_rows"]) == 50

    t1 = time.perf_counter()
    jobs_res = client.get("/api/v1/jobs?page=1&page_size=50")
    t_jobs = time.perf_counter() - t1
    assert jobs_res.status_code == 200
    assert jobs_res.json()["total"] == 1000

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    # Reasonable free-tier thresholds in dev/test runtime
    assert t_dash < 5.0, f"50-machine dashboard took {t_dash:.2f}s"
    assert t_jobs < 2.0, f"1000-job paginated query took {t_jobs:.2f}s"
    assert peak_bytes < 150 * 1024 * 1024
