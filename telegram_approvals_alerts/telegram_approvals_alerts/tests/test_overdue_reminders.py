"""
Unit tests for Overdue Customer Invoice Reminders Scheduled Task.
Verifies overdue calculation, internal management alerts, and strict customer email guards.
"""

from unittest.mock import MagicMock, patch

from telegram_approvals_alerts.tasks.overdue_reminders import (
    format_overdue_internal_message,
    get_overdue_invoices,
    send_overdue_invoice_reminders,
)


def test_get_overdue_invoices_calculates_overdue_days(mock_frappe_env):
    """Verify that invoices past due_date have correct overdue days calculated."""
    mock_invoices = [
        {
            "name": "ACC-SINV-2026-0001",
            "customer": "CUST-001",
            "customer_name": "Acme Corp",
            "posting_date": "2026-11-01",
            "due_date": "2026-11-15",
            "grand_total": 5000.0,
            "outstanding_amount": 2500.0,
            "currency": "USD",
        }
    ]
    mock_frappe_env.db.sql.return_value = mock_invoices

    invoices = get_overdue_invoices("2026-11-26")
    assert len(invoices) == 1
    # 2026-11-26 minus 2026-11-15 = 11 days overdue
    assert invoices[0]["overdue_days"] == 11
    assert invoices[0]["outstanding_amount"] == 2500.0


def test_format_overdue_internal_message():
    """Verify overdue alert message structure."""
    invoices = [
        {
            "name": "SINV-001",
            "customer": "CUST-1",
            "customer_name": "Alpha Corp",
            "due_date": "2026-11-10",
            "outstanding_amount": 1200.0,
            "currency": "USD",
            "overdue_days": 16,
        }
    ]
    msg = format_overdue_internal_message(invoices, "2026-11-26")
    assert "OVERDUE INVOICE ALERT" in msg
    assert "Alpha Corp" in msg
    assert "SINV-001" in msg
    assert "16 days overdue" in msg
    assert "USD 1,200.00" in msg


def test_customer_email_reminders_disabled_by_default(mock_frappe_env):
    """
    CRITICAL REQUIREMENT:
    Customer email reminders must remain disabled by default.
    Do not send emails directly to customers unless explicitly enabled in Telegram Settings.
    """
    mock_settings = MagicMock()
    mock_settings.enabled = 1
    mock_settings.enable_overdue_reminders = 1
    mock_settings.enable_customer_email_reminders = 0  # Disabled!
    mock_settings.accounts_chat_id = "445566"
    mock_settings.owner_chat_id = "112233"
    mock_frappe_env.get_single.return_value = mock_settings

    mock_frappe_env.db.sql.return_value = [
        {
            "name": "SINV-001",
            "customer": "CUST-001",
            "customer_name": "Test Customer",
            "due_date": "2026-11-10",
            "grand_total": 2000.0,
            "outstanding_amount": 2000.0,
            "currency": "USD",
        }
    ]

    mock_cust = MagicMock()
    mock_cust.email_id = "customer@client.com"
    mock_frappe_env.get_doc.return_value = mock_cust

    with patch("telegram_approvals_alerts.services.email_service.send_customer_overdue_email") as mock_cust_email:
        send_overdue_invoice_reminders()

        # Internal alerts sent
        # Customer email must NEVER be called when disabled
        mock_cust_email.assert_not_called()


def test_customer_email_reminders_sent_when_explicitly_enabled(mock_frappe_env):
    """When enable_customer_email_reminders is 1, reminder emails are sent to customers."""
    mock_settings = MagicMock()
    mock_settings.enabled = 1
    mock_settings.enable_overdue_reminders = 1
    mock_settings.enable_customer_email_reminders = 1  # Explicitly enabled!
    mock_settings.accounts_chat_id = "445566"
    mock_settings.owner_chat_id = None
    mock_frappe_env.get_single.return_value = mock_settings

    mock_frappe_env.db.sql.return_value = [
        {
            "name": "SINV-002",
            "customer": "CUST-002",
            "customer_name": "Beta Ltd",
            "due_date": "2026-11-12",
            "grand_total": 3500.0,
            "outstanding_amount": 3500.0,
            "currency": "USD",
        }
    ]

    mock_cust = MagicMock()
    mock_cust.email_id = "billing@betaltd.com"
    mock_frappe_env.get_doc.return_value = mock_cust

    with patch(
        "telegram_approvals_alerts.services.email_service.send_customer_overdue_email",
        return_value=(True, "Sent"),
    ) as mock_cust_email:
        send_overdue_invoice_reminders()
        mock_cust_email.assert_called_once()
        assert mock_cust_email.call_args[1]["customer_email"] == "billing@betaltd.com"


def test_send_overdue_reminders_no_overdue_invoices(mock_frappe_env):
    """When no invoices are overdue, reminders task exits without sending messages."""
    mock_settings = MagicMock()
    mock_settings.enabled = 1
    mock_settings.enable_overdue_reminders = 1
    mock_frappe_env.get_single.return_value = mock_settings
    mock_frappe_env.db.sql.return_value = []  # No overdue invoices

    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message") as mock_tg:
        send_overdue_invoice_reminders()
        mock_tg.assert_not_called()
        mock_frappe_env.sendmail.assert_not_called()


