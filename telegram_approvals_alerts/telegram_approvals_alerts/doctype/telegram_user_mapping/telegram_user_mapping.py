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
        self.before_validate()
        if hasattr(self, "telegram_chat_id") and self.telegram_chat_id:
            cleaned_id = str(self.telegram_chat_id).strip()
            self.telegram_chat_id = cleaned_id
        if hasattr(self, "telegram_username") and self.telegram_username:
            self.telegram_username = str(self.telegram_username).strip().lstrip("@")
