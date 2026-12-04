app_name = "app_installer"
app_title = "App Installer"
app_publisher = "Hashnate"
app_description = "Simple ERPNext App Installer for allowlisted GitHub repositories"
app_email = "sivathees@hashnate.com"
app_license = "MIT"

required_apps = ["frappe"]

add_to_apps_screen = [
	{
		"name": "app_installer",
		"logo": "/assets/frappe/images/frappe-framework-logo.svg",
		"title": "App Installer",
		"route": "/desk/app-installer",
		"has_permission": "app_installer.app_installer.doctype.app_installer.app_installer.has_app_permission",
	}
]
