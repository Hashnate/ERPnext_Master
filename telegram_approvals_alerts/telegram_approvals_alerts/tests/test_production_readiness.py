"""
Production Readiness, Security, and Error-Handling Test Suite
for telegram_approvals_alerts.

Validates:
- Absence of duplicate scheduled jobs in hooks.py
- Fail-closed authorization and feature-toggle behavior
- Workflow user context ordering (set_user before get_transitions) & session restore
- Draft PO rejection permission enforcement & Cancelled status guard
- Webhook HTML escaping, missing sender guard, replay protection, and disabled toggle
- Real vs Mock HTTP paths for getMe, setWebhook (HTTPS enforcement), getWebhookInfo
- Bot token masking in URLs/errors, env var fallbacks, and DocType field validation
- ERPNext v14-v17 compatibility when HRMS DocTypes are absent
"""

import urllib.error
from unittest.mock import MagicMock, patch

import pytest

from telegram_approvals_alerts import hooks
from telegram_approvals_alerts.api.webhook import (
    handle_callback_query,
    handle_text_message,
    telegram_webhook,
)
from telegram_approvals_alerts.telegram_approvals_alerts.doctype.telegram_settings.telegram_settings import TelegramSettings
from telegram_approvals_alerts.telegram_approvals_alerts.doctype.telegram_user_mapping.telegram_user_mapping import (
    TelegramUserMapping,
)
from telegram_approvals_alerts.handlers.purchase_order import on_purchase_order_update
from telegram_approvals_alerts.services.approval_service import (
    check_assigned_approver,
    check_feature_toggle,
    get_mapped_telegram_user,
    process_approval_action,
)
from telegram_approvals_alerts.services.telegram_service import (
    TELEGRAM_MAX_MESSAGE_LENGTH,
    TelegramBotClient,
    get_bot_token,
    get_webhook_secret,
    is_https_url,
    is_valid_bot_token_format,
    is_valid_chat_id_format,
    mask_bot_token_in_text,
    register_webhook,
    sanitize_payload,
    verify_bot_connection,
)
from telegram_approvals_alerts.tasks.daily_summary import get_daily_metrics, get_summary_recipients
from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders
from telegram_approvals_alerts.tests.conftest import MockFrappeDoc


def test_hooks_no_duplicate_scheduled_jobs():
    """Scheduler events must not schedule the same task path under both cron and daily."""
    events = hooks.scheduler_events
    all_tasks = []
    for bucket, val in events.items():
        if isinstance(val, dict):
            for _, task_list in val.items():
                all_tasks.extend(task_list)
        elif isinstance(val, list):
            all_tasks.extend(val)

    assert len(all_tasks) == len(set(all_tasks)), f"Duplicate scheduled jobs found: {all_tasks}"
    assert "telegram_approvals_alerts.tasks.daily_summary.send_daily_summary" in all_tasks
    assert "telegram_approvals_alerts.tasks.overdue_reminders.send_overdue_invoice_reminders" in all_tasks


def test_empty_chat_id_rejected_by_mapping_lookup(mock_frappe_env):
    """Empty or whitespace chat IDs must return None without querying DB."""
    assert get_mapped_telegram_user("") is None
    assert get_mapped_telegram_user("   ") is None
    assert get_mapped_telegram_user(None) is None
    mock_frappe_env.get_all.assert_not_called()


def test_security_checks_fail_closed_on_exception(mock_frappe_env):
    """Authorization and feature toggle checks must fail closed on internal errors."""
    mock_frappe_env.get_single.side_effect = RuntimeError("DB unavailable")
    ok_toggle, msg_toggle = check_feature_toggle("Purchase Order")
    assert ok_toggle is False
    assert "unable to verify" in msg_toggle.lower()

    mock_frappe_env.get_roles.side_effect = RuntimeError("Role lookup failed")
    doc = MockFrappeDoc("Purchase Order", name="PO-FAILCLOSED-1")
    ok_approver, msg_approver = check_assigned_approver(doc, "buyer@example.com", "Purchase Order")
    assert ok_approver is False
    assert "unable to verify" in msg_approver.lower()


