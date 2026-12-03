"""
Telegram Service for Telegram Approvals and Alerts.
Handles all outbound interactions with the Telegram Bot API.
"""

import json
import logging
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org/bot"
TELEGRAM_MAX_MESSAGE_LENGTH = 4096
BOT_TOKEN_PATTERN = re.compile(r"^\d+:[A-Za-z0-9_-]{20,}$")
CHAT_ID_PATTERN = re.compile(r"^(-?\d+|@[A-Za-z0-9_]{5,})$")
_BOT_URL_TOKEN_RE = re.compile(r"(/bot)([^/\s]+)")


def is_mock_mode_enabled(settings=None) -> bool:
    """
    Determine whether Mock Telegram API Mode is active.
    Checks TELEGRAM_MOCK_MODE or MOCK_TELEGRAM_MODE env vars first,
    then Telegram Settings.mock_mode.
    Uses exact value checks so unconfigured MagicMock objects do not trigger mock mode.
    """
    for env_name in ("TELEGRAM_MOCK_MODE", "MOCK_TELEGRAM_MODE"):
        env_val = os.environ.get(env_name, "").strip().lower()
        if env_val in ("1", "true", "yes", "on"):
            return True
        if env_val in ("0", "false", "no", "off"):
            return False

    if settings is None:
        settings = get_telegram_settings()
    if settings is not None:
        setting_val = getattr(settings, "mock_mode", 0)
        if setting_val in (1, True, "1", "true", "True"):
            return True
    return False


def get_telegram_settings():
    """Retrieve the Telegram Settings single document safely."""
    try:
        import frappe
        return frappe.get_single("Telegram Settings")
    except Exception as e:
        logger.warning("Could not load Telegram Settings from database: %s", e)
        return None


def get_bot_token(settings=None) -> Optional[str]:
    """Retrieve decrypted bot token from Telegram Settings or environment fallback."""
    if not settings:
        settings = get_telegram_settings()

    token = None
    if settings:
        try:
            if hasattr(settings, "get_password"):
                token = settings.get_password("bot_token")
        except Exception:
            pass

        if not token and hasattr(settings, "bot_token"):
            val = settings.bot_token
            if isinstance(val, str):
                token = val

    if not token:
        env_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        if env_token:
            token = env_token

    return token.strip() if (token and isinstance(token, str) and token.strip()) else None


def get_webhook_secret(settings=None) -> Optional[str]:
    """Retrieve webhook secret token from Telegram Settings or environment fallback."""
    if not settings:
        settings = get_telegram_settings()

    secret = None
    if settings:
        try:
            if hasattr(settings, "get_password"):
                pw = settings.get_password("webhook_secret")
                if isinstance(pw, str):
                    secret = pw
        except Exception:
            pass

        if not secret and hasattr(settings, "webhook_secret"):
            val = settings.webhook_secret
            if isinstance(val, str):
                secret = val

    if not secret:
        env_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
        if env_secret:
            secret = env_secret

    return secret.strip() if (secret and isinstance(secret, str) and secret.strip()) else None


def is_valid_bot_token_format(token: Optional[str]) -> bool:
    """Validate Telegram Bot Token format (<bot_id>:<secret>)."""
    if not token or not isinstance(token, str):
        return False
    return bool(BOT_TOKEN_PATTERN.match(token.strip()))


def is_valid_chat_id_format(chat_id: Optional[str], allow_mock: bool = False) -> bool:
    """Validate Telegram numeric/group Chat ID or @channel username."""
    if chat_id is None or not isinstance(chat_id, str):
        return False
    cleaned = chat_id.strip()
    if not cleaned:
        return False
    if allow_mock and cleaned.startswith("MOCK-"):
        return True
    return bool(CHAT_ID_PATTERN.match(cleaned))


def is_https_url(url: Optional[str]) -> bool:
    """Verify URL uses HTTPS scheme with a non-empty host (required by Telegram Webhooks)."""
    if not url or not isinstance(url, str):
        return False
    from urllib.parse import urlparse

    parsed = urlparse(url.strip())
    return parsed.scheme.lower() == "https" and bool(parsed.netloc and "." in parsed.netloc)


