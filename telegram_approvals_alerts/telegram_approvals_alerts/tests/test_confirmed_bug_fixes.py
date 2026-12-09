"""
Automated verification tests for confirmed defects:
- BUG-TAA-001: Telegram Bot Token validation in Live Mode vs Mock Mode
- BUG-TAA-002: Daily Summary scheduler time synchronization without duplicates
- BUG-TAA-003: Telegram Approvals Alerts Workspace JSON, shortcuts, and /desk/ routing
- BUG-TAA-004: Blocking disabled ERPNext users from notifications and inbound approvals
- TAA-TC-063:  Webhook empty body & malformed JSON HTTP 400 handling without tracebacks
"""

import datetime
import http.server
import importlib.util
import io
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from telegram_approvals_alerts import hooks
from telegram_approvals_alerts.api.webhook import handle_callback_query, telegram_webhook
from telegram_approvals_alerts.handlers.expense_claim import on_expense_claim_insert
from telegram_approvals_alerts.handlers.leave_application import on_leave_application_insert
from telegram_approvals_alerts.handlers.purchase_order import (
    get_po_approver_recipients,
    on_purchase_order_insert,
)
from telegram_approvals_alerts.services.approval_service import (
    is_erpnext_user_enabled,
    process_approval_action,
)
from telegram_approvals_alerts.tasks.daily_summary import (
    DAILY_SUMMARY_METHOD,
    build_daily_summary_cron,
    parse_daily_summary_time,
    sync_daily_summary_schedule,
)
from telegram_approvals_alerts.telegram_approvals_alerts.doctype.telegram_settings.telegram_settings import (
    TelegramSettings,
)
from telegram_approvals_alerts.tests.conftest import MockFrappeDoc
from telegram_approvals_alerts.workspace_routing import (
    get_canonical_workspace_path,
    redirect_legacy_desk_workspace,
)
from telegram_approvals_alerts.wsgi import WebhookJsonNormalizationMiddleware


# ==============================================================================
# BUG-TAA-001: Telegram Bot Token Validation
# ==============================================================================


