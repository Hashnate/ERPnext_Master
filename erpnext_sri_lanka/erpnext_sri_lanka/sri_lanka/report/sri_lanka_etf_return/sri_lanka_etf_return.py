# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from frappe import _

from erpnext_sri_lanka.sri_lanka.payroll import (
	get_missing_statutory_id_message,
	get_sri_lanka_payroll_records,
)
from erpnext_sri_lanka.sri_lanka.utils import validate_sri_lanka_report_filters


def execute(filters=None):
	filters = validate_sri_lanka_report_filters(filters, _("Sri Lanka ETF Return"))
	data = get_data(filters)
	message = get_missing_statutory_id_message(data, require_epf=True)
	return get_columns(), data, message


def get_columns():
	return [
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 180},
		{"fieldname": "epf_number", "label": _("EPF / Member No."), "fieldtype": "Data", "width": 130},
		{"fieldname": "nic_number", "label": _("NIC Number"), "fieldtype": "Data", "width": 130},
		{"fieldname": "liable_earnings", "label": _("Total Earnings for ETF"), "fieldtype": "Currency", "options": "currency", "width": 160},
		{"fieldname": "etf_employer", "label": _("ETF Contribution (3%)"), "fieldtype": "Currency", "options": "currency", "width": 160},
	]


def get_data(filters) -> list[dict]:
	return get_sri_lanka_payroll_records(filters)
