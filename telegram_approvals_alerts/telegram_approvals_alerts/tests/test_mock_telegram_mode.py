"""
Automated Test Suite for MOCK TELEGRAM API MODE.

Covers every requirement without requiring a real Telegram Bot Token or Chat ID:
1. No real Telegram Bot Token required.
2. No real Telegram Chat ID required.
3. Mock Telegram API client functionality (sendMessage, editMessageText, answerCallbackQuery, getMe).
4. Simulated Telegram message sending without external network calls.
5. Simulated Approve and Reject inline button callbacks via webhook handler.
6. Purchase Order approval & rejection end-to-end.
7. Leave Application approval & rejection end-to-end.
8. Expense Claim approval & rejection end-to-end.
9. Daily owner business summary without real token or chat ID.
10. Overdue invoice reminders without real token or chat ID (+ customer email guard).
11. Email notifications using mocked frappe.sendmail functionality.
12. Persistent saving of mock messages, callbacks, and results in log files & Telegram Log.
13. Preservation of real Telegram API integration when Mock Mode is disabled.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from telegram_approvals_alerts.telegram_approvals_alerts.doctype.telegram_user_mapping.telegram_user_mapping import (
    TelegramUserMapping,
)
from telegram_approvals_alerts.handlers.expense_claim import on_expense_claim_insert
from telegram_approvals_alerts.handlers.leave_application import on_leave_application_insert
from telegram_approvals_alerts.handlers.purchase_order import on_purchase_order_insert
from telegram_approvals_alerts.services.email_service import (
    send_approval_confirmation_email,
    send_approval_request_email,
    send_customer_overdue_email,
)
from telegram_approvals_alerts.services.mock_telegram_client import (
    DEFAULT_MOCK_ACCOUNTS_CHAT_ID,
    DEFAULT_MOCK_OWNER_CHAT_ID,
    MockTelegramBotClient,
    generate_virtual_chat_id,
    reset_shared_mock_client,
)
from telegram_approvals_alerts.services.telegram_service import (
    TelegramBotClient,
    get_telegram_client,
    is_mock_mode_enabled,
)
from telegram_approvals_alerts.tasks.daily_summary import send_daily_summary
from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders
from telegram_approvals_alerts.tests.conftest import MockFrappeDoc


@pytest.fixture
def mock_tg_env(mock_frappe_env, tmp_path, monkeypatch):
    """Configure clean Mock Telegram API Mode environment with isolated temp log dir."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "1")
    monkeypatch.setenv("TELEGRAM_MOCK_LOG_DIR", str(tmp_path))

    client = reset_shared_mock_client(log_dir=tmp_path, persist_logs=True)

    settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=1,
        bot_token=None,
        webhook_secret=None,
        owner_chat_id=None,
        accounts_chat_id=None,
        enable_po_approval=1,
        enable_leave_approval=1,
        enable_expense_approval=1,
        enable_daily_summary=1,
        enable_overdue_reminders=1,
        enable_customer_email_reminders=0,
    )
    mock_frappe_env.get_single.return_value = settings
    mock_frappe_env.db.get_value.return_value = 1

    # Capture Telegram Log inserts in memory for assertions
    telegram_logs = []

    def fake_new_doc(doctype, **kwargs):
        doc = MockFrappeDoc(doctype, **kwargs)
        if doctype == "Telegram Log":
            telegram_logs.append(doc)
        return doc

    mock_frappe_env.new_doc.side_effect = fake_new_doc

    return {
        "frappe": mock_frappe_env,
        "client": client,
        "settings": settings,
        "log_dir": tmp_path,
        "telegram_logs": telegram_logs,
    }


def test_mock_client_works_without_real_token_or_chat_id(mock_tg_env):
    """Mock client requires neither a real Bot Token nor a real Chat ID, and makes zero HTTP calls."""
    with patch("urllib.request.urlopen", side_effect=AssertionError("Real HTTP call must not occur")):
        client = TelegramBotClient(token=None)
        assert client.is_mock is True
        assert client.is_configured is True

        ok, me = client._call_api("getMe", {})
        assert ok is True
        assert me["is_bot"] is True
        assert me["mock_mode"] is True

        sent_ok, sent_res = client.send_message(
            chat_id="",
            text="<b>Mock message without chat ID</b>",
            reference_doctype="Purchase Order",
            reference_name="PO-MOCK-0001",
        )
        assert sent_ok is True
        assert sent_res["mock_mode"] is True
        assert sent_res["chat"]["id"].startswith("MOCK-CHAT-")
        assert sent_res["message_id"] >= 1001


