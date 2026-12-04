# Copyright (c) 2019, Frappe Technologies and contributors
# For license information, please see license.txt


import csv
import io
import json
import math
import os
import re
from datetime import date, datetime

import frappe
import mt940
import openpyxl
from frappe import _
from frappe.core.doctype.data_import.data_import import DataImport
from frappe.core.doctype.data_import.importer import Importer, ImportFile
from frappe.utils import cstr, flt, getdate
from frappe.utils.background_jobs import enqueue
from frappe.utils.file_manager import get_file, save_file
from frappe.utils.xlsxutils import ILLEGAL_CHARACTERS_RE, handle_html
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

INVALID_VALUES = ("", None)
ALLOWED_IMPORT_EXTENSIONS = {".csv", ".xls", ".xlsx", ".txt", ".pdf"}


class BankStatementImport(DataImport):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		bank: DF.Link | None
		bank_account: DF.Link
		company: DF.Link
		custom_delimiters: DF.Check
		delimiter_options: DF.Data | None
		google_sheets_url: DF.Data | None
		import_file: DF.Attach | None
		import_mt940_fromat: DF.Check
		import_type: DF.Literal["", "Insert New Records", "Update Existing Records"]
		mute_emails: DF.Check
		reference_doctype: DF.Link
		show_failed_logs: DF.Check
		status: DF.Literal["Pending", "Success", "Partial Success", "Error"]
		submit_after_import: DF.Check
		template_options: DF.Code | None
		template_warnings: DF.Code | None
		use_csv_sniffer: DF.Check
	# end: auto-generated types

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)

	def validate(self):
		doc_before_save = self.get_doc_before_save()
		if (
			not (self.import_file or self.google_sheets_url)
			or (doc_before_save and doc_before_save.import_file != self.import_file)
			or (doc_before_save and doc_before_save.google_sheets_url != self.google_sheets_url)
		):
			template_options_dict = {}
			column_to_field_map = {}
			if self.bank:
				bank = frappe.get_doc("Bank", self.bank)
				for i in bank.bank_transaction_mapping:
					column_to_field_map[i.file_field] = i.bank_transaction_field
			template_options_dict["column_to_field_map"] = column_to_field_map
			self.template_options = json.dumps(template_options_dict)

			self.template_warnings = ""

		if self.import_file:
			_validate_import_file(self.import_file)
			if not self.import_file.lower().endswith((".txt", ".pdf")):
				self.get_importer()
				self.validate_google_sheets_url()

	def get_preview_from_template(self, import_file=None, google_sheets_url=None):
		target_file = import_file or self.import_file
		if target_file:
			_validate_import_file(target_file)
		preview = super().get_preview_from_template(import_file, google_sheets_url)
		_annotate_statement_preview_warnings(self, preview)
		return preview

	def start_import(self):
		if self.import_file:
			_validate_import_file(self.import_file)
			if not self.bank_account:
				frappe.throw(_("Please select a Bank Account"))

		preview = frappe.get_doc("Bank Statement Import", self.name).get_preview_from_template(
			self.import_file, self.google_sheets_url
		)

		if not self.import_file and self.google_sheets_url and "Bank Account" not in json.dumps(preview["columns"]):
			frappe.throw(_("Please add the Bank Account column"))

		missing_column_errors = _get_missing_mandatory_column_messages(preview.get("columns", []))
		if missing_column_errors:
			frappe.throw(missing_column_errors[0])

		from frappe.utils.background_jobs import is_job_enqueued
		from frappe.utils.scheduler import is_scheduler_inactive

		run_now = frappe.in_test or frappe.conf.developer_mode
		if is_scheduler_inactive() and not run_now:
			frappe.throw(_("Scheduler is inactive. Cannot import data."), title=_("Scheduler Inactive"))

		job_id = f"bank_statement_import::{self.name}"
		if not is_job_enqueued(job_id):
			# nosemgrep: frappe-semgrep-rules.rules.frappe-enqueue-without-after-commit -- user action, nothing written before the enqueue
			enqueue(
				start_import,
				queue="default",
				timeout=6000,
				event="data_import",
				job_id=job_id,
				data_import=self.name,
				bank_account=self.bank_account,
				import_file_path=self.import_file,
				google_sheets_url=self.google_sheets_url,
				bank=self.bank,
				template_options=self.template_options,
				now=run_now,
			)
			return job_id

		return None


