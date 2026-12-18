import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


PRODUCT_CATEGORIES = [
	"Jaquar Bathware",
	"Tiles",
	"Granite",
	"Mosaics",
	"Installation",
]


def _build_crm_fields(insert_after):
	return [
		# 1. Classification
		{"fieldname": "custom_classification_section", "label": "Classification", "fieldtype": "Section Break", "insert_after": insert_after},
		{"fieldname": "custom_lead_type", "label": "Lead Type", "fieldtype": "Select", "options": "\nMIS\nJaquar\nWalking\nSocial Media\nProject List\nTender", "insert_after": "custom_classification_section"},
		{"fieldname": "custom_product_category", "label": "Product Category", "fieldtype": "Link", "options": "CRM Product Category", "insert_after": "custom_lead_type"},
		{"fieldname": "custom_segment", "label": "Segment", "fieldtype": "Select", "options": "\nProject\nShowroom / walk-in\nUnclassified", "insert_after": "custom_product_category"},
		{"fieldname": "custom_classification_col", "label": "", "fieldtype": "Column Break", "insert_after": "custom_segment"},
		{"fieldname": "custom_current_stage", "label": "Current Stage", "fieldtype": "Select", "options": "\nInquiry\nQuotation\nSample Submission\nNegotiation\nConfirmation\nInvoicing\nWon\nLost", "insert_after": "custom_classification_col"},
		{"fieldname": "custom_invoicing_level", "label": "Invoicing Level", "fieldtype": "Select", "options": "\nNot Invoiced\nPartly Invoiced\nFully Invoiced", "insert_after": "custom_current_stage"},
		{"fieldname": "custom_won_lost", "label": "Won / Lost", "fieldtype": "Select", "options": "\nOpen\nWon\nLost", "insert_after": "custom_invoicing_level"},
		# 2. Values
		{"fieldname": "custom_values_section", "label": "Values", "fieldtype": "Section Break", "insert_after": "custom_won_lost"},
		{"fieldname": "custom_estimated_open_value", "label": "Estimated Open Value", "fieldtype": "Currency", "options": "custom_currency", "insert_after": "custom_values_section"},
		{"fieldname": "custom_confirmed_ocn_value", "label": "Confirmed OCN Value", "fieldtype": "Currency", "options": "custom_currency", "insert_after": "custom_estimated_open_value"},
		{"fieldname": "custom_values_col", "label": "", "fieldtype": "Column Break", "insert_after": "custom_confirmed_ocn_value"},
		{"fieldname": "custom_total_invoiced_value", "label": "Total Invoiced Value", "fieldtype": "Currency", "options": "custom_currency", "insert_after": "custom_values_col"},
		{"fieldname": "custom_currency", "label": "Currency", "fieldtype": "Link", "options": "Currency", "default": "LKR", "insert_after": "custom_total_invoiced_value"},
		# 3. Project Contacts
		{"fieldname": "custom_project_contacts_section", "label": "Project Contacts", "fieldtype": "Section Break", "insert_after": "custom_currency", "collapsible": 1},
		{"fieldname": "custom_project_name", "label": "Project Name", "fieldtype": "Data", "insert_after": "custom_project_contacts_section"},
		{"fieldname": "custom_architects_company", "label": "Architect's Company", "fieldtype": "Data", "insert_after": "custom_project_name"},
		{"fieldname": "custom_project_architect", "label": "Project Architect", "fieldtype": "Data", "insert_after": "custom_architects_company"},
		{"fieldname": "custom_project_contacts_col", "label": "", "fieldtype": "Column Break", "insert_after": "custom_project_architect"},
		{"fieldname": "custom_contractor", "label": "Contractor", "fieldtype": "Data", "insert_after": "custom_project_contacts_col"},
		{"fieldname": "custom_project_manager", "label": "Project Manager", "fieldtype": "Data", "insert_after": "custom_contractor"},
		{"fieldname": "custom_project_managers_mobile", "label": "Project Manager's Mobile", "fieldtype": "Data", "insert_after": "custom_project_manager"},
		# 4. Quotation and Follow-up
		{"fieldname": "custom_quotation_followup_section", "label": "Quotation and Follow-up", "fieldtype": "Section Break", "insert_after": "custom_project_managers_mobile", "collapsible": 1},
		{"fieldname": "custom_quotation_no", "label": "Quotation No.", "fieldtype": "Data", "insert_after": "custom_quotation_followup_section"},
		{"fieldname": "custom_quotation_revision", "label": "Quotation Revision", "fieldtype": "Data", "insert_after": "custom_quotation_no"},
		{"fieldname": "custom_inquiry_date", "label": "Inquiry Date", "fieldtype": "Date", "insert_after": "custom_quotation_revision"},
		{"fieldname": "custom_inquiry_assign_date", "label": "Inquiry Assign Date", "fieldtype": "Date", "insert_after": "custom_inquiry_date"},
		{"fieldname": "custom_quotation_sent_date", "label": "Quotation Sent Date", "fieldtype": "Date", "insert_after": "custom_inquiry_assign_date"},
		{"fieldname": "custom_confirmation_date", "label": "Confirmation Date", "fieldtype": "Date", "insert_after": "custom_quotation_sent_date"},
		{"fieldname": "custom_quotation_followup_col", "label": "", "fieldtype": "Column Break", "insert_after": "custom_confirmation_date"},
		{"fieldname": "custom_next_followup_date", "label": "Next Follow-up Date", "fieldtype": "Date", "insert_after": "custom_quotation_followup_col"},
		{"fieldname": "custom_last_updated_date", "label": "Last Updated Date", "fieldtype": "Date", "insert_after": "custom_next_followup_date"},
		{"fieldname": "custom_expected_closing_month", "label": "Expected Closing Month", "fieldtype": "Date", "insert_after": "custom_last_updated_date"},
		{"fieldname": "custom_required_on_site_date", "label": "Required On Site Date", "fieldtype": "Date", "insert_after": "custom_expected_closing_month"},
		{"fieldname": "custom_next_action", "label": "Next Action", "fieldtype": "Data", "insert_after": "custom_required_on_site_date"},
		{"fieldname": "custom_loss_reason", "label": "Loss Reason", "fieldtype": "Data", "insert_after": "custom_next_action"},
		{"fieldname": "custom_competitor", "label": "Competitor", "fieldtype": "Data", "insert_after": "custom_loss_reason"},
	]


