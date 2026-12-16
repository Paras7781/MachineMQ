"""Complete Visible Live Website Demonstration & Verification for MachinaIQ.

Runs an isolated demonstration database (zero sample workbook reliance),
launches real backend + frontend servers, opens visible headed Chrome/Chromium
windows (with slow_mo ~850ms and video recording), walks through Steps 1-14
using actual UI interactions, verifies calculations and downloads, captures
screenshots, and writes a structured verification summary JSON.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import openpyxl
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
FRONTEND_DIR = ROOT / "frontend"
CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

sys.path.insert(0, str(BACKEND_DIR))


def log_step(msg: str) -> None:
    print(f"[LIVE DEMO] {msg}", flush=True)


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
        time.sleep(0.4)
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
    wait_http_ok(f"http://127.0.0.1:{port}/api/ready", timeout=30)
    return proc


def stop_proc(proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)


def init_empty_demo_db(env: dict) -> None:
    demo_db = ROOT / "storage" / "machinaiq_live_demo.db"
    if demo_db.exists():
        demo_db.unlink()

    subprocess.run([str(BACKEND_DIR / ".venv" / "Scripts" / "alembic.exe"), "upgrade", "head"], cwd=str(BACKEND_DIR), env=env, check=True)

    # Create baseline & 5 test user accounts ONLY — ZERO sample machines, jobs, or allocations!
    seed_users_code = """
import os
from app.core.database import Base, get_engine, get_session_factory
from app.core.security import hash_password
from app.models.auth import Role, User, UserRole
from app.services.bootstrap_service import ensure_system_baseline

Base.metadata.create_all(bind=get_engine())
with get_session_factory()() as db:
    company = ensure_system_baseline(db)
    accounts = [
        ("EMP-001", "admin", "Demo Administrator", "ADMIN", "Admin@12345"),
        ("EMP-002", "planner", "Demo Planner", "PLANNER", "Planner@12345"),
        ("EMP-003", "operator", "Demo Operator", "OPERATOR", "Operator@12345"),
        ("EMP-004", "supervisor", "Demo Supervisor", "SUPERVISOR", "Supervisor@12345"),
        ("EMP-005", "viewer", "Demo Viewer", "VIEWER", "Viewer@12345"),
    ]
    for emp_id, uname, fname, role_code, pwd in accounts:
        u = User(company_id=company.id, employee_id=emp_id, username=uname, full_name=fname, password_hash=hash_password(pwd), is_active=True)
        db.add(u)
        db.flush()
        r = db.query(Role).filter(Role.code == role_code).one()
        db.add(UserRole(user_id=u.id, role_id=r.id))
    db.commit()
