import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_URL = os.environ.get("MACHINAIQ_BASE_URL", "http://127.0.0.1:5174")
ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "storage" / "test-artifacts" / "playwright"
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)


def screenshot(page, name: str) -> None:
    page.screenshot(path=str(ARTIFACT_DIR / f"{name}.png"), full_page=True)


def main() -> int:
    console_errors = []
    failed_requests = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        operator_context = browser.new_context(viewport={"width": 1366, "height": 768})
        manager_context = browser.new_context(viewport={"width": 1920, "height": 1080})
        operator = operator_context.new_page()
        manager = manager_context.new_page()

        for page in (operator, manager):
            page.on("console", lambda msg, p=page: console_errors.append(f"{p.url}: {msg.text}") if msg.type == "error" else None)
            page.on("requestfailed", lambda req, p=page: failed_requests.append(f"{p.url}: {req.url} ({req.failure})"))

        operator.goto(BASE_URL, wait_until="networkidle")
        screenshot(operator, "01-login")
        operator.get_by_label("Username or Employee ID").fill("operator_test")
        operator.get_by_label("Password").fill("OperatorPass123!")
        operator.get_by_role("button", name="Sign In").click()
        operator.wait_for_url("**/", timeout=15000)
        screenshot(operator, "02-dashboard-login")

        manager.goto(BASE_URL, wait_until="networkidle")
        manager.get_by_label("Username or Employee ID").fill("planner_test")
        manager.get_by_label("Password").fill("PlannerPass123!")
        manager.get_by_role("button", name="Sign In").click()
        manager.wait_for_url("**/", timeout=15000)
        screenshot(manager, "03-manager-dashboard")

        operator.goto(f"{BASE_URL}/operator", wait_until="networkidle")
        operator.wait_for_timeout(1500)
        screenshot(operator, "04-operator-workspace")
        operator_heading = operator.get_by_text("Shop-Floor Operator Workspace")
        if operator_heading.count() == 0:
            raise RuntimeError("Operator Workspace heading was not rendered")

        m2_selector = operator.locator("button").filter(has_text="M2")
        if m2_selector.count() == 0:
            raise RuntimeError("M2 machine selector was not rendered")
        m2_selector.first.click()
        operator.wait_for_timeout(500)

        start_button = operator.get_by_role("button", name="Start Job")
        if start_button.count() == 0:
            raise RuntimeError("Start Job button was not rendered")
        start_button.click()
        operator.wait_for_timeout(7000)
        if operator.get_by_test_id("live-session-timer").count() == 0:
            raise RuntimeError("Live timer was not rendered after starting the job")
        screenshot(operator, "09-running-timer")

        manager.goto(f"{BASE_URL}/", wait_until="networkidle")
        manager.wait_for_timeout(1000)
        if manager.get_by_text("E2E-B-50", exact=False).count() == 0:
            raise RuntimeError("Manager dashboard did not receive the running-job update")
        screenshot(manager, "10-manager-running-update")

        operator.reload(wait_until="networkidle")
        operator.wait_for_timeout(1000)
        if operator.get_by_test_id("live-session-timer").count() == 0:
            raise RuntimeError("Live timer did not recover after operator-page refresh")

        operator.get_by_role("button", name="Pause Job").click()
        operator.get_by_placeholder("Reason for pausing...").fill("E2E safe-stop verification")
        operator.get_by_text("I confirm the machining operation has reached a safe stopping point").click()
        operator.get_by_role("button", name="Confirm").click()
        operator.wait_for_timeout(7000)
        screenshot(operator, "11-paused-job")
        operator.reload(wait_until="networkidle")
        operator.wait_for_timeout(1000)

        resume_button = operator.get_by_role("button", name="Resume Job")
        if resume_button.count() == 0:
            raise RuntimeError("Resume Job button was not rendered after pause")
        resume_button.click()
        operator.get_by_text("I confirm tool setup is verified and machine is ready to resume").click()
        operator.get_by_role("button", name="Confirm").click()
        operator.wait_for_timeout(1200)
        screenshot(operator, "12-resumed-job")

        manager.goto(f"{BASE_URL}/machines", wait_until="networkidle")
        screenshot(manager, "05-machine-management")
        manager.goto(f"{BASE_URL}/jobs", wait_until="networkidle")
        screenshot(manager, "06-job-management")
        manager.goto(f"{BASE_URL}/planning", wait_until="networkidle")
        screenshot(manager, "07-production-planning")
        manager.goto(f"{BASE_URL}/schedule", wait_until="networkidle")
        screenshot(manager, "08-gantt-schedule")

        browser.close()

    if console_errors:
        (ARTIFACT_DIR / "browser-console-errors.log").write_text("\n".join(console_errors), encoding="utf-8")
    if failed_requests:
        (ARTIFACT_DIR / "failed-network-requests.log").write_text("\n".join(failed_requests), encoding="utf-8")

    print(f"Playwright login and page verification completed. Screenshots: {ARTIFACT_DIR}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Playwright verification failed: {exc}", file=sys.stderr)
        raise
