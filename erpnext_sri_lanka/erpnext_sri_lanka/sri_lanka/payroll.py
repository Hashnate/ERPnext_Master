# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

from dataclasses import dataclass
import re

import frappe
from frappe import _
from frappe.utils import flt, getdate

from erpnext import get_region
from erpnext_sri_lanka.sri_lanka.constants import (
	COUNTRY_NAME,
	DEFAULT_EPF_EMPLOYEE_RATE,
	DEFAULT_EPF_EMPLOYER_RATE,
	DEFAULT_ETF_EMPLOYER_RATE,
	DEFAULT_MONTHLY_APIT_SLABS,
	DEFAULT_NON_RESIDENT_APIT_RATE,
)


@dataclass(frozen=True)
class EPFETFBreakdown:
	liable_earnings: float
	epf_employee: float
	epf_employer: float
	epf_total: float
	etf_employer: float


@dataclass(frozen=True)
class APITBreakdown:
	taxable_income: float
	regular_tax: float
	lump_sum_tax: float
	total_tax: float
	effective_rate: float


def get_epf_liable_earnings(
	earnings: list[dict],
	applicable_components: set[str] | None = None,
	precision: int = 2,
) -> float:
	"""Sum earnings components eligible for EPF and ETF contributions."""
	total = 0.0
	for row in earnings or []:
		amount = flt(row.get("amount"))
		if amount <= 0:
			continue

		component = row.get("salary_component")
		if row.get("is_epf_etf_applicable"):
			total += amount
		elif applicable_components is not None and component in applicable_components:
			total += amount

	return flt(max(total, 0.0), precision)


def calculate_epf_etf(
	liable_earnings: float,
	epf_employee_rate: float = DEFAULT_EPF_EMPLOYEE_RATE,
	epf_employer_rate: float = DEFAULT_EPF_EMPLOYER_RATE,
	etf_employer_rate: float = DEFAULT_ETF_EMPLOYER_RATE,
	precision: int = 2,
) -> EPFETFBreakdown:
	"""Calculate EPF (Employee + Employer) and ETF (Employer) contributions."""
	base = max(flt(liable_earnings), 0.0)
	if base <= 0:
		return EPFETFBreakdown(
			liable_earnings=0.0,
			epf_employee=0.0,
			epf_employer=0.0,
			epf_total=0.0,
			etf_employer=0.0,
		)

	for label, rate in (
		("EPF Employee Rate", epf_employee_rate),
		("EPF Employer Rate", epf_employer_rate),
		("ETF Employer Rate", etf_employer_rate),
	):
		if flt(rate) < 0:
			frappe.throw(_("{0} cannot be negative.").format(label))

	epf_emp = flt(base * flt(epf_employee_rate) / 100.0, precision)
	epf_er = flt(base * flt(epf_employer_rate) / 100.0, precision)
	etf_er = flt(base * flt(etf_employer_rate) / 100.0, precision)

	return EPFETFBreakdown(
		liable_earnings=flt(base, precision),
		epf_employee=epf_emp,
		epf_employer=epf_er,
		epf_total=flt(epf_emp + epf_er, precision),
		etf_employer=etf_er,
	)


def _normalize_slabs(tax_slabs: list[dict] | tuple[dict, ...] | None) -> list[dict]:
	slabs = list(tax_slabs or DEFAULT_MONTHLY_APIT_SLABS)
	normalized = []
	for slab in slabs:
		from_amt = flt(slab.get("from_amount"))
		to_amt = flt(slab.get("to_amount"))
		rate = flt(slab.get("tax_rate"))
		if rate < 0:
			frappe.throw(_("APIT slab tax rate cannot be negative."))
		normalized.append({"from_amount": from_amt, "to_amount": to_amt, "tax_rate": rate})

	normalized.sort(key=lambda s: s["from_amount"])
	return normalized


def calculate_apit(
	monthly_taxable_income: float,
	tax_slabs: list[dict] | tuple[dict, ...] | None = None,
	is_non_resident: bool = False,
	non_resident_rate: float = DEFAULT_NON_RESIDENT_APIT_RATE,
	precision: int = 2,
) -> float:
	"""Calculate monthly APIT/PAYE tax using progressive slabs or non-resident flat rate."""
	income = max(flt(monthly_taxable_income), 0.0)
	if income <= 0:
		return 0.0

	if is_non_resident:
		return flt(income * flt(non_resident_rate) / 100.0, precision)

	slabs = _normalize_slabs(tax_slabs)
	tax = 0.0
	for slab in slabs:
		lower = slab["from_amount"]
		upper = slab["to_amount"]
		rate = slab["tax_rate"]

		if income <= lower:
			break

		taxable_in_band = (min(income, upper) - lower) if upper > 0 else (income - lower)
		if taxable_in_band > 0 and rate > 0:
			tax += taxable_in_band * rate / 100.0

	return flt(tax, precision)