def test_send_overdue_reminders_disabled_in_settings(mock_frappe_env):
    """When overdue reminders toggle is disabled, task does not dispatch alerts."""
    mock_settings = MagicMock()
    mock_settings.enabled = 1
    mock_settings.enable_overdue_reminders = 0  # Disabled!
    mock_frappe_env.get_single.return_value = mock_settings

    with patch("telegram_approvals_alerts.services.telegram_service.TelegramBotClient.send_message") as mock_tg:
        send_overdue_invoice_reminders()
        mock_tg.assert_not_called()


def test_taa_tc_045_customer_overdue_email_from_invoice_contact_email_queues_email(mock_frappe_env):
    """
    Regression test for BUG-TAA-005 (TAA-TC-045):
    When Customer.email_id is empty (standard ERPNext read-only fetch field) and the overdue
    Sales Invoice has contact_email populated, customer overdue reminder must queue an Email Queue
    entry and report customer_emails_sent == 1 in Telegram Log.
    """
    import json
    from telegram_approvals_alerts.tests.conftest import MockFrappeDoc

    mock_settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=1,
        enable_overdue_reminders=1,
        enable_customer_email_reminders=1,
        accounts_chat_id="MOCK-ACCOUNTS",
        owner_chat_id=None,
    )
    mock_frappe_env.get_single.return_value = mock_settings

    mock_frappe_env.db.sql.return_value = [
        {
            "name": "ACC-SINV-2026-00006",
            "customer": "QA Customer",
            "customer_name": "QA Customer",
            "posting_date": "2026-11-01",
            "due_date": "2026-11-15",
            "grand_total": 1500.0,
            "outstanding_amount": 1500.0,
            "currency": "USD",
            "contact_email": "muhfees2018@gmail.com",
            "contact_person": None,
        }
    ]
    mock_frappe_env.get_all.return_value = []

    # Customer.email_id is None/blank as in real ERPNext when Contact is linked separately
    mock_customer = MockFrappeDoc("Customer", name="QA Customer", email_id=None, customer_primary_contact=None)
    mock_frappe_env.get_doc.return_value = mock_customer

    created_logs = []
    email_queue = []

    def fake_new_doc(doctype, **kwargs):
        doc = MockFrappeDoc(doctype, **kwargs)
        if doctype == "Telegram Log":
            created_logs.append(doc)
        return doc

    def fake_sendmail(**kwargs):
        email_queue.append(
            {
                "doctype": "Email Queue",
                "recipients": kwargs.get("recipients"),
                "subject": kwargs.get("subject"),
                "reference_doctype": kwargs.get("reference_doctype"),
                "reference_name": kwargs.get("reference_name"),
                "status": "Not Sent",
            }
        )

    mock_frappe_env.new_doc.side_effect = fake_new_doc
    mock_frappe_env.sendmail.side_effect = fake_sendmail

    send_overdue_invoice_reminders()

    assert len(email_queue) == 1
    assert email_queue[0]["recipients"] == ["muhfees2018@gmail.com"]
    assert email_queue[0]["reference_doctype"] == "Sales Invoice"
    assert email_queue[0]["reference_name"] == "ACC-SINV-2026-00006"
    assert "ACC-SINV-2026-00006" in email_queue[0]["subject"]

    overdue_logs = [log for log in created_logs if getattr(log, "action", None) == "overdue_alert"]
    assert len(overdue_logs) == 1
    payload = json.loads(overdue_logs[0].response_payload)
    assert payload["customer_emails_sent"] == 1
    assert payload["customer_emails_skipped"] == 0


