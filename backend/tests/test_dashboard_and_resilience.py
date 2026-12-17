from pathlib import Path
from unittest.mock import patch

from app.core.database import get_session_factory
from app.models.reporting import ReportGenerationJob
from app.reporting.report_runner import run_report_generation
from tests.conftest import auth_headers


def test_dashboard_utilization_gantt_audit_and_notifications(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")

    machines = client.get("/api/v1/machines", headers=planner_h).json()
    m1_id = next(m["id"] for m in machines if m["machine_code"] == "M1")

    j_resp = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={
            "job_number": "DASH-1",
            "serial_number": "1",
            "tool_name": "C - Upper Tool",
            "required_hours": 40.0,
            "assigned_machine_id": m1_id,
            "priority": "HIGH",
            "auto_schedule": False,
        },
    )
    assert j_resp.status_code == 201
    jid = j_resp.json()["id"]

    # Schedule 10h on 2026-11-18 and start + log 4h
    assert client.put(
        "/api/v1/planning/allocations",
        headers=planner_h,
        json={"machine_id": m1_id, "job_id": jid, "allocation_date": "2026-11-18", "planned_hours": 10.0},
    ).status_code == 200
    assert client.post(f"/api/v1/jobs/{jid}/start", headers=op_h, json={"machine_id": m1_id}).status_code == 200
    assert client.post(f"/api/v1/jobs/{jid}/progress", headers=op_h, json={"hours_delta": 4.0}).status_code == 200

    # Dashboard overview reflects live DB values
    dash = client.get("/api/v1/dashboard/overview?year=2026&month=11", headers=planner_h).json()
    assert dash["kpis"]["total_machines"] == 5
    assert dash["kpis"]["running_machines"] == 1
    assert dash["kpis"]["running_jobs"] == 1
    assert dash["kpis"]["completed_hours"] == 4.0
    assert dash["kpis"]["remaining_hours"] == 36.0

    # Utilization reconciles
    util = client.get("/api/v1/utilization?year=2026&month=11", headers=planner_h).json()
    m1_util = next(m for m in util["machines"] if m["machine_code"] == "M1")
    assert m1_util["planned_hours"] == 10.0

    # Gantt returns both November planned segment and live execution segment
    gantt = client.get("/api/v1/planning/gantt?start_date=2026-11-01&end_date=2026-12-31", headers=planner_h).json()
    assert len(gantt["segments"]) >= 2

    # Audit logs recorded actions
    audits = client.get("/api/v1/audit-logs", headers=admin_h).json()
    actions = {a["action"] for a in audits}
    assert "JOB_CREATE" in actions
    assert "JOB_START" in actions
    assert "JOB_PROGRESS_UPDATE" in actions

    # Job cancellation blocked while running, allowed after pause
    assert client.post(f"/api/v1/jobs/{jid}/cancel", headers=planner_h, json={"reason": "Test"}).status_code == 400
    assert client.post(
        f"/api/v1/jobs/{jid}/pause",
        headers=op_h,
        json={"pause_reason": "Order cancelled by customer", "safe_stop_confirmed": True},
    ).status_code == 200
    assert client.post(f"/api/v1/jobs/{jid}/cancel", headers=planner_h, json={"reason": "Customer cancelled"}).status_code == 200


def test_operator_can_access_dashboard_and_operator_workspace(client):
    op_h = auth_headers(client, "operator_test", "OperatorPass123!")

    dashboard = client.get("/api/v1/dashboard/overview", headers=op_h)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["kpis"]["total_machines"] == 5
    assert "available_machines" in dashboard.json()["kpis"]
    assert "breakdown_machines" in dashboard.json()["kpis"]

    jobs = client.get("/api/v1/jobs?page_size=50", headers=op_h)
    assert jobs.status_code == 200, jobs.text


def test_report_failure_preserves_previous_valid_report(client):
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")

    # Generate initial valid report
    gen = client.post("/api/v1/reports/generate", headers=planner_h, json={"planning_year": 2026, "planning_month": 11})
    assert gen.status_code == 200
    xlsx_path = Path(next(r["file_path"] for r in gen.json()["reports"] if r["format"] == "XLSX"))
    assert xlsx_path.exists()
    original_bytes = xlsx_path.read_bytes()

    # Simulate a failure during subsequent report generation
    with get_session_factory()() as db:
        job = ReportGenerationJob(
            planning_year=2026,
            planning_month=11,
            trigger_reason="simulated_failure",
            status="RUNNING",
            attempts=1,
            data_revision=2,
        )
        db.add(job)
        db.flush()
        with patch("app.reporting.report_runner.generate_master_schedule_excel", side_effect=RuntimeError("Disk write error")):
            try:
                run_report_generation(
                    db,
                    planning_year=2026,
                    planning_month=11,
                    trigger_reason="simulated_failure",
                    generation_job=job,
                )
            except RuntimeError:
                pass

    # Verify previous valid latest report was NOT corrupted or deleted
    assert xlsx_path.exists()
    assert xlsx_path.read_bytes() == original_bytes

