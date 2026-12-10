"""
Overdue Customer Invoice Reminders Scheduled Task.
Scans for overdue sales invoices and alerts management, accounts team, and optionally customers.
"""

import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _is_enabled_flag(value: Any) -> bool:
    """Return True only when a Frappe Check setting is explicitly enabled."""
    return value in (1, True, "1", "true", "True")


def _extract_valid_emails(raw_value: Any) -> List[str]:
    """Extract cleaned email addresses from a string, ignoring non-strings and invalid entries."""
    if not isinstance(raw_value, str):
        return []
    emails: List[str] = []
    for part in raw_value.replace(";", ",").split(","):
        cleaned = part.strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            continue
        local, sep, domain = cleaned.partition("@")
        if sep and local and domain:
            emails.append(cleaned)
    return emails


def _get_email_from_contact(contact_name: Any) -> Optional[str]:
    """Resolve primary or fallback email address from a Frappe Contact document."""
    if not isinstance(contact_name, str) or not contact_name.strip():
        return None
    import frappe

    try:
        contact_doc = frappe.get_doc("Contact", contact_name.strip())
    except Exception as exc:
        logger.debug("Unable to load Contact %s: %s", contact_name, exc)
        return None

    direct_emails = _extract_valid_emails(getattr(contact_doc, "email_id", None))
    if not direct_emails and hasattr(contact_doc, "get"):
        direct_emails = _extract_valid_emails(contact_doc.get("email_id"))
    if direct_emails:
        return ", ".join(dict.fromkeys(direct_emails))

    email_rows = getattr(contact_doc, "email_ids", None)
    if not isinstance(email_rows, (list, tuple)) and hasattr(contact_doc, "get"):
        maybe_rows = contact_doc.get("email_ids")
        email_rows = maybe_rows if isinstance(maybe_rows, (list, tuple)) else None

    if isinstance(email_rows, (list, tuple)):
        primary_emails: List[str] = []
        secondary_emails: List[str] = []
        for row in email_rows:
            row_email = getattr(row, "email_id", None)
            if not isinstance(row_email, str) and isinstance(row, dict):
                row_email = row.get("email_id")
            extracted = _extract_valid_emails(row_email)
            if not extracted:
                continue
            is_primary = getattr(row, "is_primary", 0) if not isinstance(row, dict) else row.get("is_primary", 0)
            if _is_enabled_flag(is_primary):
                primary_emails.extend(extracted)
            else:
                secondary_emails.extend(extracted)
        chosen = primary_emails or secondary_emails
        if chosen:
            return ", ".join(dict.fromkeys(chosen))

    return None


def resolve_customer_overdue_email(inv: Dict[str, Any]) -> Optional[str]:
    """
    Resolve customer billing/contact email for an overdue Sales Invoice.

    Lookup order:
    1. Sales Invoice `contact_email`
    2. Sales Invoice `contact_person` -> Contact email_id / Contact Email child rows
    3. Customer `email_id`
    4. Customer `customer_primary_contact` -> Contact email_id / Contact Email child rows
    5. Contacts linked to Customer via Dynamic Link (primary/billing contact first)
    """
    import frappe

    # 1. Sales Invoice contact_email
    inv_emails = _extract_valid_emails(inv.get("contact_email"))
    if inv_emails:
        return ", ".join(dict.fromkeys(inv_emails))

    # 2. Sales Invoice contact_person -> Contact
    contact_email = _get_email_from_contact(inv.get("contact_person"))
    if contact_email:
        return contact_email

    # 3. Customer email_id and Customer.customer_primary_contact -> Contact
    customer_name = inv.get("customer")
    if isinstance(customer_name, str) and customer_name.strip():
        clean_customer = customer_name.strip()
        try:
            customer_doc = frappe.get_doc("Customer", clean_customer)
            cust_emails = _extract_valid_emails(getattr(customer_doc, "email_id", None))
            if not cust_emails and hasattr(customer_doc, "get"):
                cust_emails = _extract_valid_emails(customer_doc.get("email_id"))
            if cust_emails:
                return ", ".join(dict.fromkeys(cust_emails))

            primary_contact = getattr(customer_doc, "customer_primary_contact", None)
            if not isinstance(primary_contact, str) and hasattr(customer_doc, "get"):
                primary_contact = customer_doc.get("customer_primary_contact")
            primary_email = _get_email_from_contact(primary_contact)
            if primary_email:
                return primary_email
        except Exception as exc:
            logger.debug("Unable to load Customer %s: %s", clean_customer, exc)

        # 4. Fallback: Contacts linked to Customer via Dynamic Link
        try:
            linked_contacts = frappe.get_all(
                "Contact",
                filters=[
                    ["Dynamic Link", "link_doctype", "=", "Customer"],
                    ["Dynamic Link", "link_name", "=", clean_customer],
                ],
                fields=["name", "email_id", "is_primary_contact", "is_billing_contact"],
                order_by="is_primary_contact desc, is_billing_contact desc, modified desc",
            )
            if isinstance(linked_contacts, (list, tuple)):
                for row in linked_contacts:
                    if not isinstance(row, dict):
                        continue
                    row_emails = _extract_valid_emails(row.get("email_id"))
                    if row_emails:
                        return ", ".join(dict.fromkeys(row_emails))
                    linked_contact_email = _get_email_from_contact(row.get("name"))
                    if linked_contact_email:
                        return linked_contact_email
        except Exception as exc:
            logger.debug("Unable to query linked Contacts for Customer %s: %s", clean_customer, exc)

    return None


