from tests.conftest import auth_headers


def test_unified_authenticated_company_workspace(client):
    h = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=h).json()
    m1 = next(m for m in machines if m["machine_code"] == "M1")
    job = client.post(
        "/api/v1/jobs",
        headers=h,
        json={
            "job_number": "UNIF-001",
            "serial_number": "1",
            "tool_name": "Unified Housing",
            "required_hours": 16.0,
            "assigned_machine_id": m1["id"],
        },
    ).json()

    base_cap = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=h).json()["summary"]
    base_jobs = [j["job_number"] for j in client.get("/api/v1/jobs", headers=h).json()["items"]]
    assert client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=11", headers=h).json()["summary"] == base_cap
    assert [j["job_number"] for j in client.get("/api/v1/jobs", headers=h).json()["items"]] == base_jobs
    assert client.get("/api/v1/audit-logs", headers=h).status_code == 200
    assert client.get("/api/v1/settings", headers=h).status_code == 200

    assert client.post(f"/api/v1/jobs/{job['id']}/start", headers=h, json={"machine_id": m1["id"]}).status_code == 200
    dash = client.get("/api/v1/dashboard/overview?year=2026&month=11", headers=h).json()
    m1_card = next(c for c in dash["machine_cards"] if c["machine_code"] == "M1")
    assert m1_card["operational_status"] == "RUNNING"
    assert m1_card["current_job"]["job_number"] == "UNIF-001"

    assert client.post(
        f"/api/v1/jobs/{job['id']}/pause",
        headers=h,
        json={"pause_reason": "Unified test pause", "safe_stop_confirmed": True, "hours_completed_delta": 4.0},
    ).status_code == 200

    for per in ("daily", "weekly", "monthly"):
        u = client.get(f"/api/v1/utilization?year=2026&month=11&period={per}", headers=h)
        assert u.status_code == 200
        assert u.json()["period"] == per

    dt = client.post(
        "/api/v1/calendar/downtime",
        headers=h,
        json={
            "machine_id": m1["id"],
            "downtime_type": "PLANNED_MAINTENANCE",
            "start_at": "2026-11-25T08:00:00",
            "end_at": "2026-11-25T12:00:00",
            "reason": "PM window check",
        },
    )
    assert dt.status_code == 201
    assert client.post(f"/api/v1/calendar/downtime/{dt.json()['id']}/resolve", headers=h).status_code == 200

    assert client.put("/api/v1/settings", headers=h, json={"settings": {"csv_export_profile": "FLATTENED"}}).status_code == 200

    logs = client.get("/api/v1/audit-logs", headers=h).json()
    assert any(l["actor_username"] == "default_client" and l["action"] == "JOB_CREATE" for l in logs)
    assert any(l["actor_username"] == "default_client" and l["action"] == "JOB_START" for l in logs)
    assert any(l["actor_username"] == "default_client" and l["action"] == "JOB_PAUSE" for l in logs)

    client.post("/api/v1/reports/generate", headers=h, json={"planning_year": 2026, "planning_month": 11})
    csv_a = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_UTILIZATION", headers=h).content
    csv_b = client.get("/api/v1/reports/download/latest?year=2026&month=11&report_format=CSV_UTILIZATION", headers=h).content
    assert csv_a == csv_b and len(csv_a) > 0
