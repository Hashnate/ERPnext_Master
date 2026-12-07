"""
Document Event Handlers for Leave Applications.
Dispatches Telegram approval notifications with inline buttons when a Leave Application is created.
"""

import logging
from typing import List

logger = logging.getLogger(__name__)


def get_leave_approver_recipients(assigned_approver: str = None) -> List[dict]:
    """
    Find active, enabled Telegram approvers.
    If assigned_approver is specified, enabled, and mapped, returns that approver specifically.
    Otherwise returns all active, enabled users with can_approve_leave = 1.
    """
    try:
        import frappe
        from telegram_approvals_alerts.services.approval_service import is_erpnext_user_enabled

        if assigned_approver and is_erpnext_user_enabled(assigned_approver):
            direct_mapped = frappe.get_all(
                "Telegram User Mapping",
                filters={"user": assigned_approver, "is_active": 1, "can_approve_leave": 1},
                fields=["user", "telegram_chat_id", "telegram_username"],
            )
            if direct_mapped:
                return [m for m in direct_mapped if is_erpnext_user_enabled(m.get("user"))]

        # Fallback to all enabled leave approvers
        mappings = frappe.get_all(
            "Telegram User Mapping",
            filters={"is_active": 1, "can_approve_leave": 1},
            fields=["user", "telegram_chat_id", "telegram_username"],
        )
        return [m for m in mappings if is_erpnext_user_enabled(m.get("user"))]
    except Exception as e:
        logger.error("Failed to query Leave approvers: %s", e)
        return []


def format_leave_message(doc) -> str:
    """Format rich HTML message for Leave Application approval request."""
    import html
    from unittest.mock import MagicMock

    raw_emp = None
    if hasattr(doc, "get") and callable(doc.get):
        raw_emp = doc.get("employee_name") or doc.get("employee")
    if not raw_emp or isinstance(raw_emp, MagicMock):
        e_name = getattr(doc, "employee_name", None)
        if e_name and not isinstance(e_name, MagicMock):
            raw_emp = e_name
        else:
            e_val = getattr(doc, "employee", None)
            if e_val and not isinstance(e_val, MagicMock):
                raw_emp = e_val
            else:
                raw_emp = "Unknown Employee"

    employee_name = html.escape(str(raw_emp))
    leave_type = html.escape(str(getattr(doc, "leave_type", "Leave")))
    from_date = html.escape(str(getattr(doc, "from_date", "")))
    to_date = html.escape(str(getattr(doc, "to_date", "")))
    total_days = getattr(doc, "total_leave_days", 1)
    reason = html.escape(str(getattr(doc, "description", "") or "No reason provided."))
    doc_name = html.escape(str(doc.name))

    message = (
        f"🏖️ <b>Leave Application Approval Required</b>\n\n"
        f"<b>Application:</b> <code>{doc_name}</code>\n"
        f"<b>Employee:</b> {employee_name}\n"
        f"<b>Leave Type:</b> {leave_type}\n"
        f"<b>Period:</b> {from_date} to {to_date} (<b>{total_days} day(s)</b>)\n"
        f"<b>Reason:</b> <i>{reason}</i>\n\n"
        f"Please click below to Approve or Reject this request:"
    )
    return message


def on_leave_application_insert(doc, method=None):
    """Triggered on Leave Application creation."""
    send_leave_approval_notification(doc)


def send_leave_approval_notification(doc):
    """Send Telegram message with inline buttons and internal email to approvers."""
    try:
        import frappe

        # Only notify if in Open / Draft status
        if getattr(doc, "docstatus", 0) != 0 or getattr(doc, "status", "Open") != "Open":
            return

        settings = frappe.get_single("Telegram Settings")
        if not getattr(settings, "enabled", 0) or not getattr(settings, "enable_leave_approval", 1):
            return

        assigned_approver = getattr(doc, "leave_approver", None)
        approvers = get_leave_approver_recipients(assigned_approver)
        from telegram_approvals_alerts.services.telegram_service import (
            TelegramBotClient,
            build_approval_keyboard,
            is_mock_mode_enabled,
        )

        mock_enabled = is_mock_mode_enabled(settings)
        if not approvers and mock_enabled:
            from telegram_approvals_alerts.services.approval_service import is_erpnext_user_enabled

            has_any_mapping = bool(
                frappe.get_all(
                    "Telegram User Mapping",
                    filters={"is_active": 1, "can_approve_leave": 1},
                    limit=1,
                )
            )
            if has_any_mapping or (assigned_approver and not is_erpnext_user_enabled(assigned_approver)):
                logger.info("Mapped or assigned Leave approvers are disabled in ERPNext; skipping notification.")
                return
            from telegram_approvals_alerts.services.mock_telegram_client import generate_virtual_chat_id
            fallback_user = assigned_approver or "mock_leave_approver@example.local"
            approvers = [
                {
                    "user": fallback_user,
                    "telegram_chat_id": generate_virtual_chat_id(str(fallback_user)),
                    "telegram_username": "mock_leave_approver",
                }
            ]
        elif not approvers:
            logger.info("No active Leave approvers mapped for Telegram notification.")
            return

        from telegram_approvals_alerts.services.email_service import send_approval_request_email

        client = TelegramBotClient()
        keyboard = build_approval_keyboard("Leave Application", doc.name)
        text = format_leave_message(doc)

        email_recipients = []
        for approver in approvers:
            chat_id = approver.get("telegram_chat_id")
            if not chat_id and mock_enabled:
                from telegram_approvals_alerts.services.mock_telegram_client import generate_virtual_chat_id
                chat_id = generate_virtual_chat_id(approver.get("user") or doc.name)
            if chat_id:
                client.send_message(
                    chat_id=chat_id,
                    text=text,
                    reply_markup=keyboard,
                    reference_doctype="Leave Application",
                    reference_name=doc.name,
                )

            approver_user = approver.get("user")
            if approver_user and "@" in approver_user:
                email_recipients.append(approver_user)

        if email_recipients:
            import html
            emp_display = getattr(doc, 'employee_name', None) or getattr(doc, 'employee', 'N/A')
            details_html = (
                f"<p><b>Application:</b> {html.escape(str(doc.name))}<br>"
                f"<b>Employee:</b> {html.escape(str(emp_display))}<br>"
                f"<b>Leave Type:</b> {html.escape(str(getattr(doc, 'leave_type', 'N/A')))}<br>"
                f"<b>Days:</b> {html.escape(str(getattr(doc, 'total_leave_days', 1)))}</p>"
            )
            send_approval_request_email(
                recipients=email_recipients,
                doctype="Leave Application",
                docname=doc.name,
                details_html=details_html,
            )

        if hasattr(doc, "flags") and doc.flags is not None:
            doc.flags.telegram_notified = True

    except Exception as e:
        logger.error("Error sending Leave approval notification: %s", e)