def _get_period_factor(start_date=None, end_date=None, payroll_frequency: str | None = None) -> float:
	"""Return the fraction of a standard month represented by a payroll period."""
	freq_factors = {
		"Monthly": 1.0,
		"Weekly": 12.0 / 52.0,
		"Fortnightly": 12.0 / 26.0,
		"Bimonthly": 0.5,
		"Quarterly": 3.0,
		"Half-yearly": 6.0,
		"Yearly": 12.0,
	}
	if payroll_frequency in freq_factors:
		return freq_factors[payroll_frequency]

	if start_date and end_date:
		s_date = getdate(start_date)
		e_date = getdate(end_date)
		days = (e_date - s_date).days + 1
		if days <= 0:
			return 1.0
		# Full calendar month check (e.g. 28-31 days starting on day 1, or 28-31 days)
		if 28 <= days <= 31:
			return 1.0
		return (days * 12.0) / 365.0

	return 1.0


def _get_sri_lanka_tax_year_bounds(as_on_date) -> tuple:
	"""Return (tax_year_start, as_on_date) for Sri Lanka's April 1 - March 31 tax year."""
	d = getdate(as_on_date)
	start_year = d.year if d.month >= 4 else d.year - 1
	return getdate(f"{start_year}-04-01"), d


def _get_prior_ytd_lump_sum_and_tax(
	company: str | None,
	employee: str | None,
	as_on_date=None,
	exclude_parent: str | None = None,
) -> tuple[float, float]:
	"""Fetch cumulative prior lump-sum bonuses and APIT deducted on them in the current tax year."""
	if not company or not employee or not as_on_date:
		return 0.0, 0.0

	tax_year_start, ref_date = _get_sri_lanka_tax_year_bounds(as_on_date)
	prior_lump = 0.0
	prior_lump_tax = 0.0

	if frappe.db.exists("DocType", "Sri Lanka Payroll Entry"):
		entries = frappe.get_all(
			"Sri Lanka Payroll Entry",
			filters={
				"company": company,
				"docstatus": 1,
				"posting_date": ["between", [tax_year_start, ref_date]],
				"name": ["!=", exclude_parent or ""],
			},
			pluck="name",
		)
		if entries:
			rows = frappe.get_all(
				"Sri Lanka Payroll Employee",
				filters={
					"parent": ["in", entries],
					"parenttype": "Sri Lanka Payroll Entry",
					"employee": employee,
					"lump_sum_bonus": [">", 0],
				},
				fields=["basic_salary", "epf_liable_allowances", "non_epf_allowances", "lump_sum_bonus", "apit_tax"],
			)
			settings = get_payroll_settings(company)
			slabs, _ = _extract_apit_settings(settings, as_on_date=as_on_date)
			for r in rows:
				prior_lump += flt(r.lump_sum_bonus)
				reg = flt(r.basic_salary) + flt(r.epf_liable_allowances) + flt(r.non_epf_allowances)
				reg_tax = calculate_apit(reg, tax_slabs=slabs) if reg > 0 else 0.0
				prior_lump_tax += max(flt(r.apit_tax) - reg_tax, 0.0)

	return flt(prior_lump, 2), flt(prior_lump_tax, 2)


