"""
Regression and Hardening Unit Tests for telegram_approvals_alerts.
Validates fixes for:
- Missing/deleted ERPNext User records (user_enabled is None).
- Telegram callback queries with null 'message' or 'chat' fields (inline queries).
- Update payload routing safety against null keys.
- Resolving email addresses for non-email usernames like 'Administrator'.
- User mapping username sanitization (stripping leading '@').
- Expense Claim main document status checking.
- Clean formatting of audit comments when Telegram username is absent.
"""

from unittest.mock import MagicMock, patch
import pytest

from telegram_approvals_alerts.api.webhook import (
    handle_callback_query,
    handle_text_message,
    telegram_webhook,
)
from telegram_approvals_alerts.telegram_approvals_alerts.doctype.telegram_user_mapping.telegram_user_mapping import (
    TelegramUserMapping,
)
from telegram_approvals_alerts.services.approval_service import (
    check_duplicate_or_terminal_state,
    process_approval_action,
)
from telegram_approvals_alerts.tasks.daily_summary import send_daily_summary
from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders


def test_user_authorization_missing_erpnext_user(mock_frappe_env):
    """
    Bug Fix Verification:
    If a Telegram User Mapping references an ERPNext user that does NOT exist in tabUser
    (db.get_value returns None), authorization is denied (UNAUTHORIZED).
    """
    mock_frappe_env.get_all.return_value = [{
        "user": "ghost_deleted_user@example.com",
        "telegram_chat_id": "12345",
        "can_approve_po": 1,
    }]
    # Simulate User record does not exist in ERPNext
    mock_frappe_env.db.get_value.return_value = None

    res = process_approval_action(
        telegram_chat_id="12345",
        action="approve",
        doctype="Purchase Order",
        docname="PO-2026-0001",
    )

    assert res["success"] is False
    assert res["status_code"] == "UNAUTHORIZED"
    assert "not mapped to an active erpnext user" in res["message"].lower()


def test_webhook_callback_query_with_none_message_handled_safely(mock_frappe_env):
    """
    Bug Fix Verification:
    Telegram Bot API sends callback queries with message=None for inline buttons.
    Ensure handle_callback_query does not crash with AttributeError.
    """
    client = MagicMock()
    callback_query = {
        "id": "cb_inline_1",
        "from": {"id": 12345, "username": "approver"},
        "data": "app:PO:PO-0001",
        "message": None,  # Explicitly None as per Telegram inline spec
    }

    with patch(
        "telegram_approvals_alerts.services.approval_service.process_approval_action",
        return_value={"success": True, "status_code": "SUCCESS", "user": "approver@example.com"},
    ):
        result = handle_callback_query(callback_query, client)
        assert result.get("success") is True
        client.answer_callback_query.assert_called_once()
        # edit_message_text should NOT be called since chat_id / message_id are None
        client.edit_message_text.assert_not_called()


def test_webhook_with_null_callback_and_message(mock_frappe_env):
    """
    Bug Fix Verification:
    When webhook receives an update where keys exist with None values,
    e.g. {"callback_query": None, "message": None}, it does not crash.
    """
    mock_settings = MagicMock()
    mock_settings.get_password.return_value = None  # No secret
    mock_settings.webhook_secret = None
    mock_frappe_env.get_single.return_value = mock_settings
    mock_frappe_env.request.get_json.return_value = {
        "update_id": 99999,
        "callback_query": None,
        "message": None,
    }

    res = telegram_webhook()
    assert res.get("status") == "ok"
    assert res.get("message") == "unhandled_update_type"


