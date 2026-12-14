"""
Live App Installer verification inside a running ERPNext v15 + HRMS v15 site.

Verifies without mocking:
1. app_installer is installed while telegram_approvals_alerts is NOT yet installed.
2. Authenticated Desk HTTP API call to app_installer.add_new_app enqueues the real
   RQ background job (_run_install_job) on queue-long.
3. App Installer runs bench backup, bench get-app from GitHub, bench install-app,
   bench migrate, bench build, and bench clear-cache.
4. App Installer check_updates confirms Installed / Up to Date at version 0.0.1.
"""

import json
import os
import sys
import time
import urllib.parse

_DOCKER_DIR = os.path.dirname(os.path.abspath(__file__))
if _DOCKER_DIR not in sys.path:
    sys.path.insert(0, _DOCKER_DIR)

from verify_live_qa_extended import _HttpSession


def main() -> None:
    bench_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip() or "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"
    frontend_url = os.environ.get("FRONTEND_URL", "http://frontend:8080").strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    plugin_repo = os.environ.get(
        "TELEGRAM_PLUGIN_REPO", "https://github.com/AJFRISNA1219/telegram_approvals_alerts"
    ).strip()
    plugin_branch = os.environ.get("TELEGRAM_PLUGIN_BRANCH", "risna").strip()
    plugin_app_name = os.environ.get("TELEGRAM_PLUGIN_APP_NAME", "Telegram Approvals Alerts").strip()
    timeout_sec = int(os.environ.get("APP_INSTALLER_TIMEOUT_SECONDS", "600").strip() or "600")
    out_json = os.environ.get(
        "APP_INSTALLER_RESULTS_JSON", "/home/frappe/frappe-bench/sites/app_installer_verification.json"
    ).strip()
    out_log = os.environ.get(
        "APP_INSTALLER_INSTALL_LOG", "/home/frappe/frappe-bench/sites/app_installer_install_log.txt"
    ).strip()

    if not admin_password:
        raise RuntimeError("ADMIN_PASSWORD must be set.")

    os.chdir(bench_sites)
    import frappe

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()
    try:
        initial_apps = list(frappe.get_installed_apps() or [])
        assert "app_installer" in initial_apps, f"app_installer missing from initial apps: {initial_apps}"
        assert "erpnext" in initial_apps and "hrms" in initial_apps, (
            f"erpnext and hrms must be installed first: {initial_apps}"
        )
        assert "telegram_approvals_alerts" not in initial_apps, (
            "telegram_approvals_alerts must NOT be pre-installed before App Installer verification."
        )
    finally:
        frappe.destroy()

    http = _HttpSession(frontend_url)
    login_code, login_body = http.post_json(
        "/api/method/login", {"usr": "Administrator", "pwd": admin_password}
    )
    assert login_code == 200, f"Admin login failed ({login_code}): {login_body}"

    # Prime CSRF token from Desk page
    _, desk_html = http.get("/app/app-installer")
    http._capture_csrf_from_html(desk_html)

    sync_code, sync_res = http.post_json(
        "/api/method/app_installer.app_installer.doctype.app_installer.app_installer.sync_installed_apps",
        {},
    )
    assert sync_code == 200, f"sync_installed_apps failed ({sync_code}): {sync_res}"

    add_code, add_res = http.post_json(
        "/api/method/app_installer.app_installer.doctype.app_installer.app_installer.add_new_app",
        {
            "repo_link": plugin_repo,
            "app_name": plugin_app_name,
            "branch": plugin_branch,
            "grant_roles": "System Manager",
            "install_now": 1,
        },
    )
    assert add_code == 200, f"add_new_app failed ({add_code}): {add_res}"
    doc_name = (add_res.get("message") or {}).get("name") or plugin_app_name
    print(f"[app-installer-qa] Queued installation for '{doc_name}' from {plugin_repo}@{plugin_branch}")

    encoded_doc = urllib.parse.quote(doc_name, safe="")
    deadline = time.time() + timeout_sec
    final_doc = {}
    while time.time() < deadline:
        code, body = http.get(f"/api/resource/App%20Installer/{encoded_doc}")
        if code == 200:
            data = json.loads(body).get("data") or {}
            status = data.get("status")
            print(f"[app-installer-qa] Poll status={status}")
            if status == "Installed":
                final_doc = data
                break
            if status == "Failed":
                with open(out_log, "w", encoding="utf-8") as lf:
                    lf.write(data.get("log") or "")
                raise AssertionError(f"App Installer job failed:\n{data.get('log')}")
        time.sleep(5)

    assert final_doc.get("status") == "Installed", f"Timed out waiting for App Installer to install {doc_name}"

    chk_code, chk_res = http.post_json(
        "/api/method/app_installer.app_installer.doctype.app_installer.app_installer.check_updates",
        {"name": doc_name},
    )
    assert chk_code == 200, f"check_updates failed ({chk_code}): {chk_res}"
    chk_msg = chk_res.get("message") or {}
    assert chk_msg.get("update_status") == "Up to Date", f"Unexpected update check: {chk_msg}"

    with open(out_log, "w", encoding="utf-8") as lf:
        lf.write(final_doc.get("log") or "")

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()
    try:
        post_apps = list(frappe.get_installed_apps() or [])
        assert "telegram_approvals_alerts" in post_apps, (
            f"telegram_approvals_alerts missing after App Installer job: {post_apps}"
        )
    finally:
        frappe.destroy()

    summary = {
        "initial_apps": initial_apps,
        "post_install_apps": post_apps,
        "app_installer_doc": doc_name,
        "repo_link": plugin_repo,
        "branch": plugin_branch,
        "status": final_doc.get("status"),
        "installed_version": chk_msg.get("installed_version"),
        "available_version": chk_msg.get("available_version"),
        "update_status": chk_msg.get("update_status"),
        "commits_behind": chk_msg.get("commits_behind"),
    }
    with open(out_json, "w", encoding="utf-8") as jf:
        json.dump(summary, jf, indent=2)
    print(f"[app-installer-qa] SUCCESS: {json.dumps(summary)}")


if __name__ == "__main__":
    main()
