"""
A/B Comparative Scenario Test Suite for Telegram Approvals and Alerts.
Compares paired operational scenarios to verify distinct behaviors, security guards,
and transactional outcomes.

Paired Scenarios:
1. Scenario 1 (A vs B): Authorized User vs Unauthorized User
2. Scenario 2 (A vs B): Approve Action vs Reject Action
3. Scenario 3 (A vs B): Valid Webhook Secret vs Invalid Webhook Secret
4. Scenario 4 (A vs B): First-time Valid Callback vs Duplicate Callback
5. Scenario 5 (A vs B): Normal (Current) Invoice vs Overdue Invoice
6. Scenario 6 (A vs B): Successful Email Delivery vs Email Failure Handling
"""

from unittest.mock import MagicMock, patch
import pytest

from telegram_approvals_alerts.api.webhook import telegram_webhook
from telegram_approvals_alerts.services.approval_service import process_approval_action
from telegram_approvals_alerts.services.email_service import send_email_notification
from telegram_approvals_alerts.tasks.overdue_reminders import (
    format_overdue_internal_message,
    get_overdue_invoices,
)


# ==============================================================================
# Scenario 1: Authorized User (A) vs Unauthorized User (B)
# ==============================================================================

def test_ab_scenario_1_authorized_vs_unauthorized_user(mock_frappe_env):
    """
    A/B Comparison:
      Variant A: Mapped, enabled user with can_approve_po = 1
                 -> Expected: SUCCESS (200), PO submitted, audit comment logged
      Variant B: Unmapped or disabled Telegram user
                 -> Expected: UNAUTHORIZED, document remains untouched
    """
    # Variant A: Authorized User
    mock_frappe_env.get_all.return_value = [{
        "user": "authorized_manager@example.com",
        "telegram_chat_id": "111001",
        "can_approve_po": 1,
    }]
    mock_frappe_env.db.get_value.return_value = 1  # user enabled

    doc_a = MagicMock()
    doc_a.docstatus = 0
    doc_a.name = "PO-AB-001"
    doc_a.doctype = "Purchase Order"
    doc_a.flags = MagicMock()
    mock_frappe_env.get_doc.return_value = doc_a

    result_a = process_approval_action(
        telegram_chat_id="111001",
        action="approve",
        doctype="Purchase Order",
        docname="PO-AB-001",
        telegram_username="auth_user",
    )

    assert result_a["success"] is True
    assert result_a["status_code"] == "SUCCESS"
    assert doc_a.submit.call_count == 1
    assert doc_a.add_comment.call_count == 1

    # Variant B: Unauthorized User (Chat ID not in database)
    mock_frappe_env.get_all.return_value = []  # No mapping found

    doc_b = MagicMock()
    doc_b.docstatus = 0
    doc_b.name = "PO-AB-002"
    doc_b.doctype = "Purchase Order"
    doc_b.flags = MagicMock()
    mock_frappe_env.get_doc.return_value = doc_b

    result_b = process_approval_action(
        telegram_chat_id="999000",
        action="approve",
        doctype="Purchase Order",
        docname="PO-AB-002",
        telegram_username="intruder",
    )

    assert result_b["success"] is False
    assert result_b["status_code"] == "UNAUTHORIZED"
    assert doc_b.submit.call_count == 0  # Crucial: Unmodified document
    assert doc_b.add_comment.call_count == 0

    # Comparative Assertions
    assert result_a["status_code"] != result_b["status_code"]
    assert result_a["success"] is not result_b["success"]


# ==============================================================================
# Scenario 2: Approve Action (A) vs Reject Action (B)
# ==============================================================================