LEAD_EXTRA_FIELDS = [
	{"fieldname": "custom_crm_workbook_section", "label": "Workbook Metadata", "fieldtype": "Section Break", "insert_after": "custom_competitor", "collapsible": 1},
	{"fieldname": "custom_workbook_lead_id", "label": "Workbook Lead ID", "fieldtype": "Data", "insert_after": "custom_crm_workbook_section", "unique": 1},
	{"fieldname": "custom_sales_rep", "label": "Sales Rep", "fieldtype": "Data", "insert_after": "custom_workbook_lead_id"},
	{"fieldname": "custom_sales_staff_category", "label": "Sales Staff Category", "fieldtype": "Data", "insert_after": "custom_sales_rep"},
	{"fieldname": "custom_product_requirement", "label": "Product / Requirement", "fieldtype": "Data", "insert_after": "custom_sales_staff_category"},
	{"fieldname": "custom_customer_code", "label": "Customer Code", "fieldtype": "Data", "insert_after": "custom_product_requirement"},
	{"fieldname": "custom_construction_stage", "label": "Construction Stage", "fieldtype": "Data", "insert_after": "custom_customer_code"},
	{"fieldname": "custom_ocn_sales_order_no", "label": "OCN / Sales Order No.", "fieldtype": "Data", "insert_after": "custom_construction_stage"},
	{"fieldname": "custom_project_closing_month", "label": "Project Closing Month", "fieldtype": "Data", "insert_after": "custom_ocn_sales_order_no"},
	{"fieldname": "custom_address", "label": "Address", "fieldtype": "Small Text", "insert_after": "custom_project_closing_month"},
	{"fieldname": "custom_remarks", "label": "Remarks", "fieldtype": "Small Text", "insert_after": "custom_address"},
]