@pytest.mark.parametrize("empty_token", [None, "", "   "])
def test_bug_taa_001_live_mode_empty_bot_token_rejected(mock_frappe_env, monkeypatch, empty_token):
    """Live Mode (enabled=1, mock_mode=0) rejects empty/whitespace Bot Token even if env mock flag is set."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "1")

    settings = TelegramSettings("Telegram Settings")
    settings.enabled = 1
    settings.mock_mode = 0
    settings.bot_token = empty_token

    with pytest.raises(ValueError, match="Bot Token is mandatory"):
        settings.validate()


def test_bug_taa_001_live_mode_masked_stars_without_stored_password_rejected(mock_frappe_env):
    """Live Mode rejects placeholder '***' stars when no actual token is stored."""
    settings = TelegramSettings("Telegram Settings")
    settings.enabled = 1
    settings.mock_mode = 0
    settings.bot_token = "********"
    settings.get_password = MagicMock(return_value="")

    with pytest.raises(ValueError, match="Bot Token is mandatory"):
        settings.validate()


def test_bug_taa_001_mock_mode_empty_bot_token_allowed(mock_frappe_env):
    """Mock Mode (enabled=1, mock_mode=1) continues working without a real Bot Token."""
    settings = TelegramSettings("Telegram Settings")
    settings.enabled = 1
    settings.mock_mode = 1
    settings.bot_token = ""
    settings.owner_chat_id = "MOCK-OWNER-CHAT-001"
    settings.accounts_chat_id = "MOCK-ACCOUNTS-CHAT-002"

    settings.validate()
    assert settings.webhook_url == "https://erp.example.com/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook"


def test_bug_taa_001_live_mode_valid_and_disabled_integration_allowed(mock_frappe_env):
    """Live Mode accepts valid BotFather token or stored password; disabled integration allows empty token."""
    settings = TelegramSettings("Telegram Settings")
    settings.enabled = 1
    settings.mock_mode = 0
    settings.bot_token = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ_12345"
    settings.validate()

    existing = TelegramSettings("Telegram Settings")
    existing.enabled = 1
    existing.mock_mode = 0
    existing.bot_token = "********"
    existing.is_new = lambda: False
    existing.get_password = MagicMock(return_value="123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ_12345")
    existing.validate()

    disabled = TelegramSettings("Telegram Settings")
    disabled.enabled = 0
    disabled.mock_mode = 0
    disabled.bot_token = ""
    disabled.validate()


# ==============================================================================
# BUG-TAA-002: Daily Summary Scheduler Time Synchronization
# ==============================================================================


def test_bug_taa_002_parse_and_build_daily_summary_cron():
    """Verify time parsing across string, datetime.time, and timedelta (MariaDB Time) formats."""
    assert parse_daily_summary_time("20:00:00") == (20, 0)
    assert build_daily_summary_cron("08:30:00") == "30 8 * * *"
    assert build_daily_summary_cron("14:45") == "45 14 * * *"
    assert build_daily_summary_cron(datetime.time(6, 5)) == "5 6 * * *"
    assert build_daily_summary_cron(datetime.timedelta(hours=17, minutes=40)) == "40 17 * * *"
    assert build_daily_summary_cron(None) == "0 20 * * *"

    with pytest.raises(ValueError):
        parse_daily_summary_time("25:99:00")
    with pytest.raises(ValueError):
        parse_daily_summary_time("not-a-time")


def test_bug_taa_002_changing_daily_summary_time_updates_single_job_no_duplicates(mock_frappe_env):
    """Saving Telegram Settings with different daily_summary_time updates one Scheduled Job Type without duplicates."""
    jobs_db = {
        "daily_summary.send_daily_summary": MockFrappeDoc(
            "Scheduled Job Type",
            name="daily_summary.send_daily_summary",
            method=DAILY_SUMMARY_METHOD,
            frequency="Cron",
            cron_format="0 20 * * *",
            stopped=0,
        ),
        "duplicate_extra_job": MockFrappeDoc(
            "Scheduled Job Type",
            name="duplicate_extra_job",
            method=DAILY_SUMMARY_METHOD,
            frequency="Cron",
            cron_format="0 20 * * *",
            stopped=0,
        ),
    }

    mock_frappe_env.db.exists.side_effect = lambda dt, dn=None: dn == "Scheduled Job Type"
    mock_frappe_env.get_meta = MagicMock(return_value=SimpleNamespace(has_field=lambda _f: False))

    def fake_get_all(dt, filters=None, **kwargs):
        if dt == "Scheduled Job Type" and (filters or {}).get("method") == DAILY_SUMMARY_METHOD:
            return [{"name": k} for k in jobs_db]
        return []

    def fake_get_doc(dt_or_dict, name=None):
        if isinstance(dt_or_dict, dict):
            doc = MockFrappeDoc(dt_or_dict["doctype"], **dt_or_dict)
            jobs_db[doc.name] = doc
            return doc
        return jobs_db[name]

    def fake_delete_doc(dt, name, **kwargs):
        jobs_db.pop(name, None)

    mock_frappe_env.get_all.side_effect = fake_get_all
    mock_frappe_env.get_doc.side_effect = fake_get_doc
    mock_frappe_env.delete_doc = MagicMock(side_effect=fake_delete_doc)

    settings = TelegramSettings("Telegram Settings")
    settings.enabled = 1
    settings.mock_mode = 1
    settings.enable_daily_summary = 1
    settings.daily_summary_time = "08:30:00"
    settings.validate()
    settings.on_update()

    assert len(jobs_db) == 1
    job = next(iter(jobs_db.values()))
    assert job.cron_format == "30 8 * * *"
    assert job.frequency == "Cron"
    assert job.stopped == 0

    # Change time again and verify same single record is updated
    settings.daily_summary_time = "19:15:00"
    settings.validate()
    settings.on_update()

    assert len(jobs_db) == 1
    assert job.cron_format == "15 19 * * *"


def test_bug_taa_002_after_migrate_and_install_hooks_sync_configured_time(mock_frappe_env):
    """hooks.after_migrate and hooks.after_install re-sync configured daily_summary_time without adding duplicate hooks."""
    assert hooks.after_install == "telegram_approvals_alerts.tasks.daily_summary.sync_daily_summary_schedule"
    assert hooks.after_migrate == "telegram_approvals_alerts.tasks.daily_summary.sync_daily_summary_schedule"

    settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        enable_daily_summary=1,
        daily_summary_time="11:20:00",
    )
    mock_frappe_env.get_single.return_value = settings
    mock_frappe_env.db.exists.side_effect = lambda dt, dn=None: dn == "Scheduled Job Type"
    mock_frappe_env.get_meta = MagicMock(return_value=SimpleNamespace(has_field=lambda _f: False))

    existing_job = MockFrappeDoc(
        "Scheduled Job Type",
        name="daily_summary.send_daily_summary",
        method=DAILY_SUMMARY_METHOD,
        frequency="Cron",
        cron_format="0 20 * * *",
    )
    mock_frappe_env.get_all.return_value = [{"name": existing_job.name}]
    mock_frappe_env.get_doc.return_value = existing_job

    cron = sync_daily_summary_schedule()
    assert cron == "20 11 * * *"
    assert existing_job.cron_format == "20 11 * * *"


# ==============================================================================
# BUG-TAA-003: Workspace JSON, Shortcuts, and /desk/ Routing
# ==============================================================================


def test_bug_taa_003_workspace_json_and_shortcuts():
    """Workspace JSON exists under the app module with Telegram Settings, User Mapping, and Log shortcuts."""
    app_pkg = Path(__file__).resolve().parent.parent
    ws_path = (
        app_pkg
        / "telegram_approvals_alerts"
        / "workspace"
        / "telegram_approvals_alerts"
        / "telegram_approvals_alerts.json"
    )
    assert ws_path.is_file(), f"Missing workspace file: {ws_path}"

    ws = json.loads(ws_path.read_text(encoding="utf-8"))
    assert ws["doctype"] == "Workspace"
    assert ws["name"] == "Telegram Approvals Alerts"
    assert ws["module"] == "Telegram Approvals Alerts"
    assert ws["public"] == 1
    assert ws["is_hidden"] == 0

    shortcut_targets = {s.get("link_to") for s in ws.get("shortcuts", [])}
    assert {"Telegram Settings", "Telegram User Mapping", "Telegram Log"}.issubset(shortcut_targets)

    link_targets = {l.get("link_to") for l in ws.get("links", []) if l.get("type") == "Link"}
    assert {"Telegram Settings", "Telegram User Mapping", "Telegram Log"}.issubset(link_targets)


def _load_verify_live_stack_module():
    script_path = Path(__file__).resolve().parent.parent.parent / "docker" / "verify_live_stack.py"
    spec = importlib.util.spec_from_file_location("verify_live_stack_under_test", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bug_taa_003_workspace_desk_url_routing(mock_frappe_env):
    """before_request must not raise frappe.Redirect; canonical route is /app/ on v15 and /desk/ on v16+."""
    before_req_hooks = getattr(hooks, "before_request", [])
    assert "telegram_approvals_alerts.workspace_routing.redirect_legacy_desk_workspace" not in before_req_hooks

    assert get_canonical_workspace_path("15.45.0") == "/app/telegram-approvals-alerts"
    assert get_canonical_workspace_path("16.1.0") == "/desk/telegram-approvals-alerts"

    class FakeRedirect(Exception):
        pass

    mock_frappe_env.Redirect = FakeRedirect
    mock_frappe_env.local.flags = SimpleNamespace(redirect_location=None)
    mock_frappe_env.request.path = "/desk/telegram-approvals-alerts"
    mock_frappe_env.__version__ = "15.45.0"

    with pytest.raises(FakeRedirect):
        redirect_legacy_desk_workspace()
    assert mock_frappe_env.local.flags.redirect_location == "/app/telegram-approvals-alerts"

    # Unrelated paths are not redirected
    mock_frappe_env.local.flags.redirect_location = None
    mock_frappe_env.request.path = "/desk/home"
    redirect_legacy_desk_workspace()
    assert mock_frappe_env.local.flags.redirect_location is None

    # Frappe v16+ handles /desk/<slug> natively
    mock_frappe_env.__version__ = "16.1.0"
    mock_frappe_env.request.path = "/desk/telegram-approvals-alerts"
    redirect_legacy_desk_workspace()
    assert mock_frappe_env.local.flags.redirect_location is None


def test_bug_taa_003_live_verifier_handles_valid_301_redirect_and_preserves_auth():
    """verify_workspace_and_routes validates /app/ 200, /desk/ -> /app/ 301 redirect, cookies, and workspace API."""
    vls = _load_verify_live_stack_module()

    class _FakeFrappe:
        __version__ = "15.45.0"

        class db:
            @staticmethod
            def exists(dt, name):
                return dt == "Workspace" and name == "Telegram Approvals Alerts"

        @staticmethod
        def get_doc(dt, name):
            assert dt == "Workspace" and name == "Telegram Approvals Alerts"
            return SimpleNamespace(
                shortcuts=[
                    SimpleNamespace(link_to="Telegram Settings"),
                    SimpleNamespace(link_to="Telegram User Mapping"),
                    SimpleNamespace(link_to="Telegram Log"),
                ]
            )

    class _Handler(http.server.BaseHTTPRequestHandler):
        def _is_authed(self):
            return "sid=qa_auth_cookie" in (self.headers.get("Cookie") or "")

        def do_POST(self):
            if self.path == "/api/method/login":
                body = b'{"message":"Logged In"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Set-Cookie", "sid=qa_auth_cookie; Path=/")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_GET(self):
            if self.path == "/desk/telegram-approvals-alerts":
                self.send_response(301)
                self.send_header("Location", "/app/telegram-approvals-alerts")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if self.path == "/app/telegram-approvals-alerts":
                if not self._is_authed():
                    self.send_response(302)
                    self.send_header("Location", "/login?redirect-to=/app/telegram-approvals-alerts")
                    self.end_headers()
                    return
                html = (
                    "<!DOCTYPE html><html><head><title>ERPNext</title></head><body>"
                    "<script>window.app = true; frappe.boot = {\"allowed_workspaces\":"
                    "[{\"name\":\"Telegram Approvals Alerts\"}]}; "
                    "frappe.csrf_token = \"csrf_abc_123\";</script></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if self.path == "/api/resource/Telegram%20Settings/Telegram%20Settings":
                if not self._is_authed():
                    self.send_response(403)
                    self.end_headers()
                    return
                payload = json.dumps({"data": {"name": "Telegram Settings"}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if self.path == "/api/method/frappe.desk.desktop.get_workspace_sidebar_items":
                if not self._is_authed():
                    self.send_response(403)
                    self.end_headers()
                    return
                payload = json.dumps({"message": {"pages": [{"name": "Telegram Approvals Alerts"}]}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if self.path.startswith("/api/method/frappe.desk.desktop.get_desktop_page"):
                if not self._is_authed():
                    self.send_response(403)
                    self.end_headers()
                    return
                payload = json.dumps(
                    {
                        "message": {
                            "shortcuts": {
                                "items": [
                                    {"link_to": "Telegram Settings"},
                                    {"link_to": "Telegram User Mapping"},
                                    {"link_to": "Telegram Log"},
                                ]
                            }
                        }
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        session = vls._HttpSession(f"http://127.0.0.1:{port}")
        login_res = session.post_json("/api/method/login", {"usr": "Administrator", "pwd": "test"})
        assert login_res["message"] == "Logged In"

        info = vls.verify_workspace_and_routes(session, _FakeFrappe())
        assert info["canonical_path"] == "/app/telegram-approvals-alerts"
        assert info["final_url"] == f"http://127.0.0.1:{port}/app/telegram-approvals-alerts"
        assert len(info["desk_hops"]) == 1
        assert info["desk_hops"][0]["status"] == 301
        assert info["desk_hops"][0]["location"] == "/app/telegram-approvals-alerts"
        assert info["api_shortcuts"] == ["Telegram Log", "Telegram Settings", "Telegram User Mapping"]
        assert session.csrf_token == "csrf_abc_123"

        # Paths with spaces (e.g., DocType names) are safely percent-encoded
        res_resource = session.get_json("/api/resource/Telegram Settings/Telegram Settings")
        assert res_resource["data"]["name"] == "Telegram Settings"

        # Without login cookies, canonical route redirects to /login and fails verification
        unauth_session = vls._HttpSession(f"http://127.0.0.1:{port}")
        with pytest.raises(AssertionError, match="Disallowed HTTP 302 redirect"):
            vls.verify_workspace_and_routes(unauth_session, _FakeFrappe())
    finally:
        server.shutdown()
        server.server_close()


def test_bug_taa_003_live_verifier_rejects_broken_301_and_unsafe_redirects():
    """Redirect helper fails on 301 missing Location, off-origin redirects, loops, and non-200 error pages."""
    vls = _load_verify_live_stack_module()

    class _BadHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/broken-301-no-location":
                body = b"<html><body>Server Error</body></html>"
                self.send_response(301)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/off-origin":
                self.send_response(302)
                self.send_header("Location", "https://evil.example/app/telegram-approvals-alerts")
                self.end_headers()
                return
            if self.path == "/loop":
                self.send_response(302)
                self.send_header("Location", "/loop")
                self.end_headers()
                return
            if self.path == "/not-found":
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(500)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BadHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        session = vls._HttpSession(f"http://127.0.0.1:{port}")

        with pytest.raises(AssertionError, match="missing Location header"):
            session.get_with_redirects("/broken-301-no-location")

        with pytest.raises(AssertionError, match="off-origin redirect"):
            session.get_with_redirects("/off-origin")

        with pytest.raises(AssertionError, match="Exceeded max redirects"):
            session.get_with_redirects("/loop", max_redirects=2)

        res_404 = session.get_with_redirects("/not-found")
        assert res_404["status"] == 404
        res_500 = session.get_with_redirects("/boom")
        assert res_500["status"] == 500
    finally:
        server.shutdown()
        server.server_close()


# ==============================================================================
# BUG-TAA-004: Disabled ERPNext Users Excluded from Notifications & Approvals
# ==============================================================================


def test_bug_taa_004_disabled_user_excluded_from_po_leave_expense_notifications(mock_frappe_env, tmp_path, monkeypatch):
    """Disabled ERPNext users with active mappings receive NO approval alerts while enabled users still receive them."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "1")
    monkeypatch.setenv("TELEGRAM_MOCK_LOG_DIR", str(tmp_path))

    settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=1,
        enable_po_approval=1,
        enable_leave_approval=1,
        enable_expense_approval=1,
    )
    mock_frappe_env.get_single.return_value = settings

    user_enabled_map = {
        "enabled_mgr@example.com": 1,
        "disabled_mgr@example.com": 0,
    }
    mock_frappe_env.db.get_value.side_effect = (
        lambda dt, name, field: user_enabled_map.get(name, 0) if dt == "User" and field == "enabled" else "USD"
    )

    assert is_erpnext_user_enabled("enabled_mgr@example.com") is True
    assert is_erpnext_user_enabled("disabled_mgr@example.com") is False

    # 1. Mixed enabled + disabled PO approvers -> ONLY enabled user notified
    mock_frappe_env.get_all.return_value = [
        {"user": "disabled_mgr@example.com", "telegram_chat_id": "111000", "telegram_username": "dis_mgr"},
        {"user": "enabled_mgr@example.com", "telegram_chat_id": "222000", "telegram_username": "en_mgr"},
    ]
    assert [a["user"] for a in get_po_approver_recipients()] == ["enabled_mgr@example.com"]

    po_doc = MockFrappeDoc("Purchase Order", name="PO-DIS-001", supplier="Test Supplier", grand_total=500.0)
    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message") as mock_tg, \
         patch("telegram_approvals_alerts.services.email_service.send_approval_request_email") as mock_email:
        on_purchase_order_insert(po_doc)
        assert mock_tg.call_count == 1
        assert mock_tg.call_args[1]["chat_id"] == "222000"
        assert mock_email.call_args[1]["recipients"] == ["enabled_mgr@example.com"]

    # 2. Only disabled PO approver mapped -> ZERO notifications (even in Mock Mode)
    mock_frappe_env.get_all.return_value = [
        {"user": "disabled_mgr@example.com", "telegram_chat_id": "111000", "telegram_username": "dis_mgr"},
    ]
    po_doc_2 = MockFrappeDoc("Purchase Order", name="PO-DIS-002", supplier="Test Supplier", grand_total=500.0)
    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message") as mock_tg, \
         patch("telegram_approvals_alerts.services.email_service.send_approval_request_email") as mock_email:
        on_purchase_order_insert(po_doc_2)
        mock_tg.assert_not_called()
        mock_email.assert_not_called()

    # 3. Disabled assigned Leave / Expense approvers -> ZERO notifications
    leave_doc = MockFrappeDoc(
        "Leave Application",
        name="LAP-DIS-001",
        status="Open",
        leave_approver="disabled_mgr@example.com",
    )
    exp_doc = MockFrappeDoc(
        "Expense Claim",
        name="EXP-DIS-001",
        approval_status="Draft",
        expense_approver="disabled_mgr@example.com",
    )
    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message") as mock_tg:
        on_leave_application_insert(leave_doc)
        on_expense_claim_insert(exp_doc)
        mock_tg.assert_not_called()