def test_real_telegram_integration_preserved_when_mock_disabled(mock_frappe_env, monkeypatch):
    """Production real Telegram Bot API mode stays intact when Mock Mode is disabled."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    settings = MockFrappeDoc("Telegram Settings", enabled=1, mock_mode=0, bot_token="REAL:TOKEN")
    mock_frappe_env.get_single.return_value = settings

    assert is_mock_mode_enabled(settings) is False
    prod_client = get_telegram_client(token="123456:REAL-BOT-TOKEN", mock_mode=False)
    assert prod_client.is_mock is False
    assert prod_client.is_configured is True

    fake_response = MagicMock()
    fake_response.getcode.return_value = 200
    fake_response.read.return_value = b'{"ok": true, "result": {"message_id": 777}}'
    fake_response.__enter__.return_value = fake_response
    fake_response.__exit__.return_value = None

    with patch("urllib.request.urlopen", return_value=fake_response) as mock_urlopen:
        ok, res = prod_client.send_message(chat_id="987654321", text="Real mode test")
        assert ok is True
        assert res["message_id"] == 777
        mock_urlopen.assert_called_once()


def test_mock_user_mapping_auto_generates_virtual_chat_id(mock_tg_env):
    """TelegramUserMapping automatically assigns a deterministic virtual Chat ID in Mock Mode."""
    mapping = TelegramUserMapping("Telegram User Mapping")
    mapping.user = "manager@company.local"
    mapping.telegram_chat_id = ""
    mapping.telegram_username = " @mock_mgr "
    mapping.validate()

    assert mapping.telegram_chat_id.startswith("MOCK-CHAT-")
    assert mapping.telegram_chat_id == generate_virtual_chat_id("manager@company.local")
    assert mapping.telegram_username == "mock_mgr"


def test_mock_purchase_order_approval_and_duplicate_guard(mock_tg_env):
    """Simulate full Purchase Order approval flow via Mock Telegram API Mode."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]

    virtual_chat_id = generate_virtual_chat_id("po_approver@company.local")
    frappe.get_all.return_value = [
        {
            "user": "po_approver@company.local",
            "telegram_chat_id": virtual_chat_id,
            "telegram_username": "po_mgr",
            "can_approve_po": 1,
        }
    ]

    po_doc = MockFrappeDoc(
        "Purchase Order",
        name="PO-MOCK-2026-001",
        supplier="Green Valley Farms",
        grand_total=4250.0,
        currency="USD",
        transaction_date="2026-12-02",
        owner="buyer@company.local",
        items=[MagicMock(item_code="ORGANIC-SEED", qty=10, rate=425.0)],
    )
    frappe.get_doc.return_value = po_doc

    # 1. Trigger PO insert handler (sends mock Telegram message + mocked email)
    on_purchase_order_insert(po_doc)
    assert len(client.store.sent_messages) == 1
    sent_msg = client.store.sent_messages[0]
    assert sent_msg["chat"]["id"] == virtual_chat_id
    assert "PO-MOCK-2026-001" in sent_msg["text"]
    assert sent_msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "app:PO:PO-MOCK-2026-001"
    assert frappe.sendmail.call_count == 1  # Approval request email

    # 2. Simulate clicking Approve inline button
    sim = client.simulate_button_click(
        action="approve",
        reference_doctype="Purchase Order",
        reference_name="PO-MOCK-2026-001",
        from_user_id=virtual_chat_id,
        username="po_mgr",
    )
    assert sim["result"]["success"] is True
    assert sim["result"]["status_code"] == "SUCCESS"
    assert po_doc.docstatus == 1
    assert len(po_doc.comments) == 1
    assert "Approved via Telegram" in po_doc.comments[0]["text"]
    assert frappe.sendmail.call_count == 2  # + Confirmation email
    assert sim["latest_callback_answer"]["text"] == "✅ Approved successfully!"
    assert sim["updated_message"]["reply_markup"] == {"inline_keyboard": []}
    assert "Approved" in sim["updated_message"]["text"]

    # 3. Simulate duplicate button click -> blocked
    dup = client.simulate_button_click(
        action="approve",
        reference_doctype="Purchase Order",
        reference_name="PO-MOCK-2026-001",
        from_user_id=virtual_chat_id,
        username="po_mgr",
    )
    assert dup["result"]["success"] is False
    assert dup["result"]["status_code"] == "ALREADY_PROCESSED"


