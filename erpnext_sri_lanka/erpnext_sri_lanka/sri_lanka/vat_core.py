# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from dataclasses import dataclass
import re

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.permissions import add_permission, update_permission_property
from frappe.utils import flt, getdate

from erpnext.controllers.taxes_and_totals import get_itemised_tax


@dataclass(frozen=True)
class VATReturnSummary:
	standard_rated_sales: float
	output_vat: float
	zero_rated_sales: float
	exempt_sales: float
	sales_credit_notes: float
	output_vat_adjustments: float
	standard_rated_purchases: float
	input_vat_claimable: float
	exempt_purchases: float
	purchase_debit_notes: float
	input_vat_adjustments: float
	net_vat_payable: float


def classify_vat_supply(
	is_zero_rated: bool = False,
	is_exempt: bool = False,
	is_export: bool = False,
	tax_rate: float = 0.0,
) -> str:
	"""Classify an invoice line into a VAT supply category."""
	if is_exempt:
		return "Exempt"
	if is_zero_rated or is_export:
		return "Zero Rated"
	if flt(tax_rate) > 0:
		return "Standard Rated"
	return "Zero Rated"


def compute_vat_return_summary(
	sales_rows: list[dict],
	purchase_rows: list[dict],
	precision: int = 2,
) -> VATReturnSummary:
	"""Aggregate Sales and Purchase VAT lines into a VAT Return summary."""
	std_sales = 0.0
	output_vat = 0.0
	zero_sales = 0.0
	exempt_sales = 0.0
	sales_credit_notes = 0.0
	output_vat_adj = 0.0

	for row in sales_rows:
		net = flt(row.get("net_amount"))
		vat = flt(row.get("vat_amount"))
		category = row.get("supply_category") or classify_vat_supply(
			is_zero_rated=bool(row.get("is_zero_rated")),
			is_exempt=bool(row.get("is_exempt")),
			is_export=bool(row.get("is_export")),
			tax_rate=flt(row.get("tax_rate")) or (1.0 if abs(vat) > 0 else 0.0),
		)
		if row.get("is_return"):
			sales_credit_notes += abs(net)
			output_vat_adj -= abs(vat)
			continue

		if category == "Exempt":
			exempt_sales += net
		elif category == "Zero Rated":
			zero_sales += net
		else:
			std_sales += net
			output_vat += vat

	std_purchases = 0.0
	input_vat = 0.0
	exempt_purchases = 0.0
	purchase_debit_notes = 0.0
	input_vat_adj = 0.0

	for row in purchase_rows:
		net = flt(row.get("net_amount"))
		vat = flt(row.get("vat_amount"))
		category = row.get("supply_category") or classify_vat_supply(
			is_zero_rated=bool(row.get("is_zero_rated")),
			is_exempt=bool(row.get("is_exempt")),
			tax_rate=flt(row.get("tax_rate")) or (1.0 if abs(vat) > 0 else 0.0),
		)
		if row.get("is_return"):
			purchase_debit_notes += abs(net)
			input_vat_adj -= abs(vat)
			continue

		if category == "Exempt":
			exempt_purchases += net
		else:
			std_purchases += net
			input_vat += vat

	net_output_vat = output_vat + output_vat_adj
	net_input_vat = input_vat + input_vat_adj
	net_vat_payable = flt(net_output_vat - net_input_vat, precision)

	return VATReturnSummary(
		standard_rated_sales=flt(std_sales, precision),
		output_vat=flt(output_vat, precision),
		zero_rated_sales=flt(zero_sales, precision),
		exempt_sales=flt(exempt_sales, precision),
		sales_credit_notes=flt(sales_credit_notes, precision),
		output_vat_adjustments=flt(output_vat_adj, precision),
		standard_rated_purchases=flt(std_purchases, precision),
		input_vat_claimable=flt(input_vat, precision),
		exempt_purchases=flt(exempt_purchases, precision),
		purchase_debit_notes=flt(purchase_debit_notes, precision),
		input_vat_adjustments=flt(input_vat_adj, precision),
		net_vat_payable=net_vat_payable,
	)


def is_export_invoice(doc) -> bool:
	"""Return True when a Sales Invoice supplies goods/services outside the company's country."""
	if getattr(doc, "doctype", None) not in ("Sales Invoice", "POS Invoice"):
		return False

	address_name = getattr(doc, "customer_address", None)
	if not address_name:
		return False

	company_country = frappe.get_cached_value("Company", doc.company, "country")
	customer_country = frappe.db.get_value("Address", address_name, "country")
	return bool(customer_country and company_country and customer_country != company_country)


