import io
import json
from collections import defaultdict

import frappe
from frappe.utils import flt, getdate, now_datetime
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill


def _get_sample_leads():
	"""25 illustrative CRM lead records matching all totals in the 7-page Chairman's CRM Review PDF."""
	return [
		# Jaquar Leads (5)
		{"name": "LEAD-001", "lead_name": "Prakash - Jaquar Bathware", "lead_date": "2026-01-05", "sales_rep": "Prakash", "sales_staff_category": "Field Sales", "lead_type": "Jaquar Leads", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 311000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-002", "lead_name": "Safeena - Jaquar Bathware", "lead_date": "2026-01-08", "sales_rep": "Safeena", "sales_staff_category": "Field Sales", "lead_type": "Jaquar Leads", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Open", "stage": "Quotation", "estimated_value": 299000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-003", "lead_name": "Akalanka - Jaquar Bathware A", "lead_date": "2026-01-12", "sales_rep": "Akalanka", "sales_staff_category": "Field Sales", "lead_type": "Jaquar Leads", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Open", "stage": "Sample Submission", "estimated_value": 350000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-004", "lead_name": "Akalanka - Jaquar Bathware B", "lead_date": "2026-01-15", "sales_rep": "Akalanka", "sales_staff_category": "Field Sales", "lead_type": "Jaquar Leads", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Open", "stage": "Negotiation", "estimated_value": 308000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-005", "lead_name": "Hiran - Jaquar Bathware", "lead_date": "2026-01-18", "sales_rep": "Hiran", "sales_staff_category": "Showroom Sales", "lead_type": "Jaquar Leads", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Lost", "stage": "Lost", "estimated_value": 287000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		# MIS (5)
		{"name": "LEAD-006", "lead_name": "Safeena - MIS Tiles", "lead_date": "2026-01-20", "sales_rep": "Safeena", "sales_staff_category": "Field Sales", "lead_type": "MIS", "product": "Tiles", "segment": "Project", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 380000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-007", "lead_name": "Milinda - MIS Granite", "lead_date": "2026-01-22", "sales_rep": "Milinda", "sales_staff_category": "Project Sales", "lead_type": "MIS", "product": "Granite", "segment": "Project", "lead_status": "Open", "stage": "Quotation", "estimated_value": 275000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-008", "lead_name": "Omar - MIS Mosaics", "lead_date": "2026-01-25", "sales_rep": "Omar", "sales_staff_category": "Project Sales", "lead_type": "MIS", "product": "Mosaics", "segment": "Project", "lead_status": "Open", "stage": "Sample Submission", "estimated_value": 310000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-009", "lead_name": "Shiham - MIS Granite", "lead_date": "2026-01-28", "sales_rep": "Shiham", "sales_staff_category": "Project Sales", "lead_type": "MIS", "product": "Granite", "segment": "Project", "lead_status": "Open", "stage": "Confirmation", "estimated_value": 415000.00, "confirmed_value": 394250.00, "invoiced_value": 0.00},
		{"name": "LEAD-010", "lead_name": "Nithira - MIS Jaquar", "lead_date": "2026-02-02", "sales_rep": "Nithira", "sales_staff_category": "Field Sales", "lead_type": "MIS", "product": "Jaquar Bathware", "segment": "Project", "lead_status": "Open", "stage": "Negotiation", "estimated_value": 345000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		# Project List (5)
		{"name": "LEAD-011", "lead_name": "Prakash - Project Jaquar", "lead_date": "2026-02-05", "sales_rep": "Prakash", "sales_staff_category": "Field Sales", "lead_type": "Project List", "product": "Jaquar Bathware", "segment": "Project", "lead_status": "Open", "stage": "Sample Submission", "estimated_value": 5393683.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-012", "lead_name": "Safeena - Project Jaquar", "lead_date": "2026-02-08", "sales_rep": "Safeena", "sales_staff_category": "Field Sales", "lead_type": "Project List", "product": "Jaquar Bathware", "segment": "Project", "lead_status": "Open", "stage": "Sample Submission", "estimated_value": 2500000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-013", "lead_name": "Milinda - Project Installation", "lead_date": "2026-02-11", "sales_rep": "Milinda", "sales_staff_category": "Project Sales", "lead_type": "Project List", "product": "Installation", "segment": "Project", "lead_status": "Open", "stage": "Negotiation", "estimated_value": 3000000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-014", "lead_name": "Omar - Project Tiles", "lead_date": "2026-02-14", "sales_rep": "Omar", "sales_staff_category": "Project Sales", "lead_type": "Project List", "product": "Tiles", "segment": "Project", "lead_status": "Open", "stage": "Quotation", "estimated_value": 2574000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-015", "lead_name": "Shiham - Project Tiles", "lead_date": "2026-02-17", "sales_rep": "Shiham", "sales_staff_category": "Project Sales", "lead_type": "Project List", "product": "Tiles", "segment": "Project", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 33243343.72, "confirmed_value": 0.00, "invoiced_value": 0.00},
		# Social Media (5)
		{"name": "LEAD-016", "lead_name": "Prakash - Social Tiles", "lead_date": "2026-02-20", "sales_rep": "Prakash", "sales_staff_category": "Field Sales", "lead_type": "Social Media", "product": "Tiles", "segment": "Unclassified", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 203000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-017", "lead_name": "Milinda - Social Tiles", "lead_date": "2026-02-22", "sales_rep": "Milinda", "sales_staff_category": "Project Sales", "lead_type": "Social Media", "product": "Tiles", "segment": "Unclassified", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 167000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-018", "lead_name": "Omar - Social Jaquar", "lead_date": "2026-02-24", "sales_rep": "Omar", "sales_staff_category": "Project Sales", "lead_type": "Social Media", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 191000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-019", "lead_name": "Rohan - Social Jaquar", "lead_date": "2026-02-26", "sales_rep": "Rohan", "sales_staff_category": "Showroom Sales", "lead_type": "Social Media", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 215000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-020", "lead_name": "Nithira - Social Jaquar", "lead_date": "2026-03-01", "sales_rep": "Nithira", "sales_staff_category": "Field Sales", "lead_type": "Social Media", "product": "Jaquar Bathware", "segment": "Unclassified", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 179000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		# Walkings (5)
		{"name": "LEAD-021", "lead_name": "Prakash - Walkings Tiles", "lead_date": "2026-03-03", "sales_rep": "Prakash", "sales_staff_category": "Field Sales", "lead_type": "Walkings", "product": "Tiles", "segment": "Showroom / walk-in", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 143000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-022", "lead_name": "Safeena - Walkings Jaquar", "lead_date": "2026-03-06", "sales_rep": "Safeena", "sales_staff_category": "Field Sales", "lead_type": "Walkings", "product": "Jaquar Bathware", "segment": "Showroom / walk-in", "lead_status": "Won", "stage": "Won", "estimated_value": 131000.00, "confirmed_value": 124450.00, "invoiced_value": 124450.00},
		{"name": "LEAD-023", "lead_name": "Rohan - Walkings Tiles", "lead_date": "2026-03-09", "sales_rep": "Rohan", "sales_staff_category": "Showroom Sales", "lead_type": "Walkings", "product": "Tiles", "segment": "Showroom / walk-in", "lead_status": "Won", "stage": "Won", "estimated_value": 107000.00, "confirmed_value": 101650.00, "invoiced_value": 101650.00},
		{"name": "LEAD-024", "lead_name": "Rohan - Walkings Granite", "lead_date": "2026-03-12", "sales_rep": "Rohan", "sales_staff_category": "Showroom Sales", "lead_type": "Walkings", "product": "Granite", "segment": "Showroom / walk-in", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 155000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
		{"name": "LEAD-025", "lead_name": "Shiham - Walkings Jaquar", "lead_date": "2026-03-15", "sales_rep": "Shiham", "sales_staff_category": "Project Sales", "lead_type": "Walkings", "product": "Jaquar Bathware", "segment": "Showroom / walk-in", "lead_status": "Open", "stage": "Inquiry", "estimated_value": 119000.00, "confirmed_value": 0.00, "invoiced_value": 0.00},
	]


def _derive_segment(market_segment, lead_type):
	if market_segment:
		return market_segment.strip()
	if lead_type in ("MIS", "Project List"):
		return "Project"
	if lead_type == "Walkings":
		return "Showroom / walk-in"
	return "Unclassified"


def _get_live_leads():
	lead_meta = frappe.get_meta("Lead")
	fields = [
		"name",
		"lead_name",
		"creation",
		"lead_owner",
		"status",
		"market_segment",
		"industry",
		"annual_revenue",
	]
	optional_fields = [
		"utm_source",
		"source",
		"custom_lead_type",
		"custom_segment",
		"custom_workbook_lead_id",
		"custom_inquiry_date",
		"custom_sales_rep",
		"custom_sales_staff_category",
		"custom_product_category",
		"custom_current_stage",
		"custom_won_lost",
		"custom_estimated_open_value",
		"custom_confirmed_ocn_value",
		"custom_total_invoiced_value",
	]
	for fname in optional_fields:
		if lead_meta.has_field(fname):
			fields.append(fname)

	raw_leads = frappe.get_all("Lead", fields=fields)
	if not raw_leads:
		return None

	opp_map = {}
	for opp in frappe.get_all(
		"Opportunity",
		filters={"opportunity_from": "Lead"},
		fields=["party_name", "opportunity_amount"],
	):
		opp_map[opp.party_name] = opp_map.get(opp.party_name, 0.0) + flt(opp.opportunity_amount)

	quote_map = {}
	for q in frappe.get_all(
		"Quotation",
		filters={"quotation_to": "Lead", "docstatus": ["!=", 2]},
		fields=["party_name", "grand_total"],
	):
		quote_map[q.party_name] = quote_map.get(q.party_name, 0.0) + flt(q.grand_total)

	owner_names = {}
	owners = list({r.lead_owner for r in raw_leads if r.lead_owner})
	if owners:
		for u in frappe.get_all("User", filters={"name": ["in", owners]}, fields=["name", "full_name"]):
			owner_names[u.name] = u.full_name or u.name

	sp_categories = {}
	if frappe.get_meta("Sales Person").has_field("custom_sales_staff_category"):
		for sp in frappe.get_all(
			"Sales Person",
			filters={"is_group": 0},
			fields=["sales_person_name", "custom_sales_staff_category"],
		):
			if sp.custom_sales_staff_category:
				sp_categories[sp.sales_person_name] = sp.custom_sales_staff_category

	leads = []
	for r in raw_leads:
		won_lost = (r.get("custom_won_lost") or "").strip()
		status = (r.status or "").strip()
		if won_lost in ("Open", "Won", "Lost"):
			lead_status = won_lost
		elif status == "Converted":
			lead_status = "Won"
		elif status in ("Do Not Contact", "Lost"):
			lead_status = "Lost"
		else:
			lead_status = "Open"

		lead_type = (r.get("custom_lead_type") or r.get("utm_source") or r.get("source") or "Unclassified").strip()
		segment = (r.get("custom_segment") or _derive_segment(r.market_segment, lead_type)).strip()
		est_val = (
			flt(r.get("custom_estimated_open_value"))
			or opp_map.get(r.name)
			or quote_map.get(r.name)
			or flt(r.annual_revenue)
		)
		confirmed_val = flt(r.get("custom_confirmed_ocn_value")) or (
			flt(quote_map.get(r.name, 0.0)) if lead_status == "Won" else 0.0
		)
		invoiced_val = flt(r.get("custom_total_invoiced_value"))

		sales_rep = (
			r.get("custom_sales_rep")
			or owner_names.get(r.lead_owner, r.lead_owner or "Unassigned")
		).strip()
		staff_cat = (
			sp_categories.get(sales_rep)
			or r.get("custom_sales_staff_category")
			or "Unassigned"
		).strip()

		leads.append(
			{
				"name": r.get("custom_workbook_lead_id") or r.name,
				"lead_name": r.lead_name or r.name,
				"lead_date": str(getdate(r.get("custom_inquiry_date") or r.creation)),
				"sales_rep": sales_rep,
				"sales_staff_category": staff_cat,
				"lead_type": lead_type,
				"product": (r.get("custom_product_category") or r.industry or "Unclassified").strip(),
				"segment": segment,
				"lead_status": lead_status,
				"stage": (r.get("custom_current_stage") or status or lead_status).strip(),
				"estimated_value": flt(est_val),
				"confirmed_value": flt(confirmed_val),
				"invoiced_value": flt(invoiced_val),
			}
		)
	return leads


def _parse_filters(filters):
	if not filters:
		return {}
	if isinstance(filters, str):
		return json.loads(filters)
	return filters


def _filter_leads(leads, filters):
	if not filters:
		return leads

	multi_keys = [
		"sales_rep",
		"sales_staff_category",
		"lead_type",
		"product",
		"segment",
		"lead_status",
	]
	from_date = getdate(filters["from_date"]) if filters.get("from_date") else None
	to_date = getdate(filters["to_date"]) if filters.get("to_date") else None

	filtered = []
	for row in leads:
		match = True
		for key in multi_keys:
			vals = filters.get(key)
			if vals and isinstance(vals, list) and row.get(key) not in vals:
				match = False
				break
		if not match:
			continue

		if from_date or to_date:
			row_date = getdate(row["lead_date"]) if row.get("lead_date") else None
			if from_date and (not row_date or row_date < from_date):
				continue
			if to_date and (not row_date or row_date > to_date):
				continue

		filtered.append(row)
	return filtered


def _aggregate_group(leads, key_fn):
	groups = defaultdict(
		lambda: {
			"leads": 0,
			"open": 0,
			"won": 0,
			"lost": 0,
			"invoiced_leads": 0,
			"estimated_value": 0.0,
			"open_estimated_value": 0.0,
			"confirmed_value": 0.0,
			"invoiced_value": 0.0,
		}
	)
	for row in leads:
		g = groups[key_fn(row)]
		g["leads"] += 1
		if row["lead_status"] == "Won":
			g["won"] += 1
		elif row["lead_status"] == "Lost":
			g["lost"] += 1
		else:
			g["open"] += 1
			g["open_estimated_value"] += row["estimated_value"]
		g["estimated_value"] += row["estimated_value"]
		g["confirmed_value"] += row["confirmed_value"]
		g["invoiced_value"] += row["invoiced_value"]
		if row["invoiced_value"] > 0:
			g["invoiced_leads"] += 1

	result = []
	for name, g in groups.items():
		closed = g["won"] + g["lost"]
		win_rate = round((g["won"] / closed) * 100, 1) if closed > 0 else None
		result.append({"name": name, "win_rate": win_rate, **g})

	result.sort(key=lambda r: (-r["leads"], -r["open_estimated_value"], r["name"]))
	return result


STAGE_COLUMNS = [
	"Inquiry",
	"Quotation",
	"Sample Submission",
	"Negotiation",
	"Confirmation",
	"Invoicing",
	"Won",
	"Lost",
]


def _build_stage_table(leads, key_fn):
	groups = defaultdict(lambda: defaultdict(int))
	totals = defaultdict(int)
	for r in leads:
		k = key_fn(r)
		stage = r.get("stage") or r.get("lead_status") or "Inquiry"
		groups[k][stage] += 1
		totals[k] += 1

	rows = []
	for name in sorted(groups.keys(), key=lambda k: (-totals[k], k)):
		rows.append({"name": name, "stages": {s: groups[name].get(s, 0) for s in STAGE_COLUMNS}})
	return {"columns": STAGE_COLUMNS, "rows": rows}


def _build_matrix(leads, row_key_fn, col_key_fn):
	cols = sorted({col_key_fn(r) for r in leads})
	count_matrix = defaultdict(lambda: defaultdict(int))
	value_matrix = defaultdict(lambda: defaultdict(float))
	totals = defaultdict(int)
	for r in leads:
		rk = row_key_fn(r)
		ck = col_key_fn(r)
		count_matrix[rk][ck] += 1
		value_matrix[rk][ck] += flt(r["estimated_value"])
		totals[rk] += 1

	rows = []
	for rk in sorted(count_matrix.keys(), key=lambda k: (-totals[k], k)):
		rows.append(
			{
				"name": rk,
				"counts": {c: count_matrix[rk].get(c, 0) for c in cols},
				"values": {c: round(value_matrix[rk].get(c, 0.0), 2) for c in cols},
			}
		)
	return {"columns": cols, "rows": rows}


def _build_dashboard_payload(mode="auto", filters=None):
	parsed_filters = _parse_filters(filters)
	live_leads = None if mode == "sample" else _get_live_leads()

	if live_leads is not None:
		source_mode = "live"
		all_leads = live_leads
		company = (
			frappe.defaults.get_user_default("Company")
			or frappe.db.get_single_value("Global Defaults", "default_company")
			or "ERPNext"
		)
		currency = frappe.db.get_value("Company", company, "default_currency") or "LKR"
	else:
		source_mode = "sample"
		all_leads = _get_sample_leads()
		company = "Exel Holdings (Pvt) Ltd"
		currency = "LKR"

	filter_options = {
		"sales_rep": sorted({r["sales_rep"] for r in all_leads}),
		"sales_staff_category": sorted({r["sales_staff_category"] for r in all_leads}),
		"lead_type": sorted({r["lead_type"] for r in all_leads}),
		"product": sorted({r["product"] for r in all_leads}),
		"segment": sorted({r["segment"] for r in all_leads}),
		"lead_status": ["Open", "Won", "Lost"],
	}

	leads = _filter_leads(all_leads, parsed_filters)
	total_leads = len(leads)
	open_leads = sum(1 for r in leads if r["lead_status"] == "Open")
	won_leads = sum(1 for r in leads if r["lead_status"] == "Won")
	lost_leads = sum(1 for r in leads if r["lead_status"] == "Lost")
	closed = won_leads + lost_leads
	win_rate = round((won_leads / closed) * 100, 1) if closed > 0 else 0.0

	return {
		"source_mode": source_mode,
		"company": company,
		"currency": currency,
		"filter_options": filter_options,
		"active_filters": parsed_filters,
		"kpis": {
			"leads": total_leads,
			"open": open_leads,
			"won": won_leads,
			"lost": lost_leads,
			"win_rate": win_rate,
			"total_estimated_value": round(sum(r["estimated_value"] for r in leads), 2),
			"open_estimated_value": round(
				sum(r["estimated_value"] for r in leads if r["lead_status"] == "Open"), 2
			),
			"confirmed_value": round(sum(r["confirmed_value"] for r in leads), 2),
			"invoiced_value": round(sum(r["invoiced_value"] for r in leads), 2),
		},
		"sales_rep_performance": _aggregate_group(leads, lambda r: r["sales_rep"]),
		"product_performance": _aggregate_group(leads, lambda r: r["product"]),
		"product_stage": _build_stage_table(leads, lambda r: r["product"]),
		"segment_performance": _aggregate_group(leads, lambda r: r["segment"]),
		"segment_stage": _build_stage_table(leads, lambda r: r["segment"]),
		"lead_type_performance": _aggregate_group(leads, lambda r: r["lead_type"]),
		"lead_type_stage": _build_stage_table(leads, lambda r: r["lead_type"]),
		"salesperson_by_lead_type": _build_matrix(leads, lambda r: r["sales_rep"], lambda r: r["lead_type"]),
		"lead_type_by_product": _build_matrix(leads, lambda r: r["lead_type"], lambda r: r["product"]),
		"detailed_leads": leads,
	}


@frappe.whitelist()
def get_dashboard_data(mode="auto", filters=None):
	frappe.only_for(("Chairman", "System Manager"))
	return _build_dashboard_payload(mode=mode, filters=filters)


def _style_header_row(ws, row_idx, max_col):
	fill = PatternFill(start_color="11374D", end_color="11374D", fill_type="solid")
	font = Font(color="FFFFFF", bold=True)
	for col_idx in range(1, max_col + 1):
		cell = ws.cell(row=row_idx, column=col_idx)
		cell.fill = fill
		cell.font = font
		cell.alignment = Alignment(horizontal="left" if col_idx == 1 else "right")


def _write_perf_sheet(ws, title_col, rows, stage_data=None):
	headers = [
		title_col,
		"Leads",
		"Open",
		"Won",
		"Lost",
		"Win Rate (%)",
		"Invoiced Leads",
		"Estimated Value",
		"Open Est. Value",
		"Confirmed Value",
		"Invoiced Value",
	]
	ws.append(headers)
	_style_header_row(ws, 1, len(headers))
	for r in rows:
		ws.append([
			r["name"],
			r["leads"],
			r["open"],
			r["won"],
			r["lost"],
			"N/A" if r["win_rate"] is None else r["win_rate"],
			r["invoiced_leads"],
			r["estimated_value"],
			r["open_estimated_value"],
			r["confirmed_value"],
			r["invoiced_value"],
		])

	if stage_data and stage_data.get("rows"):
		ws.append([])
		ws.append([f"Current stage by {title_col.lower()}"])
		stage_cols = stage_data["columns"]
		s_headers = [title_col] + stage_cols
		ws.append(s_headers)
		_style_header_row(ws, ws.max_row, len(s_headers))
		for sr in stage_data["rows"]:
			ws.append([sr["name"]] + [sr["stages"].get(c, 0) for c in stage_cols])


def _write_matrix_sheet(ws, row_label, matrix):
	cols = matrix["columns"]
	ws.append(["Lead count"])
	headers = [row_label] + cols + ["Total"]
	ws.append(headers)
	_style_header_row(ws, ws.max_row, len(headers))
	for r in matrix["rows"]:
		vals = [r["counts"].get(c, 0) for c in cols]
		ws.append([r["name"]] + vals + [sum(vals)])

	ws.append([])
	ws.append(["Estimated value across all leads"])
	ws.append(headers)
	_style_header_row(ws, ws.max_row, len(headers))
	for r in matrix["rows"]:
		vals = [r["values"].get(c, 0.0) for c in cols]
		ws.append([r["name"]] + vals + [round(sum(vals), 2)])


@frappe.whitelist()
def export_excel(mode="auto", filters=None):
	frappe.only_for(("Chairman", "System Manager"))
	data = _build_dashboard_payload(mode=mode, filters=filters)
	wb = openpyxl.Workbook()

	# Sheet 1: KPI Summary & Active Filters
	ws_kpi = wb.active
	ws_kpi.title = "KPI Summary"
	ws_kpi.append(["Metric", "Value"])
	_style_header_row(ws_kpi, 1, 2)
	k = data["kpis"]
	for label, val in [
		("Company", data["company"]),
		("Currency", data["currency"]),
		("Data Mode", data["source_mode"]),
		("Leads", k["leads"]),
		("Open", k["open"]),
		("Won", k["won"]),
		("Lost", k["lost"]),
		("Win Rate (%)", k["win_rate"]),
		("Total Estimated Value", k["total_estimated_value"]),
		("Open Estimated Value", k["open_estimated_value"]),
		("Confirmed Value", k["confirmed_value"]),
		("Invoiced Value", k["invoiced_value"]),
	]:
		ws_kpi.append([label, val])

	ws_kpi.append([])
	ws_kpi.append(["Active Filter", "Selection"])
	_style_header_row(ws_kpi, ws_kpi.max_row, 2)
	af = data["active_filters"] or {}
	for fkey in [
		"sales_rep",
		"sales_staff_category",
		"lead_type",
		"product",
		"segment",
		"lead_status",
		"from_date",
		"to_date",
	]:
		val = af.get(fkey)
		if isinstance(val, list):
			val = ", ".join(val) if val else "All"
		ws_kpi.append([fkey, val or "All"])

	# Sheets 2-7: Six Reports (filtered)
	_write_perf_sheet(wb.create_sheet("1. Sales Rep Perf"), "Sales Rep", data["sales_rep_performance"])
	_write_perf_sheet(
		wb.create_sheet("2. Product Perf"), "Product Category", data["product_performance"], data["product_stage"]
	)
	_write_perf_sheet(
		wb.create_sheet("3. Segment Perf"), "Segment", data["segment_performance"], data["segment_stage"]
	)
	_write_perf_sheet(
		wb.create_sheet("4. Lead Type Perf"), "Lead Type", data["lead_type_performance"], data["lead_type_stage"]
	)
	_write_matrix_sheet(wb.create_sheet("5. Rep x Lead Type"), "Sales Rep", data["salesperson_by_lead_type"])
	_write_matrix_sheet(wb.create_sheet("6. Lead Type x Product"), "Lead Type", data["lead_type_by_product"])

	# Sheet 8: Detailed Lead List (matching records)
	ws_leads = wb.create_sheet("Detailed Lead List")
	lead_headers = [
		"Lead ID",
		"Lead Name",
		"Lead Date",
		"Sales Representative",
		"Sales Staff Category",
		"Lead Type",
		"Product Type",
		"Segment",
		"Lead Status",
		"Stage",
		"Estimated Value",
		"Confirmed Value",
		"Invoiced Value",
	]
	ws_leads.append(lead_headers)
	_style_header_row(ws_leads, 1, len(lead_headers))
	for row in data["detailed_leads"]:
		ws_leads.append([
			row["name"],
			row["lead_name"],
			row["lead_date"],
			row["sales_rep"],
			row["sales_staff_category"],
			row["lead_type"],
			row["product"],
			row["segment"],
			row["lead_status"],
			row["stage"],
			row["estimated_value"],
			row["confirmed_value"],
			row["invoiced_value"],
		])

	output = io.BytesIO()
	wb.save(output)
	output.seek(0)

	frappe.response["filename"] = f"chairman_crm_dashboard_{now_datetime().strftime('%Y%m%d_%H%M%S')}.xlsx"
	frappe.response["filecontent"] = output.getvalue()
	frappe.response["type"] = "binary"
