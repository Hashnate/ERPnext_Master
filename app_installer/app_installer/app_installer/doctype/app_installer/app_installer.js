// Copyright (c) 2026, Hashnate and contributors
// For license information, please see license.txt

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
	if (frm.doc.status === "Installing") {
		frappe.msgprint(__("Installation is already in progress."));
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

function schedule_poll(frm) {
	if (frm._install_poll_timer) {
		clearTimeout(frm._install_poll_timer);
		frm._install_poll_timer = null;
	}
	if (!frm.is_new() && frm.doc.status === "Installing") {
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
		if (can_write && frm.doc.status !== "Installing") {
			frm.add_custom_button(__("Install"), () => trigger_install(frm)).add_class("btn-primary");
		}
		schedule_poll(frm);
	},
	install_btn(frm) {
		trigger_install(frm);
	},
});
