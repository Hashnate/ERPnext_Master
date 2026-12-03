try:
    import frappe
    from frappe.model.document import Document
except ImportError:
    class Document:
        pass

class TelegramUserMapping(Document):
    def before_validate(self):
        """Auto-assign a virtual Chat ID in Mock Telegram API Mode if omitted."""
        from telegram_approvals_alerts.services.telegram_service import is_mock_mode_enabled

        if not getattr(self, "telegram_chat_id", None) and is_mock_mode_enabled():
            from telegram_approvals_alerts.services.mock_telegram_client import generate_virtual_chat_id

            user_id = getattr(self, "user", None) or "mock_user"
            self.telegram_chat_id = generate_virtual_chat_id(str(user_id))

    def validate(self):
        """Validate mapping record before save."""
        from telegram_approvals_alerts.services.telegram_service import (
            is_mock_mode_enabled,
            is_valid_chat_id_format,
        )

        self.before_validate()
        if hasattr(self, "telegram_chat_id") and self.telegram_chat_id:
            cleaned_id = str(self.telegram_chat_id).strip()
            self.telegram_chat_id = cleaned_id
            if not is_valid_chat_id_format(cleaned_id, allow_mock=is_mock_mode_enabled()):
                msg = (
                    f"Invalid Telegram Chat ID '{cleaned_id}'. "
                    "Use the numeric ID returned by /start (or enable Mock Mode)."
                )
                try:
                    import frappe as _frappe

                    if hasattr(_frappe, "throw"):
                        _frappe.throw(msg)
                        return
                except Exception as exc:
                    if type(exc).__name__ == "ValidationError":
                        raise
                raise ValueError(msg)
        if hasattr(self, "telegram_username") and self.telegram_username:
            self.telegram_username = str(self.telegram_username).strip().lstrip("@")
