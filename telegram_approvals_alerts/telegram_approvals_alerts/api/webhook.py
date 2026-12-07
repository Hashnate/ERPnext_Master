"""
Telegram Webhook API Endpoint.
Receives incoming updates from Telegram Bot API securely.
"""

import hmac
import html
import json
import logging
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

TELEGRAM_MAX_MESSAGE_LENGTH = 4096


def validate_secret_token(configured_secret: Optional[str], header_token: Optional[str]) -> bool:
    """
    Validate Telegram webhook secret token using constant-time comparison.
    If no secret is configured, returns True (secret validation optional).
    """
    if not configured_secret:
        return True
    if not header_token:
        return False
    return hmac.compare_digest(configured_secret.strip(), header_token.strip())


def parse_callback_data(raw_data: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Parse callback query data formatted as '<action>:<doctype>:<docname>'.
    Supports short codes:
      app -> approve
      rej -> reject
      PO  -> Purchase Order
      LA  -> Leave Application
      EC  -> Expense Claim
    """
    if not raw_data or ":" not in raw_data:
        return None, None, None

    parts = raw_data.split(":", 2)
    if len(parts) != 3:
        return None, None, None

    raw_action, raw_dt, docname = parts[0].strip(), parts[1].strip(), parts[2].strip()

    # Normalize action
    action = "approve" if raw_action in ("app", "approve") else "reject" if raw_action in ("rej", "reject") else None

    # Normalize DocType
    doctype_map = {
        "PO": "Purchase Order",
        "LA": "Leave Application",
        "EC": "Expense Claim",
        "Purchase Order": "Purchase Order",
        "Leave Application": "Leave Application",
        "Expense Claim": "Expense Claim",
    }
    doctype = doctype_map.get(raw_dt)

    return action, doctype, docname


def parse_webhook_request() -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Parse incoming webhook JSON body strictly.
    Returns (payload_dict, error_reason):
      - (dict, None) for valid JSON object payloads (including {}).
      - (None, "empty_body") when the request body is empty or missing.
      - (None, "invalid_json") when the request body is malformed JSON or not a JSON object.
    """
    try:
        import frappe
    except ImportError:
        return None, "empty_body"

    req = getattr(frappe, "request", None)
    if req is not None:
        if hasattr(req, "get_data") and callable(req.get_data):
            raw_data = req.get_data()
            if isinstance(raw_data, (bytes, bytearray)):
                try:
                    raw_text = bytes(raw_data).decode("utf-8")
                except UnicodeDecodeError:
                    logger.warning("Telegram webhook received non-UTF-8 request body.")
                    return None, "invalid_json"
                if not raw_text.strip():
                    return None, "empty_body"
                try:
                    parsed = json.loads(raw_text)
                except (ValueError, TypeError):
                    logger.warning("Telegram webhook received malformed JSON payload.")
                    return None, "invalid_json"
                if not isinstance(parsed, dict):
                    logger.warning("Telegram webhook expected JSON object, got %s.", type(parsed).__name__)
                    return None, "invalid_json"
                return parsed, None
            elif isinstance(raw_data, str):
                if not raw_data.strip():
                    return None, "empty_body"
                try:
                    parsed = json.loads(raw_data)
                except (ValueError, TypeError):
                    logger.warning("Telegram webhook received malformed JSON payload.")
                    return None, "invalid_json"
                if not isinstance(parsed, dict):
                    logger.warning("Telegram webhook expected JSON object, got %s.", type(parsed).__name__)
                    return None, "invalid_json"
                return parsed, None

        if hasattr(req, "get_json") and callable(req.get_json):
            try:
                data = req.get_json()
            except Exception:
                logger.warning("Telegram webhook failed to parse request JSON via get_json().")
                return None, "invalid_json"
            if data is None:
                form = getattr(getattr(frappe, "local", None), "form_dict", None)
                if isinstance(form, dict) and "update_id" in form:
                    return dict(form), None
                return None, "empty_body"
            if not isinstance(data, dict):
                return None, "invalid_json"
            return data, None

    form = getattr(getattr(frappe, "local", None), "form_dict", None)
    if isinstance(form, dict) and "update_id" in form:
        return dict(form), None

    return None, "empty_body"


def get_request_data() -> Dict[str, Any]:
    """Retrieve JSON request body safely from Frappe request context."""
    data, _ = parse_webhook_request()
    return data if isinstance(data, dict) else {}


def handle_callback_query(callback_query: Dict[str, Any], client) -> Dict[str, Any]:
    """Process an incoming inline button callback query."""
    from telegram_approvals_alerts.services.approval_service import process_approval_action
    from telegram_approvals_alerts.services.telegram_service import log_telegram_event

    callback_id = callback_query.get("id")
    from_user = callback_query.get("from") or {}
    raw_from_id = from_user.get("id")
    if raw_from_id is None or str(raw_from_id).strip() == "":
        client.answer_callback_query(
            callback_id,
            text="⛔ Access Denied: Missing Telegram sender identity.",
            show_alert=True,
        )
        return {
            "success": False,
            "status_code": "UNAUTHORIZED",
            "message": "Missing Telegram sender identity.",
        }
    from_id = str(raw_from_id).strip()
    username = from_user.get("username", "")
    raw_data = callback_query.get("data", "")
    message = callback_query.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    message_id = message.get("message_id")
    original_text = message.get("text", "")

    action, doctype, docname = parse_callback_data(raw_data)

    if not action or not doctype or not docname:
        client.answer_callback_query(
            callback_id,
            text="⚠️ Invalid button payload format.",
            show_alert=True,
        )
        return {"status": "ignored", "reason": "invalid_payload"}

    # Replay / duplicate callback_query.id check when Frappe Redis cache is available
    try:
        import frappe

        if callback_id and hasattr(frappe, "cache") and callable(frappe.cache):
            cache = frappe.cache()
            cache_key = f"tg_cb_seen:{callback_id}"
            if cache.get_value(cache_key):
                client.answer_callback_query(
                    callback_id,
                    text="⚠️ Duplicate callback already processed.",
                    show_alert=True,
                )
                return {
                    "success": False,
                    "status_code": "ALREADY_PROCESSED",
                    "message": "Duplicate callback query ignored.",
                }
            cache.set_value(cache_key, 1, expires_in_sec=300)
    except Exception:
        pass

    # Process approval or rejection action
    result = process_approval_action(
        telegram_chat_id=from_id,
        action=action,
        doctype=doctype,
        docname=docname,
        telegram_username=username,
    )

    status_code = result.get("status_code")
    res_msg = result.get("message", "")

    log_telegram_event(
        direction="Inbound",
        status="Success" if result.get("success") else "Failed",
        action=action,
        reference_doctype=doctype,
        reference_name=docname,
        telegram_chat_id=from_id,
        telegram_user=result.get("user"),
        request_payload=callback_query,
        response_payload=result,
    )

    if result.get("success"):
        # Success: acknowledge and update message
        action_title = "Approved" if action == "approve" else "Rejected"
        client.answer_callback_query(
            callback_id,
            text=f"✅ {action_title} successfully!",
            show_alert=False,
        )

        # Edit Telegram message to lock buttons and show who approved
        if chat_id and message_id:
            import frappe
            now_str = frappe.utils.now_datetime().strftime("%Y-%m-%d %H:%M:%S")
            user_display = f"@{html.escape(username)}" if username else f"User {html.escape(str(from_id))}"
            safe_user = html.escape(str(result.get('user') or ''))
            footer = (
                f"\n\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"<b>Decision:</b> {'✅ Approved' if action == 'approve' else '❌ Rejected'}\n"
                f"<b>By:</b> {user_display} ({safe_user})\n"
                f"<b>Time:</b> {now_str}"
            )
            max_orig = TELEGRAM_MAX_MESSAGE_LENGTH - len(footer) - 10
            safe_original = html.escape(original_text)
            if len(safe_original) > max_orig > 0:
                safe_original = safe_original[:max_orig] + "..."
            updated_text = f"{safe_original}{footer}"
            # Remove inline keyboard by passing empty inline_keyboard
            client.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=updated_text,
                reply_markup={"inline_keyboard": []},
            )
    elif status_code == "ALREADY_PROCESSED":
        # Duplicate button click
        client.answer_callback_query(
            callback_id,
            text=f"⚠️ Notice: {res_msg}",
            show_alert=True,
        )
        if chat_id and message_id:
            safe_msg = html.escape(res_msg)
            footer = f"\n\n<i>[Action disabled: {safe_msg}]</i>"
            max_orig = TELEGRAM_MAX_MESSAGE_LENGTH - len(footer) - 10
            safe_original = html.escape(original_text)
            if len(safe_original) > max_orig > 0:
                safe_original = safe_original[:max_orig] + "..."
            # Clear buttons to stop further clicks
            client.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=f"{safe_original}{footer}",
                reply_markup={"inline_keyboard": []},
            )
    elif status_code in ("UNAUTHORIZED", "FORBIDDEN", "NOT_ASSIGNED_APPROVER"):
        client.answer_callback_query(
            callback_id,
            text=f"⛔ Access Denied: {res_msg}",
            show_alert=True,
        )
    else:
        # Other errors or workflow blocks
        client.answer_callback_query(
            callback_id,
            text=f"❌ Error: {res_msg}",
            show_alert=True,
        )

    return result