def preprocess_mt940_content(content: str) -> str:
	"""Preprocess MT940 content to fix statement number format issues.

	The MT940 standard expects statement numbers to be maximum 5 digits,
	but some banks provide longer statement numbers that cause parsing errors.
	This function truncates statement numbers longer than 5 digits to the last 5 digits.
	"""
	# Fast-path: bail if no :28C: tag exists
	if ":28C:" not in content:
		return content

	# Match :28C: at start of line, capture digits and optional /seq, preserve whitespace
	pattern = re.compile(r"(?m)^(:28C:)(\d{6,})(/\d+)?(\s*)$")

	def replace_statement_number(match):
		prefix = match.group(1)  # ':28C:'
		statement_num = match.group(2)  # The statement number
		sequence_part = match.group(3) or ""  # The sequence part like '/1'
		trailing_space = match.group(4) or ""  # Preserve trailing whitespace

		# If statement number is longer than 5 digits, truncate to last 5 digits
		if len(statement_num) > 5:
			statement_num = statement_num[-5:]

		return prefix + statement_num + sequence_part + trailing_space

	# Apply the replacement
	processed_content = pattern.sub(replace_statement_number, content)
	return processed_content


MT940_CUSTOMER_REFERENCE_MAX_LEN = 16


def get_transaction_reference(txn_data: dict) -> str:
	"""Extract the per-transaction reference from an MT940 :61: tag.

	The mt940 library exposes ``transaction_reference`` from the :20: tag, which is the
	statement-level reference and identical for every transaction in a statement. The
	real per-transaction reference is ``customer_reference`` (with any overflow captured
	into ``extra_details`` when a bank emits a single-line :61: longer than 16 chars).
	"""
	customer_reference = (txn_data.get("customer_reference") or "").strip()

	if len(customer_reference) == MT940_CUSTOMER_REFERENCE_MAX_LEN:
		customer_reference += (txn_data.get("extra_details") or "").strip()

	if customer_reference and customer_reference.upper() != "NONREF":
		return customer_reference

	return (txn_data.get("bank_reference") or "").strip() or (
		txn_data.get("transaction_reference") or ""
	).strip()


@frappe.whitelist(methods=["POST"])
def convert_mt940_to_csv(data_import: str, mt940_file_path: str):
	doc = frappe.get_doc("Bank Statement Import", data_import)
	doc.check_permission("write")

	_file_doc, content = get_file(mt940_file_path)
	if isinstance(content, bytes):
		content = content.decode("utf-8", errors="replace")

	is_mt940 = is_mt940_format(content)
	if not is_mt940:
		frappe.throw(_("The uploaded file does not appear to be in valid MT940 format."))

	if is_mt940 and not doc.import_mt940_fromat:
		frappe.throw(_("MT940 file detected. Please enable 'Import MT940 Format' to proceed."))

	try:
		# Preprocess MT940 content to fix statement number format issues
		processed_content = preprocess_mt940_content(content)
		transactions = mt940.parse(processed_content)
	except Exception as e:
		frappe.throw(_("Failed to parse MT940 format. Error: {0}").format(str(e)))

	if not transactions:
		frappe.throw(_("Parsed file is not in valid MT940 format or contains no transactions."))

	# Use in-memory file buffer instead of writing to temp file
	csv_buffer = io.StringIO()
	writer = csv.writer(csv_buffer)

	headers = ["Date", "Deposit", "Withdrawal", "Description", "Reference Number", "Bank Account", "Currency"]
	writer.writerow(headers)

	for txn in transactions:
		txn_date = getattr(txn, "date", None)
		raw_date = txn.data.get("date", "")

		if txn_date:
			date_str = txn_date.strftime("%Y-%m-%d")
		elif isinstance(raw_date, date | datetime):
			date_str = raw_date.strftime("%Y-%m-%d")
		else:
			date_str = str(raw_date)

		raw_amount = str(txn.data.get("amount", ""))
		parts = raw_amount.strip().split()
		amount_value = float(parts[0]) if parts else 0.0

		deposit = amount_value if amount_value > 0 else ""
		withdrawal = abs(amount_value) if amount_value < 0 else ""
		description = txn.data.get("transaction_details") or txn.data.get("extra_details") or ""
		reference = get_transaction_reference(txn.data)
		currency = txn.data.get("currency", "")

		writer.writerow([date_str, deposit, withdrawal, description, reference, doc.bank_account, currency])

	# Prepare in-memory CSV for upload
	csv_content = csv_buffer.getvalue().encode("utf-8")
	csv_buffer.close()

	filename = f"{frappe.utils.now_datetime().strftime('%Y%m%d%H%M%S')}_converted_mt940.csv"

	# Save to File Manager
	saved_file = save_file(filename, csv_content, doc.doctype, doc.name, is_private=True, df="import_file")

	return saved_file.file_url


