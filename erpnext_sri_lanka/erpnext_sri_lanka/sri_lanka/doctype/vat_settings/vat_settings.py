# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from erpnext import get_region
from erpnext_sri_lanka.sri_lanka.constants import COUNTRY_NAME
from erpnext_sri_lanka.sri_lanka.vat_core import (
	validate_sri_lanka_tin,
	validate_sri_lanka_vat_reg_no,
)


class VATSettings(Document):
	def validate(self):
		self.validate_company_unchanged()
		self.validate_vat_rate()
		self.validate_registration_numbers()
		self.validate_accounts()

	def validate_registration_numbers(self):
		if self.company and get_region(self.company) != COUNTRY_NAME:
			return
		if self.get("tin_number"):
			self.tin_number = validate_sri_lanka_tin(self.tin_number)
		if self.get("vat_registration_number"):
			self.vat_registration_number = validate_sri_lanka_vat_reg_no(self.vat_registration_number)

	def validate_vat_rate(self):
		rate = flt(self.get("default_vat_rate"))
		if rate < 0 or rate > 100:
			frappe.throw(_("Default Standard VAT Rate (%) must be between 0 and 100."))

	def validate_company_unchanged(self):
		if not self.is_new() and self.has_value_changed("company"):
			frappe.throw(
				_("Company cannot be changed, create VAT Settings for {0} instead").format(
					frappe.bold(self.company)
				)
			)

	def validate_accounts(self):
		accounts = set()
		for row in self.vat_accounts:
			if not row.account:
				frappe.throw(_("Row #{0}: Account is mandatory").format(row.idx))
			if row.account in accounts:
				frappe.throw(_("Row #{0}: Account {1} is added more than once").format(row.idx, row.account))

			company, is_group = frappe.get_cached_value("Account", row.account, ["company", "is_group"])
			if company != self.company:
				frappe.throw(
					_("Row #{0}: Account {1} does not belong to company {2}").format(
						row.idx, row.account, self.company
					)
				)
			if is_group:
				frappe.throw(_("Row #{0}: Account {1} is a group account").format(row.idx, row.account))
			accounts.add(row.account)