def test_ab_scenario_2_approve_vs_reject_actions(mock_frappe_env):
    """
    A/B Comparison:
      Variant A: Approve Action on Draft Leave Application
                 -> Expected: docstatus becomes 1 (submitted), status = "Approved"
      Variant B: Reject Action on Draft Leave Application
                 -> Expected: docstatus remains 0 (unsubmitted), status = "Rejected"
    """
    mock_frappe_env.get_all.return_value = [{
        "user": "hr_lead@example.com",
        "telegram_chat_id": "222002",
        "can_approve_leave": 1,
    }]
    mock_frappe_env.db.get_value.return_value = 1

    # Variant A: Approve Action
    doc_approve = MagicMock()
    doc_approve.docstatus = 0
    doc_approve.status = "Open"
    doc_approve.name = "LAP-AB-001"
    doc_approve.doctype = "Leave Application"
    doc_approve.leave_approver = "hr_lead@example.com"
    doc_approve.flags = MagicMock()
    mock_frappe_env.get_doc.return_value = doc_approve

    result_approve = process_approval_action(
        telegram_chat_id="222002",
        action="approve",
        doctype="Leave Application",
        docname="LAP-AB-001",
    )

    assert result_approve["success"] is True
    assert doc_approve.status == "Approved"
    assert doc_approve.submit.call_count == 1

    # Variant B: Reject Action
    doc_reject = MagicMock()
    doc_reject.docstatus = 0
    doc_reject.status = "Open"
    doc_reject.name = "LAP-AB-002"
    doc_reject.doctype = "Leave Application"
    doc_reject.leave_approver = "hr_lead@example.com"
    doc_reject.flags = MagicMock()
    mock_frappe_env.get_doc.return_value = doc_reject

    result_reject = process_approval_action(
        telegram_chat_id="222002",
        action="reject",
        doctype="Leave Application",
        docname="LAP-AB-002",
    )

    assert result_reject["success"] is True
    assert doc_reject.status == "Rejected"
    assert doc_reject.save.call_count == 1
    assert doc_reject.submit.call_count == 0  # Rejection does not submit

    # Comparative Assertions
    assert doc_approve.status != doc_reject.status
    assert doc_approve.submit.called and not doc_reject.submit.called


# ==============================================================================
# Scenario 3: Valid Webhook Secret (A) vs Invalid Webhook Secret (B)
# ==============================================================================

def test_ab_scenario_3_valid_vs_invalid_webhook_secret(mock_frappe_env):
    """
    A/B Comparison:
      Variant A: Incoming request with matching X-Telegram-Bot-Api-Secret-Token
                 -> Expected: HTTP 200, status "ok", payload processed
      Variant B: Incoming request with forged/mismatched secret token
                 -> Expected: HTTP 401 Unauthorized, rejected immediately
    """
    mock_settings = MagicMock()
    mock_settings.get_password.return_value = "super_secure_secret_token_123"
    mock_frappe_env.get_single.return_value = mock_settings

    # Variant A: Valid Secret Token
    mock_frappe_env.get_request_header.return_value = "super_secure_secret_token_123"
    mock_frappe_env.request.get_json.return_value = {
        "message": {"chat": {"id": 123}, "text": "/help"}
    }
    mock_frappe_env.response = {}

    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message"):
        res_a = telegram_webhook()

    assert res_a.get("status") == "ok"
    assert mock_frappe_env.response.get("http_status_code") != 401

    # Variant B: Invalid Secret Token (Spoofed Header)
    mock_frappe_env.get_request_header.return_value = "fake_attacker_token_xyz"
    mock_frappe_env.response = {}

    res_b = telegram_webhook()

    assert res_b.get("status") == "error"
    assert res_b.get("message") == "Unauthorized"
    assert mock_frappe_env.response.get("http_status_code") == 401

    # Comparative Assertions
    assert res_a["status"] != res_b["status"]


# ==============================================================================
# Scenario 4: Valid First Callback (A) vs Duplicate Callback (B)
# ==============================================================================

def test_ab_scenario_4_valid_callback_vs_duplicate_callback(mock_frappe_env):
    """
    A/B Comparison:
      Variant A: First button click on Draft Purchase Order
                 -> Expected: SUCCESS, doc.submit() called, status_code = "SUCCESS"
      Variant B: Second button click on the same document (now submitted)
                 -> Expected: ALREADY_PROCESSED, doc.submit() NOT called again, user warned
    """
    mock_frappe_env.get_all.return_value = [{
        "user": "procurement_lead@example.com",
        "telegram_chat_id": "444004",
        "can_approve_po": 1,
    }]
    mock_frappe_env.db.get_value.return_value = 1

    doc = MagicMock()
    doc.docstatus = 0
    doc.name = "PO-DUP-TEST"
    doc.doctype = "Purchase Order"
    doc.flags = MagicMock()
    mock_frappe_env.get_doc.return_value = doc

    # Click 1: Valid initial approval
    res_first = process_approval_action(
        telegram_chat_id="444004",
        action="approve",
        doctype="Purchase Order",
        docname="PO-DUP-TEST",
    )
    assert res_first["success"] is True
    assert res_first["status_code"] == "SUCCESS"
    assert doc.submit.call_count == 1

    # Simulate document state after submission
    doc.docstatus = 1

    # Click 2: Duplicate click on now-submitted document
    res_second = process_approval_action(
        telegram_chat_id="444004",
        action="approve",
        doctype="Purchase Order",
        docname="PO-DUP-TEST",
    )
    assert res_second["success"] is False
    assert res_second["status_code"] == "ALREADY_PROCESSED"
    # Ensure submit() was NOT called a second time
    assert doc.submit.call_count == 1

    # Comparative Assertions
    assert res_first["success"] != res_second["success"]
    assert res_first["status_code"] != res_second["status_code"]