def test_mock_purchase_order_rejection_flow(mock_tg_env):
    """Simulate Purchase Order rejection via Mock Reject button callback."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]

    virtual_chat_id = generate_virtual_chat_id("po_approver@company.local")
    frappe.get_all.return_value = [
        {
            "user": "po_approver@company.local",
            "telegram_chat_id": virtual_chat_id,
            "can_approve_po": 1,
        }
    ]

    po_doc = MockFrappeDoc(
        "Purchase Order",
        name="PO-MOCK-2026-002",
        supplier="High Cost Supplies",
        grand_total=9900.0,
        currency="USD",
        owner="buyer@company.local",
    )
    frappe.get_doc.return_value = po_doc

    on_purchase_order_insert(po_doc)
    sim = client.simulate_button_click(
        action="reject",
        reference_doctype="Purchase Order",
        reference_name="PO-MOCK-2026-002",
        from_user_id=virtual_chat_id,
        username="po_mgr",
    )

    assert sim["result"]["success"] is True
    assert po_doc.docstatus == 0
    assert po_doc.status == "Cancelled"
    assert "Rejected" in sim["updated_message"]["text"]
    assert sim["updated_message"]["reply_markup"] == {"inline_keyboard": []}


def test_mock_leave_application_approval_and_rejection(mock_tg_env):
    """Simulate Leave Application approval & rejection via Mock Telegram API Mode."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]

    hr_chat_id = generate_virtual_chat_id("hr_lead@company.local")
    frappe.get_all.return_value = [
        {
            "user": "hr_lead@company.local",
            "telegram_chat_id": hr_chat_id,
            "telegram_username": "hr_lead",
            "can_approve_leave": 1,
        }
    ]

    # Case A: Approval
    leave_approve = MockFrappeDoc(
        "Leave Application",
        name="HR-LAP-MOCK-001",
        employee_name="Amina Perera",
        leave_type="Annual Leave",
        from_date="2026-12-10",
        to_date="2026-12-12",
        total_leave_days=3,
        status="Open",
        leave_approver="hr_lead@company.local",
        owner="amina@company.local",
    )
    frappe.get_doc.return_value = leave_approve

    on_leave_application_insert(leave_approve)
    assert len(client.store.sent_messages) == 1
    assert "HR-LAP-MOCK-001" in client.store.sent_messages[0]["text"]

    res_app = client.simulate_button_click(
        action="approve",
        reference_doctype="Leave Application",
        reference_name="HR-LAP-MOCK-001",
        from_user_id=hr_chat_id,
        username="hr_lead",
    )
    assert res_app["result"]["success"] is True
    assert leave_approve.status == "Approved"
    assert leave_approve.docstatus == 1

    # Case B: Rejection
    leave_reject = MockFrappeDoc(
        "Leave Application",
        name="HR-LAP-MOCK-002",
        employee_name="Nimal Silva",
        leave_type="Casual Leave",
        from_date="2026-12-15",
        to_date="2026-12-16",
        total_leave_days=2,
        status="Open",
        leave_approver="hr_lead@company.local",
        owner="nimal@company.local",
    )
    frappe.get_doc.return_value = leave_reject

    on_leave_application_insert(leave_reject)
    res_rej = client.simulate_button_click(
        action="reject",
        reference_doctype="Leave Application",
        reference_name="HR-LAP-MOCK-002",
        from_user_id=hr_chat_id,
        username="hr_lead",
    )
    assert res_rej["result"]["success"] is True
    assert leave_reject.status == "Rejected"
    assert leave_reject.docstatus == 0