def _write_parsed_transactions_csv(doc, transactions: list[dict], suffix: str) -> str:
	"""Serialize parsed statement transactions to a normalized Bank Transaction CSV File."""
	csv_buffer = io.StringIO()
	writer = csv.writer(csv_buffer)

	headers = ["Date", "Deposit", "Withdrawal", "Description", "Reference Number", "Bank Account", "Currency"]
	writer.writerow(headers)

	currency = ""
	if doc.bank_account:
		gl_account = frappe.db.get_value("Bank Account", doc.bank_account, "account")
		if gl_account:
			currency = frappe.db.get_value("Account", gl_account, "account_currency") or ""
	if not currency and doc.company:
		currency = frappe.db.get_value("Company", doc.company, "default_currency") or ""
	if not currency:
		currency = "LKR"

	for txn in transactions:
		txn_date = txn.get("date")
		if txn_date:
			date_str = txn_date.strftime("%Y-%m-%d") if hasattr(txn_date, "strftime") else str(txn_date)
		else:
			date_str = ""

		deposit = txn.get("deposit") or ""
		withdrawal = txn.get("withdrawal") or ""
		description = txn.get("description") or ""
		reference = txn.get("reference_number") or ""

		writer.writerow([date_str, deposit, withdrawal, description, reference, doc.bank_account, currency])

	csv_content = csv_buffer.getvalue().encode("utf-8")
	csv_buffer.close()

	filename = f"{frappe.utils.now_datetime().strftime('%Y%m%d%H%M%S')}_{suffix}.csv"
	saved_file = save_file(filename, csv_content, doc.doctype, doc.name, is_private=True, df="import_file")

	doc.db_set("import_file", saved_file.file_url)
	return saved_file.file_url


def _is_sri_lankan_bank_csv(content: str | bytes) -> bool:
	"""Detect whether a CSV uses Sri Lankan bank statement layout/headers rather than ERPNext's standard template."""
	if isinstance(content, bytes):
		try:
			text = content.decode("utf-8")
		except UnicodeDecodeError:
			text = content.decode("latin-1", errors="replace")
	else:
		text = content or ""

	lines = [line.strip() for line in text.splitlines() if line.strip()]
	if len(lines) < 2:
		return False

	from erpnext.regional.sri_lanka.bank_reconciliation.parser import BankStatementParser

	parser = BankStatementParser()
	header_idx, headers, _bank = parser._detect_csv_header(lines)
	normalized_headers = {h.lower().replace("_", " ").strip() for h in headers}
	if "deposit" in normalized_headers or "withdrawal" in normalized_headers:
		return header_idx > 0

	sl_indicators = {
		"debit",
		"credit",
		"debit amount",
		"credit amount",
		"particulars",
		"narration",
		"txn date",
		"transaction date",
		"value date",
		"cheque no",
		"chq no",
		"cheque number",
	}
	return header_idx > 0 or bool(normalized_headers & sl_indicators)


