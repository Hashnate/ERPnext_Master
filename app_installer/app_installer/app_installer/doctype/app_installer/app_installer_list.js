// Copyright (c) 2026, Hashnate and contributors
// For license information, please see license.txt

frappe.listview_settings["App Installer"] = {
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
