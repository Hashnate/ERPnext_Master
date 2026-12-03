# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _

from erpnext import get_region
from erpnext_sri_lanka.sri_lanka.vat_core import (
	VATReturnSummary,
	classify_vat_supply,
	compute_vat_return_summary,
	get_vat_accounts,
	is_export_invoice,
	update_itemised_tax_data,
	validate_vat_item_flags,
)
from erpnext_sri_lanka.sri_lanka.constants import COUNTRY_NAME


def validate_sri_lanka_invoice(doc, method=None):
	"""Validate Sri Lanka VAT rules on Sales and Purchase Invoices."""
	if not doc.company or get_region(doc.company) != COUNTRY_NAME:
		return

	validate_vat_item_flags(doc)
	_validate_tax_invoice_registration(doc)


def _validate_tax_invoice_registration(doc):
	if doc.doctype not in ("Sales Invoice", "POS Invoice"):
		return

	vat_invoice_type = doc.get("vat_invoice_type")
	if vat_invoice_type != "Tax Invoice":
		return

	company_vat = doc.get("company_vat_reg_no") or frappe.get_cached_value("Company", doc.company, "tax_id")
	if not company_vat:
		frappe.throw(
			_("Company {0} must have a VAT Registration / TIN Number to issue a Tax Invoice.").format(
				frappe.bold(doc.company)
			)
		)

	customer_vat = doc.get("customer_vat_reg_no") or doc.get("tax_id")
	if not customer_vat and not is_export_invoice(doc):
		frappe.throw(
			_(
				"Customer VAT Registration / TIN Number is required for a Sri Lanka Tax Invoice. "
				"Use 'Simplified Tax Invoice' for unregistered customers."
			)
		)


__all__ = [
	"VATReturnSummary",
	"classify_vat_supply",
	"compute_vat_return_summary",
	"get_vat_accounts",
	"is_export_invoice",
	"update_itemised_tax_data",
	"validate_sri_lanka_invoice",
]
