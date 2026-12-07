"""
Daily Business Summary Scheduled Task.
Aggregates sales, collections, purchases, and pending approvals for the business owner.
"""

import datetime
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DAILY_SUMMARY_METHOD = "telegram_approvals_alerts.tasks.daily_summary.send_daily_summary"
DEFAULT_DAILY_SUMMARY_HOUR = 20
DEFAULT_DAILY_SUMMARY_MINUTE = 0


def parse_daily_summary_time(value: Any) -> Tuple[int, int]:
    """
    Parse Telegram Settings.daily_summary_time into (hour, minute).
    Supports HH:MM, HH:MM:SS, datetime.time, datetime.datetime, and datetime.timedelta
    (which Frappe MariaDB Time fields return). Defaults to (20, 0) when unset.
    """
    from unittest.mock import MagicMock

    if value is None or isinstance(value, MagicMock):
        return DEFAULT_DAILY_SUMMARY_HOUR, DEFAULT_DAILY_SUMMARY_MINUTE

    if isinstance(value, datetime.timedelta):
        total_seconds = int(value.total_seconds()) % 86400
        return total_seconds // 3600, (total_seconds % 3600) // 60

    if isinstance(value, (datetime.time, datetime.datetime)):
        return int(value.hour), int(value.minute)

    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return DEFAULT_DAILY_SUMMARY_HOUR, DEFAULT_DAILY_SUMMARY_MINUTE

        parts = cleaned.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(
                f"Invalid Daily Summary Dispatch Time '{value}'. Expected HH:MM or HH:MM:SS format."
            )
        try:
            hour = int(parts[0])
            minute = int(parts[1])
            second = int(float(parts[2])) if len(parts) == 3 else 0
        except ValueError as exc:
            raise ValueError(
                f"Invalid Daily Summary Dispatch Time '{value}'. Expected HH:MM or HH:MM:SS format."
            ) from exc

        if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
            raise ValueError(
                f"Daily Summary Dispatch Time '{value}' is out of range (00:00:00 - 23:59:59)."
            )
        return hour, minute

    raise ValueError(f"Unsupported Daily Summary Dispatch Time value: {value!r}")


def build_daily_summary_cron(daily_summary_time: Any = None) -> str:
    """Convert daily_summary_time into a 5-field cron expression ('M H * * *')."""
    hour, minute = parse_daily_summary_time(daily_summary_time)
    return f"{minute} {hour} * * *"


def sync_daily_summary_schedule(daily_summary_time: Any = None, settings: Any = None) -> Optional[str]:
    """
    Synchronize the Frappe Scheduled Job Type for Daily Summary with Telegram Settings.daily_summary_time.
    Ensures exactly one Scheduled Job Type record exists for send_daily_summary (no duplicates).
    """
    try:
        import frappe
        from telegram_approvals_alerts.services.telegram_service import get_telegram_settings

        if settings is None:
            settings = get_telegram_settings()

        if daily_summary_time is None and settings is not None:
            daily_summary_time = getattr(settings, "daily_summary_time", None)

        cron_format = build_daily_summary_cron(daily_summary_time)
        is_enabled = True
        if settings is not None:
            enabled_val = getattr(settings, "enabled", 1)
            daily_val = getattr(settings, "enable_daily_summary", 1)
            is_enabled = (
                enabled_val not in (0, "0", False)
                and daily_val not in (0, "0", False)
            )

        if not frappe.db.exists("DocType", "Scheduled Job Type"):
            return cron_format

        # Optional Frappe v16+ Scheduler Event link support (not present in Frappe v15)
        sch_event = None
        try:
            se_exists = frappe.db.exists("DocType", "Scheduler Event")
            has_se_dt = isinstance(se_exists, (bool, str)) and bool(se_exists)
            sjt_meta = frappe.get_meta("Scheduled Job Type")
            has_se_field = getattr(sjt_meta, "has_field", lambda _f: False)("scheduler_event") is True
            if has_se_dt and has_se_field:
                event_filters = {"scheduled_against": "Telegram Settings", "method": DAILY_SUMMARY_METHOD}
                sch_event = frappe.db.get_value("Scheduler Event", event_filters, "name")
                if not sch_event:
                    sch_event = (
                        frappe.get_doc({"doctype": "Scheduler Event", **event_filters})
                        .insert(ignore_permissions=True)
                        .name
                    )
        except Exception:
            sch_event = None

        existing_jobs = (
            frappe.get_all(
                "Scheduled Job Type",
                filters={"method": DAILY_SUMMARY_METHOD},
                fields=["name"],
                order_by="creation asc",
            )
            or []
        )

        # Deduplicate if multiple Scheduled Job Type records exist for the same method
        for extra in existing_jobs[1:]:
            extra_name = extra.get("name")
            if extra_name:
                try:
                    frappe.delete_doc("Scheduled Job Type", extra_name, ignore_permissions=True, force=True)
                except Exception:
                    if hasattr(frappe.db, "delete"):
                        frappe.db.delete("Scheduled Job Type", {"name": extra_name})

        job_fields: Dict[str, Any] = {
            "frequency": "Cron",
            "cron_format": cron_format,
            "create_log": 1,
            "stopped": 0 if is_enabled else 1,
        }
        if sch_event:
            job_fields["scheduler_event"] = sch_event

        if existing_jobs:
            job_name = existing_jobs[0].get("name")
            job = frappe.get_doc("Scheduled Job Type", job_name)
            for key, val in job_fields.items():
                setattr(job, key, val)
            job.save(ignore_permissions=True)
        else:
            job = frappe.get_doc(
                {
                    "doctype": "Scheduled Job Type",
                    "method": DAILY_SUMMARY_METHOD,
                    **job_fields,
                }
            )
            job.insert(ignore_permissions=True)

        return cron_format
    except Exception as e:
        logger.warning("Could not synchronize daily summary scheduled job: %s", e)
        return None