def calculate_apit_with_lump_sum(
	regular_monthly_income: float,
	lump_sum_amount: float = 0.0,
	tax_slabs: list[dict] | tuple[dict, ...] | None = None,
	is_non_resident: bool = False,
	non_resident_rate: float = DEFAULT_NON_RESIDENT_APIT_RATE,
	precision: int = 2,
	prior_ytd_lump_sum: float = 0.0,
	prior_ytd_lump_sum_tax: float = 0.0,
	period_factor: float = 1.0,
) -> APITBreakdown:
	"""Calculate APIT including cumulative YTD bonus/lump-sum apportionment and period scaling."""
	factor = flt(period_factor) or 1.0
	if factor <= 0:
		factor = 1.0

	regular_income = max(flt(regular_monthly_income), 0.0)
	lump_sum = max(flt(lump_sum_amount), 0.0)
	total_income = flt(regular_income + lump_sum, precision)

	if total_income <= 0:
		return APITBreakdown(
			taxable_income=0.0,
			regular_tax=0.0,
			lump_sum_tax=0.0,
			total_tax=0.0,
			effective_rate=0.0,
		)

	if is_non_resident:
		regular_tax = calculate_apit(
			regular_income,
			tax_slabs=tax_slabs,
			is_non_resident=True,
			non_resident_rate=non_resident_rate,
			precision=precision,
		)
	else:
		monthly_regular = regular_income / factor if factor != 1.0 else regular_income
		monthly_regular_tax = calculate_apit(
			monthly_regular,
			tax_slabs=tax_slabs,
			is_non_resident=False,
			precision=6,
		)
		regular_tax = flt(monthly_regular_tax * factor, precision)

	if lump_sum <= 0:
		total_tax = regular_tax
		lump_sum_tax = 0.0
	elif is_non_resident:
		lump_sum_tax = flt(lump_sum * flt(non_resident_rate) / 100.0, precision)
		total_tax = flt(regular_tax + lump_sum_tax, precision)
	else:
		# Cumulative annualized IRD method across the tax year
		monthly_regular = regular_income / factor if factor != 1.0 else regular_income
		ytd_lump_sum = max(flt(prior_ytd_lump_sum), 0.0) + lump_sum
		monthly_equivalent = monthly_regular + (ytd_lump_sum / 12.0)
		annual_tax_with_bonus = (
			calculate_apit(monthly_equivalent, tax_slabs=tax_slabs, precision=6) * 12.0
		)
		annual_tax_regular = calculate_apit(monthly_regular, tax_slabs=tax_slabs, precision=6) * 12.0
		cumulative_lump_sum_tax = max(annual_tax_with_bonus - annual_tax_regular, 0.0)
		lump_sum_tax = flt(
			max(cumulative_lump_sum_tax - max(flt(prior_ytd_lump_sum_tax), 0.0), 0.0), precision
		)
		total_tax = flt(regular_tax + lump_sum_tax, precision)

	effective_rate = flt((total_tax / total_income) * 100.0, 2) if total_income else 0.0
	return APITBreakdown(
		taxable_income=total_income,
		regular_tax=regular_tax,
		lump_sum_tax=lump_sum_tax,
		total_tax=total_tax,
		effective_rate=effective_rate,
	)


def get_payroll_settings(company: str):
	"""Return Sri Lanka Payroll Settings doc for a company, or None if not configured."""
	if not company or not frappe.db.exists("Sri Lanka Payroll Settings", company):
		return None
	return frappe.get_cached_doc("Sri Lanka Payroll Settings", company)


def apply_sri_lanka_payroll_deductions(doc, method=None):
	"""Populate EPF, ETF, and APIT values on an hrms Salary Slip for Sri Lanka companies."""
	if not getattr(doc, "company", None) or get_region(doc.company) != COUNTRY_NAME:
		return

	settings = get_payroll_settings(doc.company)
	if not settings or not getattr(settings, "auto_calculate_statutory", 1):
		return

	earnings_rows = [
		{
			"salary_component": row.salary_component,
			"amount": row.amount,
			"is_epf_etf_applicable": _is_component_epf_liable(row.salary_component),
		}
		for row in (doc.get("earnings") or [])
	]

	liable_earnings = get_epf_liable_earnings(earnings_rows)
	epf_etf = calculate_epf_etf(
		liable_earnings,
		epf_employee_rate=flt(settings.epf_employee_rate),
		epf_employer_rate=flt(settings.epf_employer_rate),
		etf_employer_rate=flt(settings.etf_employer_rate),
	)

	doc.epf_liable_earnings = epf_etf.liable_earnings
	doc.epf_employer_contribution = epf_etf.epf_employer
	doc.etf_employer_contribution = epf_etf.etf_employer

	if settings.epf_employee_component:
		_upsert_deduction_row(doc, settings.epf_employee_component, epf_etf.epf_employee)

	if settings.apit_component:
		emp_flags = (
			frappe.db.get_value(
				"Employee",
				doc.employee,
				["is_non_resident_for_apit", "nic_number", "epf_number"],
				as_dict=True,
			)
			if doc.get("employee")
			else {}
		) or {}
		is_non_resident = bool(emp_flags.get("is_non_resident_for_apit"))
		missing_ids = [
			label
			for field, label in (("nic_number", _("NIC Number")), ("epf_number", _("EPF Member No.")))
			if not (emp_flags.get(field) or "").strip()
		]
		if missing_ids and hasattr(frappe, "msgprint"):
			frappe.msgprint(
				_("Employee {0} is missing {1} required for Sri Lanka statutory reports.").format(
					frappe.bold(doc.employee), ", ".join(missing_ids)
				),
				indicator="orange",
				alert=True,
			)

		lump_sum = _get_lump_sum_earnings(doc)
		regular_taxable = max(flt(doc.get("gross_pay")) - lump_sum, 0.0)
		as_on_date = doc.get("posting_date") or doc.get("end_date") or doc.get("start_date")
		period_factor = _get_period_factor(
			start_date=doc.get("start_date"),
			end_date=doc.get("end_date"),
			payroll_frequency=doc.get("payroll_frequency"),
		)
		slabs, non_res_rate = _extract_apit_settings(settings, as_on_date=as_on_date)
		prior_lump, prior_lump_tax = (
			_get_prior_ytd_lump_sum_and_tax(doc.company, doc.get("employee"), as_on_date=as_on_date, exclude_parent=doc.get("name"))
			if lump_sum > 0
			else (0.0, 0.0)
		)
		apit = calculate_apit_with_lump_sum(
			regular_monthly_income=regular_taxable,
			lump_sum_amount=lump_sum,
			tax_slabs=slabs,
			is_non_resident=is_non_resident,
			non_resident_rate=non_res_rate,
			prior_ytd_lump_sum=prior_lump,
			prior_ytd_lump_sum_tax=prior_lump_tax,
			period_factor=period_factor,
		)
		doc.apit_tax_amount = apit.total_tax
		_upsert_deduction_row(doc, settings.apit_component, apit.total_tax)

	_recalculate_salary_slip_totals(doc)