def get_vat_accounts(company: str) -> dict[str, dict]:
	"""Fetch configured VAT Accounts for a company, falling back to Tax accounts if unconfigured."""
	if frappe.db.exists("VAT Settings", company):
		rows = frappe.get_all(
			"VAT Account",
			filters={"parent": company},
			fields=["account", "vat_type"],
		)
		return {row.account: row for row in rows}

	tax_accounts = frappe.get_all(
		"Account",
		filters={"company": company, "account_type": "Tax", "is_group": 0},
		fields=["name"],
	)
	return {
		acct.name: frappe._dict(
			account=acct.name,
			vat_type="Input VAT" if "input" in acct.name.lower() else "Output VAT",
		)
		for acct in tax_accounts
	}


def validate_vat_report_filters(filters, report_name: str = "VAT Return"):
	"""Validate date range, company presence, and company permission for VAT reports."""
	filters = frappe._dict(filters or {})
	from_date = filters.get("from_date")
	to_date = filters.get("to_date")
	if from_date and to_date and getdate(from_date) > getdate(to_date):
		frappe.throw(_("From Date must be before To Date"))

	if not filters.get("company"):
		frappe.throw(_("Company is required"))

	frappe.has_permission("Company", doc=filters.company, throw=True)
	return filters


def validate_vat_item_flags(doc):
	"""Ensure VAT supply classification flags on invoice items are mutually consistent."""
	for row in doc.get("items") or []:
		if row.get("is_exempt") and row.get("is_zero_rated"):
			frappe.throw(
				_("Row #{0}: Item {1} cannot be both Exempt and Zero Rated.").format(
					row.idx, frappe.bold(row.item_code or row.item_name)
				)
			)

		if (row.get("is_exempt") or row.get("is_zero_rated")) and flt(row.get("tax_rate")) > 0:
			label = _("Exempt") if row.get("is_exempt") else _("Zero Rated")
			frappe.throw(
				_("Row #{0}: {1} item {2} cannot carry a positive VAT rate ({3}%).").format(
					row.idx,
					label,
					frappe.bold(row.item_code or row.item_name),
					flt(row.get("tax_rate")),
				)
			)


def update_itemised_tax_data(doc):
	"""Populate item-level VAT rate, VAT amount, and supply flags on invoice lines."""
	if not getattr(doc, "items", None):
		return

	meta = frappe.get_meta(doc.items[0].doctype)
	if not meta.has_field("tax_rate"):
		return

	itemised_tax = get_itemised_tax(doc)
	export_flag = is_export_invoice(doc)
	vat_accounts = set(get_vat_accounts(doc.company).keys()) if getattr(doc, "company", None) else set()
	has_vat_settings = bool(
		getattr(doc, "company", None) and frappe.db.exists("VAT Settings", doc.company)
	)
	vat_descriptions = {
		t.description
		for t in (doc.get("taxes") or [])
		if t.get("account_head") in vat_accounts and t.get("description")
	}

	for row in doc.items:
		tax_rate = 0.0
		tax_amount = 0.0
		item_code = row.item_code or row.item_name

		if itemised_tax.get(item_code):
			for desc, tax in itemised_tax[item_code].items():
				if has_vat_settings and doc.get("taxes") and desc not in vat_descriptions:
					continue
				rate = flt(tax.get("tax_rate", 0), row.precision("tax_rate"))
				tax_amount += flt((row.net_amount * rate) / 100, row.precision("tax_amount"))
				tax_rate += rate

		if row.item_code and not row.get("is_exempt"):
			row.is_exempt = frappe.get_cached_value("Item", row.item_code, "is_exempt") or 0

		if not row.get("is_exempt") and (not tax_rate or row.get("is_zero_rated") or export_flag):
			item_zero = (
				frappe.get_cached_value("Item", row.item_code, "is_zero_rated") if row.item_code else 0
			)
			row.is_zero_rated = int(bool(export_flag or item_zero or row.get("is_zero_rated")))

		row.tax_rate = flt(tax_rate, row.precision("tax_rate"))
		row.tax_amount = flt(tax_amount, row.precision("tax_amount"))
		row.total_amount = flt(row.net_amount + row.tax_amount, row.precision("total_amount"))


