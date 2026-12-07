"""
WSGI entrypoint wrapper for Frappe + telegram_approvals_alerts.

Prevents Frappe's pre-handler form_dict JSON parser from raising HTTP 417
(ValidationError) with tracebacks when malformed JSON is POSTed to the
Telegram webhook endpoint, allowing telegram_webhook() to authenticate
the secret token and return a clean HTTP 400 JSON error instead.
"""

import io
import json

WEBHOOK_PATH = "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook"
MAX_WEBHOOK_BODY_BYTES = 10 * 1024 * 1024


class WebhookJsonNormalizationMiddleware:
    """Buffer and guard malformed JSON bodies on the Telegram webhook endpoint."""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        path = (environ.get("PATH_INFO") or "").rstrip("/")
        method = (environ.get("REQUEST_METHOD") or "").upper()
        content_type = (environ.get("CONTENT_TYPE") or "").lower()

        if path == WEBHOOK_PATH and method == "POST" and "application/json" in content_type:
            raw_stream = environ.get("wsgi.input")
            body = b""
            if raw_stream is not None:
                raw_len = environ.get("CONTENT_LENGTH")
                try:
                    length = int(raw_len) if raw_len else None
                except ValueError:
                    length = None

                if length is not None and length >= 0:
                    body = raw_stream.read(min(length, MAX_WEBHOOK_BODY_BYTES))
                else:
                    body = raw_stream.read(MAX_WEBHOOK_BODY_BYTES)

            environ["wsgi.input"] = io.BytesIO(body)
            environ["CONTENT_LENGTH"] = str(len(body))

            is_valid_json_obj = False
            if body.strip():
                try:
                    parsed = json.loads(body.decode("utf-8"))
                    is_valid_json_obj = isinstance(parsed, dict)
                except Exception:
                    is_valid_json_obj = False

            if not is_valid_json_obj:
                # Avoid Frappe make_form_dict() raising HTTP 417 before telegram_webhook() runs
                environ["CONTENT_TYPE"] = "text/plain"

        return self.app(environ, start_response)


def create_wsgi_app(app):
    """Wrap a Frappe WSGI callable with WebhookJsonNormalizationMiddleware."""
    return WebhookJsonNormalizationMiddleware(app)


try:
    from frappe.app import application as _frappe_application

    application = create_wsgi_app(_frappe_application)
except ImportError:
    application = None