def _has_field(doc, fieldname: str) -> bool:
	return hasattr(doc, fieldname) or (isinstance(doc, dict) and fieldname in doc)


def _round_total(value: float) -> float:
	rounded_fn = getattr(getattr(frappe, "utils", None), "rounded", None)
	if callable(rounded_fn):
		return flt(rounded_fn(value), 2)
	return flt(round(value), 2)


def _recalculate_salary_slip_totals(doc):
	"""Recompute Salary Slip totals after Sri Lanka statutory deductions are updated."""
	total_deduction = flt(
		sum(
			flt(row.get("amount"))
			for row in (doc.get("deductions") or [])
			if not row.get("do_not_include_in_total")
		),
		2,
	)
	gross_pay = flt(doc.get("gross_pay"), 2)
	total_loan_repayment = flt(doc.get("total_loan_repayment"), 2)
	net_pay = flt(gross_pay - total_deduction - total_loan_repayment, 2)
	if net_pay < 0:
		frappe.throw(
			_("Net Pay ({0}) cannot be negative after deductions and loan repayment.").format(net_pay)
		)
	exchange_rate = flt(doc.get("exchange_rate")) or 1.0
	rounded_disabled = bool(
		doc.is_rounded_total_disabled()
		if hasattr(doc, "is_rounded_total_disabled") and callable(doc.is_rounded_total_disabled)
		else doc.get("disable_rounded_total")
	)

	doc.total_deduction = total_deduction
	doc.net_pay = net_pay
	if _has_field(doc, "base_total_deduction"):
		doc.base_total_deduction = flt(total_deduction * exchange_rate, 2)
	if _has_field(doc, "base_net_pay"):
		doc.base_net_pay = flt(net_pay * exchange_rate, 2)
	if _has_field(doc, "rounded_total"):
		doc.rounded_total = net_pay if rounded_disabled else _round_total(net_pay)
	if _has_field(doc, "base_rounded_total"):
		base_net = flt(net_pay * exchange_rate, 2)
		doc.base_rounded_total = base_net if rounded_disabled else _round_total(base_net)
	if hasattr(doc, "set_net_total_in_words") and callable(doc.set_net_total_in_words):
		doc.set_net_total_in_words()


def _filter_slabs_by_date(raw_slabs, as_on_date=None) -> list[dict]:
	if not raw_slabs:
		return []
	target_date = getdate(as_on_date) if as_on_date else None
	dated_matches = []
	undated = []
	for s in raw_slabs:
		row = {
			"from_amount": s.get("from_amount") if isinstance(s, dict) else s.from_amount,
			"to_amount": s.get("to_amount") if isinstance(s, dict) else s.to_amount,
			"tax_rate": s.get("tax_rate") if isinstance(s, dict) else s.tax_rate,
		}
		eff_from = s.get("effective_from") if isinstance(s, dict) else getattr(s, "effective_from", None)
		eff_to = s.get("effective_to") if isinstance(s, dict) else getattr(s, "effective_to", None)
		if not eff_from and not eff_to:
			undated.append(row)
			continue
		if target_date:
			if eff_from and target_date < getdate(eff_from):
				continue
			if eff_to and target_date > getdate(eff_to):
				continue
			dated_matches.append(row)
	return dated_matches or undated


def _extract_apit_settings(settings, as_on_date=None) -> tuple[list[dict] | None, float]:
	if not settings:
		return None, DEFAULT_NON_RESIDENT_APIT_RATE

	slabs = _filter_slabs_by_date(settings.get("apit_slabs") or [], as_on_date=as_on_date)
	non_res_rate = (
		flt(settings.non_resident_apit_rate)
		if settings.non_resident_apit_rate is not None
		else DEFAULT_NON_RESIDENT_APIT_RATE
	)
	return (slabs or None), non_res_rate