def get_overdue_invoices(today_str: str) -> List[Dict[str, Any]]:
    """Query submitted Sales Invoices with outstanding balances past due date."""
    import frappe

    invoices = []
    try:
        raw_invoices = frappe.db.sql(
            """
            SELECT
                name,
                customer,
                customer_name,
                posting_date,
                due_date,
                grand_total,
                outstanding_amount,
                currency,
                contact_email,
                contact_person
            FROM `tabSales Invoice`
            WHERE docstatus = 1
              AND outstanding_amount > 0
              AND due_date < %s
            ORDER BY due_date ASC
            """,
            (today_str,),
            as_dict=True,
        )

        for inv in raw_invoices:
            due_date = str(inv.get("due_date"))
            overdue_days = frappe.utils.date_diff(today_str, due_date)
            invoices.append({
                "name": inv.get("name"),
                "customer": inv.get("customer"),
                "customer_name": inv.get("customer_name") or inv.get("customer"),
                "posting_date": str(inv.get("posting_date")),
                "due_date": due_date,
                "grand_total": float(inv.get("grand_total") or 0.0),
                "outstanding_amount": float(inv.get("outstanding_amount") or 0.0),
                "currency": inv.get("currency") or "USD",
                "overdue_days": overdue_days,
                "contact_email": inv.get("contact_email"),
                "contact_person": inv.get("contact_person"),
            })
    except Exception as e:
        logger.error("Error querying overdue invoices: %s", e)

    return invoices


def format_overdue_internal_message(invoices: List[Dict[str, Any]], today_str: str) -> str:
    """Format Telegram alert for management and accounts team."""
    import html

    total_count = len(invoices)
    total_outstanding = sum(inv["outstanding_amount"] for inv in invoices)
    currency = html.escape(str(invoices[0]["currency"] if invoices else "USD"))
    safe_today = html.escape(str(today_str))

    # Preview top 5 overdue invoices
    lines = []
    for inv in invoices[:5]:
        safe_cname = html.escape(str(inv['customer_name']))
        safe_iname = html.escape(str(inv['name']))
        safe_curr = html.escape(str(inv['currency']))
        lines.append(
            f"• <b>{safe_cname}</b> | <code>{safe_iname}</code>\n"
            f"  Due: {inv['due_date']} (<b>{inv['overdue_days']} days overdue</b>)\n"
            f"  Outstanding: <b>{safe_curr} {inv['outstanding_amount']:,.2f}</b>"
        )

    preview_text = "\n\n".join(lines)
    if total_count > 5:
        preview_text += f"\n\n<i>... and {total_count - 5} more overdue invoice(s).</i>"

    message = (
        f"⚠️ <b>OVERDUE INVOICE ALERT</b>\n"
        f"📅 <b>Date:</b> {safe_today}\n"
        f"━━━━━━━━━━━━━━━━━━━\n\n"
        f"🔢 <b>Total Overdue Invoices:</b> {total_count}\n"
        f"💰 <b>Total Outstanding:</b> <b>{currency} {total_outstanding:,.2f}</b>\n\n"
        f"<b>Overdue Invoices:</b>\n\n"
        f"{preview_text}\n\n"
        f"<i>Please review ERPNext Accounts Receivable for collection actions.</i>"
    )
    return message


