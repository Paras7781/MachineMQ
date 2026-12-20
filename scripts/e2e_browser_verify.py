"""Multi-session Playwright browser E2E verification against a separate development database.
Tests:
- Capacity-First common navigation (Capacity Dashboard default homepage, Machine Capacity, Capacity Checker,
  Production Planning, Machine Schedule Gantt, Live Production, Reports)
- Operator & Manager independent sessions + cross-browser SSE synchronization without page reload
- Server-authoritative HH:MM:SS live timer persistence across page refresh and backend server restart
- Pause with safe-stop confirmation & reason, resume, complete, duplicate start rejection, logout
- Captures PNG screenshots of live running pages
"""
import argparse
import os
import subprocess
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
FRONTEND_DIR = ROOT / "frontend"
CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def wait_http_ok(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception as exc:
            last_err = exc
        time.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for {url}: {last_err}")


def start_backend(env: dict, port: int, log_path: Path) -> subprocess.Popen:
    log_f = open(log_path, "a", encoding="utf-8")
    proc = subprocess.Popen(
        [str(BACKEND_DIR / ".venv" / "Scripts" / "uvicorn.exe"), "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=log_f,
        stderr=subprocess.STDOUT,
    )
    proc._log_file = log_f  # type: ignore[attr-defined]
    wait_http_ok(f"http://127.0.0.1:{port}/api/health", timeout=25)
    return proc


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot-dir", default=str(ROOT / "storage" / "e2e_screenshots"))
    args = parser.parse_args()

    shot_dir = Path(args.screenshot_dir)
    shot_dir.mkdir(parents=True, exist_ok=True)

    e2e_db = ROOT / "storage" / "machinaiq_e2e_browser.db"
    if e2e_db.exists():
        e2e_db.unlink()
    empty_db = ROOT / "storage" / "machinaiq_e2e_empty.db"
    if empty_db.exists():
        empty_db.unlink()

    be_port = 8011
    fe_port = 5179

    log_dir = ROOT / "storage" / "e2e_storage"
    log_dir.mkdir(parents=True, exist_ok=True)
    be_log = log_dir / "e2e_backend.log"
    fe_log = log_dir / "e2e_frontend.log"

    # --- Phase 0: Completely Empty DB Onboarding Test (no seed_dev, no Excel workbook!) ---
    empty_env = os.environ.copy()
    empty_env["APP_ENV"] = "development"
    empty_env["DATABASE_URL"] = f"sqlite:///{empty_db}"
    empty_env["STORAGE_ROOT"] = str(ROOT / "storage" / "e2e_empty_storage")
    empty_env["REFERENCE_WORKBOOK_PATH"] = "Z:/nonexistent/no_workbook.xlsx"
    empty_env["VITE_API_TARGET"] = f"http://127.0.0.1:{be_port}"

    subprocess.run([str(BACKEND_DIR / ".venv" / "Scripts" / "alembic.exe"), "upgrade", "head"], cwd=str(BACKEND_DIR), env=empty_env, check=True)

    fe_log_f = open(fe_log, "w", encoding="utf-8")
    vite_js = FRONTEND_DIR / "node_modules" / "vite" / "bin" / "vite.js"
    empty_be_proc = start_backend(empty_env, be_port, be_log)
    fe_proc = subprocess.Popen(
        ["node", str(vite_js), "preview", "--host", "127.0.0.1", "--port", str(fe_port), "--strictPort"],
        cwd=str(FRONTEND_DIR),
        env=empty_env,
        stdout=fe_log_f,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_http_ok(f"http://127.0.0.1:{fe_port}/", timeout=25)
        base_url = f"http://127.0.0.1:{fe_port}"
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME_PATH, headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            pg = ctx.new_page()
            empty_errs: list[str] = []
            pg.on("pageerror", lambda err: empty_errs.append(str(err)))
            pg.goto(f"{base_url}/", wait_until="domcontentloaded")
            pg.wait_for_selector("text=No Machines Configured Yet", timeout=15000)
            assert pg.locator("aside nav a").count() == 17, f"Expected 17 sidebar links, got {pg.locator('aside nav a').count()}"
            pg.screenshot(path=str(shot_dir / "06_empty_capacity_dashboard.png"), full_page=False)

            pg.click('a[href="/machine-capacity"]')
            pg.wait_for_selector("text=No active machines found", timeout=10000)
            pg.click('a[href="/planning"]')
            pg.wait_for_selector("text=No Active Machines Available for Planning", timeout=10000)
            pg.click('a[href="/operator"]')
            pg.wait_for_selector("text=No Active Machines Configured", timeout=10000)

            pg.click('a[href="/machines"]')
            pg.wait_for_selector("text=No machines configured yet", timeout=10000)
            pg.click('button:has-text("Add Machine")')
            pg.fill('input[placeholder*="CNC-01"]', "CNC-ALPHA")
            pg.fill('input[placeholder*="Mazak"]', "Haas VF-4SS")
            pg.fill('input[placeholder*="5-Axis VMC"]', "5-Axis CNC")
            pg.fill("#daily-available-hours", "22")
            pg.click('button:has-text("Save Machine")')
            pg.wait_for_selector("text=CNC-ALPHA", timeout=10000)
            pg.click('a[href="/"]')
            pg.wait_for_selector("text=Haas VF-4SS", timeout=10000)
            assert len(empty_errs) == 0, f"Empty DB page errors: {empty_errs}"
            print("[E2E] Empty DB onboarding & dynamic first machine creation verified!", flush=True)
            browser.close()
    finally:
        empty_be_proc.terminate()
        try:
            empty_be_proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            empty_be_proc.kill()
            empty_be_proc.wait(timeout=4)

    env = os.environ.copy()
    env["APP_ENV"] = "development"
    env["DATABASE_URL"] = f"sqlite:///{e2e_db}"
    env["STORAGE_ROOT"] = str(ROOT / "storage" / "e2e_storage")
    env["REPORT_DEBOUNCE_SECONDS"] = "0"
    env["VITE_API_TARGET"] = f"http://127.0.0.1:{be_port}"

    # 1. Initialize E2E DB via Alembic + dev seed data
    subprocess.run([str(BACKEND_DIR / ".venv" / "Scripts" / "alembic.exe"), "upgrade", "head"], cwd=str(BACKEND_DIR), env=env, check=True)
    subprocess.run(
        [
            str(BACKEND_DIR / ".venv" / "Scripts" / "python.exe"),
            str(ROOT / "scripts" / "seed_dev.py"),
            "--confirm-demo-data",
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
    )

    be_proc = start_backend(env, be_port, be_log)

    try:
        wait_http_ok(f"http://127.0.0.1:{fe_port}/", timeout=25)
        base_url = f"http://127.0.0.1:{fe_port}"

        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME_PATH, headless=True)

            # Two independent browser sessions: Operator + Manager (both see same Capacity-First nav!)
            op_ctx = browser.new_context(viewport={"width": 1366, "height": 768})
            mgr_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            op_page = op_ctx.new_page()
            mgr_page = mgr_ctx.new_page()

            console_errors: list[str] = []
            op_page.on("pageerror", lambda err: console_errors.append(f"OP pageerror: {err}"))
            mgr_page.on("pageerror", lambda err: console_errors.append(f"MGR pageerror: {err}"))

            # Browser 1 -> opens Capacity Dashboard directly (no login), navigates to Live Production
            op_page.goto(f"{base_url}/", wait_until="networkidle")
            op_page.wait_for_selector("text=Machine Capacity & Utilization Dashboard", timeout=15000)
            assert op_page.locator("aside nav a").count() == 17
            assert op_page.locator('button[title="Logout"]').count() == 0
            op_page.click('a[href="/operator"]')
            op_page.wait_for_selector("h1:has-text('Live Production')", timeout=15000)

            # Browser 2 -> opens identical Capacity Dashboard directly without login
            mgr_page.goto(f"{base_url}/", wait_until="networkidle")
            mgr_page.wait_for_selector("text=Machine Capacity & Utilization Dashboard", timeout=15000)
            mgr_page.wait_for_selector('span:text-is("Connected")', timeout=10000)
            mgr_page.screenshot(path=str(shot_dir / "01_capacity_dashboard.png"), full_page=False)

            # Browser 2 checks Machine Capacity & New Job Capacity Checker
            mgr_page.click('a[href="/machine-capacity"]')
            mgr_page.wait_for_selector("h1:has-text('Machine-Wise Capacity Planning')", timeout=15000)
            mgr_page.wait_for_selector("text=Okoma 1", timeout=10000)
            mgr_page.screenshot(path=str(shot_dir / "02_machine_capacity.png"), full_page=False)

            mgr_page.click('a[href="/capacity-checker"]')
            mgr_page.wait_for_selector("text=New Job Capacity Checker", timeout=10000)
            mgr_page.fill('input[placeholder*="Die Block"]', "New Die Check E2E")
            mgr_page.click('button:has-text("Check Capacity & Feasibility")')
            mgr_page.wait_for_selector("text=Recommended", timeout=10000)
            mgr_page.screenshot(path=str(shot_dir / "03_capacity_checker.png"), full_page=False)

            # Manager navigates to Live Overview (/live-overview) to watch SSE live timer sync
            mgr_page.goto(f"{base_url}/live-overview", wait_until="domcontentloaded")
            mgr_page.wait_for_selector("text=Production Control Dashboard", timeout=10000)

            # Operator selects M2 & starts Job (JOB-2026-002 B - Lower tool)
            op_page.click('button:has-text("M2")')
            op_page.wait_for_selector("text=JOB-2026-002", timeout=10000)
            op_page.click('button:has-text("Start Job")')

            op_timer = op_page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)
            t0 = op_timer.inner_text()
            time.sleep(2.2)
            t1 = op_timer.inner_text()
            assert t0 != t1, f"Operator timer did not tick: {t0} -> {t1}"

            # Manager session updates AUTOMATICALLY via SSE without page refresh
            mgr_timer = mgr_page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)
            assert ":" in mgr_timer.inner_text()
            print(f"[E2E] Cross-browser SSE sync verified! Operator={t1}, Manager={mgr_timer.inner_text()}")
            op_page.screenshot(path=str(shot_dir / "04_live_production_timer.png"), full_page=False)

            # Refresh Operator page -> server-authoritative timer does NOT reset to 00:00:00
            op_page.reload(wait_until="domcontentloaded")
            op_page.wait_for_selector("h1:has-text('Live Production')", timeout=15000)
            op_page.click('button:has-text("M2")')
            op_timer_after_reload = op_page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000).inner_text()
            assert not op_timer_after_reload.startswith("00:00:00"), f"Timer reset after reload: {op_timer_after_reload}"
            print(f"[E2E] Page refresh preserved timer: {op_timer_after_reload}")

            # Duplicate start rejection while M2 is RUNNING
            dup_status = op_page.evaluate(
                """async () => {
                    const jobs = await (await fetch('/api/v1/jobs?search=JOB-2026-009', {credentials:'include'})).json();
                    const jid = jobs.items[0].id;
                    const mRes = await (await fetch('/api/v1/machines', {credentials:'include'})).json();
                    const m2 = mRes.find(m => m.machine_code === 'M2').id;
                    const r = await fetch(`/api/v1/jobs/${jid}/start`, {
                        method:'POST',
                        headers:{'Content-Type':'application/json'},
                        credentials:'include',
                        body: JSON.stringify({machine_id: m2})
                    });
                    return r.status;
                }"""
            )
            assert dup_status == 409, f"Expected 409 conflict on duplicate start, got {dup_status}"
            print("[E2E] Duplicate start rejected with 409.")

            # Server Restart Recovery Test
            print("[E2E] Restarting backend server...", flush=True)
            be_proc.terminate()
            try:
                be_proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                be_proc.kill()
                be_proc.wait(timeout=4)
            be_proc = start_backend(env, be_port, be_log)
            mgr_page.wait_for_selector('span:text-is("Connected")', timeout=25000)
            recovered_timer = mgr_page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000).inner_text()
            assert not recovered_timer.startswith("00:00:00"), f"Timer lost on server restart: {recovered_timer}"
            print(f"[E2E] Server restart recovery verified! Timer={recovered_timer}")

            # Operator pauses job safely -> Manager SSE updates automatically
            op_page.click('button:has-text("Pause Job")')
            op_page.fill('input[placeholder*="Reason for pausing"]', "Urgent customer die arrived")
            op_page.check('input[type="checkbox"]')
            op_page.click('button:has-text("Confirm")')
            op_page.wait_for_selector("text=Paused Job Awaiting Action", timeout=10000)
            mgr_page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=\"live-session-timer\"]').length === 0",
                timeout=20000,
            )
            print("[E2E] Pause synced via SSE to Manager session.")

            # Manager visits Production Planning, Machine Schedule (Gantt), Utilization, Reports
            mgr_page.click('a[href="/planning"]')
            mgr_page.wait_for_selector("h1:has-text('Monthly Production Planning')", timeout=15000)
            mgr_page.wait_for_selector("table", timeout=10000)
            mgr_page.wait_for_selector('th:has-text("Future Planned Hours")', timeout=10000)
            mgr_page.wait_for_selector('th:has-text("Unallocated Hours")', timeout=10000)
            mgr_page.click('button:has-text("Recalculate Schedule")')
            mgr_page.screenshot(path=str(shot_dir / "05_monthly_planning.png"), full_page=False)

            mgr_page.click('a[href="/schedule"]')
            mgr_page.wait_for_selector("text=Interactive Machine Schedule (Gantt)", timeout=10000)

            mgr_page.click('a[href="/utilization"]')
            mgr_page.wait_for_selector("text=Machine & Category Utilization", timeout=10000)

            mgr_page.click('a[href="/reports"]')
            mgr_page.wait_for_selector("text=Reports & Master Schedule Exports", timeout=10000)
            mgr_page.wait_for_selector("text=Client Schedule Format", timeout=10000)

            # Verify Shift & Calendar CRUD UI on /calendar (Create -> Auto Net Hours -> Edit -> Delete Confirm Dialog)
            mgr_page.click('a[href="/calendar"]')
            mgr_page.wait_for_selector("h1:has-text('Capacity Calendar, Shifts & Downtime')", timeout=10000)
            mgr_page.fill('input[aria-label="Shift code"]', "E2E-S1")
            mgr_page.fill('input[aria-label="Shift name"]', "E2E Day Shift")
            mgr_page.fill('input[aria-label="Shift start time"]', "08:00")
            mgr_page.fill('input[aria-label="Shift end time"]', "18:00")
            mgr_page.fill('input[aria-label="Shift break minutes"]', "60")
            assert mgr_page.input_value('input[aria-label="Shift net hours"]') == "9"
            mgr_page.click('button:has-text("Add Shift")')
            mgr_page.wait_for_selector('button[aria-label="Edit shift E2E-S1"]', timeout=10000)
            mgr_page.click('button[aria-label="Edit shift E2E-S1"]')
            mgr_page.wait_for_selector("text=Edit Shift — E2E-S1", timeout=10000)
            mgr_page.click('button:has-text("Save Shift Changes")')
            mgr_page.click('button[aria-label="Delete shift E2E-S1"]')
            mgr_page.wait_for_selector("text=Delete Shift — E2E Day Shift", timeout=10000)
            mgr_page.click('button:has-text("Confirm Delete Shift")')
            mgr_page.wait_for_function(
                "() => !document.querySelector('button[aria-label=\"Delete shift E2E-S1\"]')",
                timeout=10000,
            )
            print("[E2E] Capacity Calendar shift create/auto-calc/edit/delete verified.")

            # Urgent job insertion on M2 while JOB-2026-002 is PAUSED:
            # Verify urgent priority ordering, Start Urgent Job CTA, and locked Resume until urgent completes
            urg_status = mgr_page.evaluate(
                """async () => {
                    const mRes = await (await fetch('/api/v1/machines', {credentials:'include'})).json();
                    const m2 = mRes.find(m => m.machine_code === 'M2').id;
                    const r = await fetch('/api/v1/jobs/urgent/insert', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        credentials: 'include',
                        body: JSON.stringify({
                            machine_id: m2,
                            job_number: 'E2E-URG-1',
                            tool_name: 'E2E Urgent Block',
                            required_hours: 4.0,
                            setup_hours: 0.5,
                            safe_stop_confirmed: true,
                            auto_start_urgent: false,
                            preview_only: false,
                            reason: 'E2E urgent verification'
                        })
                    });
                    return r.status;
                }"""
            )
            assert urg_status == 200, f"Expected 200 on urgent insert, got {urg_status}"
            op_page.reload(wait_until="domcontentloaded")
            op_page.click('button:has-text("M2")')
            op_page.wait_for_selector('button:has-text("Start Urgent Job")', timeout=10000)
            op_page.wait_for_selector("text=Resume is locked until urgent job", timeout=10000)
            assert op_page.is_disabled('button:has-text("Resume Job")'), "Resume Job must stay disabled while urgent is pending"
            op_page.click('button:has-text("Start Urgent Job")')
            op_page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)
            op_page.click('button:has-text("Complete Job")')
            op_page.click('button:has-text("Confirm")')
            op_page.locator('button:has-text("Start Urgent Job")').wait_for(state="detached", timeout=10000)
            op_page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=\"live-session-timer\"]').length === 0",
                timeout=10000,
            )
            print("[E2E] Urgent queue priority, Start Urgent Job CTA, and Resume lock/unlock verified.")

            # Operator resumes and completes original job cleanly
            op_page.click('button:has-text("Resume Job")')
            op_page.check('input[type="checkbox"]')
            op_page.click('button:has-text("Confirm")')
            op_page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)
            op_page.click('button:has-text("Complete Job")')
            op_page.click('button:has-text("Confirm")')
            op_page.wait_for_function(
                "() => document.querySelectorAll('[data-testid=\"live-session-timer\"]').length === 0",
                timeout=10000,
            )
            print("[E2E] Resume and Complete verified.")

            # Verify remaining functional pages load cleanly (all 17 routes covered)
            for route, marker in [
                ("/machines", "Machine Master"),
                ("/jobs", "Tool / Job Master"),
                ("/paused", "Paused Jobs"),
                ("/urgent", "Urgent Jobs"),
                ("/import", "Master Schedule Import Wizard"),
                ("/audit", "Immutable Audit Logs"),
                ("/settings", "Application & Report Policy Settings"),
            ]:
                op_page.goto(f"{base_url}{route}", wait_until="domcontentloaded")
                op_page.wait_for_selector(f"text={marker}", timeout=10000)

            # Verify Phase 2 Machine Family auto-code generation on /machines
            op_page.goto(f"{base_url}/machines", wait_until="domcontentloaded")
            op_page.click('button:has-text("Add Machine")')
            op_page.click('button:has-text("+ New Machine Type")')
            op_page.fill('input[aria-label="New machine type name"]', "Haas")
            assert op_page.input_value('input[placeholder*="CNC-01"]') == "HAAS-01"
            assert op_page.input_value('input[placeholder*="Mazak"]') == "Haas 1"
            op_page.fill("#daily-available-hours", "18")
            op_page.click('button:has-text("Save Machine")')
            op_page.wait_for_selector("text=HAAS-01", timeout=10000)

            # Verify Phase 5 Sync Token & Passcode UI on /settings
            op_page.goto(f"{base_url}/settings", wait_until="domcontentloaded")
            op_page.wait_for_selector("text=Windows Desktop Two-Way Sync", timeout=10000)
            op_page.click('button:has-text("Generate Sync Token")')
            op_page.wait_for_selector("text=Copy your new Sync Token", timeout=10000)
            op_page.click('button:has-text("Revoke")')
            op_page.wait_for_selector("text=REVOKED", timeout=10000)

            op_page.goto(f"{base_url}/users", wait_until="domcontentloaded")
            op_page.wait_for_url(f"{base_url}/", timeout=10000)
            print("[E2E] Unauthenticated multi-page 17-route shared access verified.")

            assert len(console_errors) == 0, f"Browser errors occurred: {console_errors}"
            browser.close()

        print(f"ALL BROWSER E2E CHECKS PASSED. Screenshots saved in: {shot_dir}")
    finally:
        for proc in (fe_proc, be_proc):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == "__main__":
    main()
