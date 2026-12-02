try:
    import frappe
    from frappe.model.document import Document
except ImportError:
    class Document:
        pass


class TelegramSettings(Document):
    def validate(self):
        """Validate and normalize Telegram Settings before saving."""
        from telegram_approvals_alerts.services.telegram_service import (
            is_mock_mode_enabled,
            is_valid_bot_token_format,
            is_valid_chat_id_format,
        )

        # Normalize text fields
        for fieldname in ("bot_username", "owner_chat_id", "accounts_chat_id"):
            val = getattr(self, fieldname, None)
            if isinstance(val, str):
                setattr(self, fieldname, val.strip())

        mock_enabled = is_mock_mode_enabled(self)

        # Validate non-empty Chat IDs
        for fieldname, label in (
            ("owner_chat_id", "Owner Telegram Chat ID"),
            ("accounts_chat_id", "Accounts Team Chat ID"),
        ):
            val = getattr(self, fieldname, None)
            if val and isinstance(val, str) and not is_valid_chat_id_format(val, allow_mock=mock_enabled):
                self._throw(
                    f"Invalid {label}: '{val}'. Must be a numeric Telegram Chat ID (or group ID starting with -)."
                )

        # Validate Bot Token format if a raw unmasked token string is set in Real Mode
        raw_token = getattr(self, "bot_token", None)
        if (
            not mock_enabled
            and raw_token
            and isinstance(raw_token, str)
            and "*" not in raw_token
            and not is_valid_bot_token_format(raw_token)
        ):
            self._throw(
                "Invalid Telegram Bot Token format. Expected '<bot_id>:<secret>' from @BotFather."
            )

        if hasattr(self, "enabled") and self.enabled:
            # Generate Webhook URL helper if frappe is available
            try:
                import frappe as _frappe

                site_url = _frappe.utils.get_url()
                self.webhook_url = (
                    f"{site_url}/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook"
                )
            except Exception:
                pass

    @staticmethod
    def _throw(message: str):
        try:
            import frappe as _frappe

            if hasattr(_frappe, "throw"):
                _frappe.throw(message)
                return
        except Exception as exc:
            if type(exc).__name__ == "ValidationError":
                raise
        raise ValueError(message)