def test_bug_taa_004_disabled_user_blocked_from_inbound_approval_and_callback(mock_frappe_env):
    """Disabled ERPNext user cannot approve via process_approval_action or Telegram callback; enabled user still works."""
    mock_frappe_env.get_all.return_value = [
        {
            "user": "disabled_mgr@example.com",
            "telegram_chat_id": "111000",
            "can_approve_po": 1,
            "can_approve_leave": 1,
            "can_approve_expense": 1,
        }
    ]
    mock_frappe_env.db.get_value.return_value = 0  # Disabled user

    po_doc = MockFrappeDoc("Purchase Order", name="PO-INBOUND-DIS-1", docstatus=0)
    mock_frappe_env.get_doc.return_value = po_doc

    res = process_approval_action(
        telegram_chat_id="111000",
        action="approve",
        doctype="Purchase Order",
        docname="PO-INBOUND-DIS-1",
    )
    assert res["success"] is False
    assert res["status_code"] == "UNAUTHORIZED"
    assert po_doc.docstatus == 0

    client = MagicMock()
    cb_res = handle_callback_query(
        {
            "id": "cb_disabled_user_1",
            "from": {"id": "111000", "username": "disabled_mgr"},
            "data": "app:PO:PO-INBOUND-DIS-1",
            "message": {"chat": {"id": "111000"}, "message_id": 55, "text": "PO"},
        },
        client,
    )
    assert cb_res["success"] is False
    assert cb_res["status_code"] == "UNAUTHORIZED"
    assert po_doc.docstatus == 0
    assert client.answer_callback_query.call_args[1]["show_alert"] is True


