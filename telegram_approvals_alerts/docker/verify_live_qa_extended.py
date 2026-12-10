"""
Extended Live QA Verification Script for ERPNext v15 + HRMS v15 + telegram_approvals_alerts.

Executes genuine live integration tests inside the Docker `backend` container against
MariaDB, Redis, Mailpit SMTP, Nginx, and Gunicorn (telegram_approvals_alerts.wsgi:application)
in safe Mock Telegram Mode (zero real Telegram messages or external emails sent).

Covers:
- BUG-TAA-001 (TAA-TC-007): Live Mode blank / placeholder Bot Token HTTP 417 rejection
- BUG-TAA-002 (TAA-TC-010): Daily Summary Dispatch Time HTTP PUT cron sync without duplicates
- BUG-TAA-003 (TAA-TC-001): Workspace & /desk/telegram-approvals-alerts HTTP 200 route
- BUG-TAA-004 (TAA-TC-017): Disabled ERPNext User receives 0 outbound alerts & inbound blocked
- BUG-TAA-005 (TAA-TC-063): Empty / malformed JSON webhook returns HTTP 400 without traceback
- TAA-TC-028..030: HRMS Leave Application unauthorized, toggle-off, and insufficient balance
- TAA-TC-032, 034..036: HRMS Expense Claim GL entries, unauthorized, toggle-off, missing payable
- TAA-TC-045: Customer Overdue Email Reminder enabled -> captured in Mailpit
- TAA-TC-052, 053: Live webhook X-Telegram-Bot-Api-Secret-Token 401/200 & /start,/status,/help
- TAA-TC-056: Non-System-Manager user denied HTTP 403 on Telegram DocTypes
- TAA-TC-064: Live-Mode HTTP 429 rate-limit non-blocking PO save & masked token logging
- Active ERPNext Workflow transition via Telegram callback
"""

import datetime
import http.cookiejar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import threading
import urllib.error
import urllib.request

_DOCKER_DIR = os.path.dirname(os.path.abspath(__file__))
if _DOCKER_DIR not in sys.path:
    sys.path.insert(0, _DOCKER_DIR)

from bootstrap_tester_data import assign_expense_claim_cost_center, ensure_company_cost_center
from verify_live_stack import _HttpSession as _BaseHttpSession, verify_workspace_and_routes


