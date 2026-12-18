import csv
import io
from datetime import datetime

import frappe
from frappe.core.doctype.data_import.data_import import start_import


WORKBOOK_ROWS = [
	("MIS-001", "02-Sep-2026", "03-Sep-2026", "MIS", "Milinda", "Mr Jayasinghe", "01 Demo Lane, Sample District", "crm-demo-001@example.com", "07X XXX 0001", "Demo Project 001", "Demo Architecture Studio 01", "Demo Architect 01", "Demo Contractor 01", "Demo Project Manager 01", "07X XXX 1001", "Granite", "Granite options for review", "Inquiry", "Not Invoiced", "DEMO-CUST-001", "Open", "Still Structural Stage and they will inform if they required. Proposed Marble, Granite and Jaquar | Estimated close in source: 6 Months | Source: Sheet1, row 26", "11-Sep-2026", "Confirm requirements", "Mid Stage", "04-Sep-2026", "25-Sep-2026", "09-Oct-2026", "275000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("MIS-002", "03-Sep-2026", "04-Sep-2026", "MIS", "Omar", "Demo Customer 002", "02 Demo Lane, Sample District", "crm-demo-002@example.com", "07X XXX 0002", "Demo Project 002", "Demo Architecture Studio 02", "Demo Architect 02", "Demo Contractor 02", "Demo Project Manager 02", "07X XXX 1002", "Mosaics", "Mosaics options for review", "Quotation", "Not Invoiced", "DEMO-CUST-002", "Open", "Couldn't find location | Estimated close in source: 6 Months | Source: Sheet1, row 28", "14-Sep-2026", "Follow up on quotation", "Mid Stage", "07-Sep-2026", "28-Sep-2026", "12-Oct-2026", "310000.00", "LKR", "DEMO-QTN-002", "R0", "07-Sep-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("MIS-003", "04-Sep-2026", "05-Sep-2026", "MIS", "Nithira", "Demo Customer 003", "03 Demo Lane, Sample District", "crm-demo-003@example.com", "07X XXX 0003", "Demo Project 003", "Demo Architecture Studio 03", "Demo Architect 03", "Demo Contractor 03", "Demo Project Manager 03", "07X XXX 1003", "Jaquar Bathware", "Jaquar Bathware options for review", "Sample Submission", "Not Invoiced", "DEMO-CUST-003", "Open", "Contacted, Requirements are still Pending | Estimated close in source: 12 Months | Source: Sheet1, row 32", "15-Sep-2026", "Check sample approval", "Foundation Stage", "08-Sep-2026", "29-Sep-2026", "13-Oct-2026", "345000.00", "LKR", "DEMO-QTN-003", "R0", "08-Sep-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("MIS-004", "05-Sep-2026", "06-Sep-2026", "MIS", "Safeena", "Demo Customer 004", "04 Demo Lane, Sample District", "crm-demo-004@example.com", "07X XXX 0004", "Demo Project 004", "Demo Architecture Studio 04", "Demo Architect 04", "Demo Contractor 04", "Demo Project Manager 04", "07X XXX 1004", "Tiles", "Tiles options for review", "Negotiation", "Not Invoiced", "DEMO-CUST-004", "Open", "Estimated close in source: 24 Months | Source: Sheet1, row 31", "16-Sep-2026", "Review revised offer", "Construction about to begin, Test Piling done", "09-Sep-2026", "30-Sep-2026", "14-Oct-2026", "380000.00", "LKR", "DEMO-QTN-004", "R0", "09-Sep-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("MIS-005", "06-Sep-2026", "07-Sep-2026", "MIS", "Shiham", "Blue Ocean Group of Companies | No 9A De Fonseka place, Colombo 04 | 112582582 | 777546546 | info@blueocena.lk | www.blueoceangroup.lk", "05 Demo Lane, Sample District", "crm-demo-005@example.com", "07X XXX 0005", "Demo Project 005", "Demo Architecture Studio 05", "Demo Architect 05", "Demo Contractor 05", "Demo Project Manager 05", "07X XXX 1005", "Granite", "Granite options for review", "Confirmation", "Not Invoiced", "DEMO-CUST-005", "Open", "Blue Oceans thes Items directly under their importation | Estimated close in source: 24 Months | Source: Sheet1, row 23", "27-Sep-2026", "Confirm order details", "Mid Stage", "20-Sep-2026", "11-Oct-2026", "25-Oct-2026", "415000.00", "LKR", "DEMO-QTN-005", "R0", "10-Sep-2026", "20-Sep-2026", "DEMO-SO-005", "394250.00", "N/A", "0.00", "N/A", "N/A"),
	("LID-2026-0119", "10-Jul-2026", "11-Jul-2026", "Walkings", "Rohan", "Mr Diniru Abeysuriya", "06 Demo Lane, Sample District", "crm-demo-006@example.com", "07X XXX 0006", "Demo Project 006", "Demo Architecture Studio 06", "Demo Architect 06", "Demo Contractor 06", "Demo Project Manager 06", "07X XXX 1006", "Tiles", "Tiles", "Won", "Fully Invoiced", "DEMO-CUST-006", "Won", "Source stage: OCN Created | Source: LEAD INBOX, row 120", "N/A", "No further sales follow-up", "Planning", "01-Aug-2026", "01-Aug-2026", "05-Sep-2026", "107000.00", "LKR", "DEMO-QTN-006", "R0", "14-Jul-2026", "24-Jul-2026", "DEMO-SO-006", "101650.00", "Aug 2026", "101650.00", "N/A", "N/A"),
	("LID-2026-0060", "23-Jun-2026", "24-Jun-2026", "Walkings", "Shiham", "Mr.Rafees", "07 Demo Lane, Sample District", "crm-demo-007@example.com", "07X XXX 0007", "Demo Project 007", "Demo Architecture Studio 07", "Demo Architect 07", "Demo Contractor 07", "Demo Project Manager 07", "07X XXX 1007", "Jaquar Bathware", "Jaquar", "Inquiry", "Not Invoiced", "DEMO-CUST-007", "Open", "Source stage: First Inquary | Source outcome: On Hold | Source: LEAD INBOX, row 61", "02-Jul-2026", "Confirm requirements", "Structuring", "25-Jun-2026", "16-Jul-2026", "30-Jul-2026", "119000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("LID-2026-0138", "03-Aug-2026", "04-Aug-2026", "Walkings", "Safeena", "Mr.Lahiru", "08 Demo Lane, Sample District", "crm-demo-008@example.com", "07X XXX 0008", "Demo Project 008", "Demo Architecture Studio 08", "Demo Architect 08", "Demo Contractor 08", "Demo Project Manager 08", "07X XXX 1008", "Jaquar Bathware", "Jaquar", "Won", "Fully Invoiced", "DEMO-CUST-008", "Won", "Source stage: Shworoom Visited | Source: LEAD INBOX, row 139", "N/A", "No further sales follow-up", "Finishing", "25-Aug-2026", "25-Aug-2026", "29-Sep-2026", "131000.00", "LKR", "DEMO-QTN-008", "R0", "07-Aug-2026", "17-Aug-2026", "DEMO-SO-008", "124450.00", "Aug 2026", "124450.00", "N/A", "N/A"),
	("LID-2026-0133", "21-Jul-2026", "22-Jul-2026", "Walkings", "Prakash", "ARCH.SUMITH", "09 Demo Lane, Sample District", "crm-demo-009@example.com", "07X XXX 0009", "Demo Project 009", "Demo Architecture Studio 09", "Demo Architect 09", "Demo Contractor 09", "Demo Project Manager 09", "07X XXX 1009", "Tiles", "Tiles", "Inquiry", "Not Invoiced", "DEMO-CUST-009", "Open", "Source stage: New Inquary | Source outcome: On Hold | Source: LEAD INBOX, row 134", "30-Jul-2026", "Confirm requirements", "Planning", "23-Jul-2026", "13-Aug-2026", "27-Aug-2026", "143000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("LID-2026-0128", "15-Jul-2026", "16-Jul-2026", "Walkings", "Rohan", "Mr Goutham Kamalanathan", "10 Demo Lane, Sample District", "crm-demo-010@example.com", "07X XXX 0010", "Demo Project 010", "Demo Architecture Studio 10", "Demo Architect 10", "Demo Contractor 10", "Demo Project Manager 10", "07X XXX 1010", "Granite", "Marble & Granite", "Inquiry", "Not Invoiced", "DEMO-CUST-010", "Open", "Source stage: Shworoom Visited | Source: LEAD INBOX, row 129", "24-Jul-2026", "Confirm requirements", "Structuring", "17-Jul-2026", "07-Aug-2026", "21-Aug-2026", "155000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("SM-001", "26-Aug-2026", "27-Aug-2026", "Social Media", "Milinda", "Senadeera Ranawarana", "11 Demo Lane, Sample District", "crm-demo-011@example.com", "07X XXX 0011", "Demo Project 011", "Demo Architecture Studio 11", "Demo Architect 11", "Demo Contractor 11", "Demo Project Manager 11", "07X XXX 1011", "Jaquar Bathware", "Bathroom Fittings", "Inquiry", "Not Invoiced", "DEMO-CUST-011", "Open", "Planning: Renovation/Refurbishment | Planned start: 3-6_Months | Source: All, row 3", "04-Sep-2026", "Confirm requirements", "Finishing", "28-Aug-2026", "18-Sep-2026", "02-Oct-2026", "167000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("SM-002", "26-Aug-2026", "27-Aug-2026", "Social Media", "Nithira", "Ghaffar Ghouse", "12 Demo Lane, Sample District", "crm-demo-012@example.com", "07X XXX 0012", "Demo Project 012", "Demo Architecture Studio 12", "Demo Architect 12", "Demo Contractor 12", "Demo Project Manager 12", "07X XXX 1012", "Tiles", "Tiles", "Inquiry", "Not Invoiced", "DEMO-CUST-012", "Open", "Planning: New_Construction | Planned start: Immediately | Source: All, row 7", "04-Sep-2026", "Confirm requirements", "Planning", "28-Aug-2026", "18-Sep-2026", "02-Oct-2026", "179000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("SM-003", "27-Aug-2026", "28-Aug-2026", "Social Media", "Omar", "Faseel Mohamed", "13 Demo Lane, Sample District", "crm-demo-013@example.com", "07X XXX 0013", "Demo Project 013", "Demo Architecture Studio 13", "Demo Architect 13", "Demo Contractor 13", "Demo Project Manager 13", "07X XXX 1013", "Tiles", "Tiles", "Inquiry", "Not Invoiced", "DEMO-CUST-013", "Open", "Planning: New_Construction | Planned start: Within_1-3_Months | Source: All, row 11", "05-Sep-2026", "Confirm requirements", "Structuring", "29-Aug-2026", "19-Sep-2026", "03-Oct-2026", "191000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("SM-004", "26-Aug-2026", "27-Aug-2026", "Social Media", "Prakash", "Vinod Lalvani", "14 Demo Lane, Sample District", "crm-demo-014@example.com", "07X XXX 0014", "Demo Project 014", "Demo Architecture Studio 14", "Demo Architect 14", "Demo Contractor 14", "Demo Project Manager 14", "07X XXX 1014", "Jaquar Bathware", "Water Heaters", "Inquiry", "Not Invoiced", "DEMO-CUST-014", "Open", "Planning: Interior_Upgrade_Only | Planned start: Within_1-3_Months | Source: All, row 15", "04-Sep-2026", "Confirm requirements", "Finishing", "28-Aug-2026", "18-Sep-2026", "02-Oct-2026", "203000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("SM-005", "26-Aug-2026", "27-Aug-2026", "Social Media", "Rohan", "Sarath Ekanayake", "15 Demo Lane, Sample District", "crm-demo-015@example.com", "07X XXX 0015", "Demo Project 015", "Demo Architecture Studio 15", "Demo Architect 15", "Demo Contractor 15", "Demo Project Manager 15", "07X XXX 1015", "Jaquar Bathware", "Bathroom Fittings", "Inquiry", "Not Invoiced", "DEMO-CUST-015", "Open", "Planning: Renovation/Refurbishment | Planned start: 3-6_Months | Source: All, row 21", "04-Sep-2026", "Confirm requirements", "Planning", "28-Aug-2026", "18-Sep-2026", "02-Oct-2026", "215000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("PR-001", "23-Jun-2025", "24-Jun-2025", "Project List", "Safeena", "Cesl Battaramulla", "16 Demo Lane, Sample District", "crm-demo-016@example.com", "07X XXX 0016", "Demo Project 016", "Demo Architecture Studio 16", "Demo Architect 16", "Demo Contractor 16", "Demo Project Manager 16", "07X XXX 1016", "Jaquar Bathware", "BathWare", "Sample Submission", "Not Invoiced", "DEMO-CUST-016", "Open", "Source: Project Tracking & Updates, row 6", "02-Nov-2025", "Check sample approval", "Structuring", "26-Oct-2025", "30-Jul-2026", "30-Sep-2025", "2500000.00", "LKR", "DEMO-QTN-016", "R0", "26-Oct-2025", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("PR-002", "07-Sep-2026", "08-Sep-2026", "Project List", "Shiham", "Maga Engineering", "17 Demo Lane, Sample District", "crm-demo-017@example.com", "07X XXX 0017", "Demo Project 017", "Demo Architecture Studio 17", "Demo Architect 17", "Demo Contractor 17", "Demo Project Manager 17", "07X XXX 1017", "Tiles", "Tiles", "Quotation", "Not Invoiced", "DEMO-CUST-017", "Open", "Pending | Source: Project Tracking & Updates, row 17", "16-Sep-2026", "Follow up on quotation", "Finishing", "09-Sep-2026", "30-Sep-2026", "14-Oct-2026", "33243343.72", "LKR", "DEMO-QTN-017", "R0", "13-Jul-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("PR-003", "15-Feb-2025", "16-Feb-2025", "Project List", "Prakash", "ARCHI,MS,Ruchi", "18 Demo Lane, Sample District", "crm-demo-018@example.com", "07X XXX 0018", "Demo Project 018", "Demo Architecture Studio 18", "Demo Architect 18", "Demo Contractor 18", "Demo Project Manager 18", "07X XXX 1018", "Jaquar Bathware", "Jaquar", "Sample Submission", "Not Invoiced", "DEMO-CUST-018", "Open", "Source: Project Tracking & Updates, row 26", "30-Jun-2026", "Check sample approval", "Planning", "23-Jun-2026", "15-Jun-2025", "08-Aug-2026", "5393683.00", "LKR", "DEMO-QTN-018", "R0", "23-Jun-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("PR-004", "26-Jun-2026", "27-Jun-2026", "Project List", "Milinda", "Ranna White Hotel", "19 Demo Lane, Sample District", "crm-demo-019@example.com", "07X XXX 0019", "Demo Project 019", "Demo Architecture Studio 19", "Demo Architect 19", "Demo Contractor 19", "Demo Project Manager 19", "07X XXX 1019", "Installation", "Supply and Installation", "Negotiation", "Not Invoiced", "DEMO-CUST-019", "Open", "Will be added some other works of their Project | Goods on site: First Week of August | Quotation: 1st Quo- 3rd July and 2nd Quo- 10th July | Source: Project Tracking & Updates, row 43", "07-Jul-2026", "Review revised offer", "Structuring", "30-Jun-2026", "31-Jul-2026", "04-Aug-2026", "3000000.00", "LKR", "DEMO-QTN-019", "R0", "30-Jun-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("PR-005", "07-Jun-2026", "08-Jun-2026", "Project List", "Omar", "Mr Senevirathne - Head Mason", "20 Demo Lane, Sample District", "crm-demo-020@example.com", "07X XXX 0020", "Demo Project 020", "Demo Architecture Studio 20", "Demo Architect 20", "Demo Contractor 20", "Demo Project Manager 20", "07X XXX 1020", "Tiles", "2x2 Tiles 1200 SQF x 3 floors", "Inquiry", "Not Invoiced", "DEMO-CUST-020", "Open", "Owners Contact information to be shared by mason. Only Tile opportunity, Sanitaryware chosen from Rocell. | Estimated sale: November | Source: Project Tracking & Updates, row 63", "16-Jun-2026", "Confirm requirements", "Finishing", "09-Jun-2026", "30-Jun-2026", "14-Jul-2026", "2574000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("JQ-001", "22-Sep-2026", "23-Sep-2026", "Jaquar Leads", "Hiran", "tharindu jayasuriya", "21 Demo Lane, Sample District", "crm-demo-021@example.com", "07X XXX 0021", "Demo Project 021", "Demo Architecture Studio 21", "Demo Architect 21", "Demo Contractor 21", "Demo Project Manager 21", "07X XXX 1021", "Jaquar Bathware", "Grab bar", "Lost", "Not Invoiced", "DEMO-CUST-021", "Lost", "Source: Sheet1, row 2", "N/A", "No further sales follow-up", "Planning", "14-Oct-2026", "14-Oct-2026", "18-Nov-2026", "287000.00", "LKR", "DEMO-QTN-021", "R0", "26-Sep-2026", "N/A", "N/A", "0.00", "Oct 2026", "0.00", "Budget exceeded", "Demo Competitor"),
	("JQ-002", "23-Sep-2026", "24-Sep-2026", "Jaquar Leads", "Safeena", "DEMAQ International (Pvt) Ltd Mr. Tharindu Lakmal", "22 Demo Lane, Sample District", "crm-demo-022@example.com", "07X XXX 0022", "Construction of Proposed Orion City Phase 2 Development", "Demo Architecture Studio 22", "Demo Architect 22", "Demo Contractor 22", "Demo Project Manager 22", "07X XXX 1022", "Jaquar Bathware", "Sanitary fittings", "Inquiry", "Not Invoiced", "DEMO-CUST-022", "Open", "Source: Sheet1, row 3", "02-Oct-2026", "Confirm requirements", "Structuring", "25-Sep-2026", "16-Oct-2026", "30-Oct-2026", "299000.00", "LKR", "N/A", "N/A", "N/A", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("JQ-003", "24-Sep-2026", "25-Sep-2026", "Jaquar Leads", "Prakash", "Demetrius Silva", "23 Demo Lane, Sample District", "crm-demo-023@example.com", "07X XXX 0023", "Demo Project 023", "Demo Architecture Studio 23", "Demo Architect 23", "Demo Contractor 23", "Demo Project Manager 23", "07X XXX 1023", "Jaquar Bathware", "Sauna", "Quotation", "Not Invoiced", "DEMO-CUST-023", "Open", "Source: Sheet1, row 4", "05-Oct-2026", "Follow up on quotation", "Finishing", "28-Sep-2026", "19-Oct-2026", "02-Nov-2026", "311000.00", "LKR", "DEMO-QTN-023", "R0", "28-Sep-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("JQ-004", "25-Sep-2026", "26-Sep-2026", "Jaquar Leads", "Akalanka", "Naveen Dissanayake", "24 Demo Lane, Sample District", "crm-demo-024@example.com", "07X XXX 0024", "Demo Project 024", "Demo Architecture Studio 24", "Demo Architect 24", "Demo Contractor 24", "Demo Project Manager 24", "07X XXX 1024", "Jaquar Bathware", "Spa", "Sample Submission", "Not Invoiced", "DEMO-CUST-024", "Open", "Source: Sheet1, row 5", "06-Oct-2026", "Check sample approval", "Planning", "29-Sep-2026", "20-Oct-2026", "03-Nov-2026", "323000.00", "LKR", "DEMO-QTN-024", "R0", "29-Sep-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
	("JQ-005", "26-Sep-2026", "27-Sep-2026", "Jaquar Leads", "Akalanka", "Dino", "25 Demo Lane, Sample District", "crm-demo-025@example.com", "07X XXX 0025", "Demo Project 025", "Demo Architecture Studio 25", "Demo Architect 25", "Demo Contractor 25", "Demo Project Manager 25", "07X XXX 1025", "Jaquar Bathware", "Water heaters", "Negotiation", "Not Invoiced", "DEMO-CUST-025", "Open", "Source: Sheet1, row 6", "07-Oct-2026", "Review revised offer", "Structuring", "30-Sep-2026", "21-Oct-2026", "04-Nov-2026", "335000.00", "LKR", "DEMO-QTN-025", "R0", "30-Sep-2026", "N/A", "N/A", "0.00", "N/A", "0.00", "N/A", "N/A"),
]


def _parse_date(val):
	if not val or val == "N/A":
		return ""
	return datetime.strptime(val.strip(), "%d-%b-%Y").strftime("%Y-%m-%d")


def _clean(val):
	return "" if not val or val == "N/A" else val.strip()


def _map_status(won_lost):
	if won_lost == "Won":
		return "Converted"
	if won_lost == "Lost":
		return "Do Not Contact"
	return "Open"


def _ensure_lead_sources():
	for src in ("MIS", "Walkings", "Social Media", "Project List", "Jaquar Leads"):
		if not frappe.db.exists("UTM Source", src):
			frappe.get_doc({"doctype": "UTM Source", "name": src}).insert(ignore_permissions=True)


def run_data_import():
	_ensure_lead_sources()

	headers = [
		"Workbook Lead ID",
		"Inquiry Date",
		"Inquiry Assign Date",
		"Source",
		"Sales Rep",
		"First Name",
		"Address",
		"Email",
		"Mobile No",
		"Project Name",
		"Architect's Company",
		"Project Architect",
		"Contractor",
		"Project Manager",
		"Project Manager's Mobile",
		"Product Category",
		"Product / Requirement",
		"Current Stage",
		"Invoicing Level",
		"Customer Code",
		"Status",
		"Won / Lost",
		"Remarks",
		"Next Follow-up Date",
		"Next Action",
		"Construction Stage",
		"Last Updated Date",
		"Expected Closing Month",
		"Required On Site Date",
		"Estimated Open Value",
		"Workbook Currency",
		"Quotation No.",
		"Quotation Revision",
		"Quotation Sent Date",
		"Confirmation Date",
		"OCN / Sales Order No.",
		"Confirmed OCN Value",
		"Project Closing Month",
		"Total Invoiced Value",
		"Loss Reason",
		"Competitor",
	]

	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow(headers)

	for row in WORKBOOK_ROWS:
		(
			lead_id, inq_date, assign_date, lead_type, sales_rep, cust_company, address, email, mobile,
			proj_name, arch_co, proj_arch, contractor, proj_mgr, proj_mgr_mob, prod_cat, prod_req,
			stage, inv_lvl, cust_code, won_lost, remarks, next_fu, next_act, const_stage,
			last_upd, exp_close, req_site, est_val, curr, qtn_no, qtn_rev, qtn_sent, conf_date,
			ocn_no, conf_val, close_month, inv_val, loss_reason, competitor,
		) = row

		writer.writerow([
			lead_id,
			_parse_date(inq_date),
			_parse_date(assign_date),
			lead_type,
			sales_rep,
			cust_company[:140],
			address,
			email,
			mobile.replace("X", "0"),
			proj_name,
			arch_co,
			proj_arch,
			contractor,
			proj_mgr,
			proj_mgr_mob,
			prod_cat,
			prod_req,
			stage,
			inv_lvl,
			cust_code,
			_map_status(won_lost),
			won_lost,
			remarks,
			_parse_date(next_fu),
			next_act,
			const_stage,
			_parse_date(last_upd),
			_parse_date(exp_close),
			_parse_date(req_site),
			est_val,
			curr,
			_clean(qtn_no),
			_clean(qtn_rev),
			_parse_date(qtn_sent),
			_parse_date(conf_date),
			_clean(ocn_no),
			conf_val,
			_clean(close_month),
			inv_val,
			_clean(loss_reason),
			_clean(competitor),
		])

	di = frappe.get_doc({
		"doctype": "Data Import",
		"reference_doctype": "Lead",
		"import_type": "Insert New Records",
		"mute_emails": 1,
	}).insert(ignore_permissions=True)

	file_doc = frappe.get_doc({
		"doctype": "File",
		"file_name": "chairman_crm_25_leads.csv",
		"attached_to_doctype": "Data Import",
		"attached_to_name": di.name,
		"content": buf.getvalue().encode("utf-8"),
		"is_private": 1,
	}).insert(ignore_permissions=True)

	di.db_set("import_file", file_doc.file_url)
	frappe.db.commit()

	start_import(di.name)
	di.reload()
	return {"data_import": di.name, "status": di.status, "lead_count": frappe.db.count("Lead")}