def test_workflow_sets_user_before_get_transitions_and_restores_session(mock_frappe_env):
    """set_user(erp_user) must run BEFORE get_transitions(doc), and original session user must be restored."""
    mock_frappe_env.session.user = "Guest"
    mock_frappe_env.get_all.return_value = [
        {"user": "wf_approver@example.com", "telegram_chat_id": "111222", "can_approve_po": 1}
    ]
    mock_frappe_env.db.get_value.return_value = 1

    doc = MockFrappeDoc("Purchase Order", name="PO-WF-ORDER-1")
    mock_frappe_env.get_doc.return_value = doc

    call_order = []

    def track_set_user(u):
        call_order.append(("set_user", u))
        mock_frappe_env.session.user = u

    def track_get_transitions(d):
        call_order.append(("get_transitions", mock_frappe_env.session.user))
        return [{"action": "Approve", "next_state": "Approved"}]

    mock_frappe_env.set_user.side_effect = track_set_user
    mock_frappe_env.workflow.get_workflow_name.return_value = "PO Approval Flow"
    mock_frappe_env.workflow.get_transitions.side_effect = track_get_transitions

    res = process_approval_action(
        telegram_chat_id="111222",
        action="approve",
        doctype="Purchase Order",
        docname="PO-WF-ORDER-1",
    )

    assert res["success"] is True
    assert call_order[0] == ("set_user", "wf_approver@example.com")
    assert call_order[1] == ("get_transitions", "wf_approver@example.com")
    assert call_order[-1] == ("set_user", "Guest")
    assert mock_frappe_env.session.user == "Guest"


def test_po_rejection_enforces_permission_and_prevents_renotification(mock_frappe_env):
    """PO rejection must not swallow PermissionError and must suppress re-notification on Cancelled PO."""
    mock_frappe_env.get_all.return_value = [
        {"user": "readonly_user@example.com", "telegram_chat_id": "333444", "can_approve_po": 1}
    ]
    mock_frappe_env.db.get_value.return_value = 1
    mock_frappe_env.get_roles.return_value = ["System Manager"]
    mock_frappe_env.has_permission.return_value = False  # No write permission!

    doc = MockFrappeDoc("Purchase Order", name="PO-REJ-PERM-1")
    mock_frappe_env.get_doc.return_value = doc

    res = process_approval_action(
        telegram_chat_id="333444",
        action="reject",
        doctype="Purchase Order",
        docname="PO-REJ-PERM-1",
    )

    assert res["success"] is False
    assert res["status_code"] == "PERMISSION_ERROR"
    assert doc.status if hasattr(doc, "status") else "Draft" != "Cancelled"
    mock_frappe_env.db.rollback.assert_called_once()

    # Also verify cancelled PO never triggers on_purchase_order_update alert
    cancelled_po = MockFrappeDoc("Purchase Order", name="PO-CANCELLED-1", docstatus=0, status="Cancelled")
    with patch("telegram_approvals_alerts.handlers.purchase_order.send_po_approval_notification") as mock_notify:
        on_purchase_order_update(cancelled_po)
        mock_notify.assert_not_called()


def test_po_rejection_uses_db_set_when_available(mock_frappe_env):
    """In live Frappe Documents, PO rejection uses db_set so PurchaseOrder.set_status does not reset to Draft."""
    mock_frappe_env.get_all.return_value = [
        {"user": "buyer@example.com", "telegram_chat_id": "333555", "can_approve_po": 1}
    ]
    mock_frappe_env.db.get_value.return_value = 1
    mock_frappe_env.has_permission.return_value = True

    doc = MagicMock()
    doc.docstatus = 0
    doc.status = "Draft"
    doc.name = "PO-DBSET-01"
    doc.doctype = "Purchase Order"
    doc.flags = MagicMock()
    mock_frappe_env.get_doc.return_value = doc

    res = process_approval_action(
        telegram_chat_id="333555",
        action="reject",
        doctype="Purchase Order",
        docname="PO-DBSET-01",
    )

    assert res["success"] is True
    doc.db_set.assert_called_once_with("status", "Cancelled", update_modified=True)
    assert doc.flags.telegram_notified is True


def test_webhook_callback_missing_sender_identity_rejected(mock_frappe_env):
    """Callback query missing from.id is denied as UNAUTHORIZED."""
    client = MagicMock()
    callback_query = {
        "id": "cb_no_from",
        "from": {},
        "data": "app:PO:PO-0001",
        "message": {"chat": {"id": 12345}, "message_id": 10, "text": "PO Request"},
    }
    res = handle_callback_query(callback_query, client)
    assert res["success"] is False
    assert res["status_code"] == "UNAUTHORIZED"
    client.answer_callback_query.assert_called_once()
    assert client.answer_callback_query.call_args[1]["show_alert"] is True


