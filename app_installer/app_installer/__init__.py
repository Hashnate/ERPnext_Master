"""App Installer: install standalone Frappe apps from GitHub via ERPNext Desk."""

__version__ = "0.0.1"


def has_app_permission() -> bool:
	"""Allow only System Managers (and Administrator) to access App Installer."""
	import frappe

	if frappe.session.user == "Administrator":
		return True
	return "System Manager" in frappe.get_roles()
