# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe

from erpnext.accounts.vat import ensure_vat_custom_fields, ensure_vat_permissions, ensure_vat_ui


def execute():
	"""Migrate legacy Sri Lanka VAT Settings / Report records to platform VAT Settings & VAT Return."""
	frappe.reload_doc("accounts", "doctype", "vat_account")
	frappe.reload_doc("accounts", "doctype", "vat_settings")
	frappe.reload_doc("accounts", "report", "vat_return")

	if frappe.db.exists("DocType", "Sri Lanka VAT Settings"):
		old_docs = frappe.get_all("Sri Lanka VAT Settings", pluck="name")
		for name in old_docs:
			if frappe.db.exists("VAT Settings", name):
				continue
			old = frappe.get_doc("Sri Lanka VAT Settings", name)
			new_doc = frappe.get_doc(
				{
					"doctype": "VAT Settings",
					"company": old.company,
					"default_vat_rate": old.get("default_vat_rate") or 0.0,
					"tin_number": old.get("tin_number"),
					"vat_registration_number": old.get("vat_registration_number"),
					"vat_accounts": [
						{"account": row.account, "vat_type": row.vat_type}
						for row in (old.get("vat_accounts") or [])
					],
				}
			)
			new_doc.flags.ignore_permissions = True
			new_doc.insert(ignore_if_duplicate=True)

	ensure_vat_custom_fields()
	ensure_vat_permissions()
	ensure_vat_ui()

	for custom_role_name in frappe.get_all(
		"Custom Role", filters={"report": "Sri Lanka VAT Return"}, pluck="name"
	):
		frappe.delete_doc("Custom Role", custom_role_name, force=True, ignore_permissions=True)

	frappe.delete_doc_if_exists("Report", "Sri Lanka VAT Return", force=1)
	frappe.delete_doc_if_exists("DocType", "Sri Lanka VAT Settings", force=1)
	frappe.delete_doc_if_exists("DocType", "Sri Lanka VAT Account", force=1)