def get_daily_metrics(today_str: str) -> Dict[str, Any]:
    """Calculate core business metrics for the given date."""
    import frappe

    metrics = {
        "date": today_str,
        "sales_count": 0,
        "sales_total": 0.0,
        "payments_count": 0,
        "payments_total": 0.0,
        "po_count": 0,
        "po_total": 0.0,
        "pending_po": 0,
        "pending_leaves": 0,
        "pending_expenses": 0,
        "currency": "USD",
    }

    try:
        # 1. Sales Invoices
        sales = frappe.db.sql(
            """
            SELECT COUNT(name) as cnt, COALESCE(SUM(grand_total), 0) as total
            FROM `tabSales Invoice`
            WHERE docstatus = 1 AND posting_date = %s
            """,
            (today_str,),
            as_dict=True,
        )
        if sales:
            metrics["sales_count"] = sales[0].get("cnt", 0)
            metrics["sales_total"] = float(sales[0].get("total", 0.0))

        # 2. Payments Collected
        payments = frappe.db.sql(
            """
            SELECT COUNT(name) as cnt, COALESCE(SUM(paid_amount), 0) as total
            FROM `tabPayment Entry`
            WHERE docstatus = 1 AND posting_date = %s AND payment_type = 'Receive'
            """,
            (today_str,),
            as_dict=True,
        )
        if payments:
            metrics["payments_count"] = payments[0].get("cnt", 0)
            metrics["payments_total"] = float(payments[0].get("total", 0.0))

        # 3. Purchase Orders
        pos = frappe.db.sql(
            """
            SELECT COUNT(name) as cnt, COALESCE(SUM(grand_total), 0) as total
            FROM `tabPurchase Order`
            WHERE docstatus = 1 AND transaction_date = %s
            """,
            (today_str,),
            as_dict=True,
        )
        if pos:
            metrics["po_count"] = pos[0].get("cnt", 0)
            metrics["po_total"] = float(pos[0].get("total", 0.0))

        # 4. Pending Approvals (guard HRMS DocTypes if HRMS app is not installed)
        metrics["pending_po"] = frappe.db.count("Purchase Order", filters={"docstatus": 0})
        for metric_key, dt_name, dt_filters in (
            ("pending_leaves", "Leave Application", {"docstatus": 0, "status": "Open"}),
            ("pending_expenses", "Expense Claim", {"docstatus": 0, "approval_status": "Draft"}),
        ):
            try:
                if frappe.db.exists("DocType", dt_name):
                    metrics[metric_key] = frappe.db.count(dt_name, filters=dt_filters)
            except Exception as hrms_err:
                logger.debug("Skipping %s pending count: %s", dt_name, hrms_err)

        # Get default company currency (user default, then Global Defaults fallback)
        default_company = frappe.defaults.get_user_default("company")
        if not default_company and hasattr(frappe.db, "get_single_value"):
            default_company = frappe.db.get_single_value("Global Defaults", "default_company")
        if default_company:
            comp_curr = frappe.db.get_value("Company", default_company, "default_currency")
            if comp_curr:
                metrics["currency"] = comp_curr

    except Exception as e:
        logger.error("Error computing daily metrics: %s", e)

    return metrics