def mask_bot_token_in_text(text: Any) -> Any:
    """Mask Telegram bot tokens in URLs or error descriptions."""
    if not isinstance(text, str):
        return text
    return _BOT_URL_TOKEN_RE.sub(r"\1******", text)


def sanitize_payload(payload: Any) -> Any:
    """Sanitize sensitive fields from payloads before logging."""
    if not payload:
        return payload
    if isinstance(payload, str):
        return mask_bot_token_in_text(payload)
    if isinstance(payload, dict):
        sanitized = {}
        for k, v in payload.items():
            kl = k.lower()
            if kl != "inline_keyboard" and any(s in kl for s in ("token", "secret", "password", "key")):
                sanitized[k] = "******"
            elif isinstance(v, (dict, list)):
                sanitized[k] = sanitize_payload(v)
            elif isinstance(v, str):
                sanitized[k] = mask_bot_token_in_text(v)
            else:
                sanitized[k] = v
        return sanitized
    elif isinstance(payload, list):
        return [sanitize_payload(item) for item in payload]
    return payload


def log_telegram_event(
    direction: str,
    status: str,
    action: str,
    reference_doctype: Optional[str] = None,
    reference_name: Optional[str] = None,
    telegram_chat_id: Optional[str] = None,
    telegram_user: Optional[str] = None,
    request_payload: Any = None,
    response_payload: Any = None,
):
    """Record an audit entry in the Telegram Log DocType."""
    try:
        import frappe

        req_clean = sanitize_payload(request_payload)
        res_clean = sanitize_payload(response_payload)

        log = frappe.new_doc("Telegram Log")
        log.timestamp = frappe.utils.now_datetime()
        log.direction = direction
        log.status = status
        log.action = action
        log.reference_doctype = reference_doctype
        log.reference_name = reference_name
        log.telegram_chat_id = str(telegram_chat_id) if telegram_chat_id else None
        log.telegram_user = telegram_user
        log.request_payload = (
            json.dumps(req_clean, default=str)
            if isinstance(req_clean, (dict, list))
            else str(req_clean or "")
        )
        log.response_payload = (
            json.dumps(res_clean, default=str)
            if isinstance(res_clean, (dict, list))
            else str(res_clean or "")
        )
        log.insert(ignore_permissions=True)
        frappe.db.commit()
    except Exception as e:
        logger.error("Failed to write to Telegram Log: %s", e)