@frappe.whitelist(methods=["POST"])
def convert_sl_csv_to_csv(data_import: str, csv_file_path: str):
	"""Normalize a Sri Lankan bank CSV statement into ERPNext's standard Bank Transaction CSV format."""
	doc = frappe.get_doc("Bank Statement Import", data_import)
	doc.check_permission("write")

	_file_doc, content = get_file(csv_file_path)
	if not _is_sri_lankan_bank_csv(content):
		return csv_file_path

	from erpnext.regional.sri_lanka.bank_reconciliation.parser import BankStatementParser

	parser = BankStatementParser(bank_name=doc.bank)
	transactions = parser.parse(content, file_type="csv")
	if not transactions:
		return csv_file_path

	return _write_parsed_transactions_csv(doc, transactions, "converted_sl")


@frappe.whitelist(methods=["POST"])
def convert_pdf_to_csv(data_import: str, pdf_file_path: str):
	doc = frappe.get_doc("Bank Statement Import", data_import)
	doc.check_permission("write")

	_file_doc, content = get_file(pdf_file_path)

	from erpnext.regional.sri_lanka.bank_reconciliation.parser import BankStatementParser

	parser = BankStatementParser(bank_name=doc.bank)
	try:
		transactions = parser.parse(content, file_type="pdf")
	except ValueError as e:
		frappe.throw(_("Failed to parse PDF bank statement. Error: {0}").format(str(e)))

	if not transactions:
		frappe.throw(_("No transactions could be parsed from the uploaded PDF bank statement."))

	return _write_parsed_transactions_csv(doc, transactions, "converted_pdf")


@frappe.whitelist()
def get_preview_from_template(
	data_import: str, import_file: str | None = None, google_sheets_url: str | None = None
):
	bsi = frappe.get_doc("Bank Statement Import", data_import)
	bsi.check_permission()
	return bsi.get_preview_from_template(import_file, google_sheets_url)


@frappe.whitelist(methods=["POST"])
def form_start_import(data_import: str):
	bsi = frappe.get_doc("Bank Statement Import", data_import)
	bsi.check_permission("write")
	return bsi.start_import()


@frappe.whitelist()
def download_errored_template(data_import_name: str):
	data_import = frappe.get_doc("Bank Statement Import", data_import_name)
	data_import.check_permission()
	data_import.export_errored_rows()


@frappe.whitelist()
def download_import_log(data_import_name: str):
	bsi = frappe.get_doc("Bank Statement Import", data_import_name)
	bsi.check_permission()
	return bsi.download_import_log()


TEMPLATE_HEADERS = [
	"Date",
	"Deposit",
	"Withdrawal",
	"Description",
	"Reference Number",
	"Bank Account",
	"Currency",
]


@frappe.whitelist()
def download_template(file_type: str = "CSV", bank_statement_import: str | None = None):
	"""Download a blank Bank Transaction CSV or Excel template for Bank Statement Import."""
	if bank_statement_import:
		doc = frappe.get_doc("Bank Statement Import", bank_statement_import)
		doc.check_permission("read")
	else:
		frappe.has_permission("Bank Statement Import", "read", throw=True)

	normalized_type = cstr(file_type or "CSV").strip().lower()

	if normalized_type in ("excel", "xlsx"):
		wb = openpyxl.Workbook(write_only=True)
		ws = wb.create_sheet("Bank Statement Template", 0)
		ws.append(TEMPLATE_HEADERS)
		output = io.BytesIO()
		wb.save(output)
		frappe.response["filename"] = "Bank_Statement_Template.xlsx"
		frappe.response["filecontent"] = output.getvalue()
		frappe.response["type"] = "binary"
		return

	buf = io.StringIO()
	writer = csv.writer(buf)
	writer.writerow(TEMPLATE_HEADERS)
	frappe.response["filename"] = "Bank_Statement_Template.csv"
	frappe.response["filecontent"] = buf.getvalue().encode("utf-8")
	frappe.response["type"] = "binary"


