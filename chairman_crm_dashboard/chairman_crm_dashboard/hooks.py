app_name = "chairman_crm_dashboard"
app_title = "Chairman CRM Dashboard"
app_publisher = "Hashnate"
app_description = "Chairman's Consolidated CRM Dashboard (KPIs and 6 Management Review Reports)"
app_email = "sivathees@hashnate.com"
app_license = "MIT"

required_apps = ["erpnext"]

after_install = "chairman_crm_dashboard.custom_fields.setup_lead_custom_fields"
after_migrate = "chairman_crm_dashboard.custom_fields.setup_lead_custom_fields"

add_to_apps_screen = [
	{
		"name": "chairman_crm_dashboard",
		"logo": "/assets/erpnext/images/erpnext-logo.svg",
		"title": "CRM Dashboard",
		"route": "/desk/chairman-crm-dashboard",
	}
]
