// Copyright (c) 2026, Hashnate and contributors
// For license information, please see license.txt

function is_protected_core_app(app_name) {
	return ["frappe", "erpnext", "hrms", "payments", "webshop", "app_installer"].includes(app_name);
}

function run_enqueue_install(frm) {
	frappe.call({
		method: "app_installer.app_installer.doctype.app_installer.app_installer.enqueue_install",
		args: { name: frm.doc.name },
		freeze: true,
		freeze_message: __("Queuing app installation..."),
		callback(r) {
			if (!r.exc) {
				frappe.show_alert({ message: __("Installation started in background."), indicator: "blue" });
				frm.reload_doc();
			}
		},
	});
}

function trigger_install(frm) {
	if (
		frm.doc.status === "Installing" ||
		frm.doc.status === "Uninstalling" ||
		frm.doc.update_status === "Updating"
	) {
		frappe.msgprint(__("Installation, update, or uninstall is already in progress."));
		return;
	}

	if (frm.is_new() || frm.is_dirty()) {
		frm.save().then(() => {
			if (!frm.is_new() && !frm.is_dirty()) {
				run_enqueue_install(frm);
			}
		});
		return;
	}

	run_enqueue_install(frm);
}

function trigger_check_update(frm) {
	if (frm.is_new()) {
		return;
	}
	frappe.call({
		method: "app_installer.app_installer.doctype.app_installer.app_installer.check_updates",
		args: { name: frm.doc.name },
		freeze: true,
		freeze_message: __("Checking GitHub for updates..."),
		callback(r) {
			if (!r.exc && r.message && r.message.results && r.message.results.length) {
				const res = r.message.results[0];
				const msg =
					res.update_status === "Update Available"
						? __("Update available: {0} → {1}", [
								res.installed_version || "?",
								res.available_version || "?",
						  ])
						: __("Up to date ({0}).", [res.installed_version || "unknown"]);
				frappe.show_alert({
					message: msg,
					indicator: res.update_status === "Update Available" ? "blue" : "green",
				});
				frm.reload_doc();
			}
		},
	});
}

function trigger_update(frm) {
	if (frm.is_new()) {
		return;
	}
	if (
		frm.doc.status === "Installing" ||
		frm.doc.status === "Uninstalling" ||
		frm.doc.update_status === "Updating"
	) {
		frappe.msgprint(__("Installation, update, or uninstall is already in progress."));
		return;
	}
	frappe.call({
		method: "app_installer.app_installer.doctype.app_installer.app_installer.enqueue_update",
		args: { name: frm.doc.name },
		freeze: true,
		freeze_message: __("Queuing app update..."),
		callback(r) {
			if (!r.exc) {
				frappe.show_alert({ message: __("Update started in background."), indicator: "blue" });
				frm.reload_doc();
			}
		},
	});
}

function trigger_uninstall(frm) {
	if (frm.is_new()) {
		return;
	}
	if (is_protected_core_app(frm.doc.app_name)) {
		frappe.msgprint(__("Core app {0} cannot be uninstalled.", [frm.doc.app_name]));
		return;
	}
	if (frm.doc.status === "Installing" || frm.doc.status === "Uninstalling" || frm.doc.update_status === "Updating") {
		frappe.msgprint(__("Installation, update, or uninstall is already in progress."));
		return;
	}

	const dialog = new frappe.ui.Dialog({
		title: __("Uninstall {0}", [frm.doc.app_name]),
		fields: [
			{
				fieldtype: "HTML",
				options: `<p>${__(
					"This will take a site backup and uninstall <b>{0}</b> from this site.",
					[frappe.utils.escape_html(frm.doc.app_name)]
				)}</p>`,
			},
			{
				fieldname: "remove_from_bench",
				fieldtype: "Check",
				label: __("Also remove app files from bench (bench remove-app)"),
				default: 0,
			},
		],
		primary_action_label: __("Uninstall"),
		primary_action(values) {
			frappe.call({
				method: "app_installer.app_installer.doctype.app_installer.app_installer.enqueue_uninstall",
				args: {
					name: frm.doc.name,
					remove_from_bench: values.remove_from_bench ? 1 : 0,
				},
				freeze: true,
				freeze_message: __("Queuing uninstall for {0}...", [frm.doc.app_name]),
				callback(r) {
					if (!r.exc) {
						dialog.hide();
						frappe.show_alert({ message: __("Uninstall started in background."), indicator: "orange" });
						frm.reload_doc();
					}
				},
			});
		},
	});
	dialog.show();
}

function schedule_poll(frm) {
	if (frm._install_poll_timer) {
		clearTimeout(frm._install_poll_timer);
		frm._install_poll_timer = null;
	}
	const busy =
		frm.doc.status === "Installing" ||
		frm.doc.status === "Uninstalling" ||
		frm.doc.update_status === "Updating";
	if (!frm.is_new() && busy) {
		frm._install_poll_timer = setTimeout(() => {
			if (cur_frm && cur_frm.docname === frm.docname) {
				frm.reload_doc();
			}
		}, 4000);
	}
}

frappe.ui.form.on("App Installer", {
	refresh(frm) {
		const can_write = frm.perm && frm.perm[0] && (frm.perm[0].write || frm.perm[0].create);
		const busy =
			frm.doc.status === "Installing" ||
			frm.doc.status === "Uninstalling" ||
			frm.doc.update_status === "Updating";

		if (frm.dashboard && frm.dashboard.clear_headline) {
			frm.dashboard.clear_headline();
		}
		if (!frm.is_new() && frm.doc.update_status === "Update Available" && frm.dashboard) {
			const installed_v = frm.doc.installed_version || "?";
			const avail_v = frm.doc.available_version || installed_v;
			const behind = frm.doc.commits_behind ? ` (${frm.doc.commits_behind} commits behind)` : "";
			const summary = frm.doc.latest_commit_summary ? ` — ${frappe.utils.escape_html(frm.doc.latest_commit_summary)}` : "";
			frm.dashboard.set_headline_alert(
				__("Update available: {0} → {1}{2}{3}", [installed_v, avail_v, behind, summary]),
				"blue"
			);
		}

		if (can_write && !busy) {
			if (!frm.is_new()) {
				frm.add_custom_button(__("Check Update"), () => trigger_check_update(frm));
			}
			if (frm.doc.update_status === "Update Available") {
				frm.add_custom_button(__("Update"), () => trigger_update(frm));
				frm.change_custom_button_type(__("Update"), null, "primary");
				frm.add_custom_button(__("Install"), () => trigger_install(frm));
			} else {
				frm.add_custom_button(__("Install"), () => trigger_install(frm));
				frm.change_custom_button_type(__("Install"), null, "primary");
			}
			if (!frm.is_new() && frm.doc.status === "Installed" && !is_protected_core_app(frm.doc.app_name)) {
				frm.add_custom_button(__("Uninstall"), () => trigger_uninstall(frm));
				frm.change_custom_button_type(__("Uninstall"), null, "danger");
			}
		}
		if (is_protected_core_app(frm.doc.app_name)) {
			frm.toggle_display("uninstall_btn", false);
		}
		schedule_poll(frm);
	},
	install_btn(frm) {
		trigger_install(frm);
	},
	update_btn(frm) {
		trigger_update(frm);
	},
	uninstall_btn(frm) {
		trigger_uninstall(frm);
	},
});
