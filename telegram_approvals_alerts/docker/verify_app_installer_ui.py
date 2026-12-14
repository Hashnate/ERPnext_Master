"""
Real ERPNext Desk UI E2E verification for App Installer + telegram_approvals_alerts.

Executes inside headless Chromium via Playwright against a live ERPNext stack:
- `--phase install`: Logs into ERPNext Desk, opens `/app/app-installer`, clicks
  `Sync Installed Apps`, opens `Add New App` dialog, enters the Telegram plugin
  GitHub repository and branch, clicks `Add & Install`, and verifies queueing.
- `--phase verify`: After multi-container restart, opens the `App Installer`
  record in Desk, clicks `Check Update`, verifies `Installed` + `Up to Date`,
  verifies the `Telegram Approvals Alerts` workspace and shortcuts load cleanly.
- `--phase post_qa`: Captures Desk screenshots of `Telegram Settings`,
  `Telegram Log`, and Mailpit inbox after live QA verification.
"""

import argparse
import json
import os
import shutil
import urllib.parse


def _launch_browser(playwright):
    chrome_path = (
        shutil.which("google-chrome")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    kwargs = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
    }
    if chrome_path:
        kwargs["executable_path"] = chrome_path
    return playwright.chromium.launch(**kwargs)


def _login_desk(page, base_url: str, admin_password: str) -> None:
    page.goto(f"{base_url}/login", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector("#login_email", timeout=30000)
    page.fill("#login_email", "Administrator")
    page.fill("#login_password", admin_password)
    page.click("button.btn-login")
    page.wait_for_url(lambda u: "/login" not in u, timeout=45000)
    page.wait_for_load_state("networkidle", timeout=45000)


def _shot(page, out_dir: str, filename: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, filename)
    page.screenshot(path=path, full_page=True)
    print(f"[ui-qa] Saved screenshot: {path}")
    return path


def run_install_phase(page, base_url: str, admin_password: str, repo_link: str, app_name: str, branch: str, grant_roles: str, out_dir: str) -> None:
    _login_desk(page, base_url, admin_password)
    page.goto(f"{base_url}/app/app-installer", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector('button:has-text("Add New App")', timeout=45000)
    page.wait_for_load_state("networkidle", timeout=30000)

    sync_btn = page.locator('button:has-text("Sync Installed Apps")')
    if sync_btn.count() > 0:
        with page.expect_response(
            lambda r: "sync_installed_apps" in r.url and r.request.method == "POST",
            timeout=45000,
        ) as sync_resp_info:
            sync_btn.first.click()
        assert sync_resp_info.value.status == 200, f"Sync Installed Apps failed: {sync_resp_info.value.status}"
        page.locator(".list-row-container").first.wait_for(state="visible", timeout=15000)

    _shot(page, out_dir, "01_app_installer_list_before.png")

    page.locator('button:has-text("Add New App")').first.click()
    modal = page.locator("div.modal.show").last
    modal.wait_for(state="visible", timeout=20000)

    repo_input = modal.locator('[data-fieldname="repo_link"] input')
    repo_input.fill(repo_link)
    repo_input.press("Tab")
    page.wait_for_timeout(500)

    app_input = modal.locator('[data-fieldname="app_name"] input')
    app_input.fill(app_name)
    app_input.press("Tab")
    assert app_input.input_value() == app_name, f"Expected app_name '{app_name}', got '{app_input.input_value()}'"

    branch_input = modal.locator('[data-fieldname="branch"] input')
    branch_input.fill(branch)

    roles_input = modal.locator('[data-fieldname="grant_roles"] textarea, [data-fieldname="grant_roles"] input').first
    roles_input.fill(grant_roles)

    install_chk = modal.locator('input.input-with-feedback[data-fieldname="install_now"]')
    if not install_chk.is_checked():
        install_chk.check()

    _shot(page, out_dir, "02_add_new_app_modal.png")

    with page.expect_response(
        lambda r: "add_new_app" in r.url and r.request.method == "POST",
        timeout=45000,
    ) as add_resp_info:
        modal.locator('button.btn-primary:has-text("Add & Install")').click()

    add_resp = add_resp_info.value
    assert add_resp.status == 200, f"add_new_app HTTP {add_resp.status}: {add_resp.text()}"
    payload = add_resp.json().get("message") or {}
    assert payload.get("status") in ("Installing", "Installed"), f"Unexpected add_new_app payload: {payload}"
    print(f"[ui-qa] Desk UI add_new_app queued: {json.dumps(payload)}")

    page.wait_for_timeout(2000)
    _shot(page, out_dir, "03_app_installer_queued.png")


def run_verify_phase(page, base_url: str, admin_password: str, app_name: str, out_dir: str) -> None:
    _login_desk(page, base_url, admin_password)
    encoded_name = urllib.parse.quote(app_name, safe="")
    page.goto(f"{base_url}/app/app-installer/{encoded_name}", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector('button:has-text("Check Update")', timeout=45000)
    page.wait_for_load_state("networkidle", timeout=30000)

    with page.expect_response(
        lambda r: "check_updates" in r.url and r.request.method == "POST",
        timeout=45000,
    ) as chk_resp_info:
        page.locator('button:has-text("Check Update")').first.click()

    chk_resp = chk_resp_info.value
    assert chk_resp.status == 200, f"check_updates HTTP {chk_resp.status}: {chk_resp.text()}"
    chk_msg = chk_resp.json().get("message") or {}
    assert chk_msg.get("update_status") == "Up to Date", f"Unexpected Check Update response: {chk_msg}"
    print(f"[ui-qa] Desk UI Check Update verified: {json.dumps(chk_msg)}")

    page.wait_for_timeout(1500)
    body_text = page.inner_text("body")
    assert "Installed" in body_text, "Installed status not visible on App Installer record"
    assert "0.0.1" in body_text, "Installed version 0.0.1 not visible on App Installer record"
    _shot(page, out_dir, "04_app_installer_installed_record.png")

    page.goto(f"{base_url}/app/app-installer", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector('button:has-text("Add New App")', timeout=45000)
    page.wait_for_load_state("networkidle", timeout=30000)
    assert app_name in page.inner_text("body"), f"'{app_name}' not visible in App Installer List View"
    _shot(page, out_dir, "05_app_installer_list_after.png")

    page.goto(f"{base_url}/app/telegram-approvals-alerts", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector('text="Telegram Settings"', timeout=45000)
    page.wait_for_load_state("networkidle", timeout=30000)
    ws_text = page.inner_text("body")
    for expected in ("Telegram Settings", "Telegram User Mapping", "Telegram Log"):
        assert expected in ws_text, f"Workspace missing '{expected}'"
    assert "Page Missing" not in ws_text and "Not Found" not in ws_text, "Workspace showed error state"
    _shot(page, out_dir, "06_telegram_workspace.png")
    print("[ui-qa] Desk UI verification of App Installer & Telegram Approvals Alerts workspace succeeded.")


def run_post_qa_phase(page, base_url: str, mailpit_url: str, admin_password: str, out_dir: str) -> None:
    _login_desk(page, base_url, admin_password)

    page.goto(f"{base_url}/app/telegram-settings", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector('[data-fieldname="enabled"]', timeout=45000)
    page.wait_for_load_state("networkidle", timeout=30000)
    _shot(page, out_dir, "07_telegram_settings.png")

    page.goto(f"{base_url}/app/telegram-log", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector(".list-row-container, .frappe-list", timeout=45000)
    page.wait_for_load_state("networkidle", timeout=30000)
    _shot(page, out_dir, "08_telegram_log.png")

    page.goto(mailpit_url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_load_state("networkidle", timeout=30000)
    _shot(page, out_dir, "09_mailpit_inbox.png")


def main() -> None:
    parser = argparse.ArgumentParser(description="Playwright Desk UI test for App Installer")
    parser.add_argument("--phase", choices=("install", "verify", "post_qa"), required=True)
    args = parser.parse_args()

    base_url = os.environ.get("ERPNEXT_URL", "http://127.0.0.1:8080").strip().rstrip("/")
    mailpit_url = os.environ.get("MAILPIT_UI_URL", "http://127.0.0.1:8025").strip().rstrip("/")
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    if not admin_password:
        raise RuntimeError("ADMIN_PASSWORD must be set.")

    repo_link = os.environ.get(
        "TELEGRAM_PLUGIN_REPO", "https://github.com/AJFRISNA1219/telegram_approvals_alerts"
    ).strip()
    app_name = os.environ.get("TELEGRAM_PLUGIN_APP_NAME", "Telegram Approvals Alerts").strip()
    branch = os.environ.get("TELEGRAM_PLUGIN_BRANCH", "risna").strip()
    grant_roles = os.environ.get("TELEGRAM_PLUGIN_ROLES", "System Manager").strip()
    out_dir = os.environ.get("UI_SCREENSHOT_DIR", "./qa-artifacts/live/screenshots").strip()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = _launch_browser(p)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        try:
            if args.phase == "install":
                run_install_phase(page, base_url, admin_password, repo_link, app_name, branch, grant_roles, out_dir)
            elif args.phase == "verify":
                run_verify_phase(page, base_url, admin_password, app_name, out_dir)
            elif args.phase == "post_qa":
                run_post_qa_phase(page, base_url, mailpit_url, admin_password, out_dir)
        except Exception:
            try:
                _shot(page, out_dir, f"error_{args.phase}.png")
            except Exception:
                pass
            raise
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