# ==============================================================================
# TAA-TC-063: Webhook Empty Body & Malformed JSON Handling
# ==============================================================================


@pytest.mark.parametrize("empty_body", [b"", b"   \n\t  ", "", "   "])
def test_taa_tc_063_empty_webhook_body_returns_400_no_traceback(mock_frappe_env, empty_body):
    """Empty webhook request body returns HTTP 400 without exposing tracebacks."""
    settings = MockFrappeDoc("Telegram Settings", enabled=1, webhook_secret=None)
    mock_frappe_env.get_single.return_value = settings
    mock_frappe_env.request.get_data.return_value = empty_body

    res = telegram_webhook()
    assert mock_frappe_env.response.get("http_status_code") == 400
    assert res["status"] == "error"
    assert "Traceback" not in json.dumps(res)


def test_taa_tc_063_none_get_json_returns_400(mock_frappe_env):
    """When get_data is unavailable and get_json returns None, webhook returns HTTP 400."""
    settings = MockFrappeDoc("Telegram Settings", enabled=1, webhook_secret=None)
    mock_frappe_env.get_single.return_value = settings
    mock_frappe_env.request.get_json.return_value = None

    res = telegram_webhook()
    assert mock_frappe_env.response.get("http_status_code") == 400
    assert res["status"] == "error"