def test_mock_expense_claim_approval_and_rejection(mock_tg_env):
    """Simulate Expense Claim approval & rejection via Mock Telegram API Mode."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]

    fin_chat_id = generate_virtual_chat_id("finance@company.local")
    frappe.get_all.return_value = [
        {
            "user": "finance@company.local",
            "telegram_chat_id": fin_chat_id,
            "telegram_username": "fin_mgr",
            "can_approve_expense": 1,
        }
    ]

    # Case A: Approval
    exp_approve = MockFrappeDoc(
        "Expense Claim",
        name="HR-EXP-MOCK-001",
        employee_name="Kasun Jayawardena",
        total_claimed_amount=320.50,
        remark="Field visit fuel",
        approval_status="Draft",
        expense_approver="finance@company.local",
        owner="kasun@company.local",
    )
    frappe.get_doc.return_value = exp_approve

    on_expense_claim_insert(exp_approve)
    res_app = client.simulate_button_click(
        action="approve",
        reference_doctype="Expense Claim",
        reference_name="HR-EXP-MOCK-001",
        from_user_id=fin_chat_id,
        username="fin_mgr",
    )
    assert res_app["result"]["success"] is True
    assert exp_approve.approval_status == "Approved"
    assert exp_approve.docstatus == 1

    # Case B: Rejection
    exp_reject = MockFrappeDoc(
        "Expense Claim",
        name="HR-EXP-MOCK-002",
        employee_name="Kasun Jayawardena",
        total_claimed_amount=1500.00,
        remark="Unverified hotel charge",
        approval_status="Draft",
        expense_approver="finance@company.local",
        owner="kasun@company.local",
    )
    frappe.get_doc.return_value = exp_reject

    on_expense_claim_insert(exp_reject)
    res_rej = client.simulate_button_click(
        action="reject",
        reference_doctype="Expense Claim",
        reference_name="HR-EXP-MOCK-002",
        from_user_id=fin_chat_id,
        username="fin_mgr",
    )
    assert res_rej["result"]["success"] is True
    assert exp_reject.approval_status == "Rejected"
    assert exp_reject.docstatus == 0


def test_mock_daily_owner_summary_without_real_chat_id(mock_tg_env):
    """Daily owner summary works in Mock Mode even when owner_chat_id and mappings are empty."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]

    def fake_sql(query, values=None, as_dict=False):
        if "tabSales Invoice" in query:
            return [{"cnt": 8, "total": 24500.00}]
        if "tabPayment Entry" in query:
            return [{"cnt": 5, "total": 18200.00}]
        if "tabPurchase Order" in query:
            return [{"cnt": 3, "total": 6400.00}]
        return []

    frappe.db.sql.side_effect = fake_sql
    frappe.db.count.side_effect = lambda dt, filters=None: 2
    frappe.get_all.side_effect = lambda dt, **kwargs: (
        [{"parent": "owner@company.local"}] if dt == "Has Role" else []
    )

    send_daily_summary()

    assert len(client.store.sent_messages) == 1
    msg = client.store.sent_messages[0]
    assert msg["chat"]["id"] == DEFAULT_MOCK_OWNER_CHAT_ID
    assert "DAILY BUSINESS SUMMARY" in msg["text"]
    assert "24,500.00" in msg["text"]
    assert frappe.sendmail.call_count == 1
    assert "owner@company.local" in frappe.sendmail.call_args[1]["recipients"]


def test_mock_overdue_invoice_reminders_and_customer_guard(mock_tg_env):
    """Overdue invoice reminders work in Mock Mode without real Chat IDs and obey customer guard."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]
    settings = mock_tg_env["settings"]

    frappe.db.sql.return_value = [
        {
            "name": "ACC-SINV-MOCK-001",
            "customer": "CUST-FARM-01",
            "customer_name": "Sunrise Agro Mart",
            "posting_date": "2026-11-01",
            "due_date": "2026-11-10",
            "grand_total": 4000.0,
            "outstanding_amount": 1750.0,
            "currency": "USD",
        }
    ]
    frappe.get_all.side_effect = lambda dt, **kwargs: (
        [{"parent": "accounts@company.local"}] if dt == "Has Role" else []
    )
    frappe.get_doc.return_value = MockFrappeDoc("Customer", name="CUST-FARM-01", email_id="billing@sunrise.local")

    # 1. Default: customer email reminders OFF
    send_overdue_invoice_reminders()
    sent_chats = {m["chat"]["id"] for m in client.store.sent_messages}
    assert DEFAULT_MOCK_ACCOUNTS_CHAT_ID in sent_chats
    assert DEFAULT_MOCK_OWNER_CHAT_ID in sent_chats
    assert frappe.sendmail.call_count == 1  # Internal accounts email only
    assert frappe.sendmail.call_args[1]["recipients"] == ["accounts@company.local"]

    # 2. Explicitly enabled: customer reminder email ALSO sent via mocked sendmail
    settings.enable_customer_email_reminders = 1
    send_overdue_invoice_reminders()
    all_email_recipients = [
        r for call in frappe.sendmail.call_args_list for r in call[1]["recipients"]
    ]
    assert "billing@sunrise.local" in all_email_recipients


def test_mock_email_notifications_success_and_failure(mock_tg_env):
    """Verify mocked email notifications record successes and handle SMTP exceptions cleanly."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]
    mock_tg_env["settings"].enable_customer_email_reminders = 1

    ok1, _ = send_approval_request_email(
        recipients=["approver@company.local"],
        doctype="Purchase Order",
        docname="PO-EMAIL-01",
        details_html="<p>PO Details</p>",
    )
    ok2, _ = send_approval_confirmation_email(
        doctype="Purchase Order",
        docname="PO-EMAIL-01",
        action="approve",
        approver_user="approver@company.local",
        owner_user="creator@company.local",
    )
    ok3, _ = send_customer_overdue_email(
        customer_email="cust@buyer.local",
        customer_name="Buyer Co",
        invoice_name="SINV-EMAIL-01",
        due_date="2026-11-01",
        outstanding_amount=500.0,
        currency="USD",
        overdue_days=25,
    )
    assert ok1 and ok2 and ok3
    assert len(client.store.mocked_emails) == 3

    # Simulated SMTP failure
    frappe.sendmail.side_effect = RuntimeError("Mock SMTP relay down")
    ok_fail, err_msg = send_approval_request_email(
        recipients=["approver@company.local"],
        doctype="Purchase Order",
        docname="PO-EMAIL-02",
        details_html="<p>Failure test</p>",
    )
    assert ok_fail is False
    assert "Mock SMTP relay down" in err_msg
    assert "Failed (Mocked)" in client.store.mocked_emails[-1]["status"]