def calculate_payroll_row(
	row,
	settings=None,
	precision: int = 2,
	period_factor: float = 1.0,
	prior_ytd_lump_sum: float = 0.0,
	prior_ytd_lump_sum_tax: float = 0.0,
) -> dict:
	"""Calculate EPF, ETF, APIT/PAYE, and Net Pay for a Sri Lanka Payroll Employee row."""
	basic = max(flt(row.get("basic_salary")), 0.0)
	epf_allowances = max(flt(row.get("epf_liable_allowances")), 0.0)
	non_epf_allowances = max(flt(row.get("non_epf_allowances")), 0.0)
	lump_sum = max(flt(row.get("lump_sum_bonus")), 0.0)
	other_deductions = max(flt(row.get("other_deductions")), 0.0)

	regular_income = flt(basic + epf_allowances + non_epf_allowances, precision)
	gross_pay = flt(regular_income + lump_sum, precision)
	liable_earnings = flt(basic + epf_allowances, precision)

	epf_emp_rate = flt(settings.epf_employee_rate) if settings else DEFAULT_EPF_EMPLOYEE_RATE
	epf_er_rate = flt(settings.epf_employer_rate) if settings else DEFAULT_EPF_EMPLOYER_RATE
	etf_er_rate = flt(settings.etf_employer_rate) if settings else DEFAULT_ETF_EMPLOYER_RATE
	epf_etf = calculate_epf_etf(
		liable_earnings,
		epf_employee_rate=epf_emp_rate,
		epf_employer_rate=epf_er_rate,
		etf_employer_rate=etf_er_rate,
		precision=precision,
	)

	slabs, non_res_rate = _extract_apit_settings(settings)
	apit = calculate_apit_with_lump_sum(
		regular_monthly_income=regular_income,
		lump_sum_amount=lump_sum,
		tax_slabs=slabs,
		is_non_resident=bool(row.get("is_non_resident_for_apit")),
		non_resident_rate=non_res_rate,
		precision=precision,
		prior_ytd_lump_sum=prior_ytd_lump_sum,
		prior_ytd_lump_sum_tax=prior_ytd_lump_sum_tax,
		period_factor=period_factor,
	)

	total_deduction = flt(epf_etf.epf_employee + apit.total_tax + other_deductions, precision)
	net_pay = flt(max(gross_pay - total_deduction, 0.0), precision)

	return {
		"gross_pay": gross_pay,
		"epf_liable_earnings": epf_etf.liable_earnings,
		"epf_employee": epf_etf.epf_employee,
		"epf_employer": epf_etf.epf_employer,
		"etf_employer": epf_etf.etf_employer,
		"apit_tax": apit.total_tax,
		"total_deduction": total_deduction,
		"net_pay": net_pay,
	}


def build_payroll_journal_accounts(doc) -> list[dict]:
	"""Build balanced Journal Entry account lines for a Sri Lanka Payroll Entry."""
	total_gross = flt(doc.get("total_gross_pay"), 2)
	total_epf_emp = flt(doc.get("total_epf_employee"), 2)
	total_epf_er = flt(doc.get("total_epf_employer"), 2)
	total_etf_er = flt(doc.get("total_etf_employer"), 2)
	total_apit = flt(doc.get("total_apit"), 2)
	total_other_ded = flt(doc.get("total_other_deductions"), 2)
	total_net = flt(doc.get("total_net_pay"), 2)

	accounts: list[dict] = []
	if total_gross > 0 and doc.get("salary_expense_account"):
		accounts.append({"account": doc.salary_expense_account, "debit_in_account_currency": total_gross})
	if total_epf_er > 0 and doc.get("epf_employer_expense_account"):
		accounts.append(
			{"account": doc.epf_employer_expense_account, "debit_in_account_currency": total_epf_er}
		)
	if total_etf_er > 0 and doc.get("etf_employer_expense_account"):
		accounts.append(
			{"account": doc.etf_employer_expense_account, "debit_in_account_currency": total_etf_er}
		)

	if total_net > 0 and doc.get("payroll_payable_account"):
		accounts.append({"account": doc.payroll_payable_account, "credit_in_account_currency": total_net})
	epf_total = flt(total_epf_emp + total_epf_er, 2)
	if epf_total > 0 and doc.get("epf_payable_account"):
		accounts.append({"account": doc.epf_payable_account, "credit_in_account_currency": epf_total})
	if total_etf_er > 0 and doc.get("etf_payable_account"):
		accounts.append({"account": doc.etf_payable_account, "credit_in_account_currency": total_etf_er})
	if total_apit > 0 and doc.get("apit_payable_account"):
		accounts.append({"account": doc.apit_payable_account, "credit_in_account_currency": total_apit})
	other_ded_acct = doc.get("other_deductions_account") or doc.get("salary_expense_account")
	if total_other_ded > 0 and other_ded_acct:
		accounts.append({"account": other_ded_acct, "credit_in_account_currency": total_other_ded})

	return accounts


