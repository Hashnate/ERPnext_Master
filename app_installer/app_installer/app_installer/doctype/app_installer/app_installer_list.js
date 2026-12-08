// Copyright (c) 2026, Hashnate and contributors
// For license information, please see license.txt

frappe.listview_settings["App Installer"] = {
	onload(listview) {
		if (!frappe.model.can_create("App Installer")) {
			return;
		}
		listview.page.add_inner_button(__("Add New App"), () => {
			const dialog = new frappe.ui.Dialog({
				title: __("Add New App"),
				fields: [
					{
						fieldname: "app_name",
						fieldtype: "Data",
						label: __("App Name"),
						description: __("Lowercase Python package / bench app name (e.g. erpnext_sri_lanka)"),
						reqd: 1,
					},
					{
						fieldname: "repo_link",
						fieldtype: "Data",
						label: __("Repo Link"),
						description: __("https://github.com/owner/repo.git"),
						reqd: 1,
					},
					{
						fieldname: "branch",
						fieldtype: "Data",
						label: __("Branch"),
						default: "main",
						reqd: 1,
					},
					{
						fieldname: "install_now",
						fieldtype: "Check",
						label: __("Install Immediately"),
						default: 1,
					},
					{
						fieldname: "force_install",
						fieldtype: "Check",
						label: __("Force Install (--force)"),
						default: 0,
					},
				],
				primary_action_label: __("Add App"),
				primary_action(values) {
					frappe.call({
						method: "app_installer.app_installer.doctype.app_installer.app_installer.add_new_app",
						args: values,
						freeze: true,
						freeze_message: __("Adding {0}...", [values.app_name]),
						callback(r) {
							if (!r.exc) {
								dialog.hide();
								const msg = values.install_now
									? __("Added and queued installation for {0}.", [values.app_name])
									: __("Added {0}.", [values.app_name]);
								frappe.show_alert({ message: msg, indicator: "green" });
								listview.refresh();
							}
						},
					});
				},
			});
			dialog.show();
		});
	},
	get_indicator(doc) {
		const map = {
			"Not Installed": [__("Not Installed"), "gray", "status,=,Not Installed"],
			Installing: [__("Installing"), "orange", "status,=,Installing"],
			Installed: [__("Installed"), "green", "status,=,Installed"],
			Failed: [__("Failed"), "red", "status,=,Failed"],
		};
		return map[doc.status] || [__(doc.status || "Not Installed"), "gray"];
	},
	button: {
		show(doc) {
			return doc.status !== "Installing";
		},
		get_label() {
			return __("Install");
		},
		get_description(doc) {
			return __("Install {0}", [doc.app_name]);
		},
		action(doc) {
			frappe.call({
				method: "app_installer.app_installer.doctype.app_installer.app_installer.enqueue_install",
				args: { name: doc.name },
				freeze: true,
				freeze_message: __("Queuing installation for {0}...", [doc.app_name]),
				callback(r) {
					if (!r.exc) {
						frappe.show_alert({
							message: __("Installation started for {0}.", [doc.app_name]),
							indicator: "blue",
						});
						cur_list.refresh();
					}
				},
			});
		},
	},
};