def is_mt940_format(content: str) -> bool:
	"""Check if the content has key MT940 tags"""
	required_tags = [":20:", ":25:", ":28C:", ":61:"]
	return all(tag in content for tag in required_tags)


def parse_data_from_template(raw_data):
	data = []

	for _i, row in enumerate(raw_data):
		if all(v in INVALID_VALUES for v in row):
			# empty row
			continue

		data.append(row)

	return data


def _validate_import_file(import_file_url: str):
	"""Ensure the uploaded statement file has an allowed extension and non-empty content."""
	if not import_file_url:
		return

	clean_path = import_file_url.split("?", 1)[0]
	ext = os.path.splitext(clean_path)[1].lower()
	if ext not in ALLOWED_IMPORT_EXTENSIONS:
		frappe.throw(
			_("Unsupported file type '{0}'. Allowed types: {1}").format(
				ext or _("unknown"), ", ".join(sorted(ALLOWED_IMPORT_EXTENSIONS))
			)
		)

	file_size = frappe.db.get_value("File", {"file_url": import_file_url}, "file_size")
	if file_size == 0:
		frappe.throw(_("The uploaded file is empty."))

	try:
		_file_doc, content = get_file(import_file_url)
	except (OSError, FileNotFoundError):
		frappe.throw(_("The uploaded file is empty or could not be found."))

	if content is None or (isinstance(content, (bytes, bytearray)) and not content.strip()) or (
		isinstance(content, str) and not content.strip()
	):
		frappe.throw(_("The uploaded file is empty."))


def _parse_amount_cell(val):
	"""Parse a statement amount cell, returning (float_value, is_valid)."""
	if val in INVALID_VALUES:
		return 0.0, True
	if isinstance(val, bool):
		return None, False
	if isinstance(val, (int, float)):
		num = float(val)
		return (num, True) if math.isfinite(num) else (None, False)

	cleaned = str(val).strip().replace(",", "")
	if not cleaned:
		return 0.0, True

	try:
		num = float(cleaned)
	except ValueError:
		return None, False

	return (num, True) if math.isfinite(num) else (None, False)


def _parse_date_cell(val) -> str | None:
	"""Try parsing a statement date cell into ISO YYYY-MM-DD; return None if invalid."""
	if val in INVALID_VALUES:
		return None
	if isinstance(val, datetime):
		return val.date().isoformat()
	if isinstance(val, date):
		return val.isoformat()

	text = str(val).strip()
	if not text:
		return None

	for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y"):
		try:
			return datetime.strptime(text, fmt).date().isoformat()
		except ValueError:
			continue

	try:
		return getdate(text).isoformat()
	except Exception:
		return None


def _get_mapped_field_indices(columns: list[dict]) -> dict[str, int]:
	"""Map Bank Transaction fieldnames to column indices from import preview columns."""
	field_indices = {}
	for idx, col in enumerate(columns or []):
		if not isinstance(col, dict):
			continue
		df = col.get("df")
		if isinstance(df, dict) and df.get("fieldname"):
			field_indices[df["fieldname"]] = idx
	return field_indices


def _get_missing_mandatory_column_messages(columns: list[dict]) -> list[str]:
	"""Return validation messages for missing mandatory Bank Transaction columns."""
	mapped = _get_mapped_field_indices(columns)
	missing = []
	if "date" not in mapped:
		missing.append(_("Missing mandatory column: Date"))
	if "deposit" not in mapped and "withdrawal" not in mapped:
		missing.append(_("Missing mandatory amount column: Deposit or Withdrawal"))
	return missing


def _find_existing_bank_transaction(bank_account: str, txn_date: str, deposit: float, withdrawal: float, reference_number: str, description: str):
	"""Return name of an existing submitted Bank Transaction matching these details, if any."""
	if not (bank_account and txn_date):
		return None

	filters = {
		"bank_account": bank_account,
		"docstatus": 1,
		"date": txn_date,
		"deposit": flt(deposit),
		"withdrawal": flt(withdrawal),
	}
	if reference_number:
		filters["reference_number"] = reference_number
	elif description:
		filters["description"] = description
		filters["reference_number"] = ["in", ["", None]]
	else:
		return None

	return frappe.db.get_value("Bank Transaction", filters, "name")


