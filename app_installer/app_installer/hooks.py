app_name = "app_installer"
app_title = "App Installer"
app_publisher = "Hasnet"
app_description = "Install standalone Frappe apps from GitHub directly inside ERPNext Desk."
app_email = "support@example.com"
app_license = "MIT"

required_apps = ["frappe"]

add_to_apps_screen = [
	{
		"name": app_name,
		"logo": "/assets/frappe/images/frappe-framework-logo.svg",
		"title": app_title,
		"route": "/desk/app-installer",
		"has_permission": "app_installer.has_app_permission",
	}
]
