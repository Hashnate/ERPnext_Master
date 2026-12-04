// Copyright (c) 2020, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt
frappe.provide("erpnext.accounts.bank_reconciliation");

frappe.ui.form.on("Bank Reconciliation Tool", {
	setup: function (frm) {
		frm.set_query("bank_account", function () {
			if (!frm.doc.company) {
				return {
					filters: {
						name: ["=", ""],
					},
				};
			}
			return {
				filters: {
					company: frm.doc.company,
					is_company_account: 1,
				},
			};
		});
		let no_bank_transactions_text = `<div class="text-muted text-center">${__(
			"No Matching Bank Transactions Found"
		)}</div>`;
		set_field_options("no_bank_transactions", no_bank_transactions_text);
	},

	onload: function (frm) {
		if (!frm.doc.company) {
			frm.set_value("company", frappe.defaults.get_default("company"));
		}

		// Set default filter dates
		let today = frappe.datetime.get_today();
		if (!frm.doc.bank_statement_from_date) {
			frm.doc.bank_statement_from_date = frappe.datetime.add_months(today, -1);
		}
		if (!frm.doc.bank_statement_to_date) {
			frm.doc.bank_statement_to_date = today;
		}

		if (frm.doc.bank_account) {
			frm.trigger("bank_account");
		}
	},

	company: function (frm) {
		if (frm._suppress_company_reset) {
			return;
		}
		if (frm.doc.bank_account) {
			frm.set_value("bank_account", "");
		} else {
			frm.set_value("account_opening_balance", 0);
			frm.doc.account_currency = "";
			frm.events.clear_reconciliation_tool(frm);
		}
		frm.events.save_tool_state(frm);
	},

	filter_by_reference_date: function (frm) {
		if (frm.doc.filter_by_reference_date) {
			if (frm.doc.bank_statement_from_date || frm.doc.bank_statement_to_date) {
				frm._saved_statement_dates = {
					from_date: frm.doc.bank_statement_from_date,
					to_date: frm.doc.bank_statement_to_date,
				};
			}
			frm.set_value("bank_statement_from_date", "");
			frm.set_value("bank_statement_to_date", "");
		} else {
			frm.set_value("from_reference_date", "");
			frm.set_value("to_reference_date", "");
			let today = frappe.datetime.get_today();
			let saved = frm._saved_statement_dates || {};
			frm.set_value("bank_statement_from_date", saved.from_date || frappe.datetime.add_months(today, -1));
			frm.set_value("bank_statement_to_date", saved.to_date || today);
		}
		frm.events.save_tool_state(frm);
	},

	refresh: function (frm) {
		frm.disable_save();
		frm.events.restore_tool_state(frm);

		let today = frappe.datetime.get_today();
		if (!frm.doc.filter_by_reference_date) {
			if (!frm.doc.bank_statement_from_date) {
				frm.set_value("bank_statement_from_date", frappe.datetime.add_months(today, -1));
			}
			if (!frm.doc.bank_statement_to_date) {
				frm.set_value("bank_statement_to_date", today);
			}
		}

		frappe.require("bank-reconciliation-tool.bundle.js", () => frm.trigger("make_reconciliation_tool"));

		frm.add_custom_button(__("Upload Bank Statement"), () =>
			frappe.call({
				method: "erpnext.accounts.doctype.bank_statement_import.bank_statement_import.upload_bank_statement",
				args: {
					dt: frm.doc.doctype,
					dn: frm.doc.name,
					company: frm.doc.company,
					bank_account: frm.doc.bank_account,
				},
				callback: function (r) {
					if (!r.exc) {
						var doc = frappe.model.sync(r.message);
						frappe.set_route("Form", doc[0].doctype, doc[0].name);
					}
				},
			})
		);

		frm.add_custom_button(__("Auto Reconcile"), function () {
			if (!frm.doc.bank_account) {
				frappe.msgprint(__("Please select Bank Account"));
				return;
			}
			frm.events.validate_dates(frm);
			const { from_date, to_date } = frm.events.get_effective_dates(frm);
			frappe.call({
				method: "erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.auto_reconcile_vouchers",
				args: {
					bank_account: frm.doc.bank_account,
					from_date: from_date,
					to_date: to_date,
					filter_by_reference_date: frm.doc.filter_by_reference_date,
					from_reference_date: frm.doc.from_reference_date,
					to_reference_date: frm.doc.to_reference_date,
				},
				callback: function (r) {
					frm.trigger("make_reconciliation_tool");
					const exceptions = r.message && r.message.exceptions;
					if (exceptions && exceptions.length > 0) {
						frm.events.show_exceptions_queue_dialog(frm, exceptions);
					}
				},
			});
		});

		frm.add_custom_button(__("Get Unreconciled Entries"), function () {
			return frm.trigger("make_reconciliation_tool");
		});
		frm.change_custom_button_type(__("Get Unreconciled Entries"), null, "primary");

		frm.set_intro(
			__("Try the {0} for a better experience.", ["<a href='/banking'>new Banking module</a>"]),
			"info"
		);
		$(frm.wrapper)
			.off("click.banking_module_link")
			.on("click.banking_module_link", "a[href='/banking']", function (e) {
				e.preventDefault();
				e.stopPropagation();
				window.location.assign("/banking");
			});
	},

	bank_account: function (frm) {
		if (!frm.doc.bank_account) {
			frm.set_value("account_opening_balance", 0);
			frm.doc.account_currency = "";
			frm.cleared_balance = undefined;
			frm.events.clear_reconciliation_tool(frm);
			frm.events.save_tool_state(frm);
			return;
		}
		if (!frm.doc.company) {
			frappe.msgprint(__("Please select a Company first."));
			frm.set_value("bank_account", "");
			return;
		}
		frm.cleared_balance = undefined;
		frm.events.clear_reconciliation_tool(frm);
		frm.events.save_tool_state(frm);
		frm.trigger("get_account_opening_balance");
		frappe.db.get_value("Bank Account", frm.doc.bank_account, "account", (r) => {
			if (!r || !r.account) {
				return;
			}
			frappe.db.get_value("Account", r.account, "account_currency", (acc) => {
				if (acc) {
					frm.doc.account_currency = acc.account_currency;
				}
				const { from_date, to_date } = frm.events.get_effective_dates(frm);
				const has_dates = frm.doc.filter_by_reference_date || (from_date && to_date);
				if (has_dates) {
					frm.trigger("make_reconciliation_tool");
				} else {
					frm.trigger("render_chart");
				}
			});
		});
	},

	bank_statement_closing_balance: function (frm) {
		if (frm.bank_reconciliation_data_table_manager) {
			frm.bank_reconciliation_data_table_manager.bank_statement_closing_balance =
				frm.doc.bank_statement_closing_balance;
		}
		if (!frm.doc.company || !frm.doc.bank_account) {
			return;
		}
		if (frm.cleared_balance === undefined) {
			frm.trigger("get_cleared_balance").then(() => frm.trigger("render_chart"));
		} else {
			frm.trigger("render_chart");
		}
	},

	bank_statement_from_date: function (frm) {
		frm.events.save_tool_state(frm);
		frm.trigger("get_account_opening_balance");
	},

	bank_statement_to_date: function (frm) {
		frm.events.save_tool_state(frm);
	},

	from_reference_date: function (frm) {
		frm.events.save_tool_state(frm);
	},

	to_reference_date: function (frm) {
		frm.events.save_tool_state(frm);
	},

	save_tool_state(frm) {
		if (frm._restoring_state) {
			return;
		}
		erpnext.accounts.bank_reconciliation._tool_state = {
			company: frm.doc.company || "",
			bank_account: frm.doc.bank_account || "",
			bank_statement_from_date: frm.doc.bank_statement_from_date || "",
			bank_statement_to_date: frm.doc.bank_statement_to_date || "",
			filter_by_reference_date: frm.doc.filter_by_reference_date || 0,
			from_reference_date: frm.doc.from_reference_date || "",
			to_reference_date: frm.doc.to_reference_date || "",
		};
	},

	restore_tool_state(frm) {
		const state = erpnext.accounts.bank_reconciliation._tool_state;
		if (!state || frm.doc.bank_account) {
			return;
		}
		if (!state.company && !state.bank_account) {
			return;
		}
		frm._restoring_state = true;
		frm._suppress_company_reset = true;
		try {
			if (state.company) {
				frm.doc.company = state.company;
				frm.refresh_field("company");
			}
			if (state.bank_account && !frm.doc.bank_account) {
				frm.doc.bank_account = state.bank_account;
				frm.refresh_field("bank_account");
			}
			if (state.filter_by_reference_date) {
				frm.doc.filter_by_reference_date = state.filter_by_reference_date;
				frm.doc.from_reference_date = state.from_reference_date;
				frm.doc.to_reference_date = state.to_reference_date;
				frm.doc.bank_statement_from_date = "";
				frm.doc.bank_statement_to_date = "";
			} else {
				frm.doc.filter_by_reference_date = 0;
				if (state.bank_statement_from_date) {
					frm.doc.bank_statement_from_date = state.bank_statement_from_date;
				}
				if (state.bank_statement_to_date) {
					frm.doc.bank_statement_to_date = state.bank_statement_to_date;
				}
			}
			frm.refresh_fields([
				"filter_by_reference_date",
				"bank_statement_from_date",
				"bank_statement_to_date",
				"from_reference_date",
				"to_reference_date",
			]);
			if (frm.doc.bank_account) {
				frm.trigger("get_account_opening_balance");
			}
		} finally {
			frm._suppress_company_reset = false;
			frm._restoring_state = false;
		}
	},

	clear_reconciliation_tool(frm) {
		frm.get_field("reconciliation_tool_cards").$wrapper.empty();
		frm.get_field("reconciliation_tool_dt").$wrapper.empty().hide();
		frm.get_field("no_bank_transactions").$wrapper.show();
	},

	show_exceptions_queue_dialog(frm, exceptions) {
		const esc = (v) => frappe.utils.escape_html(String(v == null ? "" : v));
		const rows_html = exceptions
			.map((entry) => {
				const tx = entry.transaction || {};
				const top = (entry.suggested_candidates || [])[0];
				const cand = top && (top.candidate || top);
				const suggestion = cand
					? `${esc(cand.voucher_type || "")} ${esc(cand.voucher_no || cand.name || "")} (${esc(
							Number(top.score || 0).toFixed(1)
					  )}%)`
					: __("None");
				const amt = tx.deposit > 0 ? `+${tx.deposit}` : `-${tx.withdrawal || tx.amount || 0}`;
				return `<tr>
					<td>${esc(tx.date)}</td>
					<td>${esc(tx.description)}</td>
					<td>${esc(amt)}</td>
					<td>${esc(entry.category)}</td>
					<td>${esc(entry.reason)}</td>
					<td>${suggestion}</td>
				</tr>`;
			})
			.join("");

		const dialog = new frappe.ui.Dialog({
			title: __("Unmatched Lines — Exceptions Queue ({0})", [exceptions.length]),
			size: "extra-large",
			fields: [
				{
					fieldname: "exceptions_html",
					fieldtype: "HTML",
					options: `<div style="max-height: 420px; overflow: auto;">
						<table class="table table-bordered table-condensed">
							<thead>
								<tr>
									<th>${__("Date")}</th>
									<th>${__("Description")}</th>
									<th>${__("Amount")}</th>
									<th>${__("Category")}</th>
									<th>${__("Reason")}</th>
									<th>${__("Top Rule Match")}</th>
								</tr>
							</thead>
							<tbody>${rows_html}</tbody>
						</table>
					</div>`,
				},
			],
			primary_action_label: __("Close"),
			primary_action() {
				dialog.hide();
			},
		});
		dialog.show();
	},

	get_effective_dates(frm) {
		if (frm.doc.filter_by_reference_date) {
			return {
				from_date: frm.doc.from_reference_date,
				to_date: frm.doc.to_reference_date,
			};
		}
		return {
			from_date: frm.doc.bank_statement_from_date,
			to_date: frm.doc.bank_statement_to_date,
		};
	},

	validate_dates(frm) {
		const { from_date, to_date } = frm.events.get_effective_dates(frm);
		if (from_date && to_date && from_date > to_date) {
			frappe.throw(
				frm.doc.filter_by_reference_date
					? __("From Reference Date cannot be greater than To Reference Date")
					: __("From Date cannot be greater than To Date")
			);
		}
	},

	make_reconciliation_tool(frm) {
		frm.events.validate_dates(frm);
		frm.events.clear_reconciliation_tool(frm);
		const { from_date, to_date } = frm.events.get_effective_dates(frm);
		const has_dates = frm.doc.filter_by_reference_date || (from_date && to_date);
		if (frm.doc.company && frm.doc.bank_account && has_dates) {
			return frm.trigger("get_cleared_balance").then(() => {
				if (frm.doc.company && frm.doc.bank_account) {
					return frm.trigger("render_chart").then(() => frm.trigger("render"));
				}
			}).then(() => {
				if (frm.doc.company && frm.doc.bank_account) {
					frappe.utils.scroll_to(frm.get_field("reconciliation_tool_cards").$wrapper, true, 30);
				}
			});
		}
	},

	get_account_opening_balance(frm) {
		const from_date = frm.doc.filter_by_reference_date
			? frm.doc.from_reference_date
			: frm.doc.bank_statement_from_date;
		if (frm.doc.company && frm.doc.bank_account && from_date) {
			frappe.call({
				method: "erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.get_account_opening_balance",
				args: {
					bank_account: frm.doc.bank_account,
					till_date: frappe.datetime.add_days(from_date, -1),
				},
				callback: (response) => {
					frm.set_value("account_opening_balance", response.message);
				},
			});
		}
	},

	get_cleared_balance(frm) {
		const till_date = frm.doc.filter_by_reference_date
			? frm.doc.to_reference_date || frappe.datetime.get_today()
			: frm.doc.bank_statement_to_date;
		if (frm.doc.company && frm.doc.bank_account && till_date) {
			return frappe.call({
				method: "erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.get_account_balance",
				args: {
					bank_account: frm.doc.bank_account,
					till_date: till_date,
					company: frm.doc.company,
				},
				callback: (response) => {
					frm.cleared_balance = response.message;
				},
			});
		}
		return Promise.resolve();
	},

	render_chart(frm) {
		// the bank account trigger can fire before refresh has loaded the bundle
		return frappe.require("bank-reconciliation-tool.bundle.js", () => {
			frm.cards_manager = new erpnext.accounts.bank_reconciliation.NumberCardManager({
				$reconciliation_tool_cards: frm.get_field("reconciliation_tool_cards").$wrapper,
				bank_statement_closing_balance: frm.doc.bank_statement_closing_balance,
				cleared_balance: frm.cleared_balance,
				currency: frm.doc.account_currency,
			});
		});
	},

	render(frm) {
		if (frm.doc.bank_account) {
			frm.bank_reconciliation_data_table_manager =
				new erpnext.accounts.bank_reconciliation.DataTableManager({
					company: frm.doc.company,
					bank_account: frm.doc.bank_account,
					$reconciliation_tool_dt: frm.get_field("reconciliation_tool_dt").$wrapper,
					$no_bank_transactions: frm.get_field("no_bank_transactions").$wrapper,
					bank_statement_from_date: frm.doc.bank_statement_from_date,
					bank_statement_to_date: frm.doc.bank_statement_to_date,
					filter_by_reference_date: frm.doc.filter_by_reference_date,
					from_reference_date: frm.doc.from_reference_date,
					to_reference_date: frm.doc.to_reference_date,
					bank_statement_closing_balance: frm.doc.bank_statement_closing_balance,
					cards_manager: frm.cards_manager,
				});
		}
	},
});
