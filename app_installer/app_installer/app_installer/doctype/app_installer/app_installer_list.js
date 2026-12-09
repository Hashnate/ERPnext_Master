const STATUS_COLORS = {
	"Not Installed": "gray",
	Installing: "orange",
	Installed: "green",
	Failed: "red",
};

frappe.listview_settings["App Installer"] = {
	add_fields: ["status", "app_name"],

	get_indicator(doc) {
		const color = STATUS_COLORS[doc.status] || "gray";
		return [__(doc.status || "Not Installed"), color, `status,=,${doc.status || "Not Installed"}`];
	},

	button: {
		show(doc) {
			return doc.status !== "Installing";
		},
		get_label() {
			return __("Install");
		},
		get_description(doc) {
			return __("Install {0}", [doc.app_name || doc.name]);
		},
		action(doc) {
			frappe.call({
				method: "app_installer.app_installer.doctype.app_installer.app_installer.enqueue_install",
				args: { name: doc.name },
				freeze: true,
				freeze_message: __("Queuing installation..."),
				callback(r) {
					if (!r.exc) {
						frappe.show_alert({
							message: __("Installation queued for {0}", [doc.app_name || doc.name]),
							indicator: "orange",
						});
						if (cur_list) {
							cur_list.refresh();
						}
					}
				},
			});
		},
	},
};
