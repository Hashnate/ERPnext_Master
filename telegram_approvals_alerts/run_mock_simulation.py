"""
Standalone End-to-End Simulator for MOCK TELEGRAM API MODE.

Executes all core ERPNext Telegram Approvals & Alerts workflows offline
without requiring a real Telegram Bot Token, real Telegram Chat ID, or SMTP server:
- Purchase Order approval & rejection button callbacks
- Leave Application approval
- Expense Claim approval
- Daily Business Summary to virtual owner chat
- Overdue Invoice Reminders to virtual accounts/owner chats
- Mocked email notifications
- Persistent log output saved to ./logs/
"""

import json
import os
from pathlib import Path
from unittest.mock import MagicMock

from telegram_approvals_alerts.tests.conftest import MockFrappeDoc, setup_mock_frappe


def run_simulation() -> dict:
    app_root = Path(__file__).resolve().parent
    log_dir = app_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    # Clear previous session logs for a clean run snapshot
    for fname in ("mock_telegram_messages.jsonl", "mock_telegram_session.log"):
        fpath = log_dir / fname
        if fpath.exists():
            fpath.unlink()

    os.environ["TELEGRAM_MOCK_MODE"] = "1"
    os.environ["TELEGRAM_MOCK_LOG_DIR"] = str(log_dir)

    frappe = setup_mock_frappe()

    from telegram_approvals_alerts.handlers.expense_claim import on_expense_claim_insert
    from telegram_approvals_alerts.handlers.leave_application import on_leave_application_insert
    from telegram_approvals_alerts.handlers.purchase_order import on_purchase_order_insert
    from telegram_approvals_alerts.services.mock_telegram_client import (
        generate_virtual_chat_id,
        reset_shared_mock_client,
    )
    from telegram_approvals_alerts.tasks.daily_summary import send_daily_summary
    from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders

    client = reset_shared_mock_client(log_dir=log_dir, persist_logs=True)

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
        enable_customer_email_reminders=1,
    )
    frappe.get_single.return_value = settings
    frappe.db.get_value.return_value = 1

    # Virtual mock approvers (no real Telegram Chat ID needed)
    po_chat = generate_virtual_chat_id("po_mgr@mock.local")
    hr_chat = generate_virtual_chat_id("hr_mgr@mock.local")
    fin_chat = generate_virtual_chat_id("fin_mgr@mock.local")

    approver_map = {
        po_chat: {
            "user": "po_mgr@mock.local",
            "telegram_chat_id": po_chat,
            "telegram_username": "mock_po_mgr",
            "can_approve_po": 1,
            "can_approve_leave": 0,
            "can_approve_expense": 0,
        },
        hr_chat: {
            "user": "hr_mgr@mock.local",
            "telegram_chat_id": hr_chat,
            "telegram_username": "mock_hr_mgr",
            "can_approve_po": 0,
            "can_approve_leave": 1,
            "can_approve_expense": 0,
        },
        fin_chat: {
            "user": "fin_mgr@mock.local",
            "telegram_chat_id": fin_chat,
            "telegram_username": "mock_fin_mgr",
            "can_approve_po": 0,
            "can_approve_leave": 0,
            "can_approve_expense": 1,
        },
    }

    docs_by_name = {
        "PO-SIM-001": MockFrappeDoc(
            "Purchase Order",
            name="PO-SIM-001",
            supplier="Fresh Harvest Co-op",
            grand_total=3200.0,
            currency="USD",
            transaction_date="2026-12-02",
            owner="buyer@mock.local",
            items=[MagicMock(item_code="FERTILIZER-50KG", qty=20, rate=160.0)],
        ),
        "PO-SIM-002": MockFrappeDoc(
            "Purchase Order",
            name="PO-SIM-002",
            supplier="Overpriced Imports",
            grand_total=9500.0,
            currency="USD",
            transaction_date="2026-12-02",
            owner="buyer@mock.local",
        ),
        "LAP-SIM-001": MockFrappeDoc(
            "Leave Application",
            name="LAP-SIM-001",
            employee_name="Ruwan Fernando",
            leave_type="Annual Leave",
            from_date="2026-12-10",
            to_date="2026-12-12",
            total_leave_days=3,
            status="Open",
            leave_approver="hr_mgr@mock.local",
            owner="ruwan@mock.local",
        ),
        "EXP-SIM-001": MockFrappeDoc(
            "Expense Claim",
            name="EXP-SIM-001",
            employee_name="Saman Perera",
            total_claimed_amount=485.75,
            remark="Farm inspection travel",
            approval_status="Draft",
            expense_approver="fin_mgr@mock.local",
            owner="saman@mock.local",
        ),
        "CUST-SIM-01": MockFrappeDoc(
            "Customer",
            name="CUST-SIM-01",
            email_id="billing@agrimart.mock",
        ),
    }

    def dynamic_get_all(doctype, filters=None, **kwargs):
        filters = filters or {}
        if doctype == "Telegram User Mapping":
            if "telegram_chat_id" in filters:
                rec = approver_map.get(filters["telegram_chat_id"])
                return [rec] if rec else []
            if filters.get("can_approve_po"):
                return [approver_map[po_chat]]
            if filters.get("can_approve_leave"):
                return [approver_map[hr_chat]]
            if filters.get("can_approve_expense"):
                return [approver_map[fin_chat]]
            return []
        if doctype == "Has Role":
            return [{"parent": "owner@mock.local"}]
        return []

    frappe.get_all.side_effect = dynamic_get_all
    frappe.get_doc.side_effect = lambda dt, dn: docs_by_name[dn]

    # 1. PO Approval
    on_purchase_order_insert(docs_by_name["PO-SIM-001"])
    po_app_res = client.simulate_button_click(
        action="approve",
        reference_doctype="Purchase Order",
        reference_name="PO-SIM-001",
        from_user_id=po_chat,
        username="mock_po_mgr",
    )

    # 2. PO Rejection
    on_purchase_order_insert(docs_by_name["PO-SIM-002"])
    po_rej_res = client.simulate_button_click(
        action="reject",
        reference_doctype="Purchase Order",
        reference_name="PO-SIM-002",
        from_user_id=po_chat,
        username="mock_po_mgr",
    )

    # 3. Leave Application Approval
    on_leave_application_insert(docs_by_name["LAP-SIM-001"])
    leave_app_res = client.simulate_button_click(
        action="approve",
        reference_doctype="Leave Application",
        reference_name="LAP-SIM-001",
        from_user_id=hr_chat,
        username="mock_hr_mgr",
    )

    # 4. Expense Claim Approval
    on_expense_claim_insert(docs_by_name["EXP-SIM-001"])
    exp_app_res = client.simulate_button_click(
        action="approve",
        reference_doctype="Expense Claim",
        reference_name="EXP-SIM-001",
        from_user_id=fin_chat,
        username="mock_fin_mgr",
    )

    # 5. Daily Summary
    def fake_sql(query, values=None, as_dict=False):
        if "tabSales Invoice" in query and "due_date <" in query:
            return [
                {
                    "name": "SINV-SIM-001",
                    "customer": "CUST-SIM-01",
                    "customer_name": "AgriMart Retailers",
                    "posting_date": "2026-11-01",
                    "due_date": "2026-11-12",
                    "grand_total": 3000.0,
                    "outstanding_amount": 1250.0,
                    "currency": "USD",
                }
            ]
        if "tabSales Invoice" in query:
            return [{"cnt": 6, "total": 19800.0}]
        if "tabPayment Entry" in query:
            return [{"cnt": 4, "total": 14500.0}]
        if "tabPurchase Order" in query:
            return [{"cnt": 2, "total": 5200.0}]
        return []

    frappe.db.sql.side_effect = fake_sql
    frappe.db.count.side_effect = lambda dt, filters=None: 1
    send_daily_summary()

    # 6. Overdue Invoice Reminders
    send_overdue_invoice_reminders()

    summary = {
        "mode": "MOCK_TELEGRAM_API",
        "real_telegram_messages_sent": False,
        "po_approval_success": po_app_res["result"]["success"],
        "po_rejection_success": po_rej_res["result"]["success"],
        "leave_approval_success": leave_app_res["result"]["success"],
        "expense_approval_success": exp_app_res["result"]["success"],
        "total_mock_messages_sent": len(client.store.sent_messages),
        "total_mock_message_edits": len(client.store.edited_messages),
        "total_mock_button_callbacks": len(client.store.simulated_callbacks),
        "total_mocked_emails": len(client.store.mocked_emails),
        "jsonl_log": str(log_dir / "mock_telegram_messages.jsonl"),
        "session_log": str(log_dir / "mock_telegram_session.log"),
    }
    return summary


if __name__ == "__main__":
    result = run_simulation()
    print(json.dumps(result, indent=2))
