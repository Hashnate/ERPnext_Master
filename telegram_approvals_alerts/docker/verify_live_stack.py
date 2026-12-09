"""
Live end-to-end verification script for the Docker Compose ERPNext + HRMS +
telegram_approvals_alerts stack in Mock Telegram Mode.

Runs inside the `backend` container and exercises:
- Installed apps & required custom DocTypes
- Website health (/api/method/ping, /login) via `frontend` Nginx
- Mock Telegram Mode status API
- Purchase Order approval & rejection roundtrips
- Leave Application approval & rejection roundtrips
- Expense Claim approval & rejection roundtrips
- Daily Summary & Overdue Invoice Reminder jobs
- Email delivery to Mailpit & Telegram Log audit records
"""

import datetime
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

_DOCKER_DIR = os.path.dirname(os.path.abspath(__file__))
if _DOCKER_DIR not in sys.path:
    sys.path.insert(0, _DOCKER_DIR)

from bootstrap_tester_data import assign_expense_claim_cost_center, ensure_company_cost_center

ALLOWED_REDIRECT_CODES = (301, 302, 303, 307, 308)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevent urllib from silently auto-following redirects so each hop can be validated."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _HttpSession:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.csrf_token = ""
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.no_redirect_opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar),
            _NoRedirectHandler(),
        )

    def _build_url(self, path: str) -> str:
        raw = (
            path
            if path.startswith(("http://", "https://"))
            else urllib.parse.urljoin(f"{self.base_url}/", path.lstrip("/"))
        )
        parts = urllib.parse.urlsplit(raw)
        encoded_path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=-._~%")
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, encoded_path, parts.query, parts.fragment))

    def _capture_csrf_from_html(self, body: str) -> None:
        match = re.search(r'frappe\.csrf_token\s*=\s*"([^"]+)"', body or "")
        if match and match.group(1) and match.group(1) != "None":
            self.csrf_token = match.group(1)

    def get_with_redirects(
        self,
        path: str,
        *,
        allowed_redirect_codes: tuple[int, ...] = ALLOWED_REDIRECT_CODES,
        max_redirects: int = 5,
    ) -> dict:
        """
        Perform a GET request and follow only legitimate same-origin redirects.

        Rejects missing Location headers, disallowed redirect status codes,
        off-origin/scheme changes, and redirect loops instead of blindly accepting
        arbitrary HTTP statuses.
        """
        base_parts = urllib.parse.urlparse(self.base_url)
        current_url = self._build_url(path)
        hops = []

        for _ in range(max_redirects + 1):
            req = urllib.request.Request(current_url, method="GET")
            try:
                with self.no_redirect_opener.open(req, timeout=30) as resp:
                    body = resp.read().decode("utf-8", errors="replace")
                    self._capture_csrf_from_html(body)
                    return {
                        "status": resp.getcode(),
                        "url": resp.geturl(),
                        "body": body,
                        "hops": hops,
                    }
            except urllib.error.HTTPError as err:
                code = err.code
                headers = err.headers or {}
                body = err.read().decode("utf-8", errors="replace")

                if code in (300, 301, 302, 303, 307, 308):
                    if code not in allowed_redirect_codes:
                        raise AssertionError(
                            f"Disallowed HTTP {code} redirect from {current_url} "
                            f"(allowed: {allowed_redirect_codes})"
                        ) from err

                    location = (headers.get("Location") or headers.get("location") or "").strip()
                    if not location:
                        raise AssertionError(
                            f"HTTP {code} redirect from {current_url} missing Location header "
                            f"(body_len={len(body)})"
                        ) from err

                    next_url = urllib.parse.urljoin(current_url, location)
                    next_parts = urllib.parse.urlparse(next_url)
                    if (next_parts.scheme, next_parts.netloc) != (base_parts.scheme, base_parts.netloc):
                        raise AssertionError(
                            f"Refusing off-origin redirect from {current_url} to {next_url}"
                        ) from err

                    hops.append(
                        {
                            "status": code,
                            "url": current_url,
                            "location": location,
                            "resolved_url": next_url,
                        }
                    )
                    if len(hops) > max_redirects:
                        raise AssertionError(
                            f"Exceeded max redirects ({max_redirects}) from {path}: {hops}"
                        ) from err
                    current_url = next_url
                    continue

                return {
                    "status": code,
                    "url": current_url,
                    "body": body,
                    "hops": hops,
                }

        raise AssertionError(f"Exceeded max redirects ({max_redirects}) from {path}: {hops}")

    def get(self, path: str) -> tuple[int, str]:
        res = self.get_with_redirects(path)
        return res["status"], res["body"]

    def get_json(self, path: str) -> dict:
        code, body = self.get(path)
        assert code == 200, f"GET {path} returned {code}: {body}"
        return json.loads(body)

    def post_json(self, path: str, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.csrf_token:
            headers["X-Frappe-CSRF-Token"] = self.csrf_token
        req = urllib.request.Request(
            self._build_url(path),
            data=data,
            headers=headers,
            method="POST",
        )
        with self.opener.open(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            assert resp.getcode() == 200, f"POST {path} returned {resp.getcode()}: {body}"
            return json.loads(body)


def _assert_desk_workspace_html(body: str, route_label: str) -> None:
    """Verify the Desk SPA HTML page loaded with Telegram Approvals Alerts workspace."""
    assert "<html" in body.lower(), f"{route_label} did not return HTML"
    assert "window.app = true" in body, f"{route_label} missing Frappe Desk SPA marker (window.app = true)"
    assert "frappe.boot" in body, f"{route_label} missing Frappe Desk boot payload"
    assert "Telegram Approvals Alerts" in body, (
        f"{route_label} boot payload missing 'Telegram Approvals Alerts' workspace"
    )


def verify_workspace_and_routes(http: _HttpSession, frappe) -> dict:
    """
    Verify the Telegram Approvals Alerts Workspace DocType, canonical Desk route,
    legacy /desk/ redirect (on Frappe < 16), final response URL, and Desk page API.
    """
    assert frappe.db.exists("Workspace", "Telegram Approvals Alerts"), "Telegram Approvals Alerts Workspace missing"
    ws_doc = frappe.get_doc("Workspace", "Telegram Approvals Alerts")
    expected_doctypes = {"Telegram Settings", "Telegram User Mapping", "Telegram Log"}
    shortcut_targets = {s.link_to for s in (ws_doc.shortcuts or [])}
    assert expected_doctypes.issubset(shortcut_targets), (
        f"Workspace shortcuts missing expected DocTypes: {shortcut_targets}"
    )

    version_str = str(getattr(frappe, "__version__", "") or "")
    first_part = version_str.split(".", 1)[0]
    major_version = int(first_part) if first_part.isdigit() else 15
    canonical_path = "/app/telegram-approvals-alerts" if major_version < 16 else "/desk/telegram-approvals-alerts"

    # 1. Canonical Desk route must serve HTTP 200 directly without redirecting (e.g. to /login)
    canonical_res = http.get_with_redirects(canonical_path, allowed_redirect_codes=())
    assert canonical_res["status"] == 200, (
        f"Canonical workspace route {canonical_path} returned HTTP {canonical_res['status']}"
    )
    final_canonical_path = urllib.parse.urlparse(canonical_res["url"]).path.rstrip("/")
    assert final_canonical_path == canonical_path, (
        f"Expected final URL path {canonical_path}, got {canonical_res['url']}"
    )
    _assert_desk_workspace_html(canonical_res["body"], canonical_path)

    # 2. On Frappe < v16, /desk/telegram-approvals-alerts must legitimately 301-redirect to /app/telegram-approvals-alerts
    desk_hops = []
    if major_version < 16:
        desk_res = http.get_with_redirects(
            "/desk/telegram-approvals-alerts",
            allowed_redirect_codes=(301, 302, 307, 308),
        )
        desk_hops = desk_res["hops"]
        assert len(desk_hops) == 1, f"Expected single redirect from /desk/telegram-approvals-alerts, got {desk_hops}"
        assert desk_hops[0]["status"] == 301, (
            f"Expected HTTP 301 redirect from /desk/telegram-approvals-alerts, got {desk_hops[0]}"
        )
        hop_target_path = urllib.parse.urlparse(desk_hops[0]["resolved_url"]).path.rstrip("/")
        assert hop_target_path == canonical_path, (
            f"Expected /desk/telegram-approvals-alerts to redirect to {canonical_path}, got {desk_hops[0]['resolved_url']}"
        )
        assert desk_res["status"] == 200, (
            f"Redirected workspace route returned HTTP {desk_res['status']} at {desk_res['url']}"
        )
        final_desk_path = urllib.parse.urlparse(desk_res["url"]).path.rstrip("/")
        assert final_desk_path == canonical_path, (
            f"Expected final redirected URL path {canonical_path}, got {desk_res['url']}"
        )
        _assert_desk_workspace_html(desk_res["body"], "/desk/telegram-approvals-alerts")

    # 3. Authenticated Desk Workspace API checks
    sidebar_res = http.get_json("/api/method/frappe.desk.desktop.get_workspace_sidebar_items")["message"]
    sidebar_names = {p.get("name") for p in (sidebar_res.get("pages") or [])}
    assert "Telegram Approvals Alerts" in sidebar_names, (
        f"'Telegram Approvals Alerts' missing from Desk sidebar pages: {sorted(sidebar_names)}"
    )

    page_arg = urllib.parse.quote(
        json.dumps({"name": "Telegram Approvals Alerts", "title": "Telegram Approvals Alerts", "public": 1})
    )
    desktop_page = http.get_json(f"/api/method/frappe.desk.desktop.get_desktop_page?page={page_arg}")["message"]
    api_shortcuts = {s.get("link_to") for s in ((desktop_page.get("shortcuts") or {}).get("items") or [])}
    assert expected_doctypes.issubset(api_shortcuts), (
        f"Desk get_desktop_page shortcuts missing expected DocTypes: {api_shortcuts}"
    )

    return {
        "canonical_path": canonical_path,
        "final_url": canonical_res["url"],
        "desk_hops": desk_hops,
        "shortcuts": sorted(shortcut_targets),
        "api_shortcuts": sorted(api_shortcuts),
    }


def _reload_fresh(frappe, doctype: str, name: str):
    """Commit/refresh DB snapshot, clear per-doc cache, and load fresh doc."""
    frappe.db.commit()
    frappe.clear_document_cache(doctype, name)
    return frappe.get_doc(doctype, name)


def main() -> None:
    bench_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip() or "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"
    frontend_url = os.environ.get("FRONTEND_URL", "http://frontend:8080").strip()
    mailpit_url = os.environ.get("MAILPIT_URL", "http://mailpit:8025").strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    if not admin_password:
        raise RuntimeError("ADMIN_PASSWORD environment variable must be set for live verification.")

    os.chdir(bench_sites)

    import frappe

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()

    try:
        # 1. Installed apps & DocTypes
        installed_apps = set(frappe.get_installed_apps())
        for app in ("frappe", "erpnext", "hrms", "telegram_approvals_alerts"):
            assert app in installed_apps, f"Missing installed app: {app} (found: {sorted(installed_apps)})"
        print(f"[verify] Installed apps verified: {sorted(installed_apps)}")

        for dt in ("Telegram Settings", "Telegram User Mapping", "Telegram Log"):
            assert frappe.db.exists("DocType", dt), f"Required DocType missing: {dt}"
        print("[verify] Required custom DocTypes verified.")

        settings = frappe.get_single("Telegram Settings")
        assert int(settings.enabled or 0) == 1, "Telegram Settings.enabled must be 1"
        assert int(settings.mock_mode or 0) == 1, "Telegram Settings.mock_mode must be 1"
        assert frappe.db.exists("Telegram User Mapping", {"user": "Administrator", "is_active": 1}), (
            "Active Administrator Telegram User Mapping missing"
        )
        assert frappe.db.exists("Email Account", {"default_outgoing": 1}), (
            "Default outgoing Email Account (Mailpit) missing"
        )

        # 2. Frontend HTTP checks & Mock Status
        http = _HttpSession(frontend_url)
        ping_res = http.get_json("/api/method/ping")
        assert ping_res.get("message") == "pong", f"Unexpected ping response: {ping_res}"
        login_code, login_html = http.get("/login")
        assert login_code == 200 and "<html" in login_html.lower(), "Login page did not return HTML 200"

        http.post_json("/api/method/login", {"usr": "Administrator", "pwd": admin_password})
        status_res = http.get_json("/api/method/telegram_approvals_alerts.api.mock_testing.get_mock_status")["message"]
        assert status_res["mock_mode_enabled"] is True, f"Mock mode not enabled: {status_res}"
        print("[verify] Frontend health, login, and Mock Telegram Mode verified.")

        # Resolve seeded master data
        company = frappe.db.get_single_value("Global Defaults", "default_company") or "Demo Agri Corp"
        supplier = frappe.get_all("Supplier", limit=1, pluck="name")[0]
        item_code = frappe.get_all("Item", filters={"is_stock_item": 0}, limit=1, pluck="name")[0]
        employee = frappe.get_all("Employee", limit=1, pluck="name")[0]
        leave_type = (
            "Casual Leave"
            if frappe.db.exists("Leave Type", "Casual Leave")
            else frappe.get_all("Leave Type", filters={"is_lwp": 0, "is_compensatory": 0}, limit=1, pluck="name")[0]
        )
        ect = frappe.get_all("Expense Claim Type", limit=1, pluck="name")[0]
        payable_acc = frappe.db.get_value(
            "Company", company, "default_expense_claim_payable_account"
        ) or frappe.db.get_value("Account", {"company": company, "account_type": "Payable", "is_group": 0}, "name")
        cost_center = ensure_company_cost_center(frappe, company)
        assert cost_center, f"No active non-group Cost Center resolved for Company '{company}'"

        today = datetime.date.today()
        today_str = today.isoformat()

        # 3. Purchase Order Approve & Reject
        po_approve = frappe.get_doc(
            {
                "doctype": "Purchase Order",
                "supplier": supplier,
                "company": company,
                "transaction_date": today_str,
                "schedule_date": (today + datetime.timedelta(days=5)).isoformat(),
                "items": [{"item_code": item_code, "qty": 3, "rate": 40.0}],
            }
        ).insert(ignore_permissions=True)
        po_reject = frappe.get_doc(
            {
                "doctype": "Purchase Order",
                "supplier": supplier,
                "company": company,
                "transaction_date": today_str,
                "schedule_date": (today + datetime.timedelta(days=5)).isoformat(),
                "items": [{"item_code": item_code, "qty": 2, "rate": 25.0}],
            }
        ).insert(ignore_permissions=True)
        frappe.db.commit()

        res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
            {"doctype": "Purchase Order", "docname": po_approve.name, "action": "approve"},
        )["message"]
        assert res["result"]["success"] is True, f"PO approve failed: {res}"

        res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
            {"doctype": "Purchase Order", "docname": po_reject.name, "action": "reject"},
        )["message"]
        assert res["result"]["success"] is True, f"PO reject failed: {res}"

        po_app_doc = _reload_fresh(frappe, "Purchase Order", po_approve.name)
        po_rej_doc = _reload_fresh(frappe, "Purchase Order", po_reject.name)
        assert po_app_doc.docstatus == 1, f"Expected PO docstatus 1, got {po_app_doc.docstatus}"
        assert po_rej_doc.status == "Cancelled", f"Expected PO status Cancelled, got {po_rej_doc.status}"
        assert frappe.db.exists(
            "Comment", {"reference_doctype": "Purchase Order", "reference_name": po_approve.name}
        ), "PO approval audit comment missing"
        print(f"[verify] Purchase Order approve ({po_approve.name}) & reject ({po_reject.name}) verified.")

        # 4. Leave Application Approve & Reject
        la_approve = frappe.get_doc(
            {
                "doctype": "Leave Application",
                "employee": employee,
                "company": company,
                "leave_type": leave_type,
                "from_date": (today + datetime.timedelta(days=10)).isoformat(),
                "to_date": (today + datetime.timedelta(days=10)).isoformat(),
                "leave_approver": "Administrator",
                "description": "CI live approval test",
                "status": "Open",
            }
        ).insert(ignore_permissions=True)
        la_reject = frappe.get_doc(
            {
                "doctype": "Leave Application",
                "employee": employee,
                "company": company,
                "leave_type": leave_type,
                "from_date": (today + datetime.timedelta(days=20)).isoformat(),
                "to_date": (today + datetime.timedelta(days=20)).isoformat(),
                "leave_approver": "Administrator",
                "description": "CI live rejection test",
                "status": "Open",
            }
        ).insert(ignore_permissions=True)
        frappe.db.commit()

        res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
            {"doctype": "Leave Application", "docname": la_approve.name, "action": "approve"},
        )["message"]
        assert res["result"]["success"] is True, f"Leave approve failed: {res}"

        res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
            {"doctype": "Leave Application", "docname": la_reject.name, "action": "reject"},
        )["message"]
        assert res["result"]["success"] is True, f"Leave reject failed: {res}"

        la_app_doc = _reload_fresh(frappe, "Leave Application", la_approve.name)
        la_rej_doc = _reload_fresh(frappe, "Leave Application", la_reject.name)
        assert la_app_doc.docstatus == 1 and la_app_doc.status == "Approved", (
            f"Unexpected Leave approve state: docstatus={la_app_doc.docstatus}, status={la_app_doc.status}"
        )
        assert la_rej_doc.status == "Rejected", f"Unexpected Leave reject status: {la_rej_doc.status}"
        assert frappe.db.exists(
            "Comment", {"reference_doctype": "Leave Application", "reference_name": la_approve.name}
        ), "Leave approval audit comment missing"
        print(f"[verify] Leave Application approve ({la_approve.name}) & reject ({la_reject.name}) verified.")

        # 5. Expense Claim Approve & Reject
        def _create_expense_claim(amount: float, remark: str):
            ec_doc = frappe.get_doc(
                {
                    "doctype": "Expense Claim",
                    "employee": employee,
                    "company": company,
                    "posting_date": today_str,
                    "expense_approver": "Administrator",
                    "payable_account": payable_acc,
                    "cost_center": cost_center,
                    "approval_status": "Draft",
                    "remark": remark,
                    "expenses": [
                        {
                            "expense_date": today_str,
                            "expense_type": ect,
                            "cost_center": cost_center,
                            "amount": amount,
                            "sanctioned_amount": amount,
                        }
                    ],
                }
            )
            assign_expense_claim_cost_center(frappe, ec_doc, cost_center)
            return ec_doc.insert(ignore_permissions=True)

        ec_approve = _create_expense_claim(55.0, "CI live approval test")
        ec_reject = _create_expense_claim(35.0, "CI live rejection test")
        frappe.db.commit()

        res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
            {"doctype": "Expense Claim", "docname": ec_approve.name, "action": "approve"},
        )["message"]
        assert res["result"]["success"] is True, f"Expense approve failed: {res}"

        res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
            {"doctype": "Expense Claim", "docname": ec_reject.name, "action": "reject"},
        )["message"]
        assert res["result"]["success"] is True, f"Expense reject failed: {res}"

        ec_app_doc = _reload_fresh(frappe, "Expense Claim", ec_approve.name)
        ec_rej_doc = _reload_fresh(frappe, "Expense Claim", ec_reject.name)
        assert ec_app_doc.docstatus == 1 and ec_app_doc.approval_status == "Approved", (
            f"Unexpected Expense approve state: docstatus={ec_app_doc.docstatus}, approval_status={ec_app_doc.approval_status}"
        )
        assert ec_rej_doc.approval_status == "Rejected", (
            f"Unexpected Expense reject status: {ec_rej_doc.approval_status}"
        )
        assert frappe.db.exists(
            "Comment", {"reference_doctype": "Expense Claim", "reference_name": ec_approve.name}
        ), "Expense Claim approval audit comment missing"
        print(f"[verify] Expense Claim approve ({ec_approve.name}) & reject ({ec_reject.name}) verified.")

        # 6. Daily Summary & Overdue Invoice Reminder Jobs
        daily_res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.trigger_daily_summary", {}
        )["message"]
        assert daily_res["status"] == "executed", f"Daily summary failed: {daily_res}"

        overdue_res = http.post_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.trigger_overdue_reminders", {}
        )["message"]
        assert overdue_res["status"] == "executed", f"Overdue reminders failed: {overdue_res}"

        frappe.db.commit()
        assert frappe.db.exists("Telegram Log", {"action": "daily_summary", "status": "Success"}), (
            "daily_summary audit log missing"
        )
        assert frappe.db.exists("Telegram Log", {"action": "overdue_alert", "status": "Success"}), (
            "overdue_alert audit log missing"
        )
        print("[verify] Daily Summary & Overdue Invoice Reminder jobs verified.")

        # 7. Email Notifications (Mailpit) & Audit Logs
        from frappe.email.queue import flush as flush_email_queue

        flush_email_queue()
        frappe.db.commit()

        with urllib.request.urlopen(f"{mailpit_url.rstrip('/')}/api/v1/messages", timeout=15) as resp:
            mailpit_data = json.loads(resp.read().decode("utf-8"))
        total_emails = int(mailpit_data.get("total", 0))
        assert total_emails >= 1, f"Expected >= 1 email delivered to Mailpit, got {total_emails}"
        print(f"[verify] Mailpit SMTP delivery verified ({total_emails} email(s) captured).")

        logs_res = http.get_json(
            "/api/method/telegram_approvals_alerts.api.mock_testing.get_mock_telegram_logs?limit=50"
        )["message"]
        assert logs_res["mock_file_events_count"] >= 6, (
            f"Expected >= 6 mock file events, got {logs_res['mock_file_events_count']}"
        )
        assert len(logs_res["telegram_log_records"]) >= 8, (
            f"Expected >= 8 Telegram Log records, got {len(logs_res['telegram_log_records'])}"
        )
        print(
            f"[verify] Audit & Mock logs verified: {logs_res['mock_file_events_count']} mock JSONL events, "
            f"{len(logs_res['telegram_log_records'])} Telegram Log records."
        )

        # 8. Workspace, canonical /app/ route, and /desk/ redirect verification (BUG-TAA-003)
        ws_info = verify_workspace_and_routes(http, frappe)
        print(
            f"[verify] Workspace and Desk routing verified: canonical={ws_info['canonical_path']}, "
            f"hops={len(ws_info['desk_hops'])}, shortcuts={ws_info['shortcuts']}"
        )

        # 9. Webhook empty & malformed JSON -> HTTP 400 without traceback (TAA-TC-063)
        for bad_label, bad_bytes in (("empty", b""), ("malformed", b"{invalid_json")):
            req = urllib.request.Request(
                f"{http.base_url}/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                data=bad_bytes,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            try:
                with http.opener.open(req, timeout=15) as resp:
                    raise AssertionError(f"Expected HTTP 400 for {bad_label} webhook body, got {resp.getcode()}")
            except urllib.error.HTTPError as http_err:
                err_body = http_err.read().decode("utf-8", errors="replace")
                assert http_err.code == 400, f"Expected HTTP 400 for {bad_label}, got {http_err.code}: {err_body}"
                assert "Traceback" not in err_body, f"Traceback leaked in {bad_label} response: {err_body}"
        print("[verify] Webhook empty & malformed JSON HTTP 400 checks verified.")

        # 10. Live Bot Token validation (BUG-TAA-001) & Daily Summary scheduler sync (BUG-TAA-002)
        orig_mock_mode = settings.mock_mode
        orig_time = settings.daily_summary_time
        try:
            settings.mock_mode = 0
            settings.bot_token = ""
            try:
                settings.save(ignore_permissions=True)
                raise AssertionError("Expected ValidationError when saving Live Mode with empty Bot Token")
            except frappe.ValidationError:
                pass
            frappe.db.rollback()

            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            settings.mock_mode = orig_mock_mode
            settings.daily_summary_time = "14:35:00"
            settings.save(ignore_permissions=True)
            frappe.db.commit()

            method_path = "telegram_approvals_alerts.tasks.daily_summary.send_daily_summary"
            jobs = frappe.get_all("Scheduled Job Type", filters={"method": method_path}, fields=["name", "cron_format"])
            assert len(jobs) == 1 and jobs[0]["cron_format"] == "35 14 * * *", f"Unexpected jobs: {jobs}"
        finally:
            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            settings.mock_mode = orig_mock_mode
            settings.daily_summary_time = orig_time
            settings.save(ignore_permissions=True)
            frappe.db.commit()
        print("[verify] Live Bot Token validation and Daily Summary scheduler sync verified.")

        print("[verify] ALL LIVE ERPNEXT + HRMS + MOCK TELEGRAM CHECKS PASSED!")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