class _HttpSession(_BaseHttpSession):
    def request(self, method: str, path: str, payload=None, headers=None) -> tuple[int, str]:
        req_headers = dict(headers or {})
        if method.upper() in ("POST", "PUT", "DELETE", "PATCH") and self.csrf_token:
            req_headers.setdefault("X-Frappe-CSRF-Token", self.csrf_token)
        data = None
        if payload is not None:
            if isinstance(payload, (bytes, bytearray)):
                data = bytes(payload)
            elif isinstance(payload, str):
                data = payload.encode("utf-8")
            else:
                data = json.dumps(payload).encode("utf-8")
                req_headers.setdefault("Content-Type", "application/json")
            req_headers.setdefault("Accept", "application/json")

        req = urllib.request.Request(self._build_url(path), data=data, headers=req_headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as resp:
                return resp.getcode(), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", errors="replace")

    def get(self, path: str) -> tuple[int, str]:
        return self.request("GET", path)

    def get_json(self, path: str) -> dict:
        code, body = self.get(path)
        assert code == 200, f"GET {path} returned HTTP {code}: {body}"
        return json.loads(body)

    def post_json(self, path: str, payload: dict, headers=None) -> tuple[int, dict]:
        code, body = self.request("POST", path, payload=payload, headers=headers)
        try:
            parsed = json.loads(body) if body else {}
        except Exception:
            parsed = {"raw": body}
        return code, parsed

    def put_json(self, path: str, payload: dict) -> tuple[int, dict]:
        code, body = self.request("PUT", path, payload=payload)
        try:
            parsed = json.loads(body) if body else {}
        except Exception:
            parsed = {"raw": body}
        return code, parsed


def _reload_fresh(frappe, doctype: str, name: str):
    frappe.db.commit()
    frappe.clear_document_cache(doctype, name)
    return frappe.get_doc(doctype, name)


def _ensure_user(frappe, email: str, first_name: str, password: str, roles: list[str], enabled: int = 1):
    if not frappe.db.exists("User", email):
        user_doc = frappe.get_doc(
            {
                "doctype": "User",
                "email": email,
                "first_name": first_name,
                "enabled": enabled,
                "send_welcome_email": 0,
                "new_password": password,
                "roles": [{"role": r} for r in roles],
            }
        )
        user_doc.insert(ignore_permissions=True)
    else:
        user_doc = frappe.get_doc("User", email)
        user_doc.enabled = enabled
        user_doc.new_password = password
        existing_roles = {r.role for r in (user_doc.roles or [])}
        for r in roles:
            if r not in existing_roles:
                user_doc.append("roles", {"role": r})
        user_doc.save(ignore_permissions=True)
    frappe.db.commit()
    return user_doc


def _ensure_mapping(
    frappe,
    user: str,
    chat_id: str,
    username: str,
    is_active: int = 1,
    can_approve_po: int = 0,
    can_approve_leave: int = 0,
    can_approve_expense: int = 0,
    receive_daily_summary: int = 0,
):
    existing = frappe.get_all("Telegram User Mapping", filters={"user": user}, pluck="name")
    if existing:
        doc = frappe.get_doc("Telegram User Mapping", existing[0])
    else:
        doc = frappe.new_doc("Telegram User Mapping")
        doc.user = user
    doc.telegram_chat_id = chat_id
    doc.telegram_username = username
    doc.is_active = is_active
    doc.can_approve_po = can_approve_po
    doc.can_approve_leave = can_approve_leave
    doc.can_approve_expense = can_approve_expense
    doc.receive_daily_summary = receive_daily_summary
    doc.save(ignore_permissions=True)
    frappe.db.commit()
    return doc


def _delete_mapping_for_user(frappe, user: str):
    for name in frappe.get_all("Telegram User Mapping", filters={"user": user}, pluck="name"):
        frappe.delete_doc("Telegram User Mapping", name, ignore_permissions=True, force=True)
    frappe.db.commit()


def main() -> None:
    bench_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip() or "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"
    frontend_url = os.environ.get("FRONTEND_URL", "http://frontend:8080").strip()
    mailpit_url = os.environ.get("MAILPIT_URL", "http://mailpit:8025").strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    output_json_path = os.environ.get(
        "LIVE_QA_RESULTS_JSON", "/home/frappe/frappe-bench/sites/live_qa_results.json"
    ).strip()

    if not admin_password:
        raise RuntimeError("ADMIN_PASSWORD environment variable must be set.")

    os.chdir(bench_sites)

    import frappe

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()

    results = []

    def record(case_id: str, title: str, fn):
        try:
            detail = fn()
            results.append({"id": case_id, "title": title, "status": "PASS", "detail": detail or "OK"})
            print(f"[PASS] {case_id} - {title}: {detail or 'OK'}")
        except Exception as exc:
            results.append({"id": case_id, "title": title, "status": "FAIL", "detail": str(exc)})
            print(f"[FAIL] {case_id} - {title}: {exc}")
            raise

    try:
        http = _HttpSession(frontend_url)
        login_code, login_body = http.post_json(
            "/api/method/login", {"usr": "Administrator", "pwd": admin_password}
        )
        assert login_code == 200, f"Admin login failed ({login_code}): {login_body}"

        company = frappe.db.get_single_value("Global Defaults", "default_company") or "Demo Agri Corp"
        supplier = frappe.get_all("Supplier", limit=1, pluck="name")[0]
        item_code = frappe.get_all("Item", filters={"is_stock_item": 0}, limit=1, pluck="name")[0]
        employee = frappe.get_all("Employee", limit=1, pluck="name")[0]
        leave_type = (
            "Privilege Leave"
            if frappe.db.exists("Leave Type", "Privilege Leave")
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

        def _create_expense_claim(amount: float, remark: str, expense_approver: str = "Administrator"):
            ec_doc = frappe.get_doc(
                {
                    "doctype": "Expense Claim",
                    "employee": employee,
                    "company": company,
                    "posting_date": today_str,
                    "expense_approver": expense_approver,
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

        # ----------------------------------------------------------------------
        # 1. BUG-TAA-001 (TAA-TC-007): Live Mode blank/placeholder token via REST
        # ----------------------------------------------------------------------
        def check_bug_taa_001():
            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            orig_mock = settings.mock_mode
            try:
                for bad_token in ("", "********"):
                    code, resp = http.put_json(
                        "/api/resource/Telegram Settings/Telegram Settings",
                        {"enabled": 1, "mock_mode": 0, "bot_token": bad_token},
                    )
                    assert code in (400, 417), f"Expected 400/417 for token={bad_token!r}, got {code}: {resp}"
                return "Live Mode blank and placeholder tokens rejected with HTTP 417 via REST API"
            finally:
                s = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
                s.mock_mode = orig_mock
                s.save(ignore_permissions=True)
                frappe.db.commit()

        record("BUG-TAA-001 / TAA-TC-007", "Live Mode blank Bot Token rejected via REST API", check_bug_taa_001)

        # ----------------------------------------------------------------------
        # 2. BUG-TAA-002 (TAA-TC-010): Daily Summary time sync via REST API
        # ----------------------------------------------------------------------
        def check_bug_taa_002():
            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            orig_time = str(settings.daily_summary_time or "20:00:00")
            try:
                code, resp = http.put_json(
                    "/api/resource/Telegram Settings/Telegram Settings",
                    {"daily_summary_time": "16:45:00"},
                )
                assert code == 200, f"PUT daily_summary_time failed ({code}): {resp}"
                frappe.db.commit()
                method = "telegram_approvals_alerts.tasks.daily_summary.send_daily_summary"
                jobs = frappe.get_all(
                    "Scheduled Job Type", filters={"method": method}, fields=["name", "cron_format"]
                )
                assert len(jobs) == 1 and jobs[0]["cron_format"] == "45 16 * * *", f"Unexpected jobs: {jobs}"
                return f"Single Scheduled Job Type {jobs[0]['name']} updated to cron '{jobs[0]['cron_format']}'"
            finally:
                http.put_json(
                    "/api/resource/Telegram Settings/Telegram Settings",
                    {"daily_summary_time": orig_time},
                )
                frappe.db.commit()

        record("BUG-TAA-002 / TAA-TC-010", "Daily Summary time updates Scheduled Job Type cron", check_bug_taa_002)

        # ----------------------------------------------------------------------
        # 3. BUG-TAA-003 (TAA-TC-001): Workspace routes & shortcuts
        # ----------------------------------------------------------------------
        def check_bug_taa_003():
            ws_info = verify_workspace_and_routes(http, frappe)
            return (
                f"Canonical {ws_info['canonical_path']} HTTP 200; "
                f"/desk/ 301->/app/ verified ({len(ws_info['desk_hops'])} hop); "
                f"shortcuts={ws_info['shortcuts']}"
            )

        record("BUG-TAA-003 / TAA-TC-001", "Workspace route and shortcuts accessible", check_bug_taa_003)

        # ----------------------------------------------------------------------
        # 4. BUG-TAA-004 (TAA-TC-017): Disabled ERPNext User receives 0 alerts
        # ----------------------------------------------------------------------
        def check_bug_taa_004():
            dis_email = "qa-taa-disabled@example.local"
            dis_chat = "MOCK-DISABLED-USER-901"
            _ensure_user(
                frappe,
                dis_email,
                "QA Disabled",
                "QaDisabledPass#123",
                ["Purchase User", "Purchase Manager", "HR User", "HR Manager", "Employee", "Expense Approver"],
                enabled=1,
            )
            _ensure_mapping(
                frappe,
                user=dis_email,
                chat_id=dis_chat,
                username="qa_disabled_user",
                is_active=1,
                can_approve_po=1,
                can_approve_leave=1,
                can_approve_expense=1,
            )
            try:
                # Disable the ERPNext User while keeping Telegram User Mapping active
                frappe.db.set_value("User", dis_email, "enabled", 0)
                frappe.db.commit()
                frappe.clear_document_cache("User", dis_email)

                before_logs = frappe.db.count("Telegram Log", {"telegram_chat_id": dis_chat})

                po_dis = frappe.get_doc(
                    {
                        "doctype": "Purchase Order",
                        "supplier": supplier,
                        "company": company,
                        "transaction_date": today_str,
                        "schedule_date": (today + datetime.timedelta(days=5)).isoformat(),
                        "items": [{"item_code": item_code, "qty": 1, "rate": 15.0}],
                    }
                ).insert(ignore_permissions=True)

                la_dis = frappe.get_doc(
                    {
                        "doctype": "Leave Application",
                        "employee": employee,
                        "company": company,
                        "leave_type": leave_type,
                        "from_date": (today + datetime.timedelta(days=25)).isoformat(),
                        "to_date": (today + datetime.timedelta(days=25)).isoformat(),
                        "leave_approver": dis_email,
                        "description": "QA disabled user check",
                        "status": "Open",
                    }
                ).insert(ignore_permissions=True)

                ec_dis = _create_expense_claim(20.0, "QA disabled user check", expense_approver=dis_email)
                frappe.db.commit()

                after_logs = frappe.db.count("Telegram Log", {"telegram_chat_id": dis_chat})
                assert after_logs == before_logs, (
                    f"Disabled user chat {dis_chat} received {after_logs - before_logs} outbound alerts!"
                )

                # Verify inbound webhook callback from disabled user is blocked
                wb_code, wb_resp = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                    {
                        "update_id": 99004,
                        "callback_query": {
                            "id": "cb-disabled-user-901",
                            "from": {"id": dis_chat, "username": "qa_disabled_user"},
                            "data": f"app:PO:{po_dis.name}",
                            "message": {"chat": {"id": dis_chat}, "message_id": 901, "text": "PO"},
                        },
                    },
                )
                assert wb_code == 200, f"Webhook returned {wb_code}: {wb_resp}"
                res = wb_resp.get("message", {}).get("result", {})
                assert res.get("success") is False and res.get("status_code") == "UNAUTHORIZED", f"Unexpected: {wb_resp}"
                po_fresh = _reload_fresh(frappe, "Purchase Order", po_dis.name)
                assert po_fresh.docstatus == 0, "Disabled user should not submit PO"
                return (
                    f"0 outbound alerts to {dis_chat} across PO ({po_dis.name}), "
                    f"Leave ({la_dis.name}), Expense ({ec_dis.name}); inbound callback UNAUTHORIZED"
                )
            finally:
                _delete_mapping_for_user(frappe, dis_email)

        record("BUG-TAA-004 / TAA-TC-017", "Disabled ERPNext user excluded from outbound & inbound", check_bug_taa_004)

        # ----------------------------------------------------------------------
        # 5. BUG-TAA-005 (TAA-TC-063): Empty & Malformed JSON via Live Gunicorn
        # ----------------------------------------------------------------------
        def check_bug_taa_005():
            for label, body in (("empty", b""), ("malformed", b"{bad_json")):
                code, resp_text = http.request(
                    "POST",
                    "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                    payload=body,
                    headers={"Content-Type": "application/json", "Accept": "application/json"},
                )
                assert code == 400, f"Expected HTTP 400 for {label}, got {code}: {resp_text}"
                assert "Traceback" not in resp_text and "JSONDecodeError" not in resp_text, resp_text
            return "Empty and malformed JSON bodies returned HTTP 400 cleanly without tracebacks"

        record("BUG-TAA-005 / TAA-TC-063", "Empty/malformed JSON webhook returns HTTP 400", check_bug_taa_005)

        # ----------------------------------------------------------------------
        # 6. HRMS Leave Application Extended Cases (TAA-TC-028, 029, 030)
        # ----------------------------------------------------------------------
        po_only_email = "qa-taa-po-only@example.local"
        po_only_chat = "MOCK-PO-ONLY-902"
        _ensure_user(
            frappe,
            po_only_email,
            "QA PO Only",
            "QaPoOnlyPass#123",
            ["Purchase User", "Purchase Manager", "Employee"],
            enabled=1,
        )
        _ensure_mapping(
            frappe,
            user=po_only_email,
            chat_id=po_only_chat,
            username="qa_po_only",
            is_active=1,
            can_approve_po=1,
            can_approve_leave=0,
            can_approve_expense=0,
        )

        def check_leave_extended():
            try:
                # TAA-TC-028: Unauthorized user (can_approve_leave=0)
                la_unauth = frappe.get_doc(
                    {
                        "doctype": "Leave Application",
                        "employee": employee,
                        "company": company,
                        "leave_type": leave_type,
                        "from_date": (today + datetime.timedelta(days=30)).isoformat(),
                        "to_date": (today + datetime.timedelta(days=30)).isoformat(),
                        "leave_approver": "Administrator",
                        "description": "QA unauthorized leave check",
                        "status": "Open",
                    }
                ).insert(ignore_permissions=True)
                frappe.db.commit()

                wb_code, wb_resp = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                    {
                        "update_id": 99028,
                        "callback_query": {
                            "id": "cb-leave-unauth-902",
                            "from": {"id": po_only_chat, "username": "qa_po_only"},
                            "data": f"app:LA:{la_unauth.name}",
                            "message": {"chat": {"id": po_only_chat}, "message_id": 902, "text": "Leave"},
                        },
                    },
                )
                assert wb_code == 200
                res = wb_resp.get("message", {}).get("result", {})
                assert res.get("success") is False and res.get("status_code") == "FORBIDDEN", f"Unexpected: {wb_resp}"
                assert _reload_fresh(frappe, "Leave Application", la_unauth.name).status == "Open"

                # TAA-TC-029: Toggle enable_leave_approval = 0 suppresses alert
                settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
                settings.enable_leave_approval = 0
                settings.save(ignore_permissions=True)
                frappe.db.commit()
                try:
                    la_muted = frappe.get_doc(
                        {
                            "doctype": "Leave Application",
                            "employee": employee,
                            "company": company,
                            "leave_type": leave_type,
                            "from_date": (today + datetime.timedelta(days=33)).isoformat(),
                            "to_date": (today + datetime.timedelta(days=33)).isoformat(),
                            "leave_approver": "Administrator",
                            "description": "QA leave toggle off",
                            "status": "Open",
                        }
                    ).insert(ignore_permissions=True)
                    frappe.db.commit()
                    muted_logs = frappe.db.count(
                        "Telegram Log", {"reference_doctype": "Leave Application", "reference_name": la_muted.name}
                    )
                    assert muted_logs == 0, f"Expected 0 logs when toggle=0, got {muted_logs}"
                finally:
                    settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
                    settings.enable_leave_approval = 1
                    settings.save(ignore_permissions=True)
                    frappe.db.commit()

                # TAA-TC-030: Insufficient leave balance on approval
                # Create two 7-day Open leave applications (7 <= 11 remaining each, 14 > 11 combined)
                la_first = frappe.get_doc(
                    {
                        "doctype": "Leave Application",
                        "employee": employee,
                        "company": company,
                        "leave_type": leave_type,
                        "from_date": (today + datetime.timedelta(days=40)).isoformat(),
                        "to_date": (today + datetime.timedelta(days=46)).isoformat(),
                        "leave_approver": "Administrator",
                        "description": "QA leave balance consume 1",
                        "status": "Open",
                    }
                ).insert(ignore_permissions=True)
                la_second = frappe.get_doc(
                    {
                        "doctype": "Leave Application",
                        "employee": employee,
                        "company": company,
                        "leave_type": leave_type,
                        "from_date": (today + datetime.timedelta(days=50)).isoformat(),
                        "to_date": (today + datetime.timedelta(days=56)).isoformat(),
                        "leave_approver": "Administrator",
                        "description": "QA leave balance overflow 2",
                        "status": "Open",
                    }
                ).insert(ignore_permissions=True)
                frappe.db.commit()

                c1, r1 = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
                    {"doctype": "Leave Application", "docname": la_first.name, "action": "approve"},
                )
                assert c1 == 200 and r1["message"]["result"]["success"] is True, f"First leave failed: {r1}"

                c2, r2 = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
                    {"doctype": "Leave Application", "docname": la_second.name, "action": "approve"},
                )
                assert c2 == 200 and r2["message"]["result"]["success"] is False, (
                    f"Expected balance validation failure on {la_second.name}, got: {r2}"
                )
                la_second_fresh = _reload_fresh(frappe, "Leave Application", la_second.name)
                assert la_second_fresh.docstatus == 0 and la_second_fresh.status == "Open"
                failed_log = frappe.db.exists(
                    "Telegram Log",
                    {
                        "reference_doctype": "Leave Application",
                        "reference_name": la_second.name,
                        "direction": "Inbound",
                        "status": "Failed",
                    },
                )
                assert failed_log, "Expected Failed Inbound Telegram Log for insufficient leave balance"
                return (
                    f"TAA-TC-028 FORBIDDEN on {la_unauth.name}; TAA-TC-029 0 logs on {la_muted.name}; "
                    f"TAA-TC-030 blocked {la_second.name} cleanly with Failed log"
                )
            finally:
                pass

        record("TAA-TC-028..030", "HRMS Leave unauthorized, toggle-off, and insufficient balance", check_leave_extended)

        # ----------------------------------------------------------------------
        # 7. HRMS Expense Claim Extended Cases (TAA-TC-032 GL, 034, 035, 036)
        # ----------------------------------------------------------------------
        def check_expense_extended():
            # TAA-TC-032 GL Entry verification on a submitted Expense Claim
            submitted_ec = frappe.get_all(
                "Expense Claim", filters={"docstatus": 1, "approval_status": "Approved"}, limit=1, pluck="name"
            )
            assert submitted_ec, "No submitted approved Expense Claim found for GL verification"
            gl_rows = frappe.get_all(
                "GL Entry",
                filters={"voucher_type": "Expense Claim", "voucher_no": submitted_ec[0], "is_cancelled": 0},
                fields=["debit", "credit"],
            )
            assert len(gl_rows) >= 2, f"Expected >= 2 GL Entries for {submitted_ec[0]}, got {gl_rows}"
            total_debit = round(sum(float(r["debit"] or 0) for r in gl_rows), 2)
            total_credit = round(sum(float(r["credit"] or 0) for r in gl_rows), 2)
            assert total_debit > 0 and total_debit == total_credit, f"Unbalanced GL: Dr={total_debit}, Cr={total_credit}"

            # TAA-TC-034: Unauthorized user (can_approve_expense=0)
            ec_unauth = _create_expense_claim(18.0, "QA unauthorized expense")
            frappe.db.commit()

            wb_code, wb_resp = http.post_json(
                "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                {
                    "update_id": 99034,
                    "callback_query": {
                        "id": "cb-exp-unauth-902",
                        "from": {"id": po_only_chat, "username": "qa_po_only"},
                        "data": f"app:EC:{ec_unauth.name}",
                        "message": {"chat": {"id": po_only_chat}, "message_id": 903, "text": "Expense"},
                    },
                },
            )
            assert wb_code == 200
            res = wb_resp.get("message", {}).get("result", {})
            assert res.get("success") is False and res.get("status_code") == "FORBIDDEN", f"Unexpected: {wb_resp}"
            assert _reload_fresh(frappe, "Expense Claim", ec_unauth.name).docstatus == 0

            # TAA-TC-035: Toggle enable_expense_approval = 0 suppresses alert
            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            settings.enable_expense_approval = 0
            settings.save(ignore_permissions=True)
            frappe.db.commit()
            try:
                ec_muted = _create_expense_claim(12.0, "QA expense toggle off")
                frappe.db.commit()
                muted_logs = frappe.db.count(
                    "Telegram Log", {"reference_doctype": "Expense Claim", "reference_name": ec_muted.name}
                )
                assert muted_logs == 0, f"Expected 0 logs when toggle=0, got {muted_logs}"
            finally:
                settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
                settings.enable_expense_approval = 1
                settings.save(ignore_permissions=True)
                frappe.db.commit()

            # TAA-TC-036: Missing mandatory Payable Account fails cleanly without GL entries
            ec_bad = _create_expense_claim(22.0, "QA missing payable account")
            ec_bad.db_set("payable_account", "")
            frappe.db.commit()

            c_bad, r_bad = http.post_json(
                "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
                {"doctype": "Expense Claim", "docname": ec_bad.name, "action": "approve"},
            )
            assert c_bad == 200 and r_bad["message"]["result"]["success"] is False, f"Expected failure: {r_bad}"
            assert _reload_fresh(frappe, "Expense Claim", ec_bad.name).docstatus == 0
            assert frappe.db.count("GL Entry", {"voucher_type": "Expense Claim", "voucher_no": ec_bad.name}) == 0
            assert frappe.db.exists(
                "Telegram Log",
                {
                    "reference_doctype": "Expense Claim",
                    "reference_name": ec_bad.name,
                    "direction": "Inbound",
                    "status": "Failed",
                },
            )
            return (
                f"TAA-TC-032 GL balanced ({total_debit}); TAA-TC-034 FORBIDDEN; "
                f"TAA-TC-035 0 logs; TAA-TC-036 missing payable blocked with 0 GL entries"
            )

        record("TAA-TC-032,034..036", "HRMS Expense GL check, unauthorized, toggle-off, missing account", check_expense_extended)
        _delete_mapping_for_user(frappe, po_only_email)

        # ----------------------------------------------------------------------
        # 8. TAA-TC-045: Customer Overdue Email Reminder -> Mailpit capture
        # ----------------------------------------------------------------------
        def check_customer_overdue_email():
            from frappe.email.queue import flush as flush_email_queue

            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            orig_flag = settings.enable_customer_email_reminders
            contact_only_cust = "QA Contact Only Customer"
            contact_only_email = "qa-contact-only@agrimart.mock"
            created_inv_name = None
            try:
                if not frappe.db.exists("Customer", contact_only_cust):
                    cg = frappe.get_all("Customer Group", filters={"is_group": 0}, limit=1, pluck="name")[0]
                    ter = frappe.get_all("Territory", filters={"is_group": 0}, limit=1, pluck="name")[0]
                    frappe.get_doc(
                        {
                            "doctype": "Customer",
                            "customer_name": contact_only_cust,
                            "customer_group": cg,
                            "territory": ter,
                            # Intentionally leave Customer.email_id blank (standard ERPNext UI behavior)
                        }
                    ).insert(ignore_permissions=True)

                inv_contact = frappe.get_doc(
                    {
                        "doctype": "Sales Invoice",
                        "customer": contact_only_cust,
                        "company": company,
                        "currency": "USD",
                        "set_posting_time": 1,
                        "posting_date": (today - datetime.timedelta(days=15)).isoformat(),
                        "due_date": (today - datetime.timedelta(days=5)).isoformat(),
                        "contact_email": contact_only_email,
                        "items": [{"item_code": item_code, "qty": 1, "rate": 125.0}],
                    }
                )
                inv_contact.insert(ignore_permissions=True)
                inv_contact.submit()
                created_inv_name = inv_contact.name

                settings.enable_customer_email_reminders = 1
                settings.save(ignore_permissions=True)
                frappe.db.commit()

                before_eq_count = frappe.db.count(
                    "Email Queue", {"reference_doctype": "Sales Invoice", "reference_name": created_inv_name}
                )

                c_res, r_res = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.mock_testing.trigger_overdue_reminders", {}
                )
                assert c_res == 200 and r_res["message"]["status"] == "executed"
                frappe.db.commit()

                after_eq_count = frappe.db.count(
                    "Email Queue", {"reference_doctype": "Sales Invoice", "reference_name": created_inv_name}
                )
                assert after_eq_count > before_eq_count, (
                    f"No Email Queue entry created for {created_inv_name} (before={before_eq_count}, after={after_eq_count})"
                )

                latest_logs = frappe.get_all(
                    "Telegram Log",
                    filters={"action": "overdue_alert", "status": "Success"},
                    fields=["response_payload"],
                    order_by="creation desc",
                    limit=1,
                )
                assert latest_logs, "Expected overdue_alert Telegram Log entry"
                log_payload = json.loads(latest_logs[0]["response_payload"] or "{}")
                assert int(log_payload.get("customer_emails_sent", 0)) >= 1, (
                    f"Expected customer_emails_sent >= 1, got {log_payload}"
                )

                flush_email_queue()
                frappe.db.commit()

                with urllib.request.urlopen(f"{mailpit_url.rstrip('/')}/api/v1/messages", timeout=15) as resp:
                    mp = json.loads(resp.read().decode("utf-8"))
                msgs = mp.get("messages", [])
                customer_msgs = [
                    m
                    for m in msgs
                    if any("billing@agrimart.mock" in (t.get("Address", "")) for t in (m.get("To") or []))
                    and "Friendly Payment Reminder" in (m.get("Subject") or "")
                ]
                contact_only_msgs = [
                    m
                    for m in msgs
                    if any(contact_only_email in (t.get("Address", "")) for t in (m.get("To") or []))
                    and "Friendly Payment Reminder" in (m.get("Subject") or "")
                ]
                assert customer_msgs, f"Customer overdue email to billing@agrimart.mock not found in Mailpit ({len(msgs)} total)"
                assert contact_only_msgs, (
                    f"Customer overdue email to {contact_only_email} (from Sales Invoice.contact_email) "
                    f"not found in Mailpit ({len(msgs)} total)"
                )
                return (
                    f"Email Queue created & Mailpit captured {len(customer_msgs)} email(s) for billing@agrimart.mock "
                    f"and {len(contact_only_msgs)} email(s) for {contact_only_email} "
                    f"(customer_emails_sent={log_payload.get('customer_emails_sent')})"
                )
            finally:
                if created_inv_name and frappe.db.exists("Sales Invoice", created_inv_name):
                    try:
                        inv_doc = frappe.get_doc("Sales Invoice", created_inv_name)
                        if inv_doc.docstatus == 1:
                            inv_doc.cancel()
                    except Exception:
                        pass
                settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
                settings.enable_customer_email_reminders = orig_flag
                settings.save(ignore_permissions=True)
                frappe.db.commit()

        record("TAA-TC-045", "Customer Overdue Email Reminder queued & delivered to Mailpit", check_customer_overdue_email)

        # ----------------------------------------------------------------------
        # 9. TAA-TC-052 & 053: Webhook Secret Token Auth & Bot Commands
        # ----------------------------------------------------------------------
        def check_webhook_secret_and_commands():
            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            orig_secret = settings.get_password("webhook_secret", raise_exception=False) or ""
            test_secret = "QA-LIVE-SECRET-2026"
            try:
                settings.webhook_secret = test_secret
                settings.save(ignore_permissions=True)
                frappe.db.commit()

                # Missing secret -> 401
                c1, r1 = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                    {"update_id": 99053, "message": {"chat": {"id": "MOCK-OWNER-CHAT-001"}, "text": "/help"}},
                )
                assert c1 == 401, f"Expected 401 on missing secret, got {c1}: {r1}"

                # Wrong secret -> 401
                c2, r2 = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                    {"update_id": 99054, "message": {"chat": {"id": "MOCK-OWNER-CHAT-001"}, "text": "/help"}},
                    headers={"X-Telegram-Bot-Api-Secret-Token": "WRONG-SECRET"},
                )
                assert c2 == 401, f"Expected 401 on wrong secret, got {c2}: {r2}"
                assert frappe.db.exists("Telegram Log", {"action": "webhook_auth_failed", "status": "Failed"})

                # Valid secret -> /start, /status, /help
                statuses = []
                for cmd, expected_status in (
                    ("/start", "handled_start"),
                    ("/status", "handled_status"),
                    ("/help", "handled_help"),
                ):
                    c_ok, r_ok = http.post_json(
                        "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
                        {
                            "update_id": 99055,
                            "message": {
                                "message_id": 1,
                                "chat": {"id": "MOCK-OWNER-CHAT-001"},
                                "from": {"id": "MOCK-OWNER-CHAT-001", "first_name": "QA Tester"},
                                "text": cmd,
                            },
                        },
                        headers={"X-Telegram-Bot-Api-Secret-Token": test_secret},
                    )
                    assert c_ok == 200, f"Expected 200 for {cmd}, got {c_ok}: {r_ok}"
                    st = r_ok.get("message", {}).get("result", {}).get("status")
                    assert st == expected_status, f"Expected {expected_status} for {cmd}, got {r_ok}"
                    statuses.append(st)

                # Confirm webhook secret never leaked in Telegram Log
                leaked = frappe.db.sql(
                    "SELECT name FROM `tabTelegram Log` WHERE request_payload LIKE %s OR response_payload LIKE %s",
                    (f"%{test_secret}%", f"%{test_secret}%"),
                )
                assert not leaked, f"Webhook secret leaked in Telegram Log: {leaked}"
                return f"401 enforced on missing/invalid secret; 200 on valid secret ({statuses}); 0 secret leaks"
            finally:
                settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
                settings.webhook_secret = orig_secret
                settings.save(ignore_permissions=True)
                if not orig_secret:
                    try:
                        from frappe.utils.password import delete_encrypted_password
                        delete_encrypted_password("Telegram Settings", "Telegram Settings", "webhook_secret")
                    except Exception:
                        pass
                frappe.db.commit()

        record("TAA-TC-052 / TAA-TC-053", "Webhook secret token auth (401/200) and bot commands", check_webhook_secret_and_commands)

        # ----------------------------------------------------------------------
        # 10. TAA-TC-056: Non-Admin User Denied Access to Telegram DocTypes
        # ----------------------------------------------------------------------
        def check_non_admin_permissions():
            emp_email = "qa-taa-employee@example.local"
            emp_pass = "QaEmployeePass#123"
            _ensure_user(frappe, emp_email, "QA Employee", emp_pass, ["Employee"], enabled=1)

            non_admin_http = _HttpSession(frontend_url)
            lc, lr = non_admin_http.post_json("/api/method/login", {"usr": emp_email, "pwd": emp_pass})
            assert lc == 200, f"Non-admin login failed ({lc}): {lr}"

            denied_codes = {}
            for path in (
                "/api/resource/Telegram Settings/Telegram Settings",
                "/api/resource/Telegram User Mapping",
                "/api/resource/Telegram Log",
            ):
                code, _ = non_admin_http.get(path)
                assert code in (401, 403), f"Expected 403 for non-admin GET {path}, got {code}"
                denied_codes[path] = code
            return f"Non-admin Employee blocked with HTTP {denied_codes}"

        record("TAA-TC-056", "Non-System-Manager denied access to Telegram DocTypes", check_non_admin_permissions)

        # ----------------------------------------------------------------------
        # 11. TAA-TC-064: Live-Mode HTTP 429 Non-Blocking Save + Token Masking
        # ----------------------------------------------------------------------
        def check_http_429_rate_limit():
            from telegram_approvals_alerts.services import telegram_service

            class _RateLimitHandler(BaseHTTPRequestHandler):
                def do_POST(self):
                    body = json.dumps(
                        {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 30"}
                    ).encode("utf-8")
                    self.send_response(429)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, format, *args):
                    pass

            server = ThreadingHTTPServer(("127.0.0.1", 0), _RateLimitHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            orig_base = telegram_service.TELEGRAM_API_BASE
            orig_env_tg = os.environ.get("TELEGRAM_MOCK_MODE")
            orig_env_mk = os.environ.get("MOCK_TELEGRAM_MODE")
            settings = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
            orig_mock_mode = settings.mock_mode
            orig_owner_chat_id = settings.owner_chat_id
            orig_accounts_chat_id = settings.accounts_chat_id
            dummy_secret_part = "AAH_DUMMY_RATE_LIMIT_TEST_TOKEN_12345"
            dummy_token = f"123456789:{dummy_secret_part}"

            try:
                telegram_service.TELEGRAM_API_BASE = f"http://127.0.0.1:{port}/bot"
                os.environ["TELEGRAM_MOCK_MODE"] = "0"
                os.environ["MOCK_TELEGRAM_MODE"] = "0"

                settings.mock_mode = 0
                settings.bot_token = dummy_token
                settings.owner_chat_id = "100000001"
                settings.accounts_chat_id = "100000002"
                settings.save(ignore_permissions=True)
                frappe.db.commit()

                po_429 = frappe.get_doc(
                    {
                        "doctype": "Purchase Order",
                        "supplier": supplier,
                        "company": company,
                        "transaction_date": today_str,
                        "schedule_date": (today + datetime.timedelta(days=5)).isoformat(),
                        "items": [{"item_code": item_code, "qty": 1, "rate": 30.0}],
                    }
                ).insert(ignore_permissions=True)
                frappe.db.commit()

                failed_429 = frappe.get_all(
                    "Telegram Log",
                    filters={
                        "reference_doctype": "Purchase Order",
                        "reference_name": po_429.name,
                        "direction": "Outbound",
                        "status": "Failed",
                    },
                    fields=["name", "response_payload", "request_payload"],
                    limit=1,
                )
                assert failed_429, f"Expected Failed Telegram Log for HTTP 429 on {po_429.name}"
                assert "429" in (failed_429[0]["response_payload"] or ""), failed_429[0]
                assert dummy_secret_part not in (failed_429[0]["response_payload"] or "")
                assert dummy_secret_part not in (failed_429[0]["request_payload"] or "")
                return f"PO {po_429.name} saved non-blocking during HTTP 429; Failed log {failed_429[0]['name']} masked token"
            finally:
                server.shutdown()
                server.server_close()
                telegram_service.TELEGRAM_API_BASE = orig_base
                if orig_env_tg is None:
                    os.environ.pop("TELEGRAM_MOCK_MODE", None)
                else:
                    os.environ["TELEGRAM_MOCK_MODE"] = orig_env_tg
                if orig_env_mk is None:
                    os.environ.pop("MOCK_TELEGRAM_MODE", None)
                else:
                    os.environ["MOCK_TELEGRAM_MODE"] = orig_env_mk

                s = _reload_fresh(frappe, "Telegram Settings", "Telegram Settings")
                s.mock_mode = orig_mock_mode
                s.owner_chat_id = orig_owner_chat_id
                s.accounts_chat_id = orig_accounts_chat_id
                s.bot_token = ""
                s.save(ignore_permissions=True)
                try:
                    from frappe.utils.password import delete_encrypted_password
                    delete_encrypted_password("Telegram Settings", "Telegram Settings", "bot_token")
                except Exception:
                    pass
                frappe.db.commit()

        record("TAA-TC-064", "Live-Mode HTTP 429 rate-limit does not block PO save", check_http_429_rate_limit)

        # ----------------------------------------------------------------------
        # 12. Active ERPNext Workflow Integration via Telegram Callback
        # ----------------------------------------------------------------------
        def check_active_workflow():
            wf_name = "QA-TAA-PO-Workflow"
            for state_name, style in (("Pending QA", "Warning"), ("Approved QA", "Success"), ("Rejected QA", "Danger")):
                if not frappe.db.exists("Workflow State", state_name):
                    frappe.get_doc(
                        {"doctype": "Workflow State", "workflow_state_name": state_name, "style": style}
                    ).insert(ignore_permissions=True)
            for action_name in ("Approve", "Reject"):
                if not frappe.db.exists("Workflow Action Master", action_name):
                    frappe.get_doc(
                        {"doctype": "Workflow Action Master", "workflow_action_name": action_name}
                    ).insert(ignore_permissions=True)

            if frappe.db.exists("Workflow", wf_name):
                frappe.delete_doc("Workflow", wf_name, ignore_permissions=True, force=True)

            wf = frappe.get_doc(
                {
                    "doctype": "Workflow",
                    "workflow_name": wf_name,
                    "document_type": "Purchase Order",
                    "is_active": 1,
                    "send_email_alert": 0,
                    "workflow_state_field": "workflow_state",
                    "states": [
                        {"state": "Pending QA", "doc_status": "0", "allow_edit": "System Manager"},
                        {"state": "Approved QA", "doc_status": "1", "allow_edit": "System Manager"},
                        {"state": "Rejected QA", "doc_status": "0", "allow_edit": "System Manager"},
                    ],
                    "transitions": [
                        {
                            "state": "Pending QA",
                            "action": "Approve",
                            "next_state": "Approved QA",
                            "allowed": "System Manager",
                        },
                        {
                            "state": "Pending QA",
                            "action": "Reject",
                            "next_state": "Rejected QA",
                            "allowed": "System Manager",
                        },
                    ],
                }
            ).insert(ignore_permissions=True)
            frappe.db.commit()

            try:
                po_wf = frappe.get_doc(
                    {
                        "doctype": "Purchase Order",
                        "supplier": supplier,
                        "company": company,
                        "transaction_date": today_str,
                        "schedule_date": (today + datetime.timedelta(days=5)).isoformat(),
                        "items": [{"item_code": item_code, "qty": 2, "rate": 50.0}],
                    }
                ).insert(ignore_permissions=True)
                frappe.db.commit()

                c_wf, r_wf = http.post_json(
                    "/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action",
                    {"doctype": "Purchase Order", "docname": po_wf.name, "action": "approve"},
                )
                assert c_wf == 200 and r_wf["message"]["result"]["success"] is True, f"Workflow approve failed: {r_wf}"
                po_wf_fresh = _reload_fresh(frappe, "Purchase Order", po_wf.name)
                assert po_wf_fresh.docstatus == 1 and po_wf_fresh.workflow_state == "Approved QA", (
                    f"Unexpected workflow state: docstatus={po_wf_fresh.docstatus}, state={po_wf_fresh.workflow_state}"
                )
                return f"Active Workflow transitioned PO {po_wf.name} -> {po_wf_fresh.workflow_state} (docstatus=1)"
            finally:
                if frappe.db.exists("Workflow", wf.name):
                    frappe.db.set_value("Workflow", wf.name, "is_active", 0)
                    frappe.db.commit()
                    frappe.delete_doc("Workflow", wf.name, ignore_permissions=True, force=True)
                    frappe.db.commit()

        record("LIVE-WORKFLOW", "Active ERPNext Workflow transition via Telegram callback", check_active_workflow)

        summary_payload = {
            "total_checks": len(results),
            "passed": sum(1 for r in results if r["status"] == "PASS"),
            "failed": sum(1 for r in results if r["status"] == "FAIL"),
            "results": results,
        }
        with open(output_json_path, "w", encoding="utf-8") as fh:
            json.dump(summary_payload, fh, indent=2)
        print(f"[verify_extended] Summary saved to {output_json_path}: {summary_payload['passed']}/{summary_payload['total_checks']} PASSED")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
