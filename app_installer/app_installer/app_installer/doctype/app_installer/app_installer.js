const ENQUEUE_METHOD =
	"app_installer.app_installer.doctype.app_installer.app_installer.enqueue_install";

function clear_poll_timer(frm) {
	if (frm._install_poll_timer) {
		clearInterval(frm._install_poll_timer);
		frm._install_poll_timer = null;
	}
}

function setup_polling(frm) {
	clear_poll_timer(frm);
	if (frm.is_new() || frm.doc.status !== "Installing") {
		return;
	}

	frm._install_poll_timer = setInterval(() => {
		if (cur_frm !== frm || frm.doc.status !== "Installing") {
			clear_poll_timer(frm);
			return;
		}
		frm.reload_doc();
	}, 4000);
}

function trigger_install(frm) {
	if (frm.doc.status === "Installing") {
		frappe.msgprint(__("Installation is already in progress."));
		return;
	}

	const run_enqueue = () => {
		frappe.call({
			method: ENQUEUE_METHOD,
			args: { name: frm.doc.name },
			freeze: true,
			freeze_message: __("Queuing installation..."),
			callback(r) {
				if (!r.exc) {
					frappe.show_alert({
						message: __("Installation queued for {0}", [frm.doc.app_name]),
						indicator: "orange",
					});
					frm.reload_doc();
				}
			},
		});
	};

	if (frm.is_new() || frm.is_dirty()) {
		frm.save().then(run_enqueue);
	} else {
		run_enqueue();
	}
}

frappe.ui.form.on("App Installer", {
	refresh(frm) {
		setup_polling(frm);

		if (!frm.is_new() && frm.doc.status !== "Installing") {
			const btn = frm.add_custom_button(__("Install"), () => trigger_install(frm));
			btn.addClass("btn-primary");
		}
	},

	install_btn(frm) {
		trigger_install(frm);
	},

	before_unload(frm) {
		clear_poll_timer(frm);
	},
});