def _has_hrms_salary_slip() -> bool:
	if not frappe.db.exists("DocType", "Salary Slip"):
		return False
	get_apps = getattr(frappe, "get_installed_apps", None)
	if callable(get_apps) and "hrms" not in (get_apps() or []):
		return False
	table_exists = getattr(frappe.db, "table_exists", None)
	if callable(table_exists) and not table_exists("Salary Slip"):
		return False
	return True


def get_sri_lanka_payroll_records(filters: frappe._dict) -> list[dict]:
	"""Fetch submitted payroll rows from built-in Sri Lanka Payroll Entry and optional HRMS Salary Slips."""
	settings = get_payroll_settings(filters.company)
	emp_rate = flt(settings.epf_employee_rate) if settings else DEFAULT_EPF_EMPLOYEE_RATE
	er_rate = flt(settings.epf_employer_rate) if settings else DEFAULT_EPF_EMPLOYER_RATE
	etf_rate = flt(settings.etf_employer_rate) if settings else DEFAULT_ETF_EMPLOYER_RATE
	slabs, non_res_rate = _extract_apit_settings(settings)
	currency = frappe.get_cached_value("Company", filters.company, "default_currency") or "LKR"

	records: list[dict] = []

	if frappe.db.exists("DocType", "Sri Lanka Payroll Entry"):
		entries = frappe.get_all(
			"Sri Lanka Payroll Entry",
			filters={
				"company": filters.company,
				"docstatus": 1,
				"posting_date": ["between", [filters.from_date, filters.to_date]],
			},
			pluck="name",
		)
		if entries:
			emp_rows = frappe.get_all(
				"Sri Lanka Payroll Employee",
				filters={"parent": ["in", entries], "parenttype": "Sri Lanka Payroll Entry"},
				fields=[
					"employee",
					"employee_name",
					"epf_number",
					"nic_number",
					"is_non_resident_for_apit",
					"gross_pay",
					"epf_liable_earnings",
					"epf_employee",
					"epf_employer",
					"etf_employer",
					"apit_tax",
				],
				order_by="employee asc",
			)
			for row in emp_rows:
				epf_emp = flt(row.epf_employee, 2)
				epf_er = flt(row.epf_employer, 2)
				records.append(
					{
						"employee": row.employee,
						"employee_name": row.employee_name,
						"epf_number": row.epf_number or "",
						"nic_number": row.nic_number or "",
						"is_non_resident": int(bool(row.is_non_resident_for_apit)),
						"gross_pay": flt(row.gross_pay, 2),
						"liable_earnings": flt(row.epf_liable_earnings, 2),
						"epf_employee": epf_emp,
						"epf_employer": epf_er,
						"epf_total": flt(epf_emp + epf_er, 2),
						"etf_employer": flt(row.etf_employer, 2),
						"apit_tax_amount": flt(row.apit_tax, 2),
						"currency": currency,
					}
				)

	if _has_hrms_salary_slip():
		has_column = getattr(frappe.db, "has_column", None)
		slip_fields = ["name", "employee", "employee_name", "gross_pay"]
		for optional_col in (
			"epf_liable_earnings",
			"epf_employer_contribution",
			"etf_employer_contribution",
			"apit_tax_amount",
		):
			if not callable(has_column) or has_column("Salary Slip", optional_col):
				slip_fields.append(optional_col)

		slips = frappe.get_all(
			"Salary Slip",
			filters={
				"company": filters.company,
				"docstatus": 1,
				"posting_date": ["between", [filters.from_date, filters.to_date]],
			},
			fields=slip_fields,
			order_by="employee asc",
		)
		epf_component = getattr(settings, "epf_employee_component", None) if settings else None
		for slip in slips:
			emp = frappe.db.get_value(
				"Employee",
				slip.employee,
				["epf_number", "nic_number", "is_non_resident_for_apit"],
				as_dict=True,
			) or {}
			epf_base = slip.get("epf_liable_earnings")
			base = flt(slip.get("gross_pay") if epf_base is None else epf_base)
			epf_etf = calculate_epf_etf(
				base,
				epf_employee_rate=emp_rate,
				epf_employer_rate=er_rate,
				etf_employer_rate=etf_rate,
			)
			stored_epf_emp = None
			if epf_component and slip.get("name"):
				stored_epf_emp = frappe.db.get_value(
					"Salary Detail",
					{
						"parent": slip.name,
						"parenttype": "Salary Slip",
						"parentfield": "deductions",
						"salary_component": epf_component,
					},
					"amount",
				)
			epf_employee_amt = flt(stored_epf_emp, 2) if stored_epf_emp is not None else epf_etf.epf_employee
			stored_epf_er = slip.get("epf_employer_contribution")
			stored_etf_er = slip.get("etf_employer_contribution")
			epf_employer_amt = flt(stored_epf_er, 2) if stored_epf_er is not None else epf_etf.epf_employer
			etf_employer_amt = flt(stored_etf_er, 2) if stored_etf_er is not None else epf_etf.etf_employer
			epf_total_amt = flt(epf_employee_amt + epf_employer_amt, 2)
			is_non_res = bool(emp.get("is_non_resident_for_apit"))
			raw_apit = slip.get("apit_tax_amount")
			apit_amt = flt(raw_apit)
			if raw_apit is None and flt(slip.gross_pay) > 0:
				apit_amt = calculate_apit(
					flt(slip.gross_pay),
					tax_slabs=slabs,
					is_non_resident=is_non_res,
					non_resident_rate=non_res_rate,
				)
			records.append(
				{
					"employee": slip.employee,
					"employee_name": slip.employee_name,
					"epf_number": emp.get("epf_number") or "",
					"nic_number": emp.get("nic_number") or "",
					"is_non_resident": int(is_non_res),
					"gross_pay": flt(slip.gross_pay, 2),
					"liable_earnings": epf_etf.liable_earnings,
					"epf_employee": epf_employee_amt,
					"epf_employer": epf_employer_amt,
					"epf_total": epf_total_amt,
					"etf_employer": etf_employer_amt,
					"apit_tax_amount": apit_amt,
					"currency": currency,
				}
			)

	return records