def handle_text_message(message: Dict[str, Any], client) -> Dict[str, Any]:
    """Handle incoming text commands like /start, /status, /help."""
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    text = (message.get("text") or "").strip()
    from_user = message.get("from") or {}
    first_name = from_user.get("first_name", "User")

    if not chat_id:
        return {"status": "no_chat_id"}

    if text.startswith("/start"):
        safe_name = html.escape(str(first_name or "User"))
        safe_chat_id = html.escape(str(chat_id))
        reply = (
            f"👋 <b>Welcome {safe_name}!</b>\n\n"
            f"Your Telegram Chat ID is: <code>{safe_chat_id}</code>\n\n"
            f"To receive approvals and business alerts, copy this ID and give it to your "
            f"ERPNext Administrator to configure in <b>Telegram User Mapping</b>."
        )
        client.send_message(chat_id=chat_id, text=reply)
        return {"status": "handled_start"}

    elif text.startswith("/status"):
        from telegram_approvals_alerts.services.approval_service import get_mapped_telegram_user

        safe_chat_id = html.escape(str(chat_id))
        mapping = get_mapped_telegram_user(str(chat_id))
        if mapping:
            po = "✅ Yes" if mapping.get("can_approve_po") else "❌ No"
            leave = "✅ Yes" if mapping.get("can_approve_leave") else "❌ No"
            exp = "✅ Yes" if mapping.get("can_approve_expense") else "❌ No"
            daily = "✅ Yes" if mapping.get("receive_daily_summary") else "❌ No"
            safe_user = html.escape(str(mapping.get("user") or ""))

            reply = (
                f"🔗 <b>Telegram Mapping Status: Active</b>\n\n"
                f"<b>ERPNext User:</b> {safe_user}\n"
                f"<b>Telegram Chat ID:</b> <code>{safe_chat_id}</code>\n\n"
                f"<b>Approval Permissions:</b>\n"
                f"• Purchase Orders: {po}\n"
                f"• Leave Applications: {leave}\n"
                f"• Expense Claims: {exp}\n"
                f"• Daily Summary Digest: {daily}"
            )
        else:
            reply = (
                f"⚠️ <b>Account Not Linked</b>\n\n"
                f"Your Chat ID <code>{safe_chat_id}</code> is not currently mapped to an active ERPNext user."
            )
        client.send_message(chat_id=chat_id, text=reply)
        return {"status": "handled_status"}

    elif text.startswith("/help"):
        reply = (
            "🤖 <b>ERPNext Telegram Approvals & Alerts Bot</b>\n\n"
            "<b>Available Commands:</b>\n"
            "/start - Show your Telegram Chat ID\n"
            "/status - View your linked ERPNext user and approval permissions\n"
            "/help - Display this help message"
        )
        client.send_message(chat_id=chat_id, text=reply)
        return {"status": "handled_help"}

    return {"status": "ignored"}


