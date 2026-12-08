import frappe


def execute():
	"""Remove legacy 'App Installer' Workspace that collided with the App Installer DocType route."""
	if frappe.db.exists("Workspace", "App Installer"):
		frappe.delete_doc("Workspace", "App Installer", force=True, ignore_missing=True)
