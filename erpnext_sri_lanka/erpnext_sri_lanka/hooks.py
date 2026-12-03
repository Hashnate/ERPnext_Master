app_name = "erpnext_sri_lanka"
app_title = "ERPNext Sri Lanka"
app_publisher = "Hashnate"
app_description = "Sri Lanka localization for ERPNext (EPF, ETF, APIT, VAT, and SLIPS Bank Payments)"
app_email = "sivathees@hashnate.com"
app_license = "MIT"

required_apps = ["erpnext"]

doctype_js = {
	"Payment Order": "public/js/sri_lanka_bank_payment.js",
	"Payroll Entry": "public/js/sri_lanka_bank_payment.js",
}

after_install = "erpnext_sri_lanka.sri_lanka.setup.after_install_sri_lanka"
after_migrate = "erpnext_sri_lanka.sri_lanka.setup.after_migrate_sri_lanka"

doc_events = {
	"Salary Slip": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.payroll.apply_sri_lanka_payroll_deductions",
		],
	},
	"Sales Invoice": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.validate_platform_vat_on_invoice",
		],
	},
	"Purchase Invoice": {
		"validate": [
			"erpnext_sri_lanka.sri_lanka.vat_core.validate_platform_vat_on_invoice",
		],
	},
	"Company": {
		"after_rename": "erpnext_sri_lanka.sri_lanka.vat_core.rename_sri_lanka_settings",
	},
}

regional_overrides = {
	"Sri Lanka": {
		"erpnext.controllers.taxes_and_totals.update_itemised_tax_data": "erpnext_sri_lanka.sri_lanka.vat.update_itemised_tax_data",
		"erpnext.controllers.accounts_controller.validate_regional": "erpnext_sri_lanka.sri_lanka.vat.validate_sri_lanka_invoice",
	},
}