def get_vat_custom_fields() -> dict[str, list[dict]]:
	"""Return generic platform VAT custom fields shared across countries."""
	is_zero_rated = dict(
		fieldname="is_zero_rated",
		label="Is Zero Rated",
		fieldtype="Check",
		fetch_from="item_code.is_zero_rated",
		fetch_if_empty=1,
		insert_after="description",
		print_hide=1,
	)
	is_exempt = dict(
		fieldname="is_exempt",
		label="Is Exempt",
		fieldtype="Check",
		fetch_from="item_code.is_exempt",
		fetch_if_empty=1,
		insert_after="is_zero_rated",
		print_hide=1,
	)

	invoice_item_tax_fields = [
		is_zero_rated,
		is_exempt,
		dict(
			fieldname="tax_rate",
			label="Tax Rate",
			fieldtype="Float",
			insert_after="is_exempt",
			print_hide=1,
			hidden=1,
			read_only=1,
		),
		dict(
			fieldname="tax_amount",
			label="Tax Amount",
			fieldtype="Currency",
			insert_after="tax_rate",
			print_hide=1,
			hidden=1,
			read_only=1,
			options="currency",
		),
		dict(
			fieldname="total_amount",
			label="Total Amount",
			fieldtype="Currency",
			insert_after="tax_amount",
			print_hide=1,
			hidden=1,
			read_only=1,
			options="currency",
		),
	]

	party_vat_fields = [
		dict(
			fieldname="tin_number",
			label="Tax ID / TIN Number",
			fieldtype="Data",
			insert_after="tax_id",
		),
		dict(
			fieldname="vat_reg_no",
			label="VAT Registration Number",
			fieldtype="Data",
			insert_after="tin_number",
		),
		dict(
			fieldname="is_vat_registered",
			label="Is VAT Registered",
			fieldtype="Check",
			insert_after="vat_reg_no",
		),
	]

	return {
		"Company": list(party_vat_fields),
		"Customer": list(party_vat_fields),
		"Supplier": list(party_vat_fields),
		"Item": [
			dict(
				fieldname="is_zero_rated",
				label="Is Zero Rated",
				fieldtype="Check",
				insert_after="item_group",
				print_hide=1,
			),
			dict(
				fieldname="is_exempt",
				label="Is Exempt",
				fieldtype="Check",
				insert_after="is_zero_rated",
				print_hide=1,
			),
		],
		"Sales Invoice": [
			dict(
				fieldname="vat_invoice_type",
				label="VAT Invoice Type",
				fieldtype="Select",
				options="\nTax Invoice\nSimplified Tax Invoice",
				default="Simplified Tax Invoice",
				insert_after="naming_series",
				print_hide=1,
			),
			dict(
				fieldname="company_vat_reg_no",
				label="Company VAT Registration No.",
				fieldtype="Read Only",
				fetch_from="company.vat_reg_no",
				insert_after="company_address",
				print_hide=1,
			),
			dict(
				fieldname="customer_vat_reg_no",
				label="Customer VAT Registration No.",
				fieldtype="Read Only",
				fetch_from="customer.vat_reg_no",
				insert_after="customer_address",
				print_hide=1,
			),
		],
		"Purchase Invoice": [
			dict(
				fieldname="company_vat_reg_no",
				label="Company VAT Registration No.",
				fieldtype="Read Only",
				fetch_from="company.vat_reg_no",
				insert_after="shipping_address",
				print_hide=1,
			),
			dict(
				fieldname="supplier_vat_reg_no",
				label="Supplier VAT Registration No.",
				fieldtype="Read Only",
				fetch_from="supplier.vat_reg_no",
				insert_after="supplier_address",
				print_hide=1,
			),
		],
		"Sales Invoice Item": invoice_item_tax_fields,
		"Purchase Invoice Item": invoice_item_tax_fields,
	}


def ensure_vat_custom_fields(update: bool = True):
	"""Create/update platform VAT custom fields on core accounting and item DocTypes."""
	create_custom_fields(get_vat_custom_fields(), update=update, ignore_validate=True)


def ensure_vat_permissions():
	"""Ensure standard accounting roles can use VAT Settings and VAT Return."""
	if frappe.db.exists("Report", "VAT Return") and not frappe.db.get_value(
		"Custom Role", dict(report="VAT Return")
	):
		roles = [r for r in ("Accounts User", "Accounts Manager", "Auditor") if frappe.db.exists("Role", r)]
		if roles:
			frappe.get_doc(
				doctype="Custom Role",
				report="VAT Return",
				roles=[dict(role=r) for r in roles],
			).insert(ignore_permissions=True)

	for doctype in ("VAT Settings", "VAT Account"):
		if not frappe.db.exists("DocType", doctype):
			continue
		for role in ("Accounts Manager", "Accounts User", "System Manager"):
			if frappe.db.exists("Role", role):
				add_permission(doctype, role, 0)
				update_permission_property(doctype, role, 0, "write", 1)
				update_permission_property(doctype, role, 0, "create", 1)