def send_overdue_invoice_reminders():
    """Main scheduled task for overdue invoice alerts."""
    try:
        import frappe

        settings = frappe.get_single("Telegram Settings")
        if not getattr(settings, "enabled", 0) or not getattr(settings, "enable_overdue_reminders", 1):
            logger.info("Overdue invoice reminders are disabled in Telegram Settings.")
            return

        today_str = frappe.utils.nowdate()
        invoices = get_overdue_invoices(today_str)
        if not invoices:
            logger.info("No overdue invoices found for %s.", today_str)
            return

        from telegram_approvals_alerts.services import email_service
        from telegram_approvals_alerts.services.telegram_service import (
            TelegramBotClient,
            log_telegram_event,
        )

        client = TelegramBotClient()
        internal_message = format_overdue_internal_message(invoices, today_str)

        # 1. Internal Telegram alert to Accounts and Owner
        internal_recipients = set()
        accounts_chat = getattr(settings, "accounts_chat_id", None) or os.environ.get("TELEGRAM_ACCOUNTS_CHAT_ID", "")
        owner_chat = getattr(settings, "owner_chat_id", None) or os.environ.get("TELEGRAM_OWNER_CHAT_ID", "")

        if accounts_chat and str(accounts_chat).strip():
            internal_recipients.add(str(accounts_chat).strip())
        if owner_chat and str(owner_chat).strip():
            internal_recipients.add(str(owner_chat).strip())

        if not internal_recipients:
            from telegram_approvals_alerts.services.telegram_service import is_mock_mode_enabled

            if is_mock_mode_enabled(settings):
                from telegram_approvals_alerts.services.mock_telegram_client import (
                    DEFAULT_MOCK_ACCOUNTS_CHAT_ID,
                    DEFAULT_MOCK_OWNER_CHAT_ID,
                )

                internal_recipients.add(DEFAULT_MOCK_ACCOUNTS_CHAT_ID)
                internal_recipients.add(DEFAULT_MOCK_OWNER_CHAT_ID)

        for chat_id in internal_recipients:
            client.send_message(
                chat_id=chat_id,
                text=internal_message,
                reference_doctype="Telegram Settings",
                reference_name="Overdue Reminder",
            )

        # 2. Internal SMTP Email to Accounts Team
        accounts_users = frappe.get_all(
            "Has Role",
            filters={"role": ["in", ["Accounts Manager", "Accounts User"]], "parenttype": "User"},
            fields=["parent"],
        )
        from telegram_approvals_alerts.services.approval_service import is_erpnext_user_enabled

        email_set = set()
        for u in accounts_users:
            parent = u.get("parent")
            if not parent or not is_erpnext_user_enabled(parent):
                continue
            if "@" in parent:
                email_set.add(parent)
            else:
                try:
                    user_email = frappe.db.get_value("User", parent, "email")
                    if user_email and "@" in user_email:
                        email_set.add(user_email)
                except Exception:
                    pass
        email_list = list(email_set)

        if email_list:
            email_service.send_email_notification(
                recipients=email_list,
                subject=f"Overdue Customer Invoices Alert - {today_str}",
                message=internal_message.replace("\n", "<br>"),
                reference_doctype="Telegram Settings",
                reference_name="Overdue Reminder",
            )

        # 3. Customer Email Reminders (STRICTLY GUARDED BY SETTING)
        # Must remain disabled by default. Do not send unless explicitly enabled.
        customer_emails_sent = 0
        customer_emails_skipped = 0
        customer_email_failures = []
        if _is_enabled_flag(getattr(settings, "enable_customer_email_reminders", 0)):
            for inv in invoices:
                customer_email = resolve_customer_overdue_email(inv)
                if customer_email:
                    sent, msg = email_service.send_customer_overdue_email(
                        customer_email=customer_email,
                        customer_name=inv["customer_name"],
                        invoice_name=inv["name"],
                        due_date=inv["due_date"],
                        outstanding_amount=inv["outstanding_amount"],
                        currency=inv["currency"],
                        overdue_days=inv["overdue_days"],
                    )
                    if sent:
                        customer_emails_sent += 1
                    else:
                        customer_email_failures.append({"invoice": inv["name"], "error": msg})
                        logger.warning(
                            "Customer overdue email failed for invoice %s (%s): %s",
                            inv["name"],
                            customer_email,
                            msg,
                        )
                else:
                    customer_emails_skipped += 1
                    logger.warning(
                        "No customer email found for overdue invoice %s (customer=%s).",
                        inv["name"],
                        inv.get("customer"),
                    )

        response_payload: Dict[str, Any] = {
            "telegram_recipients": len(internal_recipients),
            "customer_emails_sent": customer_emails_sent,
            "customer_emails_skipped": customer_emails_skipped,
        }
        if customer_email_failures:
            response_payload["customer_email_failures"] = customer_email_failures

        log_telegram_event(
            direction="Outbound",
            status="Success",
            action="overdue_alert",
            reference_doctype="Telegram Settings",
            reference_name="Overdue Reminder",
            request_payload={"total_overdue": len(invoices), "today": today_str},
            response_payload=response_payload,
        )

        logger.info(
            "Overdue invoice reminder processed: %d overdue invoices found, %d customer emails sent.",
            len(invoices),
            customer_emails_sent,
        )

    except Exception as e:
        logger.error("Failed to run overdue invoice reminders: %s", e)
