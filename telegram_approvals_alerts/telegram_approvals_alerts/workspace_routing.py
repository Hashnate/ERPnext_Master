"""
Workspace routing compatibility helpers for Telegram Approvals and Alerts.

In Frappe <= v15, Desk SPA routes live under `/app/<slug>` and Frappe core's
`website_redirects` (`{"source": r"/desk(.*)", "target": r"/app\\1"}`)
natively issues an HTTP 301 `Location: /app/<slug>` redirect inside
`frappe.website.serve.get_response()`. Raising `frappe.Redirect` inside a
`before_request` hook executes during `frappe.app.init_request()` where
`frappe.app.handle_exception()` turns it into a 301 error page without a
`Location` header, so it must NOT be hooked into `before_request`.
"""

WORKSPACE_SLUG = "telegram-approvals-alerts"
LEGACY_DESK_PATH = f"/desk/{WORKSPACE_SLUG}"
V15_APP_PATH = f"/app/{WORKSPACE_SLUG}"


def parse_frappe_major_version(version_str: str | None) -> int:
    """Return the integer major version from a Frappe version string (defaults to 15)."""
    first_part = str(version_str or "").split(".", 1)[0]
    return int(first_part) if first_part.isdigit() else 15


def get_canonical_workspace_path(version_str: str | None = None) -> str:
    """Return the canonical Desk workspace URL path for the running Frappe version."""
    if version_str is None:
        try:
            import frappe

            version_str = getattr(frappe, "__version__", "")
        except Exception:
            version_str = ""
    return V15_APP_PATH if parse_frappe_major_version(version_str) < 16 else LEGACY_DESK_PATH


def redirect_legacy_desk_workspace():
    """
    Helper for legacy /desk/telegram-approvals-alerts -> /app/telegram-approvals-alerts
    redirect resolution when invoked inside website path resolution (Frappe < v16).
    """
    redirect_exc = None
    should_redirect = False
    try:
        import frappe

        req = getattr(frappe, "request", None)
        path = (getattr(req, "path", "") or "").rstrip("/")
        if path != LEGACY_DESK_PATH:
            return

        major_version = parse_frappe_major_version(getattr(frappe, "__version__", ""))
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