def _annotate_statement_preview_warnings(doc, preview: dict):
	"""Append column-level and row-level bank statement validation warnings to preview."""
	if not isinstance(preview, dict):
		return

	warnings = preview.setdefault("warnings", [])
	columns = preview.get("columns", [])
	for msg in _get_missing_mandatory_column_messages(columns):
		warnings.append({"message": msg})

	field_indices = _get_mapped_field_indices(columns)
	existing_row_fields = {
		(w.get("row"), w.get("field", {}).get("fieldname") if isinstance(w.get("field"), dict) else None)
		for w in warnings
		if isinstance(w, dict) and w.get("row")
	}

	def add_row_warning(row_num, fieldname, label, message):
		if fieldname and (row_num, fieldname) in existing_row_fields:
			return
		warning = {"row": row_num, "message": message}
		if fieldname:
			warning["field"] = {
				"fieldname": fieldname,
				"label": _(label),
				"parent": doc.reference_doctype or "Bank Transaction",
			}
			existing_row_fields.add((row_num, fieldname))
		warnings.append(warning)

	seen_rows = {}
	for idx, row in enumerate(preview.get("data", []), start=1):
		if not isinstance(row, list | tuple):
			continue
		row_num = row[0] if len(row) > 0 and row[0] not in INVALID_VALUES else idx

		def cell(fieldname):
			col_idx = field_indices.get(fieldname)
			return row[col_idx] if col_idx is not None and col_idx < len(row) else None

		parsed_date = None
		if "date" in field_indices:
			raw_date = cell("date")
			if raw_date in INVALID_VALUES or (isinstance(raw_date, str) and not raw_date.strip()):
				add_row_warning(row_num, "date", "Date", _("Date is missing"))
			else:
				parsed_date = _parse_date_cell(raw_date)
				if not parsed_date:
					add_row_warning(row_num, "date", "Date", _("Invalid date value: {0}").format(raw_date))

		raw_dep = cell("deposit")
		raw_wdr = cell("withdrawal")
		dep_val, dep_ok = _parse_amount_cell(raw_dep)
		wdr_val, wdr_ok = _parse_amount_cell(raw_wdr)

		if not dep_ok:
			add_row_warning(row_num, "deposit", "Deposit", _("Invalid non-numeric amount: {0}").format(raw_dep))
		elif dep_val is not None and dep_val < 0:
			add_row_warning(row_num, "deposit", "Deposit", _("Deposit cannot be negative: {0}").format(raw_dep))

		if not wdr_ok:
			add_row_warning(
				row_num, "withdrawal", "Withdrawal", _("Invalid non-numeric amount: {0}").format(raw_wdr)
			)
		elif wdr_val is not None and wdr_val < 0:
			add_row_warning(
				row_num, "withdrawal", "Withdrawal", _("Withdrawal cannot be negative: {0}").format(raw_wdr)
			)

		if dep_ok and wdr_ok and dep_val is not None and wdr_val is not None:
			if dep_val > 0 and wdr_val > 0:
				add_row_warning(
					row_num, None, None, _("Both Deposit and Withdrawal cannot be filled in the same row")
				)
			elif dep_val == 0 and wdr_val == 0 and ("deposit" in field_indices or "withdrawal" in field_indices):
				add_row_warning(
					row_num, None, None, _("Both Deposit and Withdrawal cannot be zero or blank")
				)

		if parsed_date and dep_ok and wdr_ok and dep_val is not None and wdr_val is not None:
			desc = cstr(cell("description")).strip()
			ref = cstr(cell("reference_number")).strip()
			sig = (parsed_date, round(dep_val, 6), round(wdr_val, 6), desc, ref)
			if sig in seen_rows:
				add_row_warning(
					row_num,
					None,
					None,
					_("Duplicate row in statement file (matches row {0})").format(seen_rows[sig]),
				)
			else:
				seen_rows[sig] = row_num

			if doc.bank_account:
				existing_bt = _find_existing_bank_transaction(
					doc.bank_account, parsed_date, dep_val, wdr_val, ref, desc
				)
				if existing_bt:
					add_row_warning(
						row_num,
						None,
						None,
						_("Possible duplicate of existing Bank Transaction {0}").format(existing_bt),
					)