def test_daily_summary_resolves_admin_username_email(mock_frappe_env):
    """
    Bug Fix Verification:
    When a System Manager user is 'Administrator' (no '@' in user id),
    their email is resolved from tabUser instead of being silently skipped.
    """
    mock_settings = MagicMock()
    mock_settings.enabled = 1
    mock_settings.enable_daily_summary = 1
    mock_settings.owner_chat_id = "123456"
    mock_frappe_env.get_single.return_value = mock_settings

    # System Manager is 'Administrator'
    def fake_get_all(doctype, **kwargs):
        if doctype == "Has Role":
            return [{"parent": "Administrator"}]
        return []

    mock_frappe_env.get_all.side_effect = fake_get_all
    # User email resolution
    mock_frappe_env.db.get_value.return_value = "admin@mycompany.com"

    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message"):
        send_daily_summary()

    mock_frappe_env.sendmail.assert_called_once()
    recipients = mock_frappe_env.sendmail.call_args[1]["recipients"]
    assert "admin@mycompany.com" in recipients


def test_overdue_reminders_resolves_accounts_username_email(mock_frappe_env):
    """
    Bug Fix Verification:
    When an Accounts user has a username without '@' (e.g. 'accountant1'),
    their email is looked up in tabUser.
    """
    mock_settings = MagicMock()
    mock_settings.enabled = 1
    mock_settings.enable_overdue_reminders = 1
    mock_settings.accounts_chat_id = "5555"
    mock_frappe_env.get_single.return_value = mock_settings

    mock_frappe_env.db.sql.return_value = [
        {
            "name": "SINV-0001",
            "customer": "CUST-001",
            "customer_name": "Acme",
            "posting_date": "2026-11-01",
            "due_date": "2026-11-15",
            "grand_total": 1000.0,
            "outstanding_amount": 1000.0,
            "currency": "USD",
        }
    ]

    def fake_get_all(doctype, **kwargs):
        if doctype == "Has Role":
            return [{"parent": "accountant1"}]
        return []

    mock_frappe_env.get_all.side_effect = fake_get_all
    mock_frappe_env.db.get_value.return_value = "accountant1@company.com"

    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message"):
        send_overdue_invoice_reminders()

    mock_frappe_env.sendmail.assert_called_once()
    assert "accountant1@company.com" in mock_frappe_env.sendmail.call_args[1]["recipients"]


def test_user_mapping_sanitizes_at_symbol_in_username():
    """
    Bug Fix Verification:
    Telegram User Mapping strips '@' from username on validate.
    """
    mapping = TelegramUserMapping("Telegram User Mapping")
    mapping.telegram_chat_id = "  12345678  "
    mapping.telegram_username = " @john_doe  "
    mapping.validate()

    assert mapping.telegram_chat_id == "12345678"
    assert mapping.telegram_username == "john_doe"


def test_expense_claim_main_status_cancelled_prevents_duplicate(mock_frappe_env):
    """
    Bug Fix Verification:
    When Expense Claim doc.status is 'Cancelled', check_duplicate_or_terminal_state blocks action.
    """
    doc = MagicMock()
    doc.docstatus = 0
    doc.approval_status = "Draft"
    doc.status = "Cancelled"
    doc.name = "EXP-999"

    is_term, msg = check_duplicate_or_terminal_state(doc, "Expense Claim")
    assert is_term is True
    assert "already been cancelled" in msg.lower()


def test_audit_comment_displays_clean_na_when_no_telegram_username(mock_frappe_env):
    """
    Bug Fix Verification:
    Audit comment outputs 'Telegram User: N/A' instead of '@N/A' when telegram_username is None.
    """
    mock_frappe_env.get_all.return_value = [{
        "user": "boss@example.com",
        "telegram_chat_id": "12345",
        "can_approve_po": 1,
    }]
    mock_frappe_env.db.get_value.return_value = 1

    doc = MagicMock()
    doc.docstatus = 0
    doc.name = "PO-COMMENT-01"
    doc.doctype = "Purchase Order"
    doc.flags = MagicMock()
    mock_frappe_env.get_doc.return_value = doc

    res = process_approval_action(
        telegram_chat_id="12345",
        action="approve",
        doctype="Purchase Order",
        docname="PO-COMMENT-01",
        telegram_username=None,  # No username
    )

    assert res["success"] is True
    doc.add_comment.assert_called_once()
    comment_body = doc.add_comment.call_args[0][1]
    assert "@N/A" not in comment_body
    assert "Telegram User: N/A (ID: 12345)" in comment_body