class TelegramBotClient:
    """
    Client for Telegram Bot API communication.
    Supports both Real Telegram Bot API (production) and Mock Telegram API Mode (offline/testing).
    """

    def __init__(
        self,
        token: Optional[str] = None,
        timeout: int = 10,
        mock_mode: Optional[bool] = None,
        mock_client: Optional[Any] = None,
    ):
        self.mock_mode = is_mock_mode_enabled() if mock_mode is None else bool(mock_mode)
        self.timeout = timeout
        if self.mock_mode:
            from telegram_approvals_alerts.services.mock_telegram_client import (
                DEFAULT_MOCK_TOKEN,
                get_shared_mock_client,
            )

            self._mock_client = mock_client or get_shared_mock_client()
            self.token = token or DEFAULT_MOCK_TOKEN
        else:
            self._mock_client = None
            self.token = token or get_bot_token()

    @property
    def is_mock(self) -> bool:
        return bool(self.mock_mode)

    @property
    def is_configured(self) -> bool:
        if self.mock_mode:
            return True
        return bool(self.token)

    def _call_api(self, method: str, data: Optional[Dict[str, Any]] = None) -> Tuple[bool, Dict[str, Any]]:
        """
        Execute an HTTP POST call to Telegram Bot API (or delegate to Mock client).
        Returns (success: bool, result_or_error_dict).
        """
        if self.mock_mode and self._mock_client is not None:
            return self._mock_client._call_api(method, data)

        if not self.is_configured:
            return False, {"error": "Telegram Bot Token is not configured."}

        url = f"{TELEGRAM_API_BASE}{self.token}/{method}"
        json_data = json.dumps(data or {}).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}

        req = urllib.request.Request(url, data=json_data, headers=headers, method="POST")

        context = ssl.create_default_context()

        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=context) as response:
                status_code = response.getcode()
                body = response.read().decode("utf-8")
                res_json = json.loads(body)
                if status_code == 200 and res_json.get("ok"):
                    return True, res_json.get("result", {})
                return False, res_json
        except urllib.error.HTTPError as e:
            error_body = mask_bot_token_in_text(e.read().decode("utf-8", errors="ignore"))
            logger.error("Telegram HTTPError [%s]: %s", e.code, error_body)
            try:
                parsed_err = json.loads(error_body)
            except Exception:
                parsed_err = {"error_code": e.code, "description": error_body}
            return False, parsed_err
        except urllib.error.URLError as e:
            safe_reason = mask_bot_token_in_text(str(e.reason))
            logger.error("Telegram URLError (timeout or connection): %s", safe_reason)
            return False, {"error": "Network/timeout error", "description": safe_reason}
        except Exception as e:
            safe_err = mask_bot_token_in_text(str(e))
            logger.error("Unexpected error calling Telegram API: %s", safe_err)
            return False, {"error": "Unexpected error", "description": safe_err}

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
        """Send a text message with optional inline keyboard buttons."""
        if self.mock_mode and self._mock_client is not None:
            return self._mock_client.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
                disable_web_page_preview=disable_web_page_preview,
                reference_doctype=reference_doctype,
                reference_name=reference_name,
            )

        settings = get_telegram_settings()
        if settings and hasattr(settings, "enabled") and not settings.enabled:
            logger.info("Telegram integration is disabled in Telegram Settings.")
            return False, {"error": "Telegram integration is disabled in settings"}

        if chat_id is None or not str(chat_id).strip():
            return False, {"error": "Telegram Chat ID is required."}

        safe_text = str(text or "")
        if len(safe_text) > TELEGRAM_MAX_MESSAGE_LENGTH:
            safe_text = safe_text[: TELEGRAM_MAX_MESSAGE_LENGTH - 3] + "..."

        payload = {
            "chat_id": str(chat_id).strip(),
            "text": safe_text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup

        success, result = self._call_api("sendMessage", payload)

        status_str = "Success" if success else "Failed"
        log_telegram_event(
            direction="Outbound",
            status=status_str,
            action="send_message",
            reference_doctype=reference_doctype,
            reference_name=reference_name,
            telegram_chat_id=str(chat_id).strip(),
            request_payload=payload,
            response_payload=result,
        )

        return success, result

    def get_me(self) -> Tuple[bool, Dict[str, Any]]:
        """Verify Bot Token validity and retrieve bot identity via Telegram getMe."""
        return self._call_api("getMe", {})

    def set_webhook(
        self,
        url: str,
        secret_token: Optional[str] = None,
        allowed_updates: Optional[List[str]] = None,
        drop_pending_updates: bool = False,
    ) -> Tuple[bool, Dict[str, Any]]:
        """
        Register the HTTPS webhook URL with Telegram Bot API.
        Enforces HTTPS requirement in real production mode.
        """
        if not self.mock_mode and not is_https_url(url):
            return False, {
                "error": "HTTPS is strictly required for Telegram webhook URLs.",
                "description": f"Invalid webhook URL (must start with https://): {url}",
            }

        payload: Dict[str, Any] = {
            "url": url.strip() if isinstance(url, str) else url,
            "allowed_updates": allowed_updates or ["message", "callback_query"],
            "drop_pending_updates": bool(drop_pending_updates),
        }
        if secret_token:
            payload["secret_token"] = secret_token.strip()

        success, result = self._call_api("setWebhook", payload)
        log_telegram_event(
            direction="Outbound",
            status="Success" if success else "Failed",
            action="set_webhook",
            reference_doctype="Telegram Settings",
            reference_name="Telegram Settings",
            request_payload=payload,
            response_payload=result,
        )
        return success, result

    def get_webhook_info(self) -> Tuple[bool, Dict[str, Any]]:
        """Retrieve current webhook registration status from Telegram Bot API."""
        return self._call_api("getWebhookInfo", {})

    def delete_webhook(self, drop_pending_updates: bool = False) -> Tuple[bool, Dict[str, Any]]:
        """Remove configured Telegram webhook."""
        return self._call_api("deleteWebhook", {"drop_pending_updates": bool(drop_pending_updates)})

    def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Acknowledge a Telegram callback query."""
        if self.mock_mode and self._mock_client is not None:
            return self._mock_client.answer_callback_query(
                callback_query_id=callback_query_id,
                text=text,
                show_alert=show_alert,
            )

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
        """Edit an existing message, commonly to remove buttons after decision."""
        if self.mock_mode and self._mock_client is not None:
            return self._mock_client.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )

        payload = {
            "chat_id": str(chat_id),
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup

        success, result = self._call_api("editMessageText", payload)
        return success, result


def get_telegram_client(
    token: Optional[str] = None,
    timeout: int = 10,
    mock_mode: Optional[bool] = None,
    mock_client: Optional[Any] = None,
):
    """Factory returning TelegramBotClient configured for Real or Mock Telegram API Mode."""
    return TelegramBotClient(
        token=token,
        timeout=timeout,
        mock_mode=mock_mode,
        mock_client=mock_client,
    )


def build_approval_keyboard(doctype: str, docname: str) -> Dict[str, Any]:
    """
    Build inline Approve and Reject buttons.
    Callback data format:
      app:<doctype_code>:<docname>
      rej:<doctype_code>:<docname>
    Telegram callback_data max limit is 64 bytes.
    """
    # Mapping doctype names to short codes if needed, or using direct doctype
    dt_code = doctype
    if doctype == "Purchase Order":
        dt_code = "PO"
    elif doctype == "Leave Application":
        dt_code = "LA"
    elif doctype == "Expense Claim":
        dt_code = "EC"

    app_cb = f"app:{dt_code}:{docname}"
    rej_cb = f"rej:{dt_code}:{docname}"
    if len(app_cb.encode("utf-8")) > 64 or len(rej_cb.encode("utf-8")) > 64:
        logger.warning(
            "Telegram callback_data exceeds 64-byte limit for %s:%s", doctype, docname
        )

    return {
        "inline_keyboard": [
            [
                {
                    "text": "✅ Approve",
                    "callback_data": app_cb,
                },
                {
                    "text": "❌ Reject",
                    "callback_data": rej_cb,
                },
            ]
        ]
    }


def resolve_doctype_from_code(code: str) -> str:
    """Convert short code back to ERPNext DocType name."""
    mapping = {
        "PO": "Purchase Order",
        "LA": "Leave Application",
        "EC": "Expense Claim",
        "Purchase Order": "Purchase Order",
        "Leave Application": "Leave Application",
        "Expense Claim": "Expense Claim",
    }
    return mapping.get(code, code)


try:
    import frappe
    _admin_whitelist = frappe.whitelist()
except Exception:
    def _admin_whitelist(fn):
        return fn


@_admin_whitelist
def verify_bot_connection() -> Dict[str, Any]:
    """System Manager endpoint to test Bot Token via Telegram getMe and check webhook info."""
    import frappe

    if hasattr(frappe, "only_for"):
        frappe.only_for("System Manager")

    client = TelegramBotClient()
    if not client.is_configured:
        return {"ok": False, "error": "Telegram Bot Token is not configured."}

    me_ok, me_res = client.get_me()
    wh_ok, wh_res = client.get_webhook_info() if me_ok else (False, {})
    return {
        "ok": me_ok,
        "mock_mode": client.is_mock,
        "bot": me_res,
        "webhook_ok": wh_ok,
        "webhook": wh_res,
    }


@_admin_whitelist
def register_webhook(drop_pending_updates: bool = False) -> Dict[str, Any]:
    """System Manager endpoint to register the site's HTTPS webhook with Telegram."""
    import frappe

    if hasattr(frappe, "only_for"):
        frappe.only_for("System Manager")

    settings = get_telegram_settings()
    if not settings:
        return {"ok": False, "error": "Telegram Settings could not be loaded."}

    webhook_url = getattr(settings, "webhook_url", None)
    if not webhook_url:
        site_url = frappe.utils.get_url()
        webhook_url = f"{site_url}/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook"

    secret = get_webhook_secret(settings)
    client = TelegramBotClient()
    ok, res = client.set_webhook(
        url=webhook_url,
        secret_token=secret,
        drop_pending_updates=bool(drop_pending_updates),
    )
    return {"ok": ok, "webhook_url": webhook_url, "result": res}