def _is_component_epf_liable(component_name: str | None) -> bool:
	if not component_name:
		return False
	return bool(frappe.db.get_value("Salary Component", component_name, "is_epf_etf_applicable"))


def _get_lump_sum_earnings(doc) -> float:
	lump_sum = 0.0
	for row in doc.get("earnings") or []:
		if row.salary_component and frappe.db.get_value(
			"Salary Component", row.salary_component, "is_apit_lump_sum"
		):
			lump_sum += flt(row.amount)
	return lump_sum


def _upsert_deduction_row(doc, component_name: str, amount: float):
	deductions = doc.get("deductions") or []
	if flt(amount) <= 0:
		doc.set("deductions", [row for row in deductions if row.salary_component != component_name])
		return

	for row in deductions:
		if row.salary_component == component_name:
			row.amount = amount
			return

	doc.append("deductions", {"salary_component": component_name, "amount": amount})


_NIC_RE = re.compile(r"^(\d{9}[VX]|\d{12})$")


def validate_sri_lanka_nic(nic: str | None) -> str:
	"""Validate Sri Lanka NIC (old 9 digits + V/X or new 12 digits)."""
	cleaned = (nic or "").strip().upper()
	if not cleaned:
		return ""
	if not _NIC_RE.match(cleaned):
		frappe.throw(
			_(
				"Invalid Sri Lanka NIC Number '{0}'. "
				"Must be 9 digits followed by V or X (e.g. 901234567V) or 12 digits (e.g. 199012345678)."
			).format(cleaned)
		)
	return cleaned


def validate_employee_sri_lanka_fields(doc, method=None):
	"""Validate Sri Lanka NIC, Bank Account Number, and SLIPS codes on Employee."""
	if getattr(doc, "company", None) and get_region(doc.company) != COUNTRY_NAME:
		return
	if doc.get("nic_number"):
		doc.nic_number = validate_sri_lanka_nic(doc.nic_number)

	missing_ids = []
	if not (doc.get("nic_number") or "").strip():
		missing_ids.append(_("NIC Number"))
	if not (doc.get("epf_number") or "").strip():
		missing_ids.append(_("EPF Member No."))
	if missing_ids:
		frappe.msgprint(
			_("Warning: Employee is missing Sri Lanka statutory identifier(s) required for EPF/ETF/APIT filing: {0}").format(
				", ".join(missing_ids)
			),
			title=_("Missing Statutory Identifiers"),
			indicator="orange",
		)
	if doc.get("bank_ac_no") or doc.get("sri_lanka_bank_code") or doc.get("sri_lanka_branch_code"):
		from erpnext_sri_lanka.sri_lanka.bank_payment import (
			validate_sri_lanka_bank_account_no,
			validate_sri_lanka_bank_code,
			validate_sri_lanka_branch_code,
		)

		if doc.get("bank_ac_no"):
			doc.bank_ac_no = validate_sri_lanka_bank_account_no(doc.bank_ac_no)
		if doc.get("sri_lanka_bank_code"):
			doc.sri_lanka_bank_code = validate_sri_lanka_bank_code(doc.sri_lanka_bank_code)
		if doc.get("sri_lanka_branch_code"):
			doc.sri_lanka_branch_code = validate_sri_lanka_branch_code(doc.sri_lanka_branch_code)