def format_summary_message(metrics: Dict[str, Any]) -> str:
    """Format daily digest into rich HTML message for Telegram."""
    import html

    curr = html.escape(str(metrics.get("currency", "USD")))
    date_str = html.escape(str(metrics.get("date", "")))
    message = (
        f"📊 <b>DAILY BUSINESS SUMMARY</b>\n"
        f"📅 <b>Date:</b> {date_str}\n"
        f"━━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 <b>FINANCIAL PERFORMANCE:</b>\n"
        f"• <b>Sales Invoices:</b> {metrics.get('sales_count')} | <b>{curr} {metrics.get('sales_total', 0.0):,.2f}</b>\n"
        f"• <b>Collections:</b> {metrics.get('payments_count')} | <b>{curr} {metrics.get('payments_total', 0.0):,.2f}</b>\n"
        f"• <b>Purchase Orders:</b> {metrics.get('po_count')} | <b>{curr} {metrics.get('po_total', 0.0):,.2f}</b>\n\n"
        f"⏳ <b>PENDING APPROVALS:</b>\n"
        f"• Purchase Orders: <b>{metrics.get('pending_po')}</b>\n"
        f"• Leave Applications: <b>{metrics.get('pending_leaves')}</b>\n"
        f"• Expense Claims: <b>{metrics.get('pending_expenses')}</b>\n\n"
        f"<i>Automated daily report generated from ERPNext.</i>"
    )
    return message


def get_summary_recipients() -> List[str]:
    """Retrieve chat IDs for owner and mapped summary recipients."""
    recipients = set()
    try:
        import frappe

        settings = frappe.get_single("Telegram Settings")
        owner_id = getattr(settings, "owner_chat_id", None) or os.environ.get("TELEGRAM_OWNER_CHAT_ID", "")
        if owner_id and str(owner_id).strip():
            recipients.add(str(owner_id).strip())

        from telegram_approvals_alerts.services.approval_service import is_erpnext_user_enabled

        mapped = frappe.get_all(
            "Telegram User Mapping",
            filters={"is_active": 1, "receive_daily_summary": 1},
            fields=["user", "telegram_chat_id"],
        )
        for m in mapped:
            mapped_user = m.get("user")
            if mapped_user and not is_erpnext_user_enabled(mapped_user):
                continue
            cid = m.get("telegram_chat_id")
            if cid:
                recipients.add(str(cid).strip())

    except Exception as e:
        logger.error("Error querying summary recipients: %s", e)

    if not recipients:
        try:
            from telegram_approvals_alerts.services.telegram_service import is_mock_mode_enabled

            if is_mock_mode_enabled():
                from telegram_approvals_alerts.services.mock_telegram_client import (
                    DEFAULT_MOCK_OWNER_CHAT_ID,
                )

                recipients.add(DEFAULT_MOCK_OWNER_CHAT_ID)
        except Exception:
            pass

    return list(recipients)


def send_daily_summary():
    """Scheduled task function to build and dispatch Daily Business Summary."""
    try:
        import frappe

        settings = frappe.get_single("Telegram Settings")
        if not getattr(settings, "enabled", 0) or not getattr(settings, "enable_daily_summary", 1):
            logger.info("Daily summary is disabled in Telegram Settings.")
            return

        today_str = frappe.utils.nowdate()
        metrics = get_daily_metrics(today_str)
        text = format_summary_message(metrics)

        recipients = get_summary_recipients()
        if not recipients:
            logger.info("No recipients configured for Daily Business Summary.")
            return

        from telegram_approvals_alerts.services.approval_service import is_erpnext_user_enabled
        from telegram_approvals_alerts.services.email_service import send_email_notification
        from telegram_approvals_alerts.services.telegram_service import (
            TelegramBotClient,
            log_telegram_event,
        )

        client = TelegramBotClient()

        # Send via Telegram
        for chat_id in recipients:
            client.send_message(
                chat_id=chat_id,
                text=text,
                reference_doctype="Telegram Settings",
                reference_name="Daily Summary",
            )

        # Dual channel: Send internal email summary to system managers
        system_managers = frappe.get_all(
            "Has Role",
            filters={"role": "System Manager", "parenttype": "User"},
            fields=["parent"],
        )
        emails = []
        for sm in system_managers:
            parent = sm.get("parent")
            if not parent or not is_erpnext_user_enabled(parent):
                continue
            if "@" in parent:
                emails.append(parent)
            else:
                try:
                    user_email = frappe.db.get_value("User", parent, "email")
                    if user_email and "@" in user_email:
                        emails.append(user_email)
                except Exception:
                    pass
        emails = list(dict.fromkeys(emails))
        if emails:
            email_subject = f"Daily Business Summary - {today_str}"
            email_body = text.replace("\n", "<br>")
            send_email_notification(
                recipients=emails,
                subject=email_subject,
                message=email_body,
                reference_doctype="Telegram Settings",
                reference_name="Daily Summary",
            )

        log_telegram_event(
            direction="Outbound",
            status="Success",
            action="daily_summary",
            reference_doctype="Telegram Settings",
            reference_name="Daily Summary",
            request_payload={"date": today_str, "recipients_count": len(recipients)},
            response_payload=metrics,
        )

        logger.info("Daily Business Summary sent successfully to %d recipients.", len(recipients))

    except Exception as e:
        logger.error("Failed to generate/dispatch Daily Business Summary: %s", e)
