"""
Live App Installer verification inside a running ERPNext v15 + HRMS v15 site.

Supports phased execution for multi-container Docker environments where
already-running Python processes (Gunicorn / RQ workers / scheduler) must be
restarted after `pip install -e` adds a newly installed app package:

- `--phase wait`: Poll MariaDB `tabApp Installer` directly while `queue-long`
  executes `_run_install_job`, avoiding false timeouts when un-restarted web
  workers return HTTP 500 `ModuleNotFoundError` mid-transition.
- `--phase verify`: Run AFTER restarting `backend`, `queue-short`, `queue-long`,
  `scheduler`, and `websocket` to verify Python package importability,
  `frappe.get_installed_apps()`, `App Installer` `check_updates` (`Up to Date`),
  custom DocTypes, and Workspace registration.
- `--phase all`: Trigger via authenticated Desk HTTP API, wait via MariaDB, and
  verify (for single-process benches or callers handling reload externally).
"""

import argparse
import importlib
import json
import os
import sys
import time
import urllib.parse

_DOCKER_DIR = os.path.dirname(os.path.abspath(__file__))
if _DOCKER_DIR not in sys.path:
    sys.path.insert(0, _DOCKER_DIR)


def _read_json_file(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _query_app_installer_row(bench_sites: str, site_name: str, doc_name: str) -> dict | None:
    """Read App Installer status directly from MariaDB without loading Frappe app map."""
    import pymysql

    common_cfg = _read_json_file(os.path.join(bench_sites, "common_site_config.json"))
    site_cfg = _read_json_file(os.path.join(bench_sites, site_name, "site_config.json"))
    db_name = site_cfg.get("db_name")
    db_password = site_cfg.get("db_password")
    if not db_name or not db_password:
        raise RuntimeError(f"Missing db_name/db_password in {site_name}/site_config.json")

    db_user = site_cfg.get("db_user") or db_name
    db_host = site_cfg.get("db_host") or common_cfg.get("db_host") or "mariadb"
    db_port = int(site_cfg.get("db_port") or common_cfg.get("db_port") or 3306)

    conn = pymysql.connect(
        host=db_host,
        port=db_port,
        user=db_user,
        password=db_password,
        database=db_name,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT name, app_name, repo_link, branch, status,
                       installed_version, available_version, update_status, log
                FROM `tabApp Installer`
                WHERE name = %s
                LIMIT 1
                """,
                (doc_name,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def wait_for_app_installer_job(
    bench_sites: str,
    site_name: str,
    doc_name: str,
    timeout_sec: int,
    out_log: str,
) -> dict:
    """Wait until `tabApp Installer` transitions out of `Installing` into `Installed`."""
    deadline = time.time() + timeout_sec
    last_status = None
    last_row: dict = {}

    while time.time() < deadline:
        row = _query_app_installer_row(bench_sites, site_name, doc_name)
        if row:
            last_row = row
            status = row.get("status")
            if status != last_status:
                print(f"[app-installer-qa] DB status={status}")
                last_status = status
            if status == "Installed":
                with open(out_log, "w", encoding="utf-8") as lf:
                    lf.write(row.get("log") or "")
                return row
            if status == "Failed":
                with open(out_log, "w", encoding="utf-8") as lf:
                    lf.write(row.get("log") or "")
                raise AssertionError(f"App Installer job failed:\n{row.get('log')}")
        time.sleep(3)

    if last_row:
        with open(out_log, "w", encoding="utf-8") as lf:
            lf.write(last_row.get("log") or "")
    raise AssertionError(
        f"Timed out waiting {timeout_sec}s for App Installer to install '{doc_name}' "
        f"(last status={last_status})"
    )


def verify_post_restart(
    bench_sites: str,
    site_name: str,
    frontend_url: str,
    admin_password: str,
    plugin_repo: str,
    plugin_branch: str,
    doc_name: str,
    out_json: str,
    out_log: str,
) -> dict:
    """Verify plugin import, site registration, Desk API, and App Installer update check."""
    from verify_live_qa_extended import _HttpSession

    mod = importlib.import_module("telegram_approvals_alerts")
    mod_version = getattr(mod, "__version__", "")
    print(f"[app-installer-qa] Imported telegram_approvals_alerts v{mod_version} from {mod.__file__}")

    os.chdir(bench_sites)
    import frappe

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()
    try:
        installed_apps = list(frappe.get_installed_apps() or [])
        assert "app_installer" in installed_apps, f"app_installer missing: {installed_apps}"
        assert "telegram_approvals_alerts" in installed_apps, (
            f"telegram_approvals_alerts missing after App Installer job: {installed_apps}"
        )
        for dt in ("Telegram Settings", "Telegram User Mapping", "Telegram Log"):
            assert frappe.db.exists("DocType", dt), f"DocType missing after install: {dt}"
        assert frappe.db.exists("Workspace", "Telegram Approvals Alerts"), (
            "Telegram Approvals Alerts Workspace missing after install"
        )
        installed_app_rows = []
        if frappe.db.exists("DocType", "Installed Application"):
            installed_app_rows = frappe.get_all(
                "Installed Application",
                fields=["app_name", "app_version", "git_branch"],
                order_by="idx asc",
            )
            assert any(r.get("app_name") == "telegram_approvals_alerts" for r in installed_app_rows), (
                f"telegram_approvals_alerts missing from Installed Applications table: {installed_app_rows}"
            )
        doctype_details = {
            dt: {
                "module": frappe.db.get_value("DocType", dt, "module"),
                "issingle": frappe.db.get_value("DocType", dt, "issingle"),
            }
            for dt in ("Telegram Settings", "Telegram User Mapping", "Telegram Log")
        }
        ai_doc = frappe.get_doc("App Installer", doc_name)
        ai_status = ai_doc.status
        ai_log = ai_doc.log or ""
    finally:
        frappe.destroy()

    assert ai_status == "Installed", f"Expected App Installer status Installed, got {ai_status}"

    http = _HttpSession(frontend_url)
    login_code, login_body = http.post_json(
        "/api/method/login", {"usr": "Administrator", "pwd": admin_password}
    )
    assert login_code == 200, f"Admin login failed ({login_code}): {login_body}"

    _, desk_html = http.get("/app/app-installer")
    http._capture_csrf_from_html(desk_html)

    chk_code, chk_res = http.post_json(
        "/api/method/app_installer.app_installer.doctype.app_installer.app_installer.check_updates",
        {"name": doc_name},
    )
    assert chk_code == 200, f"check_updates failed ({chk_code}): {chk_res}"
    chk_msg = chk_res.get("message") or {}
    assert chk_msg.get("update_status") == "Up to Date", f"Unexpected update check: {chk_msg}"

    with open(out_log, "w", encoding="utf-8") as lf:
        lf.write(ai_log)

    initial_apps_raw = os.environ.get("INITIAL_APPS", "").strip()
    initial_apps = [a.strip() for a in initial_apps_raw.split(",") if a.strip()] if initial_apps_raw else []
    summary = {
        "initial_apps": initial_apps,
        "post_install_apps": installed_apps,
        "installed_applications_table": installed_app_rows,
        "doctype_details": doctype_details,
        "app_installer_doc": doc_name,
        "repo_link": plugin_repo,
        "branch": plugin_branch,
        "status": ai_status,
        "installed_version": chk_msg.get("installed_version") or mod_version,
        "available_version": chk_msg.get("available_version") or mod_version,
        "update_status": chk_msg.get("update_status"),
        "commits_behind": chk_msg.get("commits_behind"),
        "module_file": mod.__file__,
    }
    with open(out_json, "w", encoding="utf-8") as jf:
        json.dump(summary, jf, indent=2)
    print(f"[app-installer-qa] SUCCESS: {json.dumps(summary)}")
    return summary


def trigger_via_http(
    bench_sites: str,
    site_name: str,
    frontend_url: str,
    admin_password: str,
    plugin_repo: str,
    plugin_branch: str,
    plugin_app_name: str,
) -> tuple[list[str], str]:
    """Verify pre-install state and queue installation via authenticated App Installer API."""
    from verify_live_qa_extended import _HttpSession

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
    return initial_apps, doc_name


def main() -> None:
    parser = argparse.ArgumentParser(description="Live App Installer verification helper")
    parser.add_argument(
        "--phase",
        choices=("all", "wait", "verify"),
        default="all",
        help="Execution phase: 'wait' (DB poll), 'verify' (post-restart checks), or 'all'",
    )
    args = parser.parse_args()

    bench_sites = (
        os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip()
        or "/home/frappe/frappe-bench/sites"
    )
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

    if args.phase == "wait":
        row = wait_for_app_installer_job(
            bench_sites, site_name, plugin_app_name, timeout_sec, out_log
        )
        print(
            f"[app-installer-qa] Install job completed: name={row.get('name')}, "
            f"status={row.get('status')}, installed_version={row.get('installed_version')}"
        )
        return

    if not admin_password:
        raise RuntimeError("ADMIN_PASSWORD must be set.")

    if args.phase == "verify":
        verify_post_restart(
            bench_sites=bench_sites,
            site_name=site_name,
            frontend_url=frontend_url,
            admin_password=admin_password,
            plugin_repo=plugin_repo,
            plugin_branch=plugin_branch,
            doc_name=plugin_app_name,
            out_json=out_json,
            out_log=out_log,
        )
        return

    initial_apps, doc_name = trigger_via_http(
        bench_sites=bench_sites,
        site_name=site_name,
        frontend_url=frontend_url,
        admin_password=admin_password,
        plugin_repo=plugin_repo,
        plugin_branch=plugin_branch,
        plugin_app_name=plugin_app_name,
    )
    wait_for_app_installer_job(bench_sites, site_name, doc_name, timeout_sec, out_log)
    summary = verify_post_restart(
        bench_sites=bench_sites,
        site_name=site_name,
        frontend_url=frontend_url,
        admin_password=admin_password,
        plugin_repo=plugin_repo,
        plugin_branch=plugin_branch,
        doc_name=doc_name,
        out_json=out_json,
        out_log=out_log,
    )
    summary["initial_apps"] = initial_apps
    with open(out_json, "w", encoding="utf-8") as jf:
        json.dump(summary, jf, indent=2)


if __name__ == "__main__":
    main()