def _collect_invalid_amount_signatures(data: list[list], template_options: str | None) -> set[tuple]:
	"""Identify rows whose Deposit/Withdrawal cells are non-numeric so import rejects them cleanly."""
	if not data or len(data) < 2:
		return set()

	parsed_opts = frappe.parse_json(template_options) if template_options else {}
	col_map = (parsed_opts or {}).get("column_to_field_map") or {}
	header_to_idx = {}
	for idx, header in enumerate(data[0]):
		mapped = col_map.get(header)
		if not mapped and isinstance(header, str):
			normalized = header.strip().lower().replace(" ", "_")
			if normalized in ("date", "deposit", "withdrawal", "description", "reference_number"):
				mapped = normalized
		if mapped:
			header_to_idx[mapped] = idx

	dep_idx = header_to_idx.get("deposit")
	wdr_idx = header_to_idx.get("withdrawal")
	if dep_idx is None and wdr_idx is None:
		return set()

	date_idx = header_to_idx.get("date")
	desc_idx = header_to_idx.get("description")
	ref_idx = header_to_idx.get("reference_number")

	signatures = set()
	for row in data[1:]:
		dep_ok = True if dep_idx is None or dep_idx >= len(row) else _parse_amount_cell(row[dep_idx])[1]
		wdr_ok = True if wdr_idx is None or wdr_idx >= len(row) else _parse_amount_cell(row[wdr_idx])[1]
		if not dep_ok or not wdr_ok:
			raw_date = row[date_idx] if date_idx is not None and date_idx < len(row) else ""
			iso_date = _parse_date_cell(raw_date) or cstr(raw_date).strip()
			desc = cstr(row[desc_idx]).strip() if desc_idx is not None and desc_idx < len(row) else ""
			ref = cstr(row[ref_idx]).strip() if ref_idx is not None and ref_idx < len(row) else ""
			signatures.add((iso_date, desc, ref))
			signatures.add((cstr(raw_date).strip(), desc, ref))

	return signatures


def start_import(data_import, bank_account, import_file_path, google_sheets_url, bank, template_options):
	"""This method runs in background job"""

	update_mapping_db(bank, template_options)

	data_import = frappe.get_doc("Bank Statement Import", data_import)
	file = import_file_path if import_file_path else google_sheets_url

	import_file = ImportFile("Bank Transaction", file=file, import_type="Insert New Records")

	data = parse_data_from_template(import_file.raw_data)
	# Importer expects 'Data Import' class, which has 'payload_count' attribute
	if not data_import.get("payload_count"):
		data_import.payload_count = max(len(data) - 1, 0)

	if import_file_path and data:
		add_bank_account(data, bank_account)
		write_files(import_file, data)

	frappe.flags.bsi_invalid_amount_signatures = _collect_invalid_amount_signatures(data, template_options)
	try:
		i = Importer(data_import.reference_doctype, data_import=data_import)
		i.import_data()
	except Exception:
		frappe.db.rollback()
		data_import.db_set("status", "Error")
		data_import.log_error("Bank Statement Import failed")
	finally:
		frappe.flags.in_import = False
		frappe.flags.bsi_invalid_amount_signatures = None

	try:
		frappe.publish_realtime(
			"data_import_refresh",
			{"data_import": data_import.name},
			doctype=data_import.doctype,
			docname=data_import.name,
		)
	except Exception:
		pass


def update_mapping_db(bank, template_options):
	"""Update bank transaction mapping database with template options."""
	if not template_options or not bank:
		return

	bank = frappe.get_doc("Bank", bank)
	for d in bank.bank_transaction_mapping:
		d.delete()

	parsed_opts = frappe.parse_json(template_options)
	if parsed_opts and isinstance(parsed_opts, dict) and "column_to_field_map" in parsed_opts:
		for d in parsed_opts["column_to_field_map"].items():
			bank.append("bank_transaction_mapping", {"bank_transaction_field": d[1], "file_field": d[0]})

	bank.save()