# ==============================================================================
# Scenario 5: Normal Invoice (A) vs Overdue Invoice (B)
# ==============================================================================

def test_ab_scenario_5_normal_vs_overdue_invoice(mock_frappe_env):
    """
    A/B Comparison:
      Variant A: Current / Normal Invoice (due_date in future)
                 -> Expected: NOT included in overdue queries (0 alerts)
      Variant B: Overdue Invoice (due_date past current date)
                 -> Expected: Detected, overdue days calculated, alert message generated
    """
    today_str = "2026-11-26"

    # Variant A: Database returns 0 overdue invoices because due_date >= today
    mock_frappe_env.db.sql.return_value = []
    invoices_a = get_overdue_invoices(today_str)
    assert len(invoices_a) == 0

    # Variant B: Database returns overdue invoices where due_date < today
    mock_frappe_env.db.sql.return_value = [
        {
            "name": "SINV-2026-0099",
            "customer": "CUST-OVERDUE",
            "customer_name": "Late Payer Ltd",
            "posting_date": "2026-10-15",
            "due_date": "2026-11-15",
            "grand_total": 8500.0,
            "outstanding_amount": 8500.0,
            "currency": "USD",
        }
    ]
    invoices_b = get_overdue_invoices(today_str)
    assert len(invoices_b) == 1
    assert invoices_b[0]["overdue_days"] == 11
    assert invoices_b[0]["outstanding_amount"] == 8500.0

    msg_b = format_overdue_internal_message(invoices_b, today_str)
    assert "11 days overdue" in msg_b
    assert "Late Payer Ltd" in msg_b

    # Comparative Assertions
    assert len(invoices_a) != len(invoices_b)
    assert len(invoices_b) > 0


# ==============================================================================
# Scenario 6: Successful Email Delivery (A) vs Email Failure Handling (B)
# ==============================================================================

def test_ab_scenario_6_successful_email_vs_failure_handling(mock_frappe_env):
    """
    A/B Comparison:
      Variant A: SMTP service operational -> frappe.sendmail succeeds
                 -> Expected: success = True, message logged, returns success tuple
      Variant B: SMTP connection failure -> frappe.sendmail raises Exception
                 -> Expected: success = False, error logged via frappe.log_error, graceful recovery
    """
    # Variant A: Successful Email Dispatch
    mock_frappe_env.sendmail.side_effect = None  # No exception
    success_a, msg_a = send_email_notification(
        recipients=["finance@example.com"],
        subject="Approval Notification",
        message="<p>Document approved</p>",
    )

    assert success_a is True
    assert "successfully queued" in msg_a.lower()
    assert mock_frappe_env.sendmail.call_count == 1
    assert mock_frappe_env.log_error.call_count == 0

    # Variant B: SMTP Failure (Connection Timeout / Auth Error)
    mock_frappe_env.sendmail.side_effect = Exception("SMTP Connection Timeout: port 587 unreachable")
    success_b, msg_b = send_email_notification(
        recipients=["finance@example.com"],
        subject="Approval Notification",
        message="<p>Document approved</p>",
    )

    assert success_b is False
    assert "failed to send email" in msg_b.lower()
    assert "SMTP Connection Timeout" in msg_b
    assert mock_frappe_env.log_error.call_count == 1

    # Comparative Assertions
    assert success_a is not success_b
    assert "successfully" in msg_a.lower() and "failed" in msg_b.lower()
