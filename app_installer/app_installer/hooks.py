app_name = "app_installer"
app_title = "App Installer"
app_publisher = "Hashnate"
app_description = "Simple ERPNext App Installer for allowlisted GitHub repositories"
app_email = "sivathees@hashnate.com"
app_license = "MIT"

required_apps = ["frappe"]


def _get_desk_route():
	try:
		import frappe

		major = int(str(frappe.__version__).split(".", 1)[0])
		if major >= 16:
			return "/desk/app-installer"
	except Exception:
		pass
	return "/app/app-installer"


add_to_apps_screen = [
	{
		"name": "app_installer",
		"logo": "/assets/frappe/images/frappe-framework-logo.svg",
		"title": "App Installer",
		"route": _get_desk_route(),
		"has_permission": "app_installer.app_installer.doctype.app_installer.app_installer.has_app_permission",
	}
]

scheduler_events = {
	"hourly": [
		"app_installer.app_installer.doctype.app_installer.app_installer.check_all_updates_scheduled",
	]
}
