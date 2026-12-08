import frappe


def execute():
	"""Remove duplicate/conflicting App Installer Workspace and Desktop Icon entries."""
	if frappe.db.exists("Workspace", "App Installer"):
		frappe.delete_doc("Workspace", "App Installer", force=True, ignore_missing=True)

	try:
		major = int(str(frappe.__version__).split(".", 1)[0])
	except Exception:
		major = 16

	if major >= 16:
		if frappe.db.exists("Workspace", "App Installer Workspace"):
			frappe.delete_doc("Workspace", "App Installer Workspace", force=True, ignore_missing=True)
		if frappe.db.exists("Desktop Icon", "App Installer Workspace"):
			frappe.delete_doc("Desktop Icon", "App Installer Workspace", force=True, ignore_missing=True)
