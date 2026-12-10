__version__ = "0.1.0"

_WEBHOOK_PATHS = (
	"/api/method/worksight_hrms.api.webhook.receive_checkin",
	"/api/method/worksight_hrms.api.webhook.receive_checkins",
)


def _is_worksight_webhook_request(req=None) -> bool:
	try:
		import frappe

		req = req or getattr(frappe, "request", None)
		path = (getattr(req, "path", "") or "").rstrip("/")
		if path in _WEBHOOK_PATHS:
			return True
		form_dict = getattr(frappe.local, "form_dict", None) or {}
		cmd = form_dict.get("cmd") if isinstance(form_dict, dict) else None
		return cmd in (
			"worksight_hrms.api.webhook.receive_checkin",
			"worksight_hrms.api.webhook.receive_checkins",
		)
	except Exception:
		return False


def _install_webhook_request_compat() -> None:
	"""Allow WorkSight webhook endpoints to handle Bearer tokens (BUG-010) and malformed JSON (BUG-013) cleanly."""
	try:
		import frappe
		import frappe.app as frappe_app
		import frappe.auth as frappe_auth
	except Exception:
		return

	if hasattr(frappe_auth, "validate_oauth") and not getattr(frappe_auth.validate_oauth, "_ws_patched", False):
		orig_validate_oauth = frappe_auth.validate_oauth

		def _ws_validate_oauth(authorization_header):
			if _is_worksight_webhook_request():
				return
			return orig_validate_oauth(authorization_header)

		_ws_validate_oauth._ws_patched = True
		frappe_auth.validate_oauth = _ws_validate_oauth

	if hasattr(frappe_auth, "validate_auth") and not getattr(frappe_auth.validate_auth, "_ws_patched", False):
		orig_validate_auth = frappe_auth.validate_auth

		def _ws_validate_auth():
			if _is_worksight_webhook_request():
				return
			return orig_validate_auth()

		_ws_validate_auth._ws_patched = True
		frappe_auth.validate_auth = _ws_validate_auth
		if hasattr(frappe_app, "validate_auth"):
			frappe_app.validate_auth = _ws_validate_auth
	elif hasattr(frappe_app, "validate_auth") and not getattr(frappe_app.validate_auth, "_ws_patched", False):
		frappe_app.validate_auth = frappe_auth.validate_auth

	if hasattr(frappe_app, "make_form_dict") and not getattr(frappe_app.make_form_dict, "_ws_patched", False):
		orig_make_form_dict = frappe_app.make_form_dict

		def _ws_make_form_dict(request):
			if _is_worksight_webhook_request(request):
				try:
					return orig_make_form_dict(request)
				except Exception:
					frappe.local.form_dict = frappe._dict()
					return
			return orig_make_form_dict(request)

		_ws_make_form_dict._ws_patched = True
		frappe_app.make_form_dict = _ws_make_form_dict


def install_webhook_request_compat() -> None:
	"""Public hook entrypoint to ensure webhook compatibility patches are installed before auth."""
	_install_webhook_request_compat()


_install_webhook_request_compat()
