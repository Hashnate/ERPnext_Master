"""
Workspace routing compatibility helper for Telegram Approvals and Alerts.
Ensures /desk/telegram-approvals-alerts resolves cleanly on both Frappe <= v15
(where Desk SPA is mounted at /app/) and Frappe v16+ (where /desk/ is native).
"""

WORKSPACE_SLUG = "telegram-approvals-alerts"
LEGACY_DESK_PATH = f"/desk/{WORKSPACE_SLUG}"
V15_APP_PATH = f"/app/{WORKSPACE_SLUG}"


def redirect_legacy_desk_workspace():
    """
    Redirect /desk/telegram-approvals-alerts -> /app/telegram-approvals-alerts
    when running on Frappe < v16 so the URL does not return HTTP 404.
    """
    redirect_exc = None
    should_redirect = False
    try:
        import frappe

        req = getattr(frappe, "request", None)
        path = (getattr(req, "path", "") or "").rstrip("/")
        if path != LEGACY_DESK_PATH:
            return

        version_str = str(getattr(frappe, "__version__", "") or "")
        first_part = version_str.split(".", 1)[0]
        major_version = int(first_part) if first_part.isdigit() else 15

        if major_version < 16:
            frappe.local.flags.redirect_location = V15_APP_PATH
            candidate = getattr(frappe, "Redirect", None)
            if isinstance(candidate, type) and issubclass(candidate, BaseException):
                redirect_exc = candidate
                should_redirect = True
    except Exception as exc:
        if type(exc).__name__ == "Redirect":
            raise

    if should_redirect and redirect_exc is not None:
        raise redirect_exc
