from tests.conftest import auth_headers


def test_unified_company_wide_views_identical_across_roles_and_rbac_enforced(client):
    admin_h = auth_headers(client, "admin_test", "AdminPass123!")
    planner_h = auth_headers(client, "planner_test", "PlannerPass123!")
    operator_h = auth_headers(client, "operator_test", "OperatorPass123!")
    viewer_h = auth_headers(client, "viewer_test", "ViewerPass123!")

    # Planner creates a job assigned to M1
    machines = client.get("/api/v1/machines", headers=admin_h).json()
    m1 = next(m for m in machines if m["machine_code"] == "M1")
    job = client.post(
        "/api/v1/jobs",
        headers=planner_h,
        json={
            "job_number": "UNIF-001",
            "serial_number": "1",
            "tool_name": "Unified Housing",
            "required_hours": 16.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()

    # All roles see identical company-wide machines, jobs, capacity, and utilization
    base_cap = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=admin_h).json()["summary"]
    base_jobs = [j["job_number"] for j in client.get("/api/v1/jobs", headers=admin_h).json()["items"]]
    for h in (planner_h, operator_h, viewer_h):
        assert client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=h).json()["summary"] == base_cap
        assert [j["job_number"] for j in client.get("/api/v1/jobs", headers=h).json()["items"]] == base_jobs
        assert len(client.get("/api/v1/machines", headers=h).json()) == len(machines)
        assert client.get("/api/v1/audit-logs", headers=h).status_code == 200
        assert client.get("/api/v1/settings", headers=h).status_code == 200

    # Operator starts & pauses -> Audit logs attribute operator_test while all roles see updated common dashboard
    assert client.post(f"/api/v1/jobs/{job['id']}/start", headers=operator_h, json={"machine_id": m1["id"]}).status_code == 200
    dash_viewer = client.get("/api/v1/dashboard/overview?year=2026&month=11", headers=viewer_h).json()
    m1_card = next(c for c in dash_viewer["machine_cards"] if c["machine_code"] == "M1")
    assert m1_card["operational_status"] == "RUNNING"
    assert m1_card["current_job"]["job_number"] == "UNIF-001"

    assert client.post(
        f"/api/v1/jobs/{job['id']}/pause",
        headers=operator_h,
        json={"pause_reason": "Unified test pause", "safe_stop_confirmed": True, "hours_completed_delta": 4.0},
    ).status_code == 200

    # Utilization Daily / Weekly / Monthly filters work uniformly
    for per in ("daily", "weekly", "monthly"):
        u = client.get(f"/api/v1/utilization?year=2026&month=11&period={per}", headers=viewer_h)
        assert u.status_code == 200
        assert u.json()["period"] == per

    # Calendar downtime schedule + resolve works & attributes actor
    dt = client.post(
        "/api/v1/calendar/downtime",
        headers=admin_h,
        json={
            "machine_id": m1["id"],
            "downtime_type": "PLANNED_MAINTENANCE",
            "start_at": "2026-11-25T08:00:00",
            "end_at": "2026-11-25T12:00:00",
            "reason": "PM window check",
        },
    )
    assert dt.status_code == 201
    assert client.post(f"/api/v1/calendar/downtime/{dt.json()['id']}/resolve", headers=admin_h).status_code == 200

    # Audit logs identify exact actors (planner_test created job, operator_test started/paused)
    logs = client.get("/api/v1/audit-logs", headers=viewer_h).json()
    assert any(l["actor_username"] == "planner_test" and l["action"] == "JOB_CREATE" for l in logs)
    assert any(l["actor_username"] == "operator_test" and l["action"] == "JOB_START" for l in logs)
    assert any(l["actor_username"] == "operator_test" and l["action"] == "JOB_PAUSE" for l in logs)

    # Admin privileges, private user list, and security settings mutations remain strictly enforced
    for h in (operator_h, viewer_h, planner_h):
        assert client.get("/api/v1/users", headers=h).status_code == 403
        assert client.put("/api/v1/settings", headers=h, json={"settings": {"csv_export_profile": "MULTI_ROW"}}).status_code == 403
    assert client.post(f"/api/v1/jobs/{job['id']}/start", headers=viewer_h, json={"machine_id": m1["id"]}).status_code == 403

    # Generated reports are identical regardless of which user downloads them
    client.post("/api/v1/reports/generate", headers=planner_h, json={"planning_year": 2026, "planning_month": 11})
    csv_admin = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_UTILIZATION", headers=admin_h).content
    csv_viewer = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_UTILIZATION", headers=viewer_h).content
    assert csv_admin == csv_viewer
