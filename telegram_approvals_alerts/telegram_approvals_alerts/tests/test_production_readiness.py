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


def _load_bootstrap_module():
    import importlib.util
    from pathlib import Path

    bootstrap_path = Path(__file__).resolve().parent.parent.parent / "docker" / "bootstrap_tester_data.py"
    spec = importlib.util.spec_from_file_location("bootstrap_tester_data_cc", bootstrap_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_cost_center_fake_frappe(initial_ccs=None, company_defaults=None, abbr="DAC"):
    from types import SimpleNamespace

    company_name = "Demo Agri Corp"
    companies = {
        company_name: {
            "abbr": abbr,
            "cost_center": (company_defaults or {}).get("cost_center"),
            "round_off_cost_center": (company_defaults or {}).get("round_off_cost_center"),
            "depreciation_cost_center": (company_defaults or {}).get("depreciation_cost_center"),
        }
    }
    cost_centers = dict(initial_ccs or {})
    inserted = []

    def db_exists(dt, name_or_filters=None):
        if dt == "DocType":
            return name_or_filters in ("Cost Center", "Expense Claim", "Expense Claim Type")
        if dt == "Cost Center" and isinstance(name_or_filters, str):
            return name_or_filters in cost_centers
        return False

    def db_get_value(dt, filters, fieldname=None, as_dict=False):
        if dt == "Company":
            c = companies.get(filters)
            if not c:
                return None
            return c.get(fieldname)
        if dt == "Cost Center":
            if isinstance(filters, str):
                cc = cost_centers.get(filters)
                if not cc:
                    return None
                if isinstance(fieldname, list):
                    res = {k: cc.get(k) for k in fieldname}
                    return res if as_dict else tuple(res[k] for k in fieldname)
                return cc.get(fieldname)
            if isinstance(filters, dict):
                for cc_name, cc in cost_centers.items():
                    if all(cc.get(k) == v for k, v in filters.items()):
                        return cc_name
                return None
        return None

    def db_set_value(dt, name, fieldname, value):
        if dt == "Company" and name in companies:
            companies[name][fieldname] = value
        elif dt == "Cost Center" and name in cost_centers:
            cost_centers[name][fieldname] = value

    def get_doc(payload):
        doc = SimpleNamespace(**payload)
        doc.flags = SimpleNamespace()

        def insert(ignore_permissions=False):
            assert ignore_permissions is True
            if payload.get("doctype") == "Cost Center":
                cc_name = f"{payload['cost_center_name']} - {abbr}"
                if payload.get("parent_cost_center"):
                    parent = cost_centers[payload["parent_cost_center"]]
                    assert parent["is_group"] == 1
                    assert parent["company"] == payload["company"]
                else:
                    assert payload.get("is_group") == 1
                    assert getattr(doc.flags, "ignore_mandatory", False) is True
                cost_centers[cc_name] = {
                    "company": payload["company"],
                    "cost_center_name": payload["cost_center_name"],
                    "is_group": payload.get("is_group", 0),
                    "disabled": payload.get("disabled", 0),
                    "parent_cost_center": payload.get("parent_cost_center"),
                }
                doc.name = cc_name
                inserted.append(dict(cost_centers[cc_name], name=cc_name))
            return doc

        doc.insert = insert
        return doc

    fake_frappe = SimpleNamespace(
        db=SimpleNamespace(exists=db_exists, get_value=db_get_value, set_value=db_set_value),
        get_doc=get_doc,
        get_meta=lambda dt: SimpleNamespace(has_field=lambda f: f in companies[company_name]),
        clear_document_cache=MagicMock(),
    )
    return fake_frappe, companies, cost_centers, inserted


def test_ensure_company_cost_center_creates_hierarchy_and_updates_company():
    """When no Cost Center exists for the test company, create root group + leaf Cost Center."""
    mod = _load_bootstrap_module()
    fake_frappe, companies, cost_centers, inserted = _make_cost_center_fake_frappe(
        initial_ccs={
            "Main - OTHER": {"company": "Other Co", "is_group": 0, "disabled": 0, "parent_cost_center": "Other Co - OTHER"}
        }
    )

    cc_name = mod.ensure_company_cost_center(fake_frappe, "Demo Agri Corp")

    assert cc_name == "Main - DAC"
    assert cost_centers["Demo Agri Corp - DAC"]["is_group"] == 1
    assert cost_centers["Demo Agri Corp - DAC"]["parent_cost_center"] is None
    assert cost_centers["Main - DAC"]["is_group"] == 0
    assert cost_centers["Main - DAC"]["disabled"] == 0
    assert cost_centers["Main - DAC"]["company"] == "Demo Agri Corp"
    assert cost_centers["Main - DAC"]["parent_cost_center"] == "Demo Agri Corp - DAC"
    assert companies["Demo Agri Corp"]["cost_center"] == "Main - DAC"
    assert len(inserted) == 2


def test_ensure_company_cost_center_reuses_active_company_leaf_and_ignores_invalid():
    """Reuses active leaf Cost Center of the same company while ignoring disabled/wrong-company defaults."""
    mod = _load_bootstrap_module()
    fake_frappe, companies, _, inserted = _make_cost_center_fake_frappe(
        initial_ccs={
            "Wrong Co - OTH": {"company": "Other Co", "is_group": 0, "disabled": 0},
            "Disabled - DAC": {"company": "Demo Agri Corp", "is_group": 0, "disabled": 1},
            "Demo Agri Corp - DAC": {"company": "Demo Agri Corp", "is_group": 1, "disabled": 0},
            "Main - DAC": {"company": "Demo Agri Corp", "is_group": 0, "disabled": 0, "parent_cost_center": "Demo Agri Corp - DAC"},
        },
        company_defaults={"cost_center": "Wrong Co - OTH"},
    )

    cc_name = mod.ensure_company_cost_center(fake_frappe, "Demo Agri Corp")

    assert cc_name == "Main - DAC"
    assert companies["Demo Agri Corp"]["cost_center"] == "Main - DAC"
    assert inserted == []


def test_assign_expense_claim_cost_center_and_preserve_expense_accounts():
    """Assigns valid Cost Center to every Expense Claim expense row and preserves Expense Claim Type accounts."""
    mod = _load_bootstrap_module()
    fake_frappe, _, _, _ = _make_cost_center_fake_frappe(
        initial_ccs={
            "Main - DAC": {"company": "Demo Agri Corp", "is_group": 0, "disabled": 0},
            "Field Ops - DAC": {"company": "Demo Agri Corp", "is_group": 0, "disabled": 0},
            "Other - OTH": {"company": "Other Co", "is_group": 0, "disabled": 0},
        },
        company_defaults={"cost_center": "Main - DAC"},
    )

    ec_doc = MockFrappeDoc(
        "Expense Claim",
        name="HR-EXP-2026-0001",
        company="Demo Agri Corp",
        cost_center="",
        expenses=[
            MockFrappeDoc("Expense Claim Detail", idx=1, expense_type="Travel", default_account="Travel Expenses - DAC", cost_center=""),
            MockFrappeDoc("Expense Claim Detail", idx=2, expense_type="Food", default_account="Food Expenses - DAC", cost_center="Other - OTH"),
            MockFrappeDoc("Expense Claim Detail", idx=3, expense_type="Calls", default_account="Phone Expenses - DAC", cost_center="Field Ops - DAC"),
        ],
    )

    updated = mod.assign_expense_claim_cost_center(fake_frappe, ec_doc, "Main - DAC")

    assert updated is True
    assert ec_doc.cost_center == "Main - DAC"
    assert ec_doc.expenses[0].cost_center == "Main - DAC"
    assert ec_doc.expenses[1].cost_center == "Main - DAC"
    assert ec_doc.expenses[2].cost_center == "Field Ops - DAC"
    assert ec_doc.expenses[0].default_account == "Travel Expenses - DAC"
    assert ec_doc.expenses[1].default_account == "Food Expenses - DAC"
    assert ec_doc.expenses[2].default_account == "Phone Expenses - DAC"

    # Simulate HRMS validate_account_details() check before submit
    for row in ec_doc.expenses:
        assert row.cost_center, f"Row {row.idx}: Cost Center is required in the expenses table"


def test_live_qa_scripts_assign_cost_center_before_expense_claim_submit():
    """Static guard: verify_live_stack.py and verify_live_qa_extended.py resolve and assign Cost Center."""
    from pathlib import Path

    docker_dir = Path(__file__).resolve().parent.parent.parent / "docker"
    for script_name in ("verify_live_stack.py", "verify_live_qa_extended.py"):
        src = (docker_dir / script_name).read_text(encoding="utf-8")
        assert "ensure_company_cost_center" in src, f"{script_name} must resolve company Cost Center"
        assert "assign_expense_claim_cost_center" in src, f"{script_name} must assign Cost Center to Expense Claim rows"
        assert '"cost_center": cost_center' in src, f"{script_name} must pass cost_center in Expense Claim payloads"