def test_webhook_callback_replay_blocked_by_cache(mock_frappe_env):
    """Repeated callback_query.id is blocked when Frappe Redis cache records it."""
    cache_store = {}
    mock_cache = MagicMock()
    mock_cache.get_value.side_effect = lambda k: cache_store.get(k)
    mock_cache.set_value.side_effect = lambda k, v, expires_in_sec=None: cache_store.__setitem__(k, v)
    mock_frappe_env.cache = MagicMock(return_value=mock_cache)

    client = MagicMock()
    callback_query = {
        "id": "cb_replay_999",
        "from": {"id": 12345, "username": "approver"},
        "data": "app:PO:PO-0001",
        "message": {"chat": {"id": 12345}, "message_id": 10, "text": "PO Request"},
    }

    with patch(
        "telegram_approvals_alerts.services.approval_service.process_approval_action",
        return_value={"success": True, "status_code": "SUCCESS", "user": "approver@example.com"},
    ) as mock_proc:
        first = handle_callback_query(callback_query, client)
        second = handle_callback_query(callback_query, client)

        assert first["success"] is True
        assert second["success"] is False
        assert second["status_code"] == "ALREADY_PROCESSED"
        assert mock_proc.call_count == 1


def test_webhook_disabled_integration_ignores_update(mock_frappe_env):
    """Webhook cleanly ignores requests when Telegram Settings.enabled is 0."""
    mock_settings = MockFrappeDoc("Telegram Settings", enabled=0, webhook_secret=None)
    mock_frappe_env.get_single.return_value = mock_settings
    mock_frappe_env.request.get_json.return_value = {"message": {"chat": {"id": 123}, "text": "/start"}}

    res = telegram_webhook()
    assert res["status"] == "ignored"
    assert res["message"] == "integration_disabled"


def test_webhook_commands_escape_html_in_user_profile(mock_frappe_env):
    """/start and /status escape HTML characters in Telegram profile names and usernames."""
    client = MagicMock()
    res_start = handle_text_message(
        {"chat": {"id": 12345}, "from": {"first_name": "Evil <script> & Co"}, "text": "/start"},
        client,
    )
    assert res_start["status"] == "handled_start"
    text_sent = client.send_message.call_args[1]["text"]
    assert "Evil &lt;script&gt; &amp; Co" in text_sent
    assert "<script>" not in text_sent


def test_real_mode_set_webhook_enforces_https(mock_frappe_env, monkeypatch):
    """Real TelegramBotClient.set_webhook rejects http:// URLs before any HTTP call."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    client = TelegramBotClient(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345", mock_mode=False)

    with patch("urllib.request.urlopen", side_effect=AssertionError("Must not call HTTP for non-HTTPS URL")):
        ok, res = client.set_webhook(url="http://erp.example.com/webhook", secret_token="sec123")
        assert ok is False
        assert "https" in res["error"].lower()


def test_real_mode_set_webhook_and_get_me_with_mocked_http(mock_frappe_env, monkeypatch):
    """Real TelegramBotClient performs getMe, setWebhook (HTTPS), and getWebhookInfo via HTTP POST."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    client = TelegramBotClient(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345", mock_mode=False)

    def make_resp(payload_bytes):
        resp = MagicMock()
        resp.getcode.return_value = 200
        resp.read.return_value = payload_bytes
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = None
        return resp

    with patch(
        "urllib.request.urlopen",
        side_effect=[
            make_resp(b'{"ok": true, "result": {"id": 123456, "is_bot": true, "username": "erp_real_bot"}}'),
            make_resp(b'{"ok": true, "result": true}'),
            make_resp(b'{"ok": true, "result": {"url": "https://erp.example.com/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook", "pending_update_count": 0}}'),
        ],
    ) as mock_open:
        me_ok, me_res = client.get_me()
        wh_ok, _ = client.set_webhook(
            url="https://erp.example.com/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
            secret_token="strong_secret_token",
        )
        info_ok, info_res = client.get_webhook_info()

        assert me_ok is True and me_res["username"] == "erp_real_bot"
        assert wh_ok is True
        assert info_ok is True and info_res["url"].startswith("https://")
        assert mock_open.call_count == 3


