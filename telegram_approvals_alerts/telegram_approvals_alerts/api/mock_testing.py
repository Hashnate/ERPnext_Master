"""
Mock Telegram Testing Endpoints for QA & Independent Tester Verification.

All endpoints strictly require:
1. Authenticated ERPNext user with the `System Manager` role.
2. Active Mock Telegram API Mode (`MOCK_TELEGRAM_MODE=1` / `TELEGRAM_MOCK_MODE=1` or
   `Telegram Settings.mock_mode=1`) for any simulation/trigger endpoint.
"""

import json
import uuid
from typing import Any, Dict, List, Optional, Tuple

from telegram_approvals_alerts.services.mock_telegram_client import (
    DEFAULT_MOCK_CHAT_ID,
    get_default_mock_log_dir,
    get_shared_mock_client,
)
from telegram_approvals_alerts.services.telegram_service import (
    build_approval_keyboard,
    is_mock_mode_enabled,
)

try:
    import frappe

    _whitelist = frappe.whitelist()
except Exception:
    def _whitelist(fn):
        return fn


def _require_system_manager_and_mock_mode(require_mock: bool = True) -> None:
    """Ensure only System Managers can invoke mock test helpers."""
    import frappe

    if hasattr(frappe, "only_for"):
        frappe.only_for("System Manager")

    if require_mock and not is_mock_mode_enabled():
        msg = "Mock testing endpoints are disabled because Mock Telegram API Mode is not active."
        if hasattr(frappe, "throw"):
            frappe.throw(msg)
        raise PermissionError(msg)


def _resolve_mock_actor(
    doctype: str,
    telegram_chat_id: Optional[str] = None,
) -> Tuple[str, str]:
    """Resolve an active mapped Telegram Chat ID and username for simulated button clicks."""
    import frappe

    if telegram_chat_id and str(telegram_chat_id).strip():
        cid = str(telegram_chat_id).strip()
        rows = frappe.get_all(
            "Telegram User Mapping",
            filters={"telegram_chat_id": cid, "is_active": 1},
            fields=["telegram_chat_id", "telegram_username"],
            limit=1,
        )
        if rows:
            return str(rows[0].get("telegram_chat_id") or cid), str(
                rows[0].get("telegram_username") or "mock_tester"
            )
        return cid, "mock_tester"

    perm_field = {
        "Purchase Order": "can_approve_po",
        "Leave Application": "can_approve_leave",
        "Expense Claim": "can_approve_expense",
    }.get(doctype)

    filters: Dict[str, Any] = {"is_active": 1}
    if perm_field:
        filters[perm_field] = 1

    from telegram_approvals_alerts.services.approval_service import is_erpnext_user_enabled

    rows = frappe.get_all(
        "Telegram User Mapping",
        filters=filters,
        fields=["user", "telegram_chat_id", "telegram_username"],
    )
    for row in rows:
        if is_erpnext_user_enabled(row.get("user")):
            return str(row.get("telegram_chat_id") or DEFAULT_MOCK_CHAT_ID), str(
                row.get("telegram_username") or "mock_tester"
            )

    return DEFAULT_MOCK_CHAT_ID, "mock_tester"


@_whitelist
def get_mock_status() -> Dict[str, Any]:
    """Return current Mock vs Real mode status and log file paths."""
    _require_system_manager_and_mock_mode(require_mock=False)
    log_dir = get_default_mock_log_dir()
    mock_active = is_mock_mode_enabled()
    return {
        "mode": "MOCK_TELEGRAM_API" if mock_active else "REAL_TELEGRAM_API",
        "mock_mode_enabled": mock_active,
        "real_telegram_api_calls_enabled": not mock_active,
        "log_dir": str(log_dir),
        "jsonl_log": str(log_dir / "mock_telegram_messages.jsonl"),
        "session_log": str(log_dir / "mock_telegram_session.log"),
    }