def test_taa_tc_045_resolves_email_from_contact_person_and_dynamic_link_contacts(mock_frappe_env):
    """
    When both Sales Invoice.contact_email and Customer.email_id are blank, resolve email via:
    1) Sales Invoice.contact_person -> Contact.email_ids child table
    2) Customer.customer_primary_contact -> Contact.email_id
    3) Dynamic Link Contact linked to Customer
    """
    from telegram_approvals_alerts.tasks.overdue_reminders import resolve_customer_overdue_email
    from telegram_approvals_alerts.tests.conftest import MockFrappeDoc

    # Case 1: Sales Invoice contact_person -> Contact.email_ids child table
    contact_child_only = MockFrappeDoc(
        "Contact",
        name="CONT-001",
        email_id=None,
        email_ids=[MockFrappeDoc("Contact Email", email_id="billing-child@example.com", is_primary=1)],
    )
    mock_frappe_env.get_doc.side_effect = lambda dt, dn: contact_child_only if (dt == "Contact" and dn == "CONT-001") else None

    resolved_1 = resolve_customer_overdue_email(
        {
            "name": "SINV-101",
            "customer": "CUST-101",
            "contact_email": None,
            "contact_person": "CONT-001",
        }
    )
    assert resolved_1 == "billing-child@example.com"

    # Case 2: Customer.customer_primary_contact -> Contact.email_id
    cust_with_primary = MockFrappeDoc(
        "Customer",
        name="CUST-102",
        email_id=None,
        customer_primary_contact="CONT-002",
    )
    primary_contact = MockFrappeDoc("Contact", name="CONT-002", email_id="primary-contact@example.com", email_ids=[])
    mock_frappe_env.get_doc.side_effect = lambda dt, dn: (
        cust_with_primary if (dt == "Customer" and dn == "CUST-102") else primary_contact
    )

    resolved_2 = resolve_customer_overdue_email(
        {
            "name": "SINV-102",
            "customer": "CUST-102",
            "contact_email": "",
            "contact_person": None,
        }
    )
    assert resolved_2 == "primary-contact@example.com"

    # Case 3: Dynamic Link Contact linked to Customer
    cust_no_primary = MockFrappeDoc("Customer", name="CUST-103", email_id=None, customer_primary_contact=None)
    mock_frappe_env.get_doc.side_effect = lambda dt, dn: cust_no_primary
    mock_frappe_env.get_all.return_value = [
        {"name": "CONT-003", "email_id": "dynamic-link@example.com", "is_primary_contact": 0, "is_billing_contact": 1}
    ]

    resolved_3 = resolve_customer_overdue_email(
        {
            "name": "SINV-103",
            "customer": "CUST-103",
            "contact_email": None,
            "contact_person": None,
        }
    )
    assert resolved_3 == "dynamic-link@example.com"


def test_taa_tc_045_guard_blocks_invoice_contact_email_when_disabled(mock_frappe_env):
    """When enable_customer_email_reminders=0, even populated Sales Invoice.contact_email must NOT send emails."""
    import json
    from telegram_approvals_alerts.tests.conftest import MockFrappeDoc

    mock_settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=1,
        enable_overdue_reminders=1,
        enable_customer_email_reminders=0,
        accounts_chat_id="MOCK-ACCOUNTS",
        owner_chat_id=None,
    )
    mock_frappe_env.get_single.return_value = mock_settings
    mock_frappe_env.db.sql.return_value = [
        {
            "name": "ACC-SINV-2026-00006",
            "customer": "QA Customer",
            "customer_name": "QA Customer",
            "posting_date": "2026-11-01",
            "due_date": "2026-11-15",
            "grand_total": 1500.0,
            "outstanding_amount": 1500.0,
            "currency": "USD",
            "contact_email": "muhfees2018@gmail.com",
            "contact_person": None,
        }
    ]
    mock_frappe_env.get_all.return_value = []

    created_logs = []
    mock_frappe_env.new_doc.side_effect = lambda dt, **kw: (
        created_logs.append(MockFrappeDoc(dt, **kw)) or created_logs[-1]
    )

    send_overdue_invoice_reminders()

    mock_frappe_env.sendmail.assert_not_called()
    overdue_logs = [log for log in created_logs if getattr(log, "action", None) == "overdue_alert"]
    assert len(overdue_logs) == 1
    payload = json.loads(overdue_logs[0].response_payload)
    assert payload["customer_emails_sent"] == 0


def test_taa_tc_045_records_email_failure_when_sendmail_fails(mock_frappe_env):
    """When frappe.sendmail raises (e.g. OutgoingEmailError), customer_emails_sent stays 0 and failure is logged."""
    import json
    from telegram_approvals_alerts.tests.conftest import MockFrappeDoc

    mock_settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=1,
        enable_overdue_reminders=1,
        enable_customer_email_reminders=1,
        accounts_chat_id="MOCK-ACCOUNTS",
        owner_chat_id=None,
    )
    mock_frappe_env.get_single.return_value = mock_settings
    mock_frappe_env.db.sql.return_value = [
        {
            "name": "ACC-SINV-2026-00006",
            "customer": "QA Customer",
            "customer_name": "QA Customer",
            "posting_date": "2026-11-01",
            "due_date": "2026-11-15",
            "grand_total": 1500.0,
            "outstanding_amount": 1500.0,
            "currency": "USD",
            "contact_email": "muhfees2018@gmail.com",
            "contact_person": None,
        }
    ]
    mock_frappe_env.get_all.return_value = []
    mock_frappe_env.sendmail.side_effect = Exception("OutgoingEmailError: No default outgoing Email Account")

    created_logs = []
    mock_frappe_env.new_doc.side_effect = lambda dt, **kw: (
        created_logs.append(MockFrappeDoc(dt, **kw)) or created_logs[-1]
    )

    send_overdue_invoice_reminders()

    overdue_logs = [log for log in created_logs if getattr(log, "action", None) == "overdue_alert"]
    assert len(overdue_logs) == 1
    payload = json.loads(overdue_logs[0].response_payload)
    assert payload["customer_emails_sent"] == 0
    assert len(payload["customer_email_failures"]) == 1
    assert payload["customer_email_failures"][0]["invoice"] == "ACC-SINV-2026-00006"