print("Empty demo DB initialized cleanly (0 machines, 0 jobs).")
"""
    subprocess.run([str(BACKEND_DIR / ".venv" / "Scripts" / "python.exe"), "-c", seed_users_code], cwd=str(BACKEND_DIR), env=env, check=True)


def set_plan_period(page: Page, month: int, year: int) -> None:
    page.select_option('select[aria-label="Planning Year"]', str(year))
    page.select_option('select[aria-label="Planning Month"]', str(month))


ROUTE_PARENTS = {
    "/machine-capacity": "/machines",
    "/calendar": "/machines",
    "/utilization": "/machines",
    "/operator": "/jobs",
    "/urgent": "/jobs",
    "/paused": "/jobs",
    "/capacity-checker": "/planning",
    "/schedule": "/planning",
    "/import": "/reports",
    "/audit": "/settings",
    "/users": "/settings",
}


def open_route(page: Page, route: str) -> None:
    parent = ROUTE_PARENTS.get(route)
    if parent:
        if page.locator(f'a[href="{route}"]').count() == 0:
            page.click(f'a[href="{parent}"]')
            page.wait_for_selector(f'a[href="{route}"]', timeout=10000)
    page.click(f'a[href="{route}"]')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slow-mo", type=int, default=1000)
    parser.add_argument("--run-id", default=datetime.now().strftime("%Y%m%d_%H%M%S"))
    parser.add_argument("--backend-port", type=int, default=8000)
    parser.add_argument("--frontend-port", type=int, default=5173)
    args = parser.parse_args()

    run_root = ROOT / "storage" / f"live_demo_{args.run_id}"
    if run_root.exists():
        raise FileExistsError(f"Demo run directory already exists; choose a fresh --run-id: {run_root}")
    shot_dir = run_root / "screenshots"
    video_dir = run_root / "video"
    dl_dir = run_root / "downloads"
    summary_path = run_root / "demo_results.json"
    shot_dir.mkdir(parents=True, exist_ok=True)
    video_dir.mkdir(parents=True, exist_ok=True)
    dl_dir.mkdir(parents=True, exist_ok=True)

    demo_db = run_root / "machinaiq_live_demo.db"
    demo_storage = run_root / "demo_storage"
    demo_storage.mkdir(parents=True, exist_ok=True)

    be_port = args.backend_port
    fe_port = args.frontend_port

    env = os.environ.copy()
    env["APP_ENV"] = "development"
    env["DATABASE_URL"] = f"sqlite:///{demo_db}"
    env["STORAGE_ROOT"] = str(demo_storage)
    env["REPORT_DEBOUNCE_SECONDS"] = "0"
    env["REFERENCE_WORKBOOK_PATH"] = "Z:/nonexistent/no_example_workbook.xlsx"
    env["VITE_API_TARGET"] = f"http://127.0.0.1:{be_port}"

    log_step("Initializing isolated empty demonstration DB...")
    init_empty_demo_db(env)

    be_log = demo_storage / "demo_backend.log"
    fe_log = demo_storage / "demo_frontend.log"
    be_proc = start_backend(env, be_port, be_log)
    fe_log_f = open(fe_log, "w", encoding="utf-8")
    vite_js = FRONTEND_DIR / "node_modules" / "vite" / "bin" / "vite.js"
    fe_proc = subprocess.Popen(
        ["node", str(vite_js), "preview", "--host", "127.0.0.1", "--port", str(fe_port), "--strictPort"],
        cwd=str(FRONTEND_DIR),
        env=env,
        stdout=fe_log_f,
        stderr=subprocess.STDOUT,
    )

    results: dict = {"steps": {}, "calculations": {}, "errors": [], "downloads": {}, "screenshots": []}

    def shot(page: Page, filename: str) -> None:
        p = shot_dir / filename
        page.screenshot(path=str(p), full_page=False)
        results["screenshots"].append(str(p))

    try:
        wait_http_ok(f"http://127.0.0.1:{fe_port}/", timeout=25)
        base_url = f"http://127.0.0.1:{fe_port}"

        with sync_playwright() as pw:
            log_step(f"Launching visible Chromium browser (slow_mo={args.slow_mo}ms)...")
            browser1 = pw.chromium.launch(
                executable_path=CHROME_PATH,
                headless=False,
                slow_mo=args.slow_mo,
                args=["--window-position=10,10", "--window-size=1260,860"],
            )
            ctx1 = browser1.new_context(
                viewport={"width": 1240, "height": 820},
                accept_downloads=True,
                record_video_dir=str(video_dir),
                record_video_size={"width": 1240, "height": 820},
            )
            page = ctx1.new_page()
            console_errors: list[str] = []
            server_5xx: list[str] = []
            page.on("pageerror", lambda err: console_errors.append(f"pageerror: {err}"))
            page.on("response", lambda resp: server_5xx.append(f"{resp.status} {resp.url}") if resp.status >= 500 else None)

            # ---------------- STEP 1: Login ----------------
            log_step("Step 1 — Opening Login page & authenticating as admin...")
            page.goto(f"{base_url}/login", wait_until="domcontentloaded")
            page.fill('input[placeholder*="admin"]', "admin")
            page.fill('input[type="password"]', "Admin@12345")
            shot(page, "01_login.png")
            page.click('button[type="submit"]')
            page.wait_for_selector("text=Machine Capacity & Utilization Dashboard", timeout=15000)
            main_sidebar_links = ["/", "/machines", "/jobs", "/planning", "/reports"]
            assert page.locator("aside nav a").count() == 5, f"Expected 5 main sidebar links, got {page.locator('aside nav a').count()}"
            for href in main_sidebar_links:
                assert page.locator(f'aside nav a[href="{href}"]').count() == 1, f"Missing main nav link {href}"
            assert page.locator('aside a[href="/settings"]').count() == 1, "Missing Settings link in sidebar footer"
            all_routes = [
                "/", "/machines", "/machine-capacity", "/calendar", "/utilization",
                "/jobs", "/operator", "/urgent", "/paused",
                "/planning", "/capacity-checker", "/schedule",
                "/reports", "/import", "/settings", "/audit", "/users",
            ]
            results["steps"]["Step 1 - Login & 5-Page Navigation"] = "PASS"

            # ---------------- STEP 2: Empty Dashboard ----------------
            log_step("Step 2 — Verifying Empty Database experience (no workbook, 0 sample records)...")
            page.wait_for_selector("text=No Machines Configured Yet", timeout=10000)
            set_plan_period(page, 11, 2026)  # Nov 2026 has 25 Mon-Sat working days!
            time.sleep(0.6)
            shot(page, "02_empty_dashboard.png")
            for empty_route, expected_msg in [
                ("/machine-capacity", "No active machines found"),
                ("/planning", "No Active Machines Available for Planning"),
                ("/operator", "No Active Machines Configured"),
            ]:
                open_route(page, empty_route)
                page.wait_for_selector(f"text={expected_msg}", timeout=10000)
            results["steps"]["Step 2 - Empty Database"] = "PASS"

            # ---------------- STEP 3: Add 5 Machines (M1=22, M2=22, M3=20, M4=18, M5=16) ----------------
            log_step("Step 3 — Adding 5 machines through Machine Master UI (M1..M5)...")
            page.click('a[href="/machines"]')
            page.wait_for_selector("text=No machines configured yet", timeout=10000)

            machines_spec = [
                ("M1", "Finish Mill 1", "Finish VMC", "22", "Finish, Contouring"),
                ("M2", "Finish Mill 2", "Finish VMC", "22", "Finish, 3-Axis"),
                ("M3", "Rough Mill 3", "Roughing", "20", "Rough, Heavy Cut"),
                ("M4", "Boring Mill 4", "Block Milling", "18", "Boring, Drilling"),
                ("M5", "Surface Grd 5", "Finishing", "16", "Grinding, Polish"),
            ]
            for idx, (mcode, mname, cat_name, hrs, ops) in enumerate(machines_spec):
                page.click('button:has-text("Add Machine")')
                page.fill('input[placeholder*="CNC-01"]', mcode)
                page.fill('input[placeholder*="Mazak"]', mname)
                if idx > 0 and page.locator('button:has-text("+ New Category")').count() > 0:
                    page.click('button:has-text("+ New Category")')
                cat_input = page.locator('input[placeholder*="5-Axis VMC"]')
                if cat_input.count() > 0:
                    cat_input.fill(cat_name)
                page.locator('input[type="number"][max="24"]').fill(hrs)
                page.fill('input[placeholder*="Milling, Turning"]', ops)
                page.click('button:has-text("Save Machine")')
                page.wait_for_selector(f"text={mcode}", timeout=10000)

            shot(page, "03_machines_added.png")
            page.click('a[href="/"]')
            set_plan_period(page, 11, 2026)
            page.wait_for_selector("text=98h", timeout=10000)
            page.wait_for_selector("text=2450h", timeout=10000)
            shot(page, "03b_capacity_dashboard_2450h.png")

            open_route(page, "/machine-capacity")
            page.wait_for_selector("text=Finish Mill 1", timeout=10000)
            page.wait_for_selector("text=550", timeout=10000)  # 25 * 22 = 550h
            results["calculations"]["Step 3 Capacity"] = {"expected_daily_h": 98, "expected_monthly_h": 2450, "actual_text_verified": "98h / 2450h (M1=550h..M5=400h)"}
            results["steps"]["Step 3 - Add 5 Machines (98h/d, 2450h/mo)"] = "PASS"

            # ---------------- STEP 4: Create Tool A..E (330h) & Allocate in Nov 2026 ----------------
            log_step("Step 4 — Creating Tools A..E (40+50+60+80+100 = 330h) and allocating across Nov 2026...")
            page.click('a[href="/jobs"]')
            page.wait_for_selector("h1:has-text('Tool / Job Master')", timeout=10000)

            jobs_spec = [
                ("JOB-A", "1", "Tool A", "40", "M1", "Finish"),
                ("JOB-B", "2", "Tool B", "50", "M2", "Finish"),
                ("JOB-C", "3", "Tool C", "60", "M3", "Rough"),
                ("JOB-D", "4", "Tool D", "80", "M4", "Boring"),
                ("JOB-E", "5", "Tool E", "100", "M5", "Grinding"),
            ]
            for jnum, sno, tname, req_h, mcode, op_type in jobs_spec:
                page.click('button:has-text("Create Tool Job")')
                page.fill('input[placeholder="JOB-2026-011"]', jnum)
                page.fill('input[placeholder="11"]', sno)
                page.fill('input[placeholder*="Lower tool"]', tname)
                modal = page.locator("div.fixed.inset-0")
                modal.locator('input[type="number"]').nth(0).fill(req_h)
                modal.locator('input[type="number"]').nth(1).fill("0")
                # Select assigned machine matching mcode
                opt_val = modal.locator("select").nth(1).locator(f'option:has-text("{mcode}")').get_attribute("value")
                modal.locator("select").nth(1).select_option(opt_val)
                modal.locator("input").nth(5).fill(op_type)
                page.click('button:has-text("Create Job")')
                page.wait_for_selector(f"text={tname}", timeout=10000)

            # Allocate 330h on Production Planning grid for Nov 2026 via interactive UI clicks
            page.click('a[href="/planning"]')
            set_plan_period(page, 11, 2026)
            page.wait_for_selector("td:has-text('Tool A')", timeout=10000)

            # Helper to allocate (tool, date 'MM-DD', machineCode, hours) via UI cell click
            def alloc_cell(tool: str, mmdd: str, mcode: str, hrs: str) -> None:
                # Find column index for mmdd + mcode
                col_idx = page.evaluate(
                    """([mmdd, mcode]) => {
                        const thead = document.querySelector('table thead');
                        const row0 = Array.from(thead.rows[0].cells);
                        const row1 = Array.from(thead.rows[1].cells);
                        let dateStart = 0;
                        let targetDayPos = -1;
                        for (let i = 7; i < row0.length; i++) {
                            const txt = row0[i].innerText.trim();
                            const span = row0[i].colSpan || 1;
                            if (txt === mmdd) { targetDayPos = dateStart; break; }
                            dateStart += span;
                        }
                        if (targetDayPos < 0) return -1;
                        for (let j = targetDayPos; j < targetDayPos + 5; j++) {
                            if (row1[j] && row1[j].innerText.trim() === mcode) {
                                return 7 + j;
                            }
                        }
                        return -1;
                    }""",
                    [mmdd, mcode],
                )
                assert col_idx >= 7, f"Column not found for {mmdd} {mcode}"
                row_loc = page.locator(f'tbody tr:has(div[title$="— {tool}"])').first
                cell_loc = row_loc.locator("td").nth(col_idx)
                cell_loc.scroll_into_view_if_needed()
                cell_loc.click()
                page.locator('div.fixed.inset-0 input[type="number"]').fill(hrs)
                page.click('button:has-text("Save Allocation")')
                page.wait_for_selector("div.fixed.inset-0", state="detached", timeout=10000)

            # Allocate exact 330h across Nov 2..9 (within each machine daily capacity!)
            allocs = [
                ("Tool A", "11-02", "M1", "20"), ("Tool A", "11-03", "M1", "20"),
                ("Tool B", "11-02", "M2", "20"), ("Tool B", "11-03", "M2", "20"), ("Tool B", "11-04", "M2", "10"),
                ("Tool C", "11-02", "M3", "20"), ("Tool C", "11-03", "M3", "20"), ("Tool C", "11-04", "M3", "20"),
                ("Tool D", "11-02", "M4", "18"), ("Tool D", "11-03", "M4", "18"), ("Tool D", "11-04", "M4", "18"), ("Tool D", "11-05", "M4", "18"), ("Tool D", "11-06", "M4", "8"),
                ("Tool E", "11-02", "M5", "16"), ("Tool E", "11-03", "M5", "16"), ("Tool E", "11-04", "M5", "16"), ("Tool E", "11-05", "M5", "16"), ("Tool E", "11-06", "M5", "16"), ("Tool E", "11-07", "M5", "16"), ("Tool E", "11-09", "M5", "4"),
            ]
            for t, d, mc, h in allocs:
                alloc_cell(t, d, mc, h)

            page.click('a[href="/"]')
            set_plan_period(page, 11, 2026)
            page.wait_for_selector("text=330h", timeout=10000)
            page.wait_for_selector("text=2120h", timeout=10000)
            page.wait_for_selector("text=13.47%", timeout=10000)
            time.sleep(0.8)
            shot(page, "04_jobs_330h_13_47pct.png")
            results["calculations"]["Step 4 Dashboard"] = {
                "expected": {"total_h": 2450, "allocated_h": 330, "available_h": 2120, "planned_util_pct": "13.47%"},
                "actual": "2450h / 330h / 2120h / 13.47%",
            }
            results["steps"]["Step 4 - Add 5 Jobs & 330h Allocation (13.47%)"] = "PASS"

            # ---------------- STEP 5: Capacity Checker (Feasible 80h & Shortage) ----------------
            log_step("Step 5 — Demonstrating New Job Capacity Checker (Feasible + Impossible Deadline)...")
            open_route(page, "/capacity-checker")
            page.wait_for_selector("h1:has-text('New Job Capacity Checker')", timeout=10000)
            # First: impossible deadline (80h between Nov 10 and Nov 11 -> max 44h on M1/M2 -> Shortage warning!)
            page.fill('input[placeholder*="Die Block"]', "Shortage Check Part")
            req_inp = page.locator("div.grid input[type='number']").nth(0)
            setup_inp = page.locator("div.grid input[type='number']").nth(1)
            req_inp.fill("80")
            setup_inp.fill("0")
            page.fill('input[placeholder*="Finish"]', "Finish")
            date_inputs = page.locator('input[type="date"]')
            date_inputs.nth(0).fill("2026-11-10")
            date_inputs.nth(1).fill("2026-11-11")
            page.click('button:has-text("Check Capacity & Feasibility")')
            page.wait_for_selector("text=Capacity Shortage", timeout=10000)
            shot(page, "05a_capacity_checker_shortage.png")

            # Now widen deadline (Nov 10 to Nov 14 -> 5 days = 110h on M1/M2 -> Feasible!)
            page.fill('input[placeholder*="Die Block"]', "Checked 80h Die")
            date_inputs.nth(1).fill("2026-11-14")
            page.click('button:has-text("Check Capacity & Feasibility")')
            page.wait_for_selector("text=Feasible:", timeout=10000)
            shot(page, "05b_capacity_checker_feasible.png")
            page.locator('button:has-text("Confirm & Schedule on")').first.click()
            page.wait_for_selector("text=Confirmed and scheduled", timeout=10000)

            page.click('a[href="/"]')
            set_plan_period(page, 11, 2026)
            page.wait_for_selector("text=410h", timeout=10000)  # 330 + 80 = 410h!
            results["steps"]["Step 5 - Capacity Checker (80h Feasible & Shortage Warning)"] = "PASS"

            # ---------------- STEP 6: Production Planning, Filters & Overload Prevention ----------------
            log_step("Step 6 — Testing Capacity filters (Daily/Weekly/Monthly) & Overload prevention on Planning grid...")
            page.click('button:has-text("Daily")')
            time.sleep(0.5)
            page.click('button:has-text("Weekly")')
            time.sleep(0.5)
            page.click('button:has-text("Monthly")')
            time.sleep(0.5)

            page.click('a[href="/planning"]')
            set_plan_period(page, 11, 2026)
            page.wait_for_selector("td:has-text('Tool A')", timeout=10000)
            # Modify Tool A on 11-02 (currently 20h, cap 22h) -> try entering 24h without overload checkbox -> blocked!
            col_1102_m1 = 7 + 1 * 5 + 0  # day 2 (index 1 * 5 + M1 idx 0)
            cell_m1 = page.locator('tbody tr:has(div[title$="— Tool A"]) td').nth(col_1102_m1)
            cell_m1.scroll_into_view_if_needed()
            cell_m1.click()
            page.locator('div.fixed.inset-0 input[type="number"]').fill("24")
            page.click('button:has-text("Save Allocation")')
            page.wait_for_selector("text=Allocation causes overload", timeout=10000)
            shot(page, "06_planning_overload_blocked.png")
            page.click('button:has-text("Cancel")')
            results["steps"]["Step 6 - Production Planning & Overload Prevention"] = "PASS"

            # ---------------- STEP 7: Live Production (Timer, Pause, Resume, Progress, Refresh) ----------------
            log_step("Step 7 — Live Production on M2 (Tool B 50h): Start, Timer, Pause, Resume, +10h, Reload...")
            open_route(page, "/operator")
            page.wait_for_selector("button:has-text('M2')", timeout=10000)
            page.click('button:has-text("M2")')
            page.wait_for_selector("text=JOB-B", timeout=10000)
            page.click('button:has-text("Start Job")')

            timer = page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)
            t0 = timer.inner_text()
            time.sleep(2.2)
            t1 = timer.inner_text()
            assert t0 != t1, f"Live timer did not advance: {t0} -> {t1}"

            # Pause Job safely
            page.click('button:has-text("Pause Job")')
            page.fill('input[placeholder*="Reason for pausing"]', "Tool inspection stop")
            page.check('input[type="checkbox"]')
            page.click('button:has-text("Confirm")')
            page.wait_for_selector("text=Paused Job Awaiting Action", timeout=10000)

            # Resume Job
            page.click('button:has-text("Resume Job")')
            page.check('input[type="checkbox"]')
            page.click('button:has-text("Confirm")')
            page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)

            # Update Completed Hours +10h (simulated shift work -> 10h done / 40h left)
            page.click('button:has-text("Update Completed Hours")')
            page.locator('div.fixed.inset-0 input[type="number"]').fill("10")
            page.click('button:has-text("Confirm")')
            page.wait_for_selector("text=10h", timeout=10000)
            page.wait_for_selector("text=40h", timeout=10000)
            shot(page, "07_live_timer_and_10h_progress.png")

            # Refresh browser -> verify timer and 10h progress persist!
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector("button:has-text('M2')", timeout=10000)
            page.click('button:has-text("M2")')
            t_reload = page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000).inner_text()
            assert not t_reload.startswith("00:00:00"), f"Timer reset after reload: {t_reload}"
            page.wait_for_selector("text=40h", timeout=10000)
            results["steps"]["Step 7 - Live Production, Timer, Pause/Resume & Reload"] = "PASS"

            # ---------------- STEP 8: Mandatory Urgent Job Scenario (50h -> 30h -> 5h URG -> 50h) ----------------
            log_step("Step 8 — Urgent Interruption Scenario (Tool B 30h done/20h rem + 5h Urgent + Resume + Complete -> 55h)...")
            # Advance Tool B by +20h (simulated shift progress) -> 30h completed, 20h remaining!
            page.click('button:has-text("Update Completed Hours")')
            page.locator('div.fixed.inset-0 input[type="number"]').fill("20")
            page.click('button:has-text("Confirm")')
            page.wait_for_selector("text=30h", timeout=10000)
            page.wait_for_selector("text=20h", timeout=10000)

            # Insert Urgent Job via Urgent Modal on /live-overview
            page.goto(f"{base_url}/live-overview", wait_until="domcontentloaded")
            page.wait_for_selector('button:has-text("Insert Urgent Job")', timeout=10000)
            page.click('button:has-text("Insert Urgent Job")')
            urg_modal = page.locator("div.fixed.inset-0")
            m2_val = urg_modal.locator("select").nth(0).locator('option:has-text("M2")').get_attribute("value")
            urg_modal.locator("select").nth(0).select_option(m2_val)
            urg_modal.locator('input[placeholder*="Auto URG"]').fill("URG-DEMO-01")
            urg_modal.locator('input[placeholder*="Urgent Die Insert"]').fill("Urgent Customer Tool")
            urg_modal.locator('input[type="number"]').nth(0).fill("5")
            urg_modal.locator('input[placeholder*="Customer breakdown"]').fill("Critical customer emergency")
            # Ensure Start Urgent Job Immediately is unchecked so operator explicitly starts & observes Step 8 timer
            first_cb = urg_modal.locator('input[type="checkbox"]').first
            if first_cb.is_checked():
                first_cb.uncheck()
            # Safe stop confirmation checkbox (last checkbox before preview/commit)
            urg_modal.locator('input[type="checkbox"]').last.check()
            urg_modal.locator('button:has-text("Preview Schedule Impact")').click()
            page.locator("text=Alternative Compatible Machines").wait_for(timeout=10000)
            shot(page, "08a_urgent_preview.png")
            urg_modal.locator('button:has-text("Commit Urgent Insertion")').click()
            page.wait_for_selector("div.fixed.inset-0", state="detached", timeout=10000)

            # Operator starts & completes Urgent Job (5h) on M2, then resumes & completes Tool B (remaining 20h)
            open_route(page, "/operator")
            page.click('button:has-text("M2")')
            page.wait_for_selector("text=URG-DEMO-01", timeout=10000)
            page.click('button:has-text("Start Job")')
            page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)
            page.click('button:has-text("Complete Job")')
            page.locator('div.fixed.inset-0 input[type="number"]').fill("5")
            page.click('button:has-text("Confirm")')

            # Now paused Tool B appears with exactly 20h remaining!
            page.wait_for_selector("text=JOB-B", timeout=10000)
            page.wait_for_selector("text=20h remaining", timeout=10000)
            page.click('button:has-text("Resume Job")')
            page.check('input[type="checkbox"]')
            page.click('button:has-text("Confirm")')
            page.wait_for_selector('[data-testid="live-session-timer"]', timeout=10000)
            page.click('button:has-text("Complete Job")')
            page.locator('div.fixed.inset-0 input[type="number"]').fill("20")
            page.click('button:has-text("Confirm")')
            shot(page, "08b_urgent_and_original_completed.png")

            # Check Utilization / Jobs page confirms Tool B = 50h, URG-DEMO-01 = 5h (55h combined)
            page.click('a[href="/jobs"]')
            page.wait_for_selector("tr:has-text('JOB-B') >> text=COMPLETED", timeout=10000)
            results["calculations"]["Step 8 Mandatory Urgent"] = {"tool_b_h": 50, "urgent_h": 5, "combined_h": 55}
            results["steps"]["Step 8 - Urgent Interruption (50h + 5h = 55h)"] = "PASS"

            # ---------------- STEP 9: Machine Breakdown (4h -> 18h) & Overlapping Maintenance ----------------
            log_step("Step 9 — Breakdown (4h on M1 -> 18h net) + Overlapping Maintenance (no double count)...")
            open_route(page, "/calendar")
            page.wait_for_selector("h1:has-text('Capacity Calendar')", timeout=10000)
            # Record a 4h Breakdown on M1 and verify the requested 18h remaining capacity.
            page.locator('input[aria-label="Downtime Start"]').fill("2026-11-25T08:00")
            page.locator('input[aria-label="Downtime End"]').fill("2026-11-25T12:00")
            page.locator('select:has(option[value="PLANNED_MAINTENANCE"])').select_option("BREAKDOWN")
            page.fill('input[placeholder*="Maintenance / breakdown reason"]', "Spindle drive breakdown")
            page.click('button:has-text("Schedule Downtime / Breakdown")')
            page.wait_for_selector("text=Spindle drive breakdown", timeout=10000)
            open_route(page, "/machine-capacity")
            set_plan_period(page, 11, 2026)
            nov25_row = page.locator('tbody tr:has-text("2026-11-25")')
            nov25_row.scroll_into_view_if_needed()
            breakdown_row_txt = nov25_row.inner_text()
            assert "4.00" in breakdown_row_txt and "18" in breakdown_row_txt, (
                f"Expected 4.00h breakdown and 18h net capacity, got: {breakdown_row_txt}"
            )
            shot(page, "09a_breakdown_4h_net_18h.png")

            # Schedule overlapping Maintenance on M1 (2026-11-25 10:00..14:00 -> union 08:00..14:00 = 6h, NOT 8h!)
            open_route(page, "/calendar")
            page.locator('input[aria-label="Downtime Start"]').fill("2026-11-25T10:00")
            page.locator('input[aria-label="Downtime End"]').fill("2026-11-25T14:00")
            page.locator('select:has(option[value="PLANNED_MAINTENANCE"])').select_option("PLANNED_MAINTENANCE")
            page.fill('input[placeholder*="Maintenance / breakdown reason"]', "Overlapping PM check")
            page.click('button:has-text("Schedule Downtime / Breakdown")')
            page.wait_for_selector("text=Overlapping PM check", timeout=10000)

            open_route(page, "/machine-capacity")
            set_plan_period(page, 11, 2026)
            nov25_row = page.locator('tbody tr:has-text("2026-11-25")')
            nov25_row.scroll_into_view_if_needed()
            row_txt = nov25_row.inner_text()
            assert "6.00" in row_txt and "16" in row_txt, f"Expected merged 6.00h downtime -> 16h net, got: {row_txt}"
            shot(page, "09_breakdown_and_overlap_union_16h.png")

            # Resolve both downtime entries to verify restoration flow
            open_route(page, "/calendar")
            while page.locator('div:has(h2:has-text("Machine Breakdowns")) button:has-text("Resolve")').count() > 0:
                page.locator('div:has(h2:has-text("Machine Breakdowns")) button:has-text("Resolve")').first.click()
                time.sleep(0.5)
            page.wait_for_selector("text=Resolved", timeout=10000)
            results["calculations"]["Step 9 Overlap Union"] = {
                "gross_h": 22,
                "breakdown_only_net_h": 18,
                "breakdown_plus_overlapping_maintenance_union_h": 6.0,
                "net_after_overlap_h": 16,
            }
            results["steps"]["Step 9 - Breakdown & Maintenance (No Double-Count)"] = "PASS"

            # ---------------- STEP 10: Machine Utilization (Daily/Weekly/Monthly Filters) ----------------
            log_step("Step 10 — Verifying Machine Utilization page & Daily/Weekly/Monthly filters...")
            open_route(page, "/utilization")
            set_plan_period(page, 11, 2026)
            page.wait_for_selector("h1:has-text('Machine & Category Utilization')", timeout=10000)
            page.click('button:has-text("Daily")')
            page.wait_for_selector("text=55h", timeout=10000)  # 55h actual hours completed today from Step 8!
            page.click('button:has-text("Weekly")')
            time.sleep(0.5)
            page.click('button:has-text("Monthly")')
            page.wait_for_selector("text=410h", timeout=10000)  # 410h planned in Nov 2026!
            shot(page, "10_utilization_monthly.png")
            results["steps"]["Step 10 - Machine Utilization (Daily/Weekly/Monthly)"] = "PASS"

            # ---------------- STEP 11: Dynamic Excel & CSV Download + Live Regeneration Compare ----------------
            log_step("Step 11 — Downloading Excel & CSV reports, editing Tool A, verifying auto-regeneration...")
            page.click('a[href="/reports"]')
            set_plan_period(page, 11, 2026)
            page.click('button:has-text("Regenerate Now")')
            time.sleep(1.5)

            with page.expect_download() as dl_xlsx1:
                page.click('button:has-text("Download .xlsx")')
            p_xlsx1 = dl_dir / "v1_Master_Schedule.xlsx"
            dl_xlsx1.value.save_as(str(p_xlsx1))

            with page.expect_download() as dl_csv1:
                page.click('button:has-text("Flattened")')
            p_csv1 = dl_dir / "v1_Monthly_Planning.csv"
            dl_csv1.value.save_as(str(p_csv1))

            wb1 = openpyxl.load_workbook(p_xlsx1, data_only=False)
            assert "Monthly Planning" in wb1.sheetnames
            tool_a_old_req = wb1["Monthly Planning"]["C13"].value  # or locate Tool A row
            for r in range(13, 30):
                if wb1["Monthly Planning"].cell(row=r, column=2).value == "Tool A":
                    tool_a_old_req = wb1["Monthly Planning"].cell(row=r, column=3).value
                    break
            assert float(tool_a_old_req) == 40.0, f"Expected Tool A 40h in XLSX v1, got {tool_a_old_req}"

            # Verify CSV rows
            with open(p_csv1, "r", encoding="utf-8-sig") as f:
                csv_rows1 = list(csv.reader(f))
            assert any("Tool B" in r and "50.00" in r for r in csv_rows1), "Tool B completed 50h missing in CSV"

            # Edit Tool A via Website UI (40h -> 45h) -> verify auto regeneration!
            page.click('a[href="/jobs"]')
            page.locator('tbody tr:has-text("JOB-A") button:has-text("Edit")').click()
            page.locator('div.fixed.inset-0 input[type="number"]').nth(0).fill("45")
            page.click('button:has-text("Save Changes")')
            page.wait_for_selector("tr:has-text('JOB-A') >> text=45", timeout=10000)

            page.click('a[href="/reports"]')
            set_plan_period(page, 11, 2026)
            page.click('button:has-text("Regenerate Now")')
            time.sleep(1.5)
            with page.expect_download() as dl_xlsx2:
                page.click('button:has-text("Download .xlsx")')
            p_xlsx2 = dl_dir / "v2_Master_Schedule.xlsx"
            dl_xlsx2.value.save_as(str(p_xlsx2))
            wb2 = openpyxl.load_workbook(p_xlsx2, data_only=False)
            tool_a_new_req = None
            for r in range(13, 30):
                if wb2["Monthly Planning"].cell(row=r, column=2).value == "Tool A":
                    tool_a_new_req = wb2["Monthly Planning"].cell(row=r, column=3).value
                    break
            assert float(tool_a_new_req) == 45.0, f"Expected updated Tool A 45h in XLSX v2, got {tool_a_new_req}"
            shot(page, "11_reports_downloads_verified.png")
            results["downloads"] = {"v1_tool_a_req": tool_a_old_req, "v2_tool_a_req": tool_a_new_req, "xlsx_path": str(p_xlsx2), "csv_path": str(p_csv1)}
            results["steps"]["Step 11 - Dynamic Excel & CSV Reports"] = "PASS"

            # ---------------- STEP 12: Two Visible Side-by-Side Browsers + Live SSE Sync + RBAC ----------------
            log_step("Step 12 — Opening second side-by-side Chromium session (Operator) & verifying live SSE + RBAC...")
            browser2 = pw.chromium.launch(
                executable_path=CHROME_PATH,
                headless=False,
                slow_mo=600,
                args=["--window-position=660,10", "--window-size=640,840"],
            )
            ctx2 = browser2.new_context(viewport={"width": 620, "height": 780})
            page2 = ctx2.new_page()
            page2.goto(f"{base_url}/login", wait_until="domcontentloaded")
            page2.fill('input[placeholder*="admin"]', "operator")
            page2.fill('input[type="password"]', "Operator@12345")
            page2.click('button[type="submit"]')
            page2.wait_for_selector("text=Machine Capacity & Utilization Dashboard", timeout=15000)

            # Verify identical 5-page sidebar navigation, open Tool Jobs on Browser 2 (disabled Create button), and create a job in Browser 1
            assert page2.locator("aside nav a").count() == 5, "Operator main nav count != 5"
            assert page2.locator('aside a[href="/settings"]').count() == 1, "Operator missing Settings link"
            page2.click('a[href="/jobs"]')
            page2.wait_for_selector("text=JOB-A", timeout=10000)
            assert page2.locator('button:has-text("Create Tool Job")').is_disabled(), "Operator Create Job button should be disabled"

            page.click('a[href="/jobs"]')
            page.click('button:has-text("Create Tool Job")')
            page.fill('input[placeholder="JOB-2026-011"]', "SYNC-99")
            page.fill('input[placeholder*="Lower tool"]', "SSE Sync Bracket")
            page.click('button:has-text("Create Job")')

            # Browser 2 updates automatically via SSE WITHOUT page refresh!
            page2.wait_for_selector("text=SSE Sync Bracket", timeout=15000)
            shot(page, "12a_browser1_admin_jobs.png")
            shot(page2, "12b_browser2_operator_sse_sync.png")

            # Verify Operator RBAC still blocks admin mutations at API level (403 Forbidden)
            op_rbac_code = page2.evaluate(
                """async () => {
                    const r = await fetch('/api/v1/machines', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        credentials: 'include',
                        body: JSON.stringify({machine_code: 'HACK', machine_name: 'Unauth', category_name: 'General'})
                    });
                    return r.status;
                }"""
            )
            assert op_rbac_code == 403, f"Expected 403 for operator creating machine, got {op_rbac_code}"
            results["steps"]["Step 12 - Two Side-by-Side Browsers, SSE Sync & RBAC"] = "PASS"

            # ---------------- STEP 13: Visit Every Page & Responsive Mobile Check ----------------
            log_step("Step 13 — Visiting all 5 main sections, sub-tabs & mobile viewport...")
            for route in all_routes:
                open_route(page, route)
                time.sleep(0.35)
                body_len = len(page.locator("main").inner_text().strip())
                assert body_len > 20, f"Blank page on {route}"
            # Quick mobile viewport check
            page.set_viewport_size({"width": 390, "height": 844})
            open_route(page, "/")
            time.sleep(0.5)
            shot(page, "13_mobile_capacity_dashboard.png")
            page.set_viewport_size({"width": 1240, "height": 820})
            results["steps"]["Step 13 - All Pages, Sub-Tabs & Mobile Responsiveness"] = "PASS"

            # ---------------- STEP 14: Persistence, Logout/Login, Session Reopen, Backend Restart ----------------
            log_step("Step 14 — Logout/Login, Close/Reopen Browser 2, Restart Backend & Verify SSE Reconnect...")
            page.click('button[title="Logout"]')
            page.wait_for_url(f"{base_url}/login", timeout=10000)
            page.fill('input[placeholder*="admin"]', "admin")
            page.fill('input[type="password"]', "Admin@12345")
            page.click('button[type="submit"]')
            page.wait_for_selector("text=Machine Capacity & Utilization Dashboard", timeout=15000)

            ctx2.close()
            browser2.close()
            browser2 = pw.chromium.launch(executable_path=CHROME_PATH, headless=False, slow_mo=500)
            ctx2 = browser2.new_context(viewport={"width": 640, "height": 800})
            page2 = ctx2.new_page()
            page2.goto(f"{base_url}/login", wait_until="domcontentloaded")
            page2.fill('input[placeholder*="admin"]', "planner")
            page2.fill('input[type="password"]', "Planner@12345")
            page2.click('button[type="submit"]')
            page2.wait_for_selector("text=SSE Sync Bracket", timeout=15000) if "/jobs" in page2.url else page2.wait_for_selector("text=Machine Capacity & Utilization Dashboard", timeout=15000)
            ctx2.close()
            browser2.close()

            log_step("Restarting backend server & report worker cleanly...")
            stop_proc(be_proc)
            be_proc = start_backend(env, be_port, be_log)
            page.reload(wait_until="domcontentloaded")
            set_plan_period(page, 11, 2026)
            page.wait_for_selector('span:text-is("Connected")', timeout=20000)
            page.wait_for_selector("text=2450h", timeout=15000)  # Gross preserved
            page.wait_for_selector("text=2444h", timeout=15000)  # Net after 6h merged downtime preserved!
            shot(page, "14_final_dashboard_after_restart.png")
            results["steps"]["Step 14 - Persistence, Recovery & Backend Restart"] = "PASS"

            assert len(console_errors) == 0, f"Browser JS errors: {console_errors}"
            assert len(server_5xx) == 0, f"HTTP 5xx errors: {server_5xx}"

            ctx1.close()
            browser1.close()
            log_step("Live visible demonstration completed with 0 errors!")
    finally:
        stop_proc(fe_proc)
        stop_proc(be_proc)

    results["video_files"] = [str(p) for p in video_dir.glob("*.webm")]
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    log_step(f"Saved results JSON to {summary_path}")


if __name__ == "__main__":
    main()