LEAD_CUSTOM_FIELDS = {
	"Sales Person": [
		{
			"fieldname": "custom_sales_staff_category",
			"label": "Sales Staff Category",
			"fieldtype": "Select",
			"options": "\nProject Sales Staff\nShowroom Staff\nFreelance Staff",
			"insert_after": "sales_person_name",
		},
	],
	"Lead": _build_crm_fields("annual_revenue") + LEAD_EXTRA_FIELDS,
	"Opportunity": _build_crm_fields("opportunity_amount"),
}


def setup_product_categories():
	if not frappe.db.exists("DocType", "CRM Product Category"):
		return
	for cat in PRODUCT_CATEGORIES:
		if not frappe.db.exists("CRM Product Category", cat):
			frappe.get_doc({"doctype": "CRM Product Category", "product_category_name": cat}).insert(
				ignore_permissions=True
			)


def setup_crm_workspace_shortcuts():
	"""Place Chairman's CRM Dashboard & Product Category inside ERPNext's CRM Sidebar and Workspace."""
	if frappe.db.exists("Sidebar", "CRM"):
		sb = frappe.get_doc("Sidebar", "CRM")
		existing_links = {item.link_to for item in sb.items if item.link_to}
		sb_changed = False

		if "chairman-crm-dashboard" not in existing_links:
			sb.append(
				"items",
				{
					"label": "Chairman's CRM Dashboard",
					"type": "Link",
					"link_type": "Page",
					"link_to": "chairman-crm-dashboard",
					"icon": "chart",
					"idx": 2,
				},
			)
			sb_changed = True

		if "CRM Product Category" not in existing_links:
			sb.append(
				"items",
				{
					"label": "CRM Product Category",
					"type": "Link",
					"link_type": "DocType",
					"link_to": "CRM Product Category",
					"icon": "tag",
				},
			)
			sb_changed = True

		if sb_changed:
			sb.save(ignore_permissions=True)

	if not frappe.db.exists("Workspace", "CRM"):
		return

	import json

	ws = frappe.get_doc("Workspace", "CRM")
	existing_links = {s.link_to for s in ws.shortcuts}
	changed = False

	if "chairman-crm-dashboard" not in existing_links:
		ws.append(
			"shortcuts",
			{
				"label": "Chairman's CRM Dashboard",
				"type": "Page",
				"link_to": "chairman-crm-dashboard",
				"color": "Teal",
			},
		)
		changed = True

	if "CRM Product Category" not in existing_links:
		ws.append(
			"shortcuts",
			{
				"label": "CRM Product Category",
				"type": "DocType",
				"link_to": "CRM Product Category",
			},
		)
		changed = True

	if changed:
		content = json.loads(ws.content or "[]")
		existing_ids = {block.get("id") for block in content}
		if "crm_chairman_header" not in existing_ids:
			content.append(
				{
					"id": "crm_chairman_header",
					"type": "header",
					"data": {"text": "<span class=\"h4\"><b>Chairman's CRM Analytics</b></span>", "col": 12},
				}
			)
		if "crm_chairman_dash_sc" not in existing_ids:
			content.append(
				{
					"id": "crm_chairman_dash_sc",
					"type": "shortcut",
					"data": {"shortcut_name": "Chairman's CRM Dashboard", "col": 4},
				}
			)
		if "crm_product_cat_sc" not in existing_ids:
			content.append(
				{
					"id": "crm_product_cat_sc",
					"type": "shortcut",
					"data": {"shortcut_name": "CRM Product Category", "col": 4},
				}
			)
		ws.content = json.dumps(content)
		ws.save(ignore_permissions=True)


def setup_chairman_role():
	if not frappe.db.exists("Role", "Chairman"):
		frappe.get_doc({"doctype": "Role", "role_name": "Chairman", "desk_access": 1}).insert(
			ignore_permissions=True
		)


def setup_lead_custom_fields():
	setup_chairman_role()
	setup_product_categories()
	for dt, fields in LEAD_CUSTOM_FIELDS.items():
		for df in fields:
			cf_name = f"{dt}-{df['fieldname']}"
			old_type = frappe.db.get_value("Custom Field", cf_name, "fieldtype")
			if old_type and old_type != df["fieldtype"]:
				frappe.delete_doc("Custom Field", cf_name, ignore_permissions=True)
	create_custom_fields(LEAD_CUSTOM_FIELDS, update=True)
	setup_crm_workspace_shortcuts()
	frappe.db.commit()