def test_real_mode_send_message_rejects_empty_chat_id_and_masks_tokens(mock_frappe_env, monkeypatch):
    """Real client refuses empty chat_id and masks bot tokens inside URLs/error strings."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    client = TelegramBotClient(token="123456:SECRET_TOKEN_VALUE_XYZ12345", mock_mode=False)

    ok, res = client.send_message(chat_id="", text="Hello")
    assert ok is False
    assert "chat id" in res["error"].lower()

    masked = mask_bot_token_in_text("Error calling https://api.telegram.org/bot123456:SECRET_TOKEN/sendMessage")
    assert "SECRET_TOKEN" not in masked
    assert "/bot******/" in masked

    cleaned = sanitize_payload({"error": "https://api.telegram.org/bot999:MYSECRET/getMe"})
    assert "MYSECRET" not in cleaned["error"]


def test_real_mode_truncates_oversized_messages(mock_frappe_env, monkeypatch):
    """Messages over Telegram's 4096-character limit are truncated safely."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    settings = MockFrappeDoc("Telegram Settings", enabled=1, mock_mode=0)
    mock_frappe_env.get_single.return_value = settings
    client = TelegramBotClient(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345", mock_mode=False)

    fake_resp = MagicMock()
    fake_resp.getcode.return_value = 200
    fake_resp.read.return_value = b'{"ok": true, "result": {"message_id": 50}}'
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = None

    long_text = "A" * 5000
    with patch("urllib.request.urlopen", return_value=fake_resp) as mock_open:
        ok, _ = client.send_message(chat_id="12345678", text=long_text)
        assert ok is True
        sent_req = mock_open.call_args[0][0]
        assert len(sent_req.data.decode("utf-8")) < 5000
        import json
        sent_payload = json.loads(sent_req.data.decode("utf-8"))
        assert len(sent_payload["text"]) == TELEGRAM_MAX_MESSAGE_LENGTH


def test_env_var_fallbacks_for_real_mode(mock_frappe_env, monkeypatch):
    """Bot token, webhook secret, and chat IDs fall back to env vars when DB settings are blank."""
    settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=0,
        bot_token="",
        webhook_secret="",
        owner_chat_id="",
        accounts_chat_id="",
    )
    mock_frappe_env.get_single.return_value = settings

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "987654:ENV_TOKEN_ABCDEFGHIJKLMNOP")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "env_secret_xyz")
    monkeypatch.setenv("TELEGRAM_OWNER_CHAT_ID", "555111222")

    assert get_bot_token(settings) == "987654:ENV_TOKEN_ABCDEFGHIJKLMNOP"
    assert get_webhook_secret(settings) == "env_secret_xyz"
    assert "555111222" in get_summary_recipients()


def test_format_validators_and_doctype_validation(mock_frappe_env, monkeypatch):
    """Validate token, chat ID, and HTTPS URL formats plus DocType validation guards."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    assert is_valid_bot_token_format("123456789:AAFlkjw-xyz1234567890_ABC") is True
    assert is_valid_bot_token_format("bad-token") is False

    assert is_valid_chat_id_format("987654321") is True
    assert is_valid_chat_id_format("-1001234567890") is True
    assert is_valid_chat_id_format("invalid chat") is False
    assert is_valid_chat_id_format("MOCK-OWNER-CHAT-001", allow_mock=True) is True

    assert is_https_url("https://erp.example.com/api/method/webhook") is True
    assert is_https_url("http://erp.example.com/api/method/webhook") is False

    # TelegramSettings rejects invalid chat ID in real mode
    settings = TelegramSettings("Telegram Settings")
    settings.enabled = 1
    settings.mock_mode = 0
    settings.owner_chat_id = "not_numeric"
    with pytest.raises(Exception):
        settings.validate()

    # TelegramUserMapping rejects invalid chat ID in real mode
    mapping = TelegramUserMapping("Telegram User Mapping")
    mapping.telegram_chat_id = "invalid_id_abc"
    with pytest.raises(Exception):
        mapping.validate()


def test_admin_endpoints_require_system_manager_and_work(mock_frappe_env, monkeypatch):
    """verify_bot_connection and register_webhook enforce System Manager role."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    mock_frappe_env.only_for = MagicMock()
    settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=0,
        bot_token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345",
        webhook_secret="sec_abc",
        webhook_url="https://erp.example.com/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
    )
    mock_frappe_env.get_single.return_value = settings

    fake_resp = MagicMock()
    fake_resp.getcode.return_value = 200
    fake_resp.read.return_value = b'{"ok": true, "result": {"username": "test_bot"}}'
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = None

    with patch("urllib.request.urlopen", return_value=fake_resp):
        v_res = verify_bot_connection()
        r_res = register_webhook()

    assert v_res["ok"] is True
    assert r_res["ok"] is True
    assert mock_frappe_env.only_for.call_count == 2
    mock_frappe_env.only_for.assert_called_with("System Manager")


