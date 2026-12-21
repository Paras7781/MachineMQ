from tests.conftest import auth_headers
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import delete

from app.core.database import get_session_factory
from app.models.machine import Machine, MachineFamily


def _wipe_machines_and_families():
    with get_session_factory()() as db:
        db.execute(delete(Machine))
        db.execute(delete(MachineFamily))
        db.commit()


def test_machine_family_empty_db_returns_no_hardcoded_families(client):
    auth_headers(client)
    _wipe_machines_and_families()
    assert client.get("/api/v1/machines/families").json() == []


def test_machine_family_discovery_auto_code_editable_name_new_type_and_retired_skip(client):
    """
    Section 5 & 10C verification:
    - Existing OKUMA-01, OKUMA-02, SNK-01 are preserved untouched.
    - Selecting Okuma -> suggests and assigns OKUMA-03 / Okuma 3.
    - Selecting SNK -> suggests and assigns SNK-02 / SNK 2.
    - Adding new family 'Mazak' -> generates MAZAK-01 / Mazak 1.
    - Retiring OKUMA-03 still advances sequence -> next Okuma is OKUMA-05 (after custom-named OKUMA-04).
    - Newly created machines appear immediately in dashboard & planning endpoints.
    """
    auth_headers(client)
    _wipe_machines_and_families()
    cats = client.get("/api/v1/machines/categories").json()
    cat_id = cats[0]["id"]

    # Seed existing company machines manually
    for code, name in [("OKUMA-01", "Okuma 1"), ("OKUMA-02", "Okuma 2"), ("SNK-01", "SNK 1")]:
        res = client.post(
            "/api/v1/machines",
            json={"machine_code": code, "machine_name": name, "category_id": cat_id, "daily_available_hours": 22.0},
        )
        assert res.status_code == 201, res.text

    families = client.get("/api/v1/machines/families").json()
    by_name = {f["name"]: f for f in families}
    assert by_name["Okuma"]["suggested_code"] == "OKUMA-03"
    assert by_name["Okuma"]["suggested_name"] == "Okuma 3"
    assert by_name["SNK"]["suggested_code"] == "SNK-02"
    assert by_name["SNK"]["suggested_name"] == "SNK 2"

    # Create Okuma via family ID (auto code + suggested name)
    ok3 = client.post(
        "/api/v1/machines",
        json={"machine_family_id": by_name["Okuma"]["id"], "category_id": cat_id, "daily_available_hours": 22.0},
    )
    assert ok3.status_code == 201
    assert ok3.json()["machine_code"] == "OKUMA-03"
    assert ok3.json()["machine_name"] == "Okuma 3"

    # Create Okuma with editable custom machine name
    ok4 = client.post(
        "/api/v1/machines",
        json={
            "machine_family_id": by_name["Okuma"]["id"],
            "machine_name": "Okuma 4 High-Speed",
            "category_id": cat_id,
            "daily_available_hours": 20.0,
        },
    )
    assert ok4.status_code == 201
    assert ok4.json()["machine_code"] == "OKUMA-04"
    assert ok4.json()["machine_name"] == "Okuma 4 High-Speed"

    # Retire (deactivate) OKUMA-03 and confirm retired code is never reused
    assert client.patch(f"/api/v1/machines/{ok3.json()['id']}", json={"is_active": False}).status_code == 200
    sug_after_retire = client.get(f"/api/v1/machines/families/suggest?family_id={by_name['Okuma']['id']}").json()
    assert sug_after_retire["suggested_code"] == "OKUMA-05"

    # Create SNK-02
    snk2 = client.post(
        "/api/v1/machines",
        json={"machine_family_id": by_name["SNK"]["id"], "category_id": cat_id, "daily_available_hours": 18.0},
    )
    assert snk2.status_code == 201
    assert snk2.json()["machine_code"] == "SNK-02"
    assert snk2.json()["machine_name"] == "SNK 2"

    # Create brand-new machine type "Mazak" -> MAZAK-01 / Mazak 1
    maz1 = client.post(
        "/api/v1/machines",
        json={"new_family_name": "Mazak", "category_name": "5-Axis CNC", "daily_available_hours": 22.0},
    )
    assert maz1.status_code == 201
    assert maz1.json()["machine_code"] == "MAZAK-01"
    assert maz1.json()["machine_name"] == "Mazak 1"

    # Confirm existing OKUMA-01, OKUMA-02, SNK-01 preserved & MAZAK-01 visible across app
    all_machines = client.get("/api/v1/machines").json()
    codes = {m["machine_code"] for m in all_machines}
    assert {"OKUMA-01", "OKUMA-02", "SNK-01", "OKUMA-04", "SNK-02", "MAZAK-01"}.issubset(codes)
    assert "OKUMA-03" not in codes  # deactivated

    dash = client.get("/api/v1/capacity/dashboard?period=monthly&year=2026&month=12").json()
    dash_codes = {r["machine_code"] for r in dash["machine_capacity_rows"]}
    assert "MAZAK-01" in dash_codes and "SNK-02" in dash_codes


def test_concurrent_machine_creation_in_same_family_assigns_unique_codes(client):
    """Concurrent creation of multiple machines in the same family must produce strictly unique sequential codes."""
    auth_headers(client)
    _wipe_machines_and_families()
    fam = client.post("/api/v1/machines/families", json={"name": "Makino", "code_prefix": "MAKINO"}).json()

    def _create_one(_idx: int):
        return client.post(
            "/api/v1/machines",
            json={"machine_family_id": fam["id"], "category_name": "EDM", "daily_available_hours": 20.0},
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(_create_one, range(4)))

    assert all(r.status_code == 201 for r in responses), [r.text for r in responses]
    codes = sorted(r.json()["machine_code"] for r in responses)
    assert codes == ["MAKINO-01", "MAKINO-02", "MAKINO-03", "MAKINO-04"]
