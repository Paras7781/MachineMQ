import asyncio
from threading import Thread

from app.api.v1.system import _read_realtime_events_after
from app.services.realtime_service import RealtimeBroker, broker
from tests.conftest import auth_headers


def test_publish_from_worker_thread_wakes_subscriber_event_loop():
    async def verify_delivery():
        broker = RealtimeBroker()
        queue = broker.subscribe()
        event = {"event_type": "job.paused", "entity_id": 42}
        publisher = Thread(target=broker.publish_local, args=(event,))
        publisher.start()
        try:
            received = await asyncio.wait_for(queue.get(), timeout=1)
            assert received == event
        finally:
            publisher.join(timeout=1)
            broker.unsubscribe(queue)

    asyncio.run(verify_delivery())


def test_job_event_reaches_subscriber_after_database_commit(client):
    planner_headers = auth_headers(client, "planner_test", "PlannerPass123!")
    operator_headers = auth_headers(client, "operator_test", "OperatorPass123!")
    machines = client.get("/api/v1/machines", headers=planner_headers).json()
    machine_id = next(machine["id"] for machine in machines if machine["machine_code"] == "M2")
    job = client.post(
        "/api/v1/jobs",
        headers=planner_headers,
        json={
            "job_number": "SSE-COMMIT-1",
            "serial_number": "SSE-COMMIT-1",
            "tool_name": "SSE Commit Check",
            "required_hours": 1,
            "assigned_machine_id": machine_id,
        },
    ).json()

    async def verify_committed_event():
        queue = broker.subscribe()
        try:
            response = client.post(
                f"/api/v1/jobs/{job['id']}/start",
                headers=operator_headers,
                json={"machine_id": machine_id},
            )
            assert response.status_code == 200, response.text
            event = await asyncio.wait_for(queue.get(), timeout=1)
            assert event["event_type"] == "job.started"
            persisted_job = client.get(f"/api/v1/jobs/{job['id']}", headers=planner_headers).json()
            assert persisted_job["status"] == "RUNNING"
            replayed = _read_realtime_events_after(event["id"] - 1)
            assert any(item["id"] == event["id"] and item["event_type"] == "job.started" for item in replayed)
        finally:
            broker.unsubscribe(queue)

    asyncio.run(verify_committed_event())


def test_realtime_subscriber_filters_unrelated_background_events_before_during_after(client):
    planner_headers = auth_headers(client)
    machines = client.get("/api/v1/machines", headers=planner_headers).json()
    machine_id = next(machine["id"] for machine in machines if machine["machine_code"] == "M2")
    job = client.post(
        "/api/v1/jobs",
        headers=planner_headers,
        json={
            "job_number": "SSE-NOISE-1",
            "serial_number": "SSE-NOISE-1",
            "tool_name": "SSE Noise Ordering Check",
            "required_hours": 2,
            "assigned_machine_id": machine_id,
        },
    ).json()

    async def verify_ordering():
        queue = broker.subscribe()
        try:
            # Unrelated event arriving BEFORE the job.started trigger
            broker.publish_local({"id": 0, "event_type": "report.generated", "entity_type": "report", "entity_id": 999})
            resp = client.post(
                f"/api/v1/jobs/{job['id']}/start",
                headers=planner_headers,
                json={"machine_id": machine_id},
            )
            assert resp.status_code == 200, resp.text
            # Unrelated event arriving DURING/CONCURRENTLY with queue consumption
            broker.publish_local({"id": 0, "event_type": "report.generated", "entity_type": "report", "entity_id": 1000})

            seen = []
            matched = None
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5.0
            while loop.time() < deadline:
                rem = max(0.05, deadline - loop.time())
                ev = await asyncio.wait_for(queue.get(), timeout=rem)
                seen.append(ev)
                if ev.get("event_type") == "job.started" and ev.get("entity_id") == job["id"]:
                    matched = ev
                    break

            assert matched is not None, f"Did not receive job.started; seen={seen}"
            assert any(e.get("event_type") == "report.generated" for e in seen), f"Unrelated events lost; seen={seen}"
            replayed = _read_realtime_events_after(matched["id"] - 1)
            assert any(item["id"] == matched["id"] and item["event_type"] == "job.started" and item["entity_id"] == job["id"] for item in replayed)

            # Unrelated event arriving AFTER match still delivers cleanly
            broker.publish_local({"id": 0, "event_type": "schedule.reconciled", "entity_type": "company", "entity_id": 1})
            after_ev = None
            deadline_after = loop.time() + 2.0
            while loop.time() < deadline_after:
                ev2 = await asyncio.wait_for(queue.get(), timeout=max(0.05, deadline_after - loop.time()))
                if ev2.get("event_type") == "schedule.reconciled":
                    after_ev = ev2
                    break
            assert after_ev is not None
        finally:
            broker.unsubscribe(queue)

    asyncio.run(verify_ordering())
