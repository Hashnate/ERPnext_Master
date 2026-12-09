// Copyright (c) 2026, Hashnate and contributors
// For license information, please see license.txt

frappe.listview_settings["App Installer"] = {
	onload(listview) {
		if (!frappe.model.can_create("App Installer")) {
			return;
		}
		listview.page.add_inner_button(__("Check Updates"), () => {
			frappe.call({
				method: "app_installer.app_installer.doctype.app_installer.app_installer.check_updates",
				freeze: true,
				freeze_message: __("Checking GitHub for updates..."),
				callback(r) {
					if (!r.exc && r.message) {
						const count = r.message.updates_available || 0;
						frappe.show_alert({
							message: count
								? __("{0} app update(s) available.", [count])
								: __("All checked apps are up to date."),
							indicator: count ? "blue" : "green",
						});
						listview.refresh();
					}
				},
			});
		});
		listview.page.add_inner_button(__("Sync Installed Apps"), () => {
			frappe.call({
				method: "app_installer.app_installer.doctype.app_installer.app_installer.sync_installed_apps",
				freeze: true,
				freeze_message: __("Syncing installed apps and versions..."),
				callback(r) {
					if (!r.exc && r.message) {
						frappe.show_alert({
							message: __("Synced {0} installed app(s).", [r.message.synced || 0]),
							indicator: "green",
						});
						listview.refresh();
					}
				},
			});
		});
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
	add_fields: ["status", "update_status", "installed_version", "available_version", "commits_behind"],
	get_indicator(doc) {
		if (doc.update_status === "Updating") {
			return [__("Updating"), "orange", "update_status,=,Updating"];
		}
		if (doc.update_status === "Update Available") {
			const ver = doc.available_version || doc.installed_version || "";
			const label = ver ? __("Update Available ({0})", [ver]) : __("Update Available");
			return [label, "blue", "update_status,=,Update Available"];
		}
		const map = {
			"Not Installed": [__("Not Installed"), "gray", "status,=,Not Installed"],
			Installing: [__("Installing"), "orange", "status,=,Installing"],
			Installed: [__("Installed"), "green", "status,=,Installed"],
			Uninstalling: [__("Uninstalling"), "orange", "status,=,Uninstalling"],
			Failed: [__("Failed"), "red", "status,=,Failed"],
		};
		return map[doc.status] || [__(doc.status || "Not Installed"), "gray"];
	},
	button: {
		show(doc) {
			return doc.status !== "Installing" && doc.status !== "Uninstalling" && doc.update_status !== "Updating";
		},
		get_label(doc) {
			return doc.update_status === "Update Available" ? __("Update") : __("Install");
		},
		get_description(doc) {
			return doc.update_status === "Update Available"
				? __("Update {0} to {1}", [doc.app_name, doc.available_version || "latest"])
				: __("Install {0}", [doc.app_name]);
		},
		action(doc) {
			const is_update = doc.update_status === "Update Available";
			const method = is_update
				? "app_installer.app_installer.doctype.app_installer.app_installer.enqueue_update"
				: "app_installer.app_installer.doctype.app_installer.app_installer.enqueue_install";
			frappe.call({
				method,
				args: { name: doc.name },
				freeze: true,
				freeze_message: is_update
					? __("Queuing update for {0}...", [doc.app_name])
					: __("Queuing installation for {0}...", [doc.app_name]),
				callback(r) {
					if (!r.exc) {
						frappe.show_alert({
							message: is_update
								? __("Update started for {0}.", [doc.app_name])
								: __("Installation started for {0}.", [doc.app_name]),
							indicator: "blue",
						});
						cur_list.refresh();
					}
				},
			});
		},
	},
};
