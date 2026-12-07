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

        from telegram_approvals_alerts.tasks.daily_summary import parse_daily_summary_time

        # Normalize text fields
        for fieldname in ("bot_username", "owner_chat_id", "accounts_chat_id"):
            val = getattr(self, fieldname, None)
            if isinstance(val, str):
                setattr(self, fieldname, val.strip())

        is_enabled = getattr(self, "enabled", 0) in (1, True, "1", "true", "True")
        doc_mock_enabled = getattr(self, "mock_mode", 0) in (1, True, "1", "true", "True")
        mock_enabled = doc_mock_enabled or is_mock_mode_enabled(self)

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

        # Validate Bot Token: mandatory when integration is enabled and Mock Mode is disabled
        raw_token = getattr(self, "bot_token", None)
        cleaned_token = raw_token.strip() if isinstance(raw_token, str) else ""
        is_masked_stars = bool(cleaned_token) and set(cleaned_token) == {"*"}

        stored_token = ""
        if hasattr(self, "get_password"):
            try:
                pw = self.get_password("bot_token")
                if isinstance(pw, str):
                    stored_token = pw.strip()
            except Exception:
                pass

        if is_enabled and not doc_mock_enabled:
            if not cleaned_token:
                self._throw(
                    "Telegram Bot Token is mandatory when Telegram Integration is enabled and Mock Mode is disabled."
                )
            if is_masked_stars:
                is_new_doc = callable(getattr(self, "is_new", None)) and self.is_new()
                if is_new_doc or not stored_token:
                    self._throw(
                        "Telegram Bot Token is mandatory when Telegram Integration is enabled and Mock Mode is disabled."
                    )
                if not is_valid_bot_token_format(stored_token):
                    self._throw(
                        "Invalid Telegram Bot Token format. Expected '<bot_id>:<secret>' from @BotFather."
                    )
            else:
                if not is_valid_bot_token_format(cleaned_token):
                    self._throw(
                        "Invalid Telegram Bot Token format. Expected '<bot_id>:<secret>' from @BotFather."
                    )
                self.bot_token = cleaned_token
        elif cleaned_token and not is_masked_stars and not doc_mock_enabled:
            if not is_valid_bot_token_format(cleaned_token):
                self._throw(
                    "Invalid Telegram Bot Token format. Expected '<bot_id>:<secret>' from @BotFather."
                )
            self.bot_token = cleaned_token

        # Validate Daily Summary Dispatch Time format
        try:
            parse_daily_summary_time(getattr(self, "daily_summary_time", None))
        except ValueError as time_err:
            self._throw(str(time_err))

        if is_enabled:
            # Generate Webhook URL helper if frappe is available
            try:
                import frappe as _frappe

                site_url = _frappe.utils.get_url()
                self.webhook_url = (
                    f"{site_url}/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook"
                )
            except Exception:
                pass

    def on_update(self):
        """Sync Daily Summary scheduled job whenever Telegram Settings are saved."""
        from telegram_approvals_alerts.tasks.daily_summary import sync_daily_summary_schedule

        sync_daily_summary_schedule(
            daily_summary_time=getattr(self, "daily_summary_time", None),
            settings=self,
        )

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