def test_mock_messages_and_results_saved_in_logs(mock_tg_env):
    """Verify mock messages, callbacks, and emails are persisted to JSONL, text log, and Telegram Log."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]
    log_dir = mock_tg_env["log_dir"]
    tg_logs = mock_tg_env["telegram_logs"]

    chat_id = generate_virtual_chat_id("po_approver@company.local")
    frappe.get_all.return_value = [
        {"user": "po_approver@company.local", "telegram_chat_id": chat_id, "can_approve_po": 1}
    ]
    po_doc = MockFrappeDoc("Purchase Order", name="PO-LOG-001", supplier="Log Supplier", grand_total=100.0)
    frappe.get_doc.return_value = po_doc

    on_purchase_order_insert(po_doc)
    client.simulate_button_click(
        action="approve",
        reference_doctype="Purchase Order",
        reference_name="PO-LOG-001",
        from_user_id=chat_id,
        username="log_approver",
    )

    jsonl_path = log_dir / "mock_telegram_messages.jsonl"
    text_log_path = log_dir / "mock_telegram_session.log"
    assert jsonl_path.exists()
    assert text_log_path.exists()

    entries = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    event_types = [e["event_type"] for e in entries]
    assert "MOCK_SEND_MESSAGE" in event_types
    assert "MOCK_EMAIL_DISPATCH" in event_types
    assert "MOCK_ANSWER_CALLBACK" in event_types
    assert "MOCK_EDIT_MESSAGE" in event_types
    assert "MOCK_BUTTON_CALLBACK" in event_types
    assert all(e["mode"] == "MOCK_TELEGRAM_API" for e in entries)
    send_entry = next(e for e in entries if e["event_type"] == "MOCK_SEND_MESSAGE")
    assert isinstance(send_entry["data"]["reply_markup"]["inline_keyboard"], list)

    assert len(tg_logs) >= 2
    assert any('"mock_mode": true' in log.request_payload.lower() for log in tg_logs)


def test_mock_bot_commands_start_status_help(mock_tg_env):
    """Simulate /start, /status, /help commands without real token or real chat ID."""
    frappe = mock_tg_env["frappe"]
    client = mock_tg_env["client"]

    chat_id = generate_virtual_chat_id("cmd_user@company.local")
    frappe.get_all.return_value = [
        {
            "user": "cmd_user@company.local",
            "telegram_chat_id": chat_id,
            "can_approve_po": 1,
            "can_approve_leave": 0,
            "can_approve_expense": 1,
            "receive_daily_summary": 1,
        }
    ]

    r_start = client.simulate_text_command("/start", chat_id=chat_id, first_name="MockTester")
    r_status = client.simulate_text_command("/status", chat_id=chat_id, first_name="MockTester")
    r_help = client.simulate_text_command("/help", chat_id=chat_id, first_name="MockTester")

    assert r_start["status"] == "handled_start"
    assert r_status["status"] == "handled_status"
    assert r_help["status"] == "handled_help"
    assert len(client.store.sent_messages) == 3
    assert chat_id in client.store.sent_messages[0]["text"]
    assert "cmd_user@company.local" in client.store.sent_messages[1]["text"]