@pytest.mark.parametrize("bad_body", [b"{invalid json", b'["not", "an_object"]', b"\xff\xfe", "{bad"])
def test_taa_tc_063_malformed_json_returns_400_no_traceback(mock_frappe_env, bad_body):
    """Malformed JSON or non-object JSON payload returns HTTP 400 without tracebacks."""
    settings = MockFrappeDoc("Telegram Settings", enabled=1, webhook_secret=None)
    mock_frappe_env.get_single.return_value = settings
    mock_frappe_env.request.get_data.return_value = bad_body

    res = telegram_webhook()
    assert mock_frappe_env.response.get("http_status_code") == 400
    assert res["status"] == "error"
    serialized = json.dumps(res)
    assert "Traceback" not in serialized
    assert "JSONDecodeError" not in serialized


def test_taa_tc_063_invalid_secret_still_returns_401_with_malformed_body(mock_frappe_env):
    """Secret token authentication runs before payload parsing and returns 401 on invalid token."""
    settings = MockFrappeDoc("Telegram Settings", enabled=1, webhook_secret="top_secret")
    mock_frappe_env.get_single.return_value = settings
    mock_frappe_env.get_request_header.return_value = "wrong_secret"
    mock_frappe_env.request.get_data.return_value = b"{bad_json"

    res = telegram_webhook()
    assert mock_frappe_env.response.get("http_status_code") == 401
    assert res == {"status": "error", "message": "Unauthorized"}