def _replace_or_insert_vat_sidebar_items(items: list[dict], new_items: list[dict]) -> bool:
	"""Replace legacy Sri Lanka VAT sidebar links or insert platform VAT items under Taxes."""
	legacy_targets = {"Sri Lanka VAT Settings", "Sri Lanka VAT Return"}
	replacement_by_legacy = {
		"Sri Lanka VAT Settings": new_items[0],
		"Sri Lanka VAT Return": new_items[1],
	}
	existing_targets = {row.get("link_to") for row in items if row.get("link_to")}
	changed = False

	cleaned: list[dict] = []
	for row in items:
		target = row.get("link_to")
		if target in legacy_targets:
			replacement = replacement_by_legacy[target]
			changed = True
			if replacement["link_to"] not in existing_targets:
				cleaned.append(dict(replacement))
				existing_targets.add(replacement["link_to"])
			continue
		cleaned.append(row)

	if len(cleaned) != len(items):
		items[:] = cleaned
	elif changed:
		items[:] = cleaned

	to_add = [dict(item) for item in new_items if item["link_to"] not in existing_targets]
	if not to_add:
		return changed

	insert_at = len(items)
	in_section = False
	for idx, row in enumerate(items):
		if row.get("type") == "Section Break":
			if in_section:
				insert_at = idx
				break
			if row.get("label") == "Taxes":
				in_section = True
		elif in_section and not row.get("child"):
			insert_at = idx
			break

	for offset, item in enumerate(to_add):
		items.insert(insert_at + offset, item)
	return True


def ensure_vat_ui():
	"""Keep platform VAT Settings & VAT Return links synced in Accounts sidebars and Workspace."""
	sidebar_items = [
		{
			"child": 1,
			"collapsible": 1,
			"indent": 0,
			"keep_closed": 0,
			"label": "VAT Settings",
			"link_to": "VAT Settings",
			"link_type": "DocType",
			"open_in_new_tab": 0,
			"show_arrow": 0,
			"type": "Link",
		},
		{
			"child": 1,
			"collapsible": 1,
			"indent": 0,
			"keep_closed": 0,
			"label": "VAT Return",
			"link_to": "VAT Return",
			"link_type": "Report",
			"open_in_new_tab": 0,
			"show_arrow": 0,
			"type": "Link",
		},
	]
	for sb_doctype in ("Sidebar", "Workspace Sidebar"):
		if not frappe.db.exists("DocType", sb_doctype) or not frappe.db.exists(sb_doctype, "Accounts"):
			continue
		doc = frappe.get_doc(sb_doctype, "Accounts")
		items = [row.as_dict() for row in (doc.get("items") or [])]
		if _replace_or_insert_vat_sidebar_items(items, sidebar_items):
			doc.set("items", [])
			for item in items:
				item.pop("name", None)
				item.pop("idx", None)
				doc.append("items", item)
			doc.flags.ignore_permissions = True
			doc.save()

	if not frappe.db.exists("DocType", "Workspace") or not frappe.db.exists("Workspace", "Accounting"):
		return

	ws = frappe.get_doc("Workspace", "Accounting")
	links = [row.as_dict() for row in (ws.get("links") or [])]
	legacy_targets = {"Sri Lanka VAT Settings", "Sri Lanka VAT Return"}
	vat_links = [
		{
			"hidden": 0,
			"is_query_report": 0,
			"label": "VAT Settings",
			"link_count": 0,
			"link_to": "VAT Settings",
			"link_type": "DocType",
			"onboard": 0,
			"type": "Link",
		},
		{
			"hidden": 0,
			"is_query_report": 1,
			"label": "VAT Return",
			"link_count": 0,
			"link_to": "VAT Return",
			"link_type": "Report",
			"onboard": 0,
			"type": "Link",
		},
	]
	replacement_by_legacy = {
		"Sri Lanka VAT Settings": vat_links[0],
		"Sri Lanka VAT Return": vat_links[1],
	}

	existing_targets = {row.get("link_to") for row in links if row.get("link_to")}
	changed = False
	cleaned_links: list[dict] = []
	for row in links:
		target = row.get("link_to")
		if target in legacy_targets:
			changed = True
			replacement = replacement_by_legacy[target]
			if replacement["link_to"] not in existing_targets:
				cleaned_links.append(dict(replacement))
				existing_targets.add(replacement["link_to"])
			continue
		if target in ("VAT Settings", "VAT Return") and row.get("only_for"):
			row["only_for"] = ""
			changed = True
		cleaned_links.append(row)

	to_add = [dict(item) for item in vat_links if item["link_to"] not in existing_targets]
	if to_add:
		changed = True
		insert_at = len(cleaned_links)
		in_card = False
		card_idx = None
		for idx, row in enumerate(cleaned_links):
			if row.get("type") == "Card Break":
				if in_card:
					insert_at = idx
					break
				if row.get("label") == "Tax & Compliance":
					in_card = True
					card_idx = idx

		for offset, item in enumerate(to_add):
			cleaned_links.insert(insert_at + offset, item)
		if card_idx is not None:
			cleaned_links[card_idx]["link_count"] = int(cleaned_links[card_idx].get("link_count") or 0) + len(
				to_add
			)

	if not changed:
		return

	ws.set("links", [])
	for item in cleaned_links:
		item.pop("name", None)
		item.pop("idx", None)
		ws.append("links", item)
	ws.flags.ignore_permissions = True
	ws.save()