def get_missing_statutory_id_message(records: list[dict], require_epf: bool = True) -> str | None:
	"""Return a warning banner when statutory report rows have blank NIC or EPF Member No."""
	missing = []
	for row in records or []:
		issues = []
		if not (row.get("nic_number") or "").strip():
			issues.append(_("NIC Number"))
		if require_epf and not (row.get("epf_number") or "").strip():
			issues.append(_("EPF Member No."))
		if issues:
			missing.append(f"{row.get('employee')} ({', '.join(issues)})")

	if not missing:
		return None
	return _(
		"Warning: The following employees are missing statutory identifiers required for filing: {0}"
	).format(", ".join(missing))


def append_employer_epf_etf_to_payroll_jv(doc, method=None):
	"""Append Employer EPF (12%) & ETF (3%) accrual lines to HRMS Payroll Entry Journal Entries."""
	if not getattr(doc, "company", None) or get_region(doc.company) != COUNTRY_NAME:
		return
	if not _has_hrms_salary_slip():
		return

	payroll_entries = {
		row.get("reference_name")
		for row in (doc.get("accounts") or [])
		if row.get("reference_type") == "Payroll Entry" and row.get("reference_name")
	}
	if not payroll_entries:
		return

	settings = get_payroll_settings(doc.company)
	if not settings:
		return

	epf_exp = settings.get("epf_employer_expense_account")
	epf_pay = settings.get("epf_payable_account")
	etf_exp = settings.get("etf_employer_expense_account")
	etf_pay = settings.get("etf_payable_account")
	if not ((epf_exp and epf_pay) or (etf_exp and etf_pay)):
		return

	existing_accounts = {row.get("account") for row in (doc.get("accounts") or [])}
	for pe_name in sorted(payroll_entries):
		slips = frappe.get_all(
			"Salary Slip",
			filters={"payroll_entry": pe_name, "docstatus": 1},
			fields=["epf_employer_contribution", "etf_employer_contribution"],
		)
		if not slips:
			slips = frappe.get_all(
				"Salary Slip",
				filters={"payroll_entry": pe_name, "docstatus": ["!=", 2]},
				fields=["epf_employer_contribution", "etf_employer_contribution"],
			)
		total_epf_er = flt(sum(flt(s.get("epf_employer_contribution")) for s in slips), 2)
		total_etf_er = flt(sum(flt(s.get("etf_employer_contribution")) for s in slips), 2)

		if total_epf_er > 0 and epf_exp and epf_pay and epf_exp not in existing_accounts:
			doc.append(
				"accounts",
				{
					"account": epf_exp,
					"debit_in_account_currency": total_epf_er,
					"reference_type": "Payroll Entry",
					"reference_name": pe_name,
				},
			)
			doc.append(
				"accounts",
				{
					"account": epf_pay,
					"credit_in_account_currency": total_epf_er,
					"reference_type": "Payroll Entry",
					"reference_name": pe_name,
				},
			)
			existing_accounts.update({epf_exp, epf_pay})

		if total_etf_er > 0 and etf_exp and etf_pay and etf_exp not in existing_accounts:
			doc.append(
				"accounts",
				{
					"account": etf_exp,
					"debit_in_account_currency": total_etf_er,
					"reference_type": "Payroll Entry",
					"reference_name": pe_name,
				},
			)
			doc.append(
				"accounts",
				{
					"account": etf_pay,
					"credit_in_account_currency": total_etf_er,
					"reference_type": "Payroll Entry",
					"reference_name": pe_name,
				},
			)
			existing_accounts.update({etf_exp, etf_pay})


def warn_payroll_entry_jv_on_slip_cancel(doc, method=None):
	"""Warn if a cancelled Salary Slip belongs to a Payroll Entry with a submitted Journal Entry."""
	if not getattr(doc, "company", None) or get_region(doc.company) != COUNTRY_NAME:
		return
	pe_name = doc.get("payroll_entry")
	if not pe_name:
		return

	linked_jvs = frappe.get_all(
		"Journal Entry Account",
		filters={"reference_type": "Payroll Entry", "reference_name": pe_name, "docstatus": 1},
		pluck="parent",
	)
	if linked_jvs and hasattr(frappe, "msgprint"):
		frappe.msgprint(
			_(
				"Payroll Entry {0} already has submitted Journal Entry {1}. "
				"Please cancel and re-create the Journal Entry after amending Salary Slips so GL balances match."
			).format(frappe.bold(pe_name), frappe.bold(", ".join(sorted(set(linked_jvs))))),
			indicator="orange",
		)