try:
    import frappe
    whitelist_decorator = frappe.whitelist(allow_guest=True, methods=["POST"])
except Exception:
    def whitelist_decorator(fn):
        return fn


@whitelist_decorator
def telegram_webhook():
    """
    Main public webhook receiver for Telegram Bot API.
    Secured by Telegram secret token header check.
    """
    try:
        import frappe
    except ImportError:
        return {"status": "error", "message": "Frappe not available"}

    from telegram_approvals_alerts.services.telegram_service import (
        TelegramBotClient,
        get_telegram_settings,
        get_webhook_secret,
        log_telegram_event,
    )

    try:
        # 1. Validate Secret Token Header
        settings = get_telegram_settings()
        configured_secret = get_webhook_secret(settings)
        header_secret = None
        if hasattr(frappe, "get_request_header") and callable(frappe.get_request_header):
            header_secret = frappe.get_request_header("X-Telegram-Bot-Api-Secret-Token")
            if not header_secret:
                header_secret = frappe.get_request_header("x-telegram-bot-api-secret-token")
        if not header_secret and hasattr(frappe, "request") and hasattr(frappe.request, "headers"):
            headers = getattr(frappe.request, "headers", None) or {}
            for k, v in headers.items():
                if k.lower() == "x-telegram-bot-api-secret-token":
                    header_secret = v
                    break

        if configured_secret and not validate_secret_token(configured_secret, header_secret):
            logger.warning("Telegram webhook received with invalid secret token.")
            log_telegram_event(
                direction="Inbound",
                status="Failed",
                action="webhook_auth_failed",
                request_payload={"header_received": bool(header_secret)},
                response_payload={"error": "Unauthorized secret token"},
            )
            frappe.response["http_status_code"] = 401
            return {"status": "error", "message": "Unauthorized"}

        # Check if integration is explicitly disabled
        if settings is not None and getattr(settings, "enabled", 1) in (0, "0", False):
            return {"status": "ignored", "message": "integration_disabled"}

        # 2. Extract and strictly validate Update Data
        update_data, parse_error = parse_webhook_request()
        if parse_error == "empty_body":
            frappe.response["http_status_code"] = 400
            return {"status": "error", "message": "Empty webhook request body."}
        if parse_error == "invalid_json":
            frappe.response["http_status_code"] = 400
            return {"status": "error", "message": "Malformed JSON webhook payload."}
        if not update_data:
            return {"status": "ok", "message": "empty_payload"}

        client = TelegramBotClient()

        # 3. Route Callback Query (Buttons) vs Message
        if update_data.get("callback_query"):
            result = handle_callback_query(update_data["callback_query"], client)
            return {"status": "ok", "result": result}

        elif update_data.get("message"):
            result = handle_text_message(update_data["message"], client)
            return {"status": "ok", "result": result}

        return {"status": "ok", "message": "unhandled_update_type"}
    except Exception:
        logger.exception("Unhandled exception while processing Telegram webhook")
        frappe.response["http_status_code"] = 500
        return {"status": "error", "message": "Webhook processing failed."}