def after_migrate_vat():
	"""Keep platform VAT fields, permissions, and UI links intact after bench migrate."""
	if not frappe.db.exists("DocType", "VAT Settings"):
		return

	ensure_vat_custom_fields()
	ensure_vat_permissions()
	ensure_vat_ui()


_TIN_RE = re.compile(r"^\d{9}$")
_VAT_REG_RE = re.compile(r"^\d{9}-\d{4}$")


def validate_sri_lanka_tin(tin: str | None) -> str:
	"""Validate Sri Lanka 9-digit Taxpayer Identification Number (TIN)."""
	cleaned = (tin or "").strip()
	if not cleaned:
		return ""
	if not _TIN_RE.match(cleaned):
		frappe.throw(
			_("Invalid Sri Lanka TIN Number '{0}'. Must be a 9-digit number (e.g. 123456789).").format(cleaned)
		)
	return cleaned


def validate_sri_lanka_vat_reg_no(vat_reg_no: str | None) -> str:
	"""Validate Sri Lanka VAT Registration Number (e.g. 123456789-7000)."""
	cleaned = (vat_reg_no or "").strip()
	if not cleaned:
		return ""
	if not _VAT_REG_RE.match(cleaned):
		frappe.throw(
			_(
				"Invalid Sri Lanka VAT Registration Number '{0}'. "
				"Must be 9 digits followed by a 4-digit suffix (e.g. 123456789-7000)."
			).format(cleaned)
		)
	return cleaned


def validate_party_vat_identifiers(doc, method=None):
	"""Validate Sri Lanka TIN and VAT Registration Number on Company, Customer, and Supplier."""
	if doc.doctype == "Company":
		if doc.get("country") != COUNTRY_NAME:
			return
	elif doc.get("country") and doc.get("country") != COUNTRY_NAME:
		return

	if doc.get("tin_number"):
		doc.tin_number = validate_sri_lanka_tin(doc.tin_number)
	if doc.get("vat_reg_no"):
		doc.vat_reg_no = validate_sri_lanka_vat_reg_no(doc.vat_reg_no)


def sanitize_return_payment_schedule(doc, method=None):
	"""Ensure Credit/Debit Notes (is_return=1) do not fail on hidden Payment Schedule Due Date."""
	if not doc.get("is_return") or not doc.get("payment_schedule"):
		return

	fallback_date = doc.get("due_date") or doc.get("posting_date") or doc.get("transaction_date")
	for row in doc.get("payment_schedule") or []:
		if not row.get("due_date") and fallback_date:
			row.due_date = fallback_date


def validate_platform_vat_on_invoice(doc, method=None):
	"""Validate VAT item flags on invoices for companies with VAT Settings configured."""
	if getattr(doc, "company", None) and frappe.db.exists("VAT Settings", doc.company):
		validate_vat_item_flags(doc)


def rename_sri_lanka_settings(doc, method, old_name: str, new_name: str, merge: bool = False) -> None:
	"""Keep VAT Settings and Sri Lanka Payroll Settings named after their company on rename."""
	from frappe.model.rename_doc import rename_doc

	for doctype in ("VAT Settings", "Sri Lanka Payroll Settings"):
		if frappe.db.exists(doctype, old_name) and not frappe.db.exists(doctype, new_name):
			rename_doc(doctype, old_name, new_name, force=True, ignore_permissions=True, show_alert=False)
