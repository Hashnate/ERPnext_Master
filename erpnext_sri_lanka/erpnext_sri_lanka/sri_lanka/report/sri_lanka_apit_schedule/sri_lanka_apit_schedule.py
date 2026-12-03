# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from frappe import _

from erpnext_sri_lanka.sri_lanka.payroll import (
	get_missing_statutory_id_message,
	get_sri_lanka_payroll_records,
)
from erpnext_sri_lanka.sri_lanka.utils import validate_sri_lanka_report_filters


def execute(filters=None):
	filters = validate_sri_lanka_report_filters(filters, _("Sri Lanka APIT Schedule"))
	data = get_data(filters)
	message = get_missing_statutory_id_message(data, require_epf=False)
	return get_columns(), data, message


def get_columns():
	return [
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 180},
		{"fieldname": "nic_number", "label": _("NIC Number"), "fieldtype": "Data", "width": 130},
		{"fieldname": "gross_pay", "label": _("Monthly Remuneration"), "fieldtype": "Currency", "options": "currency", "width": 160},
		{"fieldname": "is_non_resident", "label": _("Non-Resident"), "fieldtype": "Check", "width": 110},
		{"fieldname": "apit_tax_amount", "label": _("APIT / PAYE Deducted"), "fieldtype": "Currency", "options": "currency", "width": 160},
	]


def get_data(filters) -> list[dict]:
	return get_sri_lanka_payroll_records(filters)
