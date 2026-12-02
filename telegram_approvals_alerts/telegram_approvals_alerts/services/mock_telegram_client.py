"""
Mock Telegram Bot API Client and Persistent Mock Logger.

Provides a drop-in local simulator for Telegram Bot API interactions so the entire
ERPNext Telegram Approval & Notification workflow can be developed, demonstrated,
and tested end-to-end without a real Telegram Bot Token or real Telegram Chat ID.

All simulated outbound messages, message edits, callback acknowledgements,
Approve/Reject button clicks, and mocked email notifications are recorded in memory
and persisted to structured log files.
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_MOCK_TOKEN = "MOCK_BOT_TOKEN_NO_REAL_API"
DEFAULT_MOCK_BOT_ID = 900000001
DEFAULT_MOCK_BOT_USERNAME = "mock_erpnext_approvals_bot"
DEFAULT_MOCK_OWNER_CHAT_ID = "MOCK-OWNER-CHAT-001"
DEFAULT_MOCK_ACCOUNTS_CHAT_ID = "MOCK-ACCOUNTS-CHAT-002"
DEFAULT_MOCK_CHAT_ID = "MOCK-CHAT-DEFAULT"


def get_default_mock_log_dir() -> Path:
    """Resolve directory where mock Telegram logs are stored."""
    env_dir = os.environ.get("TELEGRAM_MOCK_LOG_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    # Default: <app_root>/logs
    return Path(__file__).resolve().parent.parent.parent / "logs"


def generate_virtual_chat_id(identifier: str, prefix: str = "MOCK-CHAT") -> str:
    """Generate a deterministic virtual Chat ID for an ERPNext user/recipient."""
    clean = (identifier or "default").strip().lower()
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:8].upper()
    return f"{prefix}-{digest}"


class MockTelegramStore:
    """In-memory state store simulating Telegram server chat messages and callbacks."""

    def __init__(self):
        self._lock = threading.Lock()
        self._msg_seq = 1000
        self._cb_seq = 1
        self.messages: Dict[Tuple[str, int], Dict[str, Any]] = {}
        self.sent_messages: List[Dict[str, Any]] = []
        self.edited_messages: List[Dict[str, Any]] = []
        self.callback_answers: List[Dict[str, Any]] = []
        self.simulated_callbacks: List[Dict[str, Any]] = []
        self.simulated_commands: List[Dict[str, Any]] = []
        self.mocked_emails: List[Dict[str, Any]] = []
        self.api_calls: List[Dict[str, Any]] = []

    def clear(self) -> None:
        with self._lock:
            self._msg_seq = 1000
            self._cb_seq = 1
            self.messages.clear()
            self.sent_messages.clear()
            self.edited_messages.clear()
            self.callback_answers.clear()
            self.simulated_callbacks.clear()
            self.simulated_commands.clear()
            self.mocked_emails.clear()
            self.api_calls.clear()

    def next_message_id(self) -> int:
        with self._lock:
            self._msg_seq += 1
            return self._msg_seq

    def next_callback_id(self) -> str:
        with self._lock:
            cb_id = f"mock_cb_{self._cb_seq:05d}"
            self._cb_seq += 1
            return cb_id


class MockTelegramLogWriter:
    """Persists mock Telegram messages, callbacks, and results to JSONL and text logs."""

    def __init__(self, log_dir: Optional[Path] = None, enabled: bool = True):
        self.enabled = enabled
        self.log_dir = Path(log_dir) if log_dir else get_default_mock_log_dir()
        self.jsonl_path = self.log_dir / "mock_telegram_messages.jsonl"
        self.text_log_path = self.log_dir / "mock_telegram_session.log"
        self._lock = threading.Lock()

    def write_event(self, event_type: str, data: Dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            from telegram_approvals_alerts.services.telegram_service import sanitize_payload

            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            clean_data = sanitize_payload(data)
            entry = {
                "timestamp": now_iso,
                "mode": "MOCK_TELEGRAM_API",
                "event_type": event_type,
                "data": clean_data,
            }

            with self._lock:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                with open(self.jsonl_path, "a", encoding="utf-8") as jf:
                    jf.write(json.dumps(entry, default=str) + "\n")

                summary_line = self._format_text_line(now_iso, event_type, clean_data)
                with open(self.text_log_path, "a", encoding="utf-8") as tf:
                    tf.write(summary_line + "\n")
        except Exception as exc:
            logger.warning("Failed to write mock Telegram log entry: %s", exc)

    @staticmethod
    def _format_text_line(ts: str, event_type: str, data: Dict[str, Any]) -> str:
        chat_id = data.get("chat_id", "-")
        msg_id = data.get("message_id", "-")
        ref_dt = data.get("reference_doctype", "-")
        ref_dn = data.get("reference_name", "-")
        action = data.get("action", data.get("callback_data", "-"))
        status = data.get("status", "OK")
        return (
            f"[{ts}] [MOCK] {event_type:<22} | chat={chat_id} | msg_id={msg_id} "
            f"| ref={ref_dt}:{ref_dn} | action={action} | status={status}"
        )


class MockTelegramBotClient:
    """
    Mock Telegram Bot API client.
    Drop-in replacement for TelegramBotClient in Mock Telegram API Mode:
    - Does not require a real Bot Token.
    - Does not require a real Telegram Chat ID.
    - Never performs external HTTP calls to api.telegram.org.
    - Simulates sendMessage, editMessageText, answerCallbackQuery, getMe,
      and inline Approve/Reject button callback roundtrips.
    """

    is_mock = True

    def __init__(
        self,
        token: Optional[str] = None,
        timeout: int = 10,
        store: Optional[MockTelegramStore] = None,
        log_writer: Optional[MockTelegramLogWriter] = None,
        log_dir: Optional[Path] = None,
        persist_logs: bool = True,
    ):
        self.token = token or DEFAULT_MOCK_TOKEN
        self.timeout = timeout
        self.store = store or MockTelegramStore()
        self.log_writer = log_writer or MockTelegramLogWriter(
            log_dir=log_dir,
            enabled=persist_logs,
        )

    @property
    def is_configured(self) -> bool:
        """Mock client is always configured without requiring a real Bot Token."""
        return True

    def _resolve_chat_id(
        self,
        chat_id: Optional[Any],
        reference_doctype: Optional[str] = None,
        reference_name: Optional[str] = None,
    ) -> str:
        if chat_id is not None and str(chat_id).strip():
            return str(chat_id).strip()
        if reference_doctype or reference_name:
            return generate_virtual_chat_id(f"{reference_doctype}:{reference_name}")
        return DEFAULT_MOCK_CHAT_ID

    def _call_api(
        self,
        method: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, Dict[str, Any]]:
        payload = copy.deepcopy(data or {})

        if method == "sendMessage":
            chat_id = self._resolve_chat_id(payload.get("chat_id"))
            msg_id = self.store.next_message_id()
            msg_obj = {
                "message_id": msg_id,
                "from": {
                    "id": DEFAULT_MOCK_BOT_ID,
                    "is_bot": True,
                    "first_name": "Mock ERPNext Approvals Bot",
                    "username": DEFAULT_MOCK_BOT_USERNAME,
                },
                "chat": {"id": chat_id, "type": "private"},
                "date": int(time.time()),
                "text": payload.get("text", ""),
                "parse_mode": payload.get("parse_mode", "HTML"),
                "reply_markup": copy.deepcopy(payload.get("reply_markup")),
                "original_reply_markup": copy.deepcopy(payload.get("reply_markup")),
                "mock_mode": True,
                "edit_history": [],
            }
            self.store.messages[(chat_id, msg_id)] = msg_obj
            self.store.sent_messages.append(copy.deepcopy(msg_obj))
            res: Any = copy.deepcopy(msg_obj)

        elif method == "editMessageText":
            chat_id = self._resolve_chat_id(payload.get("chat_id"))
            msg_id = int(payload.get("message_id"))
            existing = self.store.messages.get((chat_id, msg_id))
            if not existing:
                existing = {
                    "message_id": msg_id,
                    "chat": {"id": chat_id, "type": "private"},
                    "date": int(time.time()),
                    "text": "",
                    "reply_markup": None,
                    "original_reply_markup": None,
                    "mock_mode": True,
                    "edit_history": [],
                }
                self.store.messages[(chat_id, msg_id)] = existing

            existing["edit_history"].append(
                {
                    "previous_text": existing.get("text"),
                    "previous_reply_markup": copy.deepcopy(existing.get("reply_markup")),
                    "edited_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                }
            )
            existing["text"] = payload.get("text", existing.get("text", ""))
            if "reply_markup" in payload:
                existing["reply_markup"] = copy.deepcopy(payload.get("reply_markup"))
            edit_record = {
                "chat_id": chat_id,
                "message_id": msg_id,
                "text": existing["text"],
                "reply_markup": copy.deepcopy(existing.get("reply_markup")),
                "mock_mode": True,
            }
            self.store.edited_messages.append(edit_record)
            self.log_writer.write_event("MOCK_EDIT_MESSAGE", edit_record)
            res = copy.deepcopy(existing)

        elif method == "answerCallbackQuery":
            ack_record = {
                "callback_query_id": payload.get("callback_query_id"),
                "text": payload.get("text"),
                "show_alert": bool(payload.get("show_alert", False)),
                "mock_mode": True,
            }
            self.store.callback_answers.append(ack_record)
            self.log_writer.write_event("MOCK_ANSWER_CALLBACK", ack_record)
            res = True

        elif method == "getMe":
            res = {
                "id": DEFAULT_MOCK_BOT_ID,
                "is_bot": True,
                "first_name": "Mock ERPNext Approvals Bot",
                "username": DEFAULT_MOCK_BOT_USERNAME,
                "mock_mode": True,
            }

        elif method in ("setWebhook", "getWebhookInfo"):
            res = {
                "url": payload.get("url", "mock://erpnext/telegram_webhook"),
                "has_custom_certificate": False,
                "pending_update_count": 0,
                "mock_mode": True,
            }

        else:
            res = {"mock_mode": True, "method": method, "payload": payload}

        self.store.api_calls.append(
            {
                "method": method,
                "request": payload,
                "response": res,
                "mock_mode": True,
            }
        )
        return True, res

    def send_message(
        self,
        chat_id: Optional[str],
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: str = "HTML",
        disable_web_page_preview: bool = True,
        reference_doctype: Optional[str] = None,
        reference_name: Optional[str] = None,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Simulate sending a Telegram message without a real token or chat ID."""
        from telegram_approvals_alerts.services.telegram_service import (
            get_telegram_settings,
            log_telegram_event,
        )

        settings = get_telegram_settings()
        if settings and hasattr(settings, "enabled"):
            enabled_val = getattr(settings, "enabled", 1)
            if enabled_val in (0, "0", False):
                logger.info("Telegram integration is disabled in Telegram Settings.")
                return False, {"error": "Telegram integration is disabled in settings", "mock_mode": True}

        effective_chat_id = self._resolve_chat_id(
            chat_id,
            reference_doctype=reference_doctype,
            reference_name=reference_name,
        )

        payload: Dict[str, Any] = {
            "chat_id": effective_chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup

        success, result = self._call_api("sendMessage", payload)

        # Annotate stored record with ERPNext reference metadata
        msg_id = result.get("message_id")
        if (effective_chat_id, msg_id) in self.store.messages:
            self.store.messages[(effective_chat_id, msg_id)]["reference_doctype"] = reference_doctype
            self.store.messages[(effective_chat_id, msg_id)]["reference_name"] = reference_name
        if self.store.sent_messages:
            self.store.sent_messages[-1]["reference_doctype"] = reference_doctype
            self.store.sent_messages[-1]["reference_name"] = reference_name

        self.log_writer.write_event(
            "MOCK_SEND_MESSAGE",
            {
                "chat_id": effective_chat_id,
                "message_id": msg_id,
                "reference_doctype": reference_doctype,
                "reference_name": reference_name,
                "text": text,
                "reply_markup": reply_markup,
                "status": "Success" if success else "Failed",
            },
        )

        log_telegram_event(
            direction="Outbound",
            status="Success" if success else "Failed",
            action="mock_send_message",
            reference_doctype=reference_doctype,
            reference_name=reference_name,
            telegram_chat_id=effective_chat_id,
            request_payload={**payload, "mock_mode": True},
            response_payload={**result, "mock_mode": True} if isinstance(result, dict) else result,
        )

        return success, result

    def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Simulate acknowledging a Telegram inline callback query."""
        payload: Dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        if show_alert:
            payload["show_alert"] = True
        return self._call_api("answerCallbackQuery", payload)

    def edit_message_text(
        self,
        chat_id: str,
        message_id: int,
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: str = "HTML",
    ) -> Tuple[bool, Dict[str, Any]]:
        """Simulate editing an existing mock Telegram message."""
        payload: Dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._call_api("editMessageText", payload)

    def get_me(self) -> Tuple[bool, Dict[str, Any]]:
        """Simulate Telegram getMe bot identity verification."""
        return self._call_api("getMe", {})

    def record_mock_email(
        self,
        recipients: List[str],
        subject: str,
        message: str,
        reference_doctype: Optional[str] = None,
        reference_name: Optional[str] = None,
        status: str = "Sent (Mocked)",
    ) -> Dict[str, Any]:
        """Record a mocked email notification into store and mock log."""
        email_record = {
            "recipients": list(recipients),
            "subject": subject,
            "message_preview": (message or "")[:240],
            "reference_doctype": reference_doctype,
            "reference_name": reference_name,
            "status": status,
            "mock_mode": True,
        }
        self.store.mocked_emails.append(email_record)
        self.log_writer.write_event("MOCK_EMAIL_DISPATCH", email_record)
        return email_record

    def find_message(
        self,
        message_id: Optional[int] = None,
        reference_doctype: Optional[str] = None,
        reference_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Locate a stored mock message by message_id or ERPNext document reference."""
        if message_id is not None:
            for (_, mid), msg in self.store.messages.items():
                if mid == message_id:
                    return msg
        if reference_doctype or reference_name:
            for msg in reversed(self.store.sent_messages):
                if (not reference_doctype or msg.get("reference_doctype") == reference_doctype) and (
                    not reference_name or msg.get("reference_name") == reference_name
                ):
                    key = (str(msg["chat"]["id"]), int(msg["message_id"]))
                    return self.store.messages.get(key, msg)
        return None

    @staticmethod
    def _extract_callback_data(msg: Dict[str, Any], action: str, allow_cleared: bool = True) -> Optional[str]:
        """Find Approve/Reject button callback_data on a mock message."""
        action_lower = action.lower().strip()
        markup = msg.get("reply_markup")
        if not markup and allow_cleared:
            markup = msg.get("original_reply_markup")
        if not isinstance(markup, dict):
            return None

        rows = markup.get("inline_keyboard") or []
        if not rows and allow_cleared:
            orig = msg.get("original_reply_markup") or {}
            rows = orig.get("inline_keyboard") or []

        for row in rows:
            for btn in row:
                cb_data = btn.get("callback_data", "")
                btn_text = btn.get("text", "").lower()
                if action_lower in ("approve", "app"):
                    if cb_data.startswith("app:") or cb_data.startswith("approve:") or "approve" in btn_text:
                        return cb_data
                elif action_lower in ("reject", "rej"):
                    if cb_data.startswith("rej:") or cb_data.startswith("reject:") or "reject" in btn_text:
                        return cb_data
        return None

    def simulate_button_click(
        self,
        action: str,
        message_id: Optional[int] = None,
        reference_doctype: Optional[str] = None,
        reference_name: Optional[str] = None,
        from_user_id: Optional[str] = None,
        username: str = "mock_approver",
        callback_data: Optional[str] = None,
        allow_duplicate_click: bool = True,
    ) -> Dict[str, Any]:
        """
        Simulate a user clicking an Approve or Reject inline keyboard button in Telegram.
        Dispatches through handle_callback_query and records the full result.
        """
        from telegram_approvals_alerts.api.webhook import handle_callback_query

        msg = self.find_message(
            message_id=message_id,
            reference_doctype=reference_doctype,
            reference_name=reference_name,
        )
        if not msg and not callback_data:
            raise ValueError("No matching mock Telegram message found for simulated button click.")

        resolved_cb_data = callback_data
        if not resolved_cb_data and msg:
            resolved_cb_data = self._extract_callback_data(
                msg, action=action, allow_cleared=allow_duplicate_click
            )
        if not resolved_cb_data:
            raise ValueError(f"No '{action}' button callback_data found on message.")

        chat_id = str(msg["chat"]["id"]) if msg else DEFAULT_MOCK_CHAT_ID
        effective_msg_id = int(msg["message_id"]) if msg else (message_id or 0)
        actor_id = str(from_user_id) if from_user_id is not None else chat_id
        cb_id = self.store.next_callback_id()

        callback_query = {
            "id": cb_id,
            "from": {
                "id": actor_id,
                "is_bot": False,
                "first_name": "Mock Approver",
                "username": username,
            },
            "message": {
                "message_id": effective_msg_id,
                "chat": {"id": chat_id, "type": "private"},
                "text": msg.get("text", "") if msg else "",
                "reply_markup": copy.deepcopy(msg.get("reply_markup")) if msg else None,
            },
            "chat_instance": f"mock_ci_{chat_id}",
            "data": resolved_cb_data,
        }

        result = handle_callback_query(callback_query, self)

        sim_record = {
            "callback_query_id": cb_id,
            "action": action,
            "callback_data": resolved_cb_data,
            "chat_id": chat_id,
            "from_user_id": actor_id,
            "message_id": effective_msg_id,
            "reference_doctype": reference_doctype or (msg.get("reference_doctype") if msg else None),
            "reference_name": reference_name or (msg.get("reference_name") if msg else None),
            "status": result.get("status_code") or result.get("status") or ("SUCCESS" if result.get("success") else "FAILED"),
            "result": result,
            "mock_mode": True,
        }
        self.store.simulated_callbacks.append(sim_record)
        self.log_writer.write_event("MOCK_BUTTON_CALLBACK", sim_record)

        return {
            "callback_query": callback_query,
            "result": result,
            "updated_message": copy.deepcopy(self.store.messages.get((chat_id, effective_msg_id))),
            "latest_callback_answer": copy.deepcopy(self.store.callback_answers[-1])
            if self.store.callback_answers
            else None,
        }

    def simulate_text_command(
        self,
        text: str,
        chat_id: Optional[str] = None,
        username: str = "mock_user",
        first_name: str = "MockUser",
    ) -> Dict[str, Any]:
        """Simulate a user sending /start, /status, or /help to the mock bot."""
        from telegram_approvals_alerts.api.webhook import handle_text_message

        effective_chat_id = self._resolve_chat_id(chat_id)
        message_payload = {
            "message_id": self.store.next_message_id(),
            "chat": {"id": effective_chat_id, "type": "private"},
            "from": {"id": effective_chat_id, "first_name": first_name, "username": username},
            "text": text,
        }
        result = handle_text_message(message_payload, self)
        cmd_record = {
            "chat_id": effective_chat_id,
            "text": text,
            "result": result,
            "status": result.get("status", "unknown"),
            "mock_mode": True,
        }
        self.store.simulated_commands.append(cmd_record)
        self.log_writer.write_event("MOCK_TEXT_COMMAND", cmd_record)
        return cmd_record


_SHARED_STORE = MockTelegramStore()
_SHARED_CLIENT: Optional[MockTelegramBotClient] = None
_SHARED_LOCK = threading.Lock()


def get_shared_mock_client(
    log_dir: Optional[Path] = None,
    persist_logs: bool = True,
) -> MockTelegramBotClient:
    """Return the process-wide shared MockTelegramBotClient instance."""
    global _SHARED_CLIENT
    with _SHARED_LOCK:
        if _SHARED_CLIENT is None:
            _SHARED_CLIENT = MockTelegramBotClient(
                store=_SHARED_STORE,
                log_dir=log_dir,
                persist_logs=persist_logs,
            )
        elif log_dir is not None:
            _SHARED_CLIENT.log_writer = MockTelegramLogWriter(
                log_dir=log_dir,
                enabled=persist_logs,
            )
        return _SHARED_CLIENT


def reset_shared_mock_client(
    log_dir: Optional[Path] = None,
    persist_logs: bool = True,
) -> MockTelegramBotClient:
    """Clear the shared mock store and return a fresh MockTelegramBotClient."""
    global _SHARED_CLIENT
    with _SHARED_LOCK:
        _SHARED_STORE.clear()
        _SHARED_CLIENT = MockTelegramBotClient(
            store=_SHARED_STORE,
            log_dir=log_dir,
            persist_logs=persist_logs,
        )
        return _SHARED_CLIENT