def add_bank_account(data, bank_account):
	"""Add bank account information to data rows."""
	if not data:
		return

	bank_account_loc = None
	if "Bank Account" not in data[0]:
		data[0].append("Bank Account")
		bank_account_loc = len(data[0]) - 1
	else:
		bank_account_loc = data[0].index("Bank Account")

	expected_len = len(data[0])
	for row in data[1:]:
		while len(row) < expected_len:
			row.append("")
		row[bank_account_loc] = bank_account


def write_files(import_file, data):
	"""Write processed data to CSV or Excel files."""
	full_file_path = import_file.file_doc.get_full_path()
	parts = import_file.file_doc.get_extension()
	extension = parts[1]
	extension = extension.lstrip(".")

	if extension == "csv":
		# nosemgrep: frappe-semgrep-rules.rules.security.frappe-security-file-traversal -- path comes from a File document or upload
		with open(full_file_path, "w", newline="", encoding="utf-8") as file:
			writer = csv.writer(file)
			writer.writerows(data)
	elif extension in ("xlsx", "xls"):
		write_xlsx(data, "trans", file_path=full_file_path)


def write_xlsx(data, sheet_name, wb=None, column_widths=None, file_path=None):
	"""Write data to Excel file with formatting."""
	# from xlsx utils with changes
	column_widths = column_widths or []
	if wb is None:
		wb = openpyxl.Workbook(write_only=True)

	ws = wb.create_sheet(sheet_name, 0)

	for i, column_width in enumerate(column_widths):
		if column_width:
			ws.column_dimensions[get_column_letter(i + 1)].width = column_width

	row1 = ws.row_dimensions[1]
	row1.font = Font(name="Calibri", bold=True)

	for row in data:
		clean_row = []
		for item in row:
			if isinstance(item, str) and (sheet_name not in ["Data Import Template", "Data Export"]):
				value = handle_html(item)
			else:
				value = item

			if isinstance(item, str) and next(ILLEGAL_CHARACTERS_RE.finditer(value), None):
				# Remove illegal characters from the string
				value = re.sub(ILLEGAL_CHARACTERS_RE, "", value)

			clean_row.append(value)

		ws.append(clean_row)

	wb.save(file_path)
	return True


@frappe.whitelist()
def get_import_status(docname: str):
	import_status = {}

	data_import = frappe.get_doc("Bank Statement Import", docname)
	data_import.check_permission()
	import_status["status"] = data_import.status

	logs = frappe.get_all(
		"Data Import Log",
		fields=[{"COUNT": "*", "as": "count"}, "success"],
		filters={"data_import": docname},
		group_by="success",
	)

	total_payload_count = 0

	for log in logs:
		total_payload_count += log.get("count", 0)
		if log.get("success"):
			import_status["success"] = log.get("count")
		else:
			import_status["failed"] = log.get("count")

	import_status["total_records"] = total_payload_count

	return import_status


@frappe.whitelist()
def get_import_logs(docname: str):
	frappe.has_permission("Bank Statement Import", throw=True)

	return frappe.get_all(
		"Data Import Log",
		fields=["success", "docname", "messages", "exception", "row_indexes"],
		filters={"data_import": docname},
		limit_page_length=5000,
		order_by="log_index",
	)


@frappe.whitelist()
def upload_bank_statement(**args):
	# The only caller is the Bank Reconciliation Tool's "Upload Bank Statement" button, whose
	# callback routes straight into a new Bank Statement Import form — so `create` is exactly the
	# right to require, and both doctypes are System Manager only, which makes it loser-free.
	frappe.has_permission("Bank Statement Import", "create", throw=True)

	args = frappe._dict(args)
	bsi = frappe.new_doc("Bank Statement Import")

	if args.company:
		bsi.update(
			{
				"company": args.company,
			}
		)

	if args.bank_account:
		bsi.update({"bank_account": args.bank_account})

	return bsi
