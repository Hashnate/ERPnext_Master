app_name = "erpnext_sri_lanka"
app_title = "ERPNext Sri Lanka"
app_publisher = "Hashnate"
app_description = "Sri Lanka localization for ERPNext (EPF, ETF, APIT, VAT, and SLIPS Bank Payments)"
app_email = "sivathees@hashnate.com"
app_license = "MIT"

required_apps = ["erpnext"]

app_include_css = "/assets/erpnext_sri_lanka/css/desktop_theme.css"
app_include_js = "/assets/erpnext_sri_lanka/js/desktop_theme.js"

doctype_js = {
	"Payment Order": "public/js/sri_lanka_bank_payment.js",
	"Payroll Entry": "public/js/sri_lanka_bank_payment.js",
}

after_install = "erpnext_sri_lanka.sri_lanka.setup.after_install_sri_lanka"
after_migrate = "erpnext_sri_lanka.sri_lanka.setup.after_migrate_sri_lanka"

doc_events = {
	"Bank": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.bank_payment.validate_bank_swift_number",
		],
	},
	"Bank Account": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.bank_payment.validate_bank_account_sri_lanka",
		],
	},
	"Journal Entry": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.payroll.append_employer_epf_etf_to_payroll_jv",
		],
	},
	"Salary Slip": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.payroll.apply_sri_lanka_payroll_deductions",
		],
		"on_cancel": [
			"erpnext_sri_lanka.sri_lanka.payroll.warn_payroll_entry_jv_on_slip_cancel",
		],
	},
	"Sales Invoice": {
		"before_validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.sanitize_return_payment_schedule",
		],
		"validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.validate_platform_vat_on_invoice",
		],
	},
	"Purchase Invoice": {
		"before_validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.sanitize_return_payment_schedule",
		],
		"validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.validate_platform_vat_on_invoice",
		],
	},
	"Employee": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.payroll.validate_employee_sri_lanka_fields",
		],
	},
	"Customer": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.validate_party_vat_identifiers",
		],
	},
	"Supplier": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.validate_party_vat_identifiers",
		],
	},
	"Company": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.validate_party_vat_identifiers",
		],
		"after_rename": "erpnext_sri_lanka.sri_lanka.vat_core.rename_sri_lanka_settings",
	},
}

regional_overrides = {
	"Sri Lanka": {
		"erpnext.controllers.taxes_and_totals.update_itemised_tax_data": "erpnext_sri_lanka.sri_lanka.vat.update_itemised_tax_data",
		"erpnext.controllers.accounts_controller.validate_regional": "erpnext_sri_lanka.sri_lanka.vat.validate_sri_lanka_invoice",
	},
}