@_whitelist
def simulate_approval_action(
    doctype: str,
    docname: str,
    action: str = "approve",
    telegram_chat_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Simulate an inline Approve or Reject button click in Mock Telegram API Mode.
    Works across multi-worker Gunicorn setups by constructing a standard webhook
    callback_query payload and dispatching it through handle_callback_query.
    """
    _require_system_manager_and_mock_mode(require_mock=True)

    from telegram_approvals_alerts.api.webhook import handle_callback_query

    clean_action = (action or "").strip().lower()
    if clean_action not in ("approve", "reject"):
        return {
            "success": False,
            "status_code": "INVALID_ACTION",
            "message": "Action must be 'approve' or 'reject'.",
        }

    actor_chat_id, actor_username = _resolve_mock_actor(doctype, telegram_chat_id)
    keyboard = build_approval_keyboard(doctype, docname)
    btn_index = 0 if clean_action == "approve" else 1
    callback_data = keyboard["inline_keyboard"][0][btn_index]["callback_data"]

    client = get_shared_mock_client()
    existing_msg = client.find_message(reference_doctype=doctype, reference_name=docname)
    msg_id = int(existing_msg["message_id"]) if existing_msg else client.store.next_message_id()
    msg_text = existing_msg.get("text", "") if existing_msg else f"[Simulated Telegram Card] {doctype}: {docname}"

    cb_id = f"mock_sim_{uuid.uuid4().hex[:12]}"
    callback_query = {
        "id": cb_id,
        "from": {
            "id": actor_chat_id,
            "is_bot": False,
            "first_name": "Mock Tester",
            "username": actor_username,
        },
        "message": {
            "message_id": msg_id,
            "chat": {"id": actor_chat_id, "type": "private"},
            "text": msg_text,
        },
        "chat_instance": f"mock_ci_{actor_chat_id}",
        "data": callback_data,
    }

    result = handle_callback_query(callback_query, client)
    client.log_writer.write_event(
        "MOCK_BUTTON_CALLBACK",
        {
            "callback_query_id": cb_id,
            "action": clean_action,
            "callback_data": callback_data,
            "chat_id": actor_chat_id,
            "from_user_id": actor_chat_id,
            "message_id": msg_id,
            "reference_doctype": doctype,
            "reference_name": docname,
            "status": result.get("status_code") or ("SUCCESS" if result.get("success") else "FAILED"),
            "result": result,
            "mock_mode": True,
        },
    )

    return {
        "mode": "MOCK_TELEGRAM_API",
        "simulated": True,
        "callback_data": callback_data,
        "actor_chat_id": actor_chat_id,
        "result": result,
    }


@_whitelist
def trigger_daily_summary() -> Dict[str, Any]:
    """Trigger Daily Business Summary immediately in Mock Telegram API Mode."""
    _require_system_manager_and_mock_mode(require_mock=True)

    from telegram_approvals_alerts.tasks.daily_summary import send_daily_summary

    send_daily_summary()
    return {
        "mode": "MOCK_TELEGRAM_API",
        "simulated": True,
        "task": "daily_summary",
        "status": "executed",
    }


@_whitelist
def trigger_overdue_reminders() -> Dict[str, Any]:
    """Trigger Overdue Invoice Reminders immediately in Mock Telegram API Mode."""
    _require_system_manager_and_mock_mode(require_mock=True)

    from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders

    send_overdue_invoice_reminders()
    return {
        "mode": "MOCK_TELEGRAM_API",
        "simulated": True,
        "task": "overdue_reminders",
        "status": "executed",
    }


@_whitelist
def get_mock_telegram_logs(limit: int = 25) -> Dict[str, Any]:
    """Return recent simulated JSONL events and Telegram Log entries clearly tagged by mode."""
    _require_system_manager_and_mock_mode(require_mock=False)
    import frappe

    max_items = max(1, min(int(limit or 25), 200))
    log_dir = get_default_mock_log_dir()
    jsonl_path = log_dir / "mock_telegram_messages.jsonl"

    mock_events: List[Dict[str, Any]] = []
    if jsonl_path.exists():
        lines = jsonl_path.read_text(encoding="utf-8").splitlines()
        for line in lines[-max_items:]:
            if line.strip():
                try:
                    mock_events.append(json.loads(line))
                except Exception:
                    pass

    db_logs = frappe.get_all(
        "Telegram Log",
        fields=[
            "name",
            "timestamp",
            "direction",
            "status",
            "action",
            "reference_doctype",
            "reference_name",
            "telegram_chat_id",
            "telegram_user",
        ],
        order_by="timestamp desc",
        limit=max_items,
    )

    return {
        "active_mode": "MOCK_TELEGRAM_API" if is_mock_mode_enabled() else "REAL_TELEGRAM_API",
        "mock_file_events_count": len(mock_events),
        "mock_file_events": mock_events,
        "telegram_log_records": db_logs,
    }