def test_taa_tc_063_wsgi_middleware_normalizes_malformed_and_empty_webhook_json():
    """WSGI middleware rewrites invalid/empty application/json webhook requests to text/plain so Frappe does not raise 417."""
    captured = {}

    def fake_app(environ, start_response):
        captured["content_type"] = environ.get("CONTENT_TYPE")
        captured["body"] = environ["wsgi.input"].read()
        start_response("400 Bad Request", [("Content-Type", "application/json")])
        return [b'{"status":"error"}']

    middleware = WebhookJsonNormalizationMiddleware(fake_app)

    # 1. Malformed JSON -> CONTENT_TYPE rewritten to text/plain, raw body preserved
    env_bad = {
        "PATH_INFO": "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": "9",
        "wsgi.input": io.BytesIO(b"{bad_json"),
    }
    middleware(env_bad, lambda status, headers: None)
    assert captured["content_type"] == "text/plain"
    assert captured["body"] == b"{bad_json"

    # 2. Empty body -> CONTENT_TYPE rewritten to text/plain
    env_empty = {
        "PATH_INFO": "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": "0",
        "wsgi.input": io.BytesIO(b""),
    }
    middleware(env_empty, lambda status, headers: None)
    assert captured["content_type"] == "text/plain"
    assert captured["body"] == b""

    # 3. Valid JSON object -> CONTENT_TYPE kept as application/json
    valid_payload = b'{"update_id": 1, "message": {"chat": {"id": 1}, "text": "/start"}}'
    env_ok = {
        "PATH_INFO": "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(valid_payload)),
        "wsgi.input": io.BytesIO(valid_payload),
    }
    middleware(env_ok, lambda status, headers: None)
    assert captured["content_type"] == "application/json"
    assert captured["body"] == valid_payload