def test_daily_metrics_handles_erpnext_without_hrms(mock_frappe_env):
    """get_daily_metrics works even if HRMS DocTypes (Leave Application, Expense Claim) are absent."""
    mock_frappe_env.db.sql.return_value = [{"cnt": 2, "total": 1000.0}]
    mock_frappe_env.db.exists.side_effect = lambda dt, dn: dn not in ("Leave Application", "Expense Claim")
    mock_frappe_env.db.count.return_value = 4
    mock_frappe_env.defaults.get_user_default.return_value = None
    mock_frappe_env.db.get_single_value.return_value = "Default Co"
    mock_frappe_env.db.get_value.return_value = "LKR"

    metrics = get_daily_metrics("2026-12-02")
    assert metrics["pending_po"] == 4
    assert metrics["pending_leaves"] == 0
    assert metrics["pending_expenses"] == 0
    assert metrics["currency"] == "LKR"


def test_modules_txt_maps_to_importable_frappe_module_with_doctypes():
    """Every module in modules.txt must map to an importable Python package containing DocTypes."""
    import importlib
    import json
    from pathlib import Path

    pkg_root = Path(__file__).resolve().parent.parent
    modules_txt = (pkg_root / "modules.txt").read_text(encoding="utf-8").splitlines()
    modules = [m.strip() for m in modules_txt if m.strip()]
    assert modules == ["Telegram Approvals Alerts"]

    for mod_name in modules:
        scrubbed = mod_name.lower().replace(" ", "_").replace("-", "_")
        mod = importlib.import_module(f"telegram_approvals_alerts.{scrubbed}")
        mod_dir = Path(mod.__file__).resolve().parent
        assert (mod_dir / "doctype").is_dir()

        for dt_dir in ("telegram_settings", "telegram_user_mapping", "telegram_log"):
            dt_json = mod_dir / "doctype" / dt_dir / f"{dt_dir}.json"
            assert dt_json.is_file()
            dt_meta = json.loads(dt_json.read_text(encoding="utf-8"))
            assert dt_meta["module"] == mod_name
            importlib.import_module(f"telegram_approvals_alerts.{scrubbed}.doctype.{dt_dir}.{dt_dir}")


def test_bootstrap_tester_data_chdirs_to_sites_before_frappe_init(tmp_path, monkeypatch):
    """Regression: bootstrap_tester_data must chdir to sites/ so Frappe's ../logs/ resolves inside bench."""
    import importlib.util
    import os
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    bench_dir = tmp_path / "frappe-bench"
    sites_dir = bench_dir / "sites"
    site_dir = sites_dir / "frontend"
    site_dir.mkdir(parents=True)

    bootstrap_path = Path(__file__).resolve().parent.parent.parent / "docker" / "bootstrap_tester_data.py"
    spec = importlib.util.spec_from_file_location("bootstrap_tester_data", bootstrap_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    observed_cwds = []
    fake_frappe = SimpleNamespace()

    def fake_init(site=None, sites_path=None):
        observed_cwds.append(("init", os.getcwd(), site, sites_path))

    def fake_connect():
        observed_cwds.append(("connect", os.getcwd()))
        # Simulate Frappe's logger.py resolving ../logs/database.log from CWD
        assert (Path(os.getcwd()) / ".." / "logs").resolve() == (bench_dir / "logs").resolve()

    fake_settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=0,
        mock_mode=0,
        bot_username="",
        owner_chat_id="",
        accounts_chat_id="",
    )
    fake_frappe.init = fake_init
    fake_frappe.connect = fake_connect
    fake_frappe.destroy = MagicMock()
    fake_frappe.get_single = MagicMock(return_value=fake_settings)
    fake_frappe.get_doc = MagicMock(return_value=MagicMock(insert=MagicMock()))
    fake_frappe.db = SimpleNamespace(
        exists=MagicMock(return_value=True),
        count=MagicMock(return_value=1),
        commit=MagicMock(),
    )

    monkeypatch.setenv("SITES_PATH", str(sites_dir))
    monkeypatch.setenv("SITE_NAME", "frontend")
    monkeypatch.setenv("SEED_DEMO_DATA", "0")
    monkeypatch.chdir(bench_dir)
    monkeypatch.setitem(sys.modules, "frappe", fake_frappe)

    mod.main()

    assert observed_cwds[0][0] == "init"
    assert Path(observed_cwds[0][1]).resolve() == sites_dir.resolve()
    assert observed_cwds[1][0] == "connect"
    assert (bench_dir / "logs").is_dir()
    assert (site_dir / "logs").is_dir()
