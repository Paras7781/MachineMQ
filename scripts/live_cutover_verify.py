"""Non-destructive post-cutover live acceptance verification script (Section 23).

Safety invariants:
- Read-only / non-destructive against production data (creates/edits/deletes ZERO machines, jobs, or settings).
- Prompts for WORKSPACE_PASSCODE via masked getpass (never printed or logged).
- Verifies commit indicator, health/readiness, 404 docs, 401 locked endpoints, invalid sync token 401,
  unlock flow, preserved machine/job presence, all 17 SPA routes, and downloadable .xlsx/.csv templates.
"""
import argparse
import getpass
import json
import sys
import urllib.error
import urllib.request
from http.cookiejar import CookieJar


def main() -> int:
    parser = argparse.ArgumentParser(description="MachinaIQ Non-Destructive Live Cutover Acceptance Check")
    parser.add_argument("--url", default="https://machinemq.onrender.com", help="Target MachinaIQ base URL")
    parser.add_argument("--passcode", default="", help="Optional non-interactive passcode (discouraged; prefers prompt)")
    args = parser.parse_args()

    base = args.url.strip().rstrip("/")
    cj = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def call(path: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | str]:
        hdrs = dict(headers or {})
        hdrs.setdefault("Connection", "close")
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"{base}{path}", data=data, headers=hdrs, method=method)
        try:
            with opener.open(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(raw)
                except Exception:
                    return resp.status, raw
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                return err.code, json.loads(raw)
            except Exception:
                return err.code, raw

    print(f"=== Live Cutover Non-Destructive Acceptance Check: {base} ===")

    # 1. Health & Readiness
    c_h, b_h = call("/api/health")
    assert c_h == 200 and isinstance(b_h, dict) and b_h.get("status") == "ok", f"/api/health failed: {c_h} {b_h}"
    c_r, b_r = call("/api/ready")
    assert c_r == 200 and isinstance(b_r, dict) and b_r.get("database") == "connected", f"/api/ready failed: {c_r} {b_r}"
    print(f"[PASS] /api/health (env={b_h.get('env')}) & /api/ready (connected)")

    # 2. Docs 404 in production
    for dpath in ("/docs", "/redoc", "/openapi.json", "/api/docs", "/api/redoc", "/api/openapi.json"):
        dc, _ = call(dpath)
        assert dc == 404, f"Expected 404 on {dpath}, got {dc}"
    print("[PASS] All 6 OpenAPI/Swagger documentation paths return 404")

    # 3. Startup lock active before auth (also confirms upgraded commit vs 5bd6edc)
    sc, sb = call("/api/v1/workspace/security")
    assert sc == 200 and sb == {"passcode_enabled": True, "unlocked": False}, f"Expected locked upgraded app, got {sc} {sb}"
    print("[PASS] Upgraded commit active & locked before auth (/workspace/security -> passcode_enabled=True, unlocked=False)")

    # 4. Unauthenticated rejections across APIs, reports, settings, SSE & invalid sync tokens
    for p in (
        "/api/v1/machines",
        "/api/v1/jobs",
        "/api/v1/reports/download/latest?year=2026&month=12&report_format=XLSX",
        "/api/v1/reports/templates/client-schedule?format=xlsx",
        "/api/v1/settings",
        "/api/v1/events/since",
        "/api/v1/events/stream",
        "/api/v1/sync/clients",
        "/api/v1/sync/state",
    ):
        rc, _ = call(p)
        assert rc == 401, f"Expected 401 for unauthenticated {p}, got {rc}"
    assert call("/api/v1/sync/state", headers={"X-Sync-Token": "invalid_token_probe"})[0] == 401
    assert call("/api/v1/sync/push", method="POST", body={})[0] == 401
    assert call("/api/v1/sync/confirm-delete", method="POST", body={})[0] == 401
    print("[PASS] Unauthorized API, report, settings, SSE & sync requests all return 401")

    # 5. Unlock with masked passcode
    passcode = args.passcode or getpass.getpass("Enter production WORKSPACE_PASSCODE (input hidden): ")
    uc, ub = call("/api/v1/workspace/unlock", method="POST", body={"passcode": passcode})
    assert uc == 200 and isinstance(ub, dict) and ub.get("unlocked") is True, f"Unlock failed: {uc}"
    print("[PASS] Workspace unlock succeeded via HttpOnly cookie")

    # 6. Read-only inspection of preserved data & key endpoints
    mc, machines = call("/api/v1/machines")
    jc, jobs_payload = call("/api/v1/jobs")
    assert mc == 200 and isinstance(machines, list), f"GET /machines failed: {mc}"
    jobs_list = jobs_payload.get("items") if isinstance(jobs_payload, dict) else jobs_payload
    jobs_total = jobs_payload.get("total", len(jobs_list or [])) if isinstance(jobs_payload, dict) else len(jobs_list or [])
    assert jc == 200 and isinstance(jobs_list, list), f"GET /jobs failed: {jc}"
    print(f"[PASS] Read-only inventory verified: {len(machines)} machines, {jobs_total} jobs")

    # 7. All 17 frontend routes serve SPA HTML cleanly
    routes = [
        "/", "/live-overview", "/machines", "/machine-capacity", "/capacity-checker",
        "/jobs", "/planning", "/schedule", "/operator", "/paused", "/urgent",
        "/calendar", "/utilization", "/reports", "/import", "/audit", "/settings",
    ]
    for r in routes:
        rc, rb = call(r)
        assert rc == 200 and "MachinaIQ" in str(rb), f"SPA route {r} failed: {rc}"
    print(f"[PASS] All {len(routes)} SPA routes serve 200 OK cleanly")

    # 8. Template download checks (read-only)
    xc, _ = call("/api/v1/reports/templates/client-schedule?format=xlsx")
    cc, cb = call("/api/v1/reports/templates/client-schedule?format=csv")
    assert xc == 200 and cc == 200 and "Job order no" in str(cb), f"Templates failed: xlsx={xc}, csv={cc}"
    print("[PASS] Client .xlsx & .csv templates download cleanly")

    print("\nALL NON-DESTRUCTIVE LIVE ACCEPTANCE CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
