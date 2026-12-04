// Unit tests for Bank Reconciliation Tool form script and DataTableManager.
// Run with `node --test erpnext/tests/js`.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const plain = (value) => JSON.parse(JSON.stringify(value));
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const TOOL_SOURCE = path.resolve(
	__dirname,
	"../../accounts/doctype/bank_reconciliation_tool/bank_reconciliation_tool.js"
);
const DT_SOURCE = path.resolve(
	__dirname,
	"../../public/js/bank_reconciliation_tool/data_table_manager.js"
);

function makeWrapper(initialHtml = "") {
	const state = { html: initialHtml, visible: true };
	return {
		state,
		empty() {
			state.html = "";
			return this;
		},
		hide() {
			state.visible = false;
			return this;
		},
		show() {
			state.visible = true;
			return this;
		},
		html(content) {
			if (content === undefined) return state.html;
			state.html = content;
			return this;
		},
		get() {
			return {};
		},
	};
}

function load_tool_env({ default_company = "Hashnate", bank_accounts = {} } = {}) {
	const calls = {
		frappe_calls: [],
		msgprints: [],
		throws: [],
		assigned_urls: [],
		form_handlers: {},
		queries: {},
	};

	const clickHandlers = {};
	const sandbox = {
		console,
		window: {
			location: {
				assign(url) {
					calls.assigned_urls.push(url);
				},
			},
		},
		set_field_options() {},
	};

	const jqueryFn = (target) => ({
		off() {
			return this;
		},
		on(eventName, selector, handler) {
			clickHandlers[`${eventName}:${selector}`] = handler;
			return this;
		},
		css() {
			return this;
		},
	});
	sandbox.$ = jqueryFn;

	sandbox.frappe = {
		provide(namespace) {
			let obj = sandbox;
			for (const part of namespace.split(".")) {
				obj[part] = obj[part] || {};
				obj = obj[part];
			}
		},
		defaults: {
			get_default(key) {
				return key === "company" ? default_company : null;
			},
		},
		datetime: {
			get_today: () => "2026-11-10",
			add_months: () => "2026-10-10",
			add_days: (d, n) => `${d}+${n}`,
		},
		ui: {
			Dialog: class {
				constructor(opts) {
					this.opts = opts;
					calls.dialogs = calls.dialogs || [];
					calls.dialogs.push(this);
				}
				show() {
					this.shown = true;
				}
				hide() {
					this.shown = false;
				}
			},
			form: {
				on(doctype, handlers) {
					calls.form_handlers[doctype] = handlers;
				},
			},
		},
		db: {
			get_value(doctype, name, field, cb) {
				if (doctype === "Bank Account") {
					cb(bank_accounts[name] || null);
				} else if (doctype === "Account") {
					cb({ account_currency: "LKR" });
				}
			},
		},
		call(opts) {
			calls.frappe_calls.push(opts);
			if (opts.method.endsWith("get_account_opening_balance")) {
				opts.callback?.({ message: 1000 });
			} else if (opts.method.endsWith("get_account_balance")) {
				opts.callback?.({ message: 2500 });
			} else if (opts.method.endsWith("get_bank_transactions")) {
				opts.callback?.({ message: [] });
			}
			return Promise.resolve({ message: 2500 });
		},
		require(_bundle, cb) {
			return Promise.resolve(cb());
		},
		msgprint(msg) {
			calls.msgprints.push(msg);
		},
		throw(msg) {
			calls.throws.push(msg);
			throw new Error(msg);
		},
		utils: {
			scroll_to() {},
			escape_html: (s) => s,
		},
		form: {
			formatters: {
				Date: (v) => v,
				Link: (v) => v,
			},
		},
		DataTable: class {
			constructor() {
				this.style = { scopeClass: "dt-scope" };
			}
		},
	};
	sandbox.__ = (text) => text;
	sandbox.format_currency = (v) => String(v);
	sandbox.erpnext = {
		accounts: {
			bank_reconciliation: {
				NumberCardManager: class {
					constructor(opts) {
						opts.$reconciliation_tool_cards.html("cards");
					}
				},
				DialogManager: class {},
			},
		},
	};

	vm.createContext(sandbox);
	vm.runInContext(fs.readFileSync(TOOL_SOURCE, "utf8"), sandbox, { filename: TOOL_SOURCE });
	vm.runInContext(fs.readFileSync(DT_SOURCE, "utf8"), sandbox, { filename: DT_SOURCE });

	const handlers = calls.form_handlers["Bank Reconciliation Tool"];
	const fields = {
		reconciliation_tool_cards: makeWrapper(),
		reconciliation_tool_dt: makeWrapper(),
		no_bank_transactions: makeWrapper(),
	};

	const frm = {
		doc: {
			doctype: "Bank Reconciliation Tool",
			name: "Bank Reconciliation Tool",
			company: "",
			bank_account: "",
			filter_by_reference_date: 0,
			bank_statement_from_date: "",
			bank_statement_to_date: "",
			from_reference_date: "",
			to_reference_date: "",
		},
		wrapper: {},
		events: handlers,
		set_query(fieldname, fn) {
			calls.queries[fieldname] = fn;
		},
		set_value(fieldname, value) {
			frm.doc[fieldname] = value;
			if (handlers[fieldname]) {
				handlers[fieldname](frm);
			}
			return Promise.resolve();
		},
		trigger(event) {
			if (handlers[event]) {
				return handlers[event](frm);
			}
			return Promise.resolve();
		},
		get_field(name) {
			return { $wrapper: fields[name] };
		},
		refresh_field() {},
		refresh_fields() {},
		disable_save() {},
		add_custom_button(label, fn) {
			calls.buttons = calls.buttons || {};
			calls.buttons[label] = fn;
		},
		change_custom_button_type() {},
		set_intro() {},
	};

	handlers.setup(frm);
	return { calls, frm, fields, handlers, clickHandlers, sandbox };
}

describe("Bank Reconciliation Tool QA fixes", () => {
	it("TC-UI-04: navigates to /banking when clicking banner link", () => {
		const { frm, handlers, clickHandlers, calls } = load_tool_env();
		handlers.refresh(frm);
		const handler = clickHandlers["click.banking_module_link:a[href='/banking']"];
		assert.ok(handler, "click handler for /banking link should be registered");
		let prevented = false;
		let stopped = false;
		handler({
			preventDefault() {
				prevented = true;
			},
			stopPropagation() {
				stopped = true;
			},
		});
		assert.equal(prevented, true);
		assert.equal(stopped, true);
		assert.deepEqual(calls.assigned_urls, ["/banking"]);
	});

	it("TC-FLT-03 & TC-FLT-11: changing or clearing Company clears Bank Account, cards, and stale rows", () => {
		const { frm, fields, handlers } = load_tool_env({
			bank_accounts: { "Bank A": { account: "GL Bank A" } },
		});
		handlers.onload(frm);
		frm.set_value("bank_account", "Bank A");
		fields.reconciliation_tool_cards.html("stale-cards");
		fields.reconciliation_tool_dt.html("stale-rows").show();

		frm.set_value("company", "Other Company");

		assert.equal(frm.doc.bank_account, "");
		assert.equal(fields.reconciliation_tool_cards.state.html, "");
		assert.equal(fields.reconciliation_tool_dt.state.html, "");
		assert.equal(fields.reconciliation_tool_dt.state.visible, false);
		assert.equal(fields.no_bank_transactions.state.visible, true);
	});

	it("TC-FLT-04: restricts Bank Account query and validates when Company is empty", () => {
		const { frm, calls } = load_tool_env();
		frm.doc.company = "";
		const emptyQuery = calls.queries.bank_account();
		assert.deepEqual(plain(emptyQuery), { filters: { name: ["=", ""] } });

		frm.set_value("bank_account", "Any Bank");
		assert.equal(frm.doc.bank_account, "");
		assert.equal(calls.msgprints.length, 1);
	});

	it("TC-FLT-06 & TC-FLT-08: Filter by Reference Date fetches transactions and unticking restores statement dates", async () => {
		const { frm, calls, handlers } = load_tool_env({
			bank_accounts: { "Bank A": { account: "GL Bank A" } },
		});
		handlers.onload(frm);
		frm.set_value("bank_account", "Bank A");

		frm.set_value("filter_by_reference_date", 1);
		assert.equal(frm.doc.bank_statement_from_date, "");
		assert.equal(frm.doc.bank_statement_to_date, "");

		frm.set_value("from_reference_date", "2026-11-03");
		frm.set_value("to_reference_date", "2026-11-08");

		calls.frappe_calls.length = 0;
		await handlers.make_reconciliation_tool(frm);

		const btCall = calls.frappe_calls.find((c) => c.method.endsWith("get_bank_transactions"));
		assert.ok(btCall, "get_bank_transactions must be called when Filter by Reference Date is active");
		assert.equal(btCall.args.from_date, "2026-11-03");
		assert.equal(btCall.args.to_date, "2026-11-08");

		// Untick Filter by Reference Date
		frm.set_value("filter_by_reference_date", 0);
		assert.equal(frm.doc.bank_statement_from_date, "2026-10-10");
		assert.equal(frm.doc.bank_statement_to_date, "2026-11-10");

		calls.frappe_calls.length = 0;
		await handlers.make_reconciliation_tool(frm);
		const restoredCall = calls.frappe_calls.find((c) => c.method.endsWith("get_bank_transactions"));
		assert.ok(restoredCall, "get_bank_transactions must be called after unticking Filter by Reference Date");
		assert.equal(restoredCall.args.from_date, "2026-10-10");
		assert.equal(restoredCall.args.to_date, "2026-11-10");
	});

	it("TC-UI-08: restores last filter state across SPA Back navigation without leaving broken stale rows", () => {
		const { frm, fields, handlers } = load_tool_env({
			bank_accounts: { "Bank A": { account: "GL Bank A" } },
		});
		handlers.onload(frm);
		frm.set_value("company", "Hashnate");
		frm.set_value("bank_account", "Bank A");

		// Simulate navigating back with wiped doc state and stale DOM
		frm.doc.company = "";
		frm.doc.bank_account = "";
		frm.doc.bank_statement_from_date = "";
		frm.doc.bank_statement_to_date = "";
		fields.reconciliation_tool_dt.html("stale");

		handlers.refresh(frm);

		assert.equal(frm.doc.company, "Hashnate");
		assert.equal(frm.doc.bank_account, "Bank A");
		assert.equal(frm.doc.bank_statement_from_date, "2026-10-10");
		assert.equal(frm.doc.bank_statement_to_date, "2026-11-10");
	});

	it("Dev 2 without SL Plugin: Auto Reconcile opens Exceptions Queue dialog and adds no SL Plugin button", () => {
		const { frm, handlers, calls } = load_tool_env({
			bank_accounts: { "Bank A": { account: "GL Bank A" } },
		});
		handlers.onload(frm);
		frm.set_value("bank_account", "Bank A");
		handlers.refresh(frm);

		assert.equal(calls.buttons["SL Plugin"], undefined);
		assert.ok(calls.buttons["Auto Reconcile"]);

		// Simulate Auto Reconcile returning unmatched exceptions
		const origCall = calls.frappe_calls;
		calls.frappe_calls.length = 0;
		const origFrappeCall = frm.trigger;
		calls.buttons["Auto Reconcile"]();
		const autoCall = origCall.find((c) => c.method.endsWith("auto_reconcile_vouchers"));
		assert.ok(autoCall, "auto_reconcile_vouchers must be called");
		autoCall.callback({
			message: {
				reconciled: [],
				partially_reconciled: [],
				exceptions: [
					{
						category: "NO_MATCH_FOUND",
						reason: "No matching voucher found",
						transaction: { date: "2026-11-05", description: "BANK CHARGES", withdrawal: 250, deposit: 0 },
						suggested_candidates: [],
					},
				],
			},
		});
		assert.equal(calls.dialogs.length, 1);
		assert.equal(calls.dialogs[0].shown, true);
	});

	it("BUG-002 & BUG-004: live-updates cards on closing balance entry and refreshes rows/cards on bank_account switch", async () => {
		const { frm, handlers, fields, calls, sandbox } = load_tool_env({
			bank_accounts: {
				"Bank A": { account: "GL Bank A" },
				"Bank B": { account: "GL Bank B" },
			},
		});
		const cardRenders = [];
		sandbox.erpnext.accounts.bank_reconciliation.NumberCardManager = class {
			constructor(opts) {
				cardRenders.push(opts);
				opts.$reconciliation_tool_cards.html(`closing=${opts.bank_statement_closing_balance}`);
			}
		};

		handlers.onload(frm);
		frm.set_value("company", "Hashnate");
		frm.set_value("bank_account", "Bank A");
		await Promise.resolve();
		await Promise.resolve();

		// BUG-002: changing closing balance re-renders cards immediately
		frm.doc.bank_statement_closing_balance = 15000;
		handlers.bank_statement_closing_balance(frm);
		assert.equal(cardRenders.at(-1).bank_statement_closing_balance, 15000);
		assert.equal(fields.reconciliation_tool_cards.state.html, "closing=15000");

		// BUG-004: switching bank_account clears previous rows and reloads transactions + cleared balance
		fields.reconciliation_tool_dt.html("old Bank A rows");
		calls.frappe_calls.length = 0;
		frm.set_value("bank_account", "Bank B");
		await Promise.resolve();
		await Promise.resolve();
		assert.ok(
			calls.frappe_calls.some((c) => c.method.endsWith("get_account_balance")),
			"switching bank account must fetch new cleared balance"
		);
		assert.ok(
			calls.frappe_calls.some((c) => c.method.endsWith("get_bank_transactions")),
			"switching bank account must refresh transactions"
		);
	});

	it("BUG-003: NumberCardManager labels cleared balance card accurately", () => {
		const numCardSource = fs.readFileSync(
			path.resolve(__dirname, "../../public/js/bank_reconciliation_tool/number_card.js"),
			"utf8"
		);
		const summaries = [];
		const ctx = {
			$: () => ({
				appendTo() {
					return this;
				},
				css() {
					return this;
				},
				show() {
					return this;
				},
				hide() {
					return this;
				},
			}),
			erpnext: { accounts: { bank_reconciliation: {} } },
			__: (t) => t,
			flt: (v) => Number(v) || 0,
			frappe: {
				provide(ns) {
					let obj = ctx;
					for (const part of ns.split(".")) {
						obj[part] = obj[part] || {};
						obj = obj[part];
					}
				},
				utils: {
					build_summary_item(opts) {
						summaries.push(opts);
						return {
							appendTo() {},
							find() {
								return {
									text() {},
									removeClass() {
										return this;
									},
									addClass() {
										return this;
									},
								};
							},
						};
					},
				},
			},
		};
		vm.createContext(ctx);
		vm.runInContext(numCardSource, ctx);
		new ctx.erpnext.accounts.bank_reconciliation.NumberCardManager({
			$reconciliation_tool_cards: {
				empty() {},
				append() {},
				css() {},
				show() {},
			},
			bank_statement_closing_balance: 15000,
			cleared_balance: 4000,
			currency: "LKR",
		});
		assert.equal(summaries[1].label, "Cleared Balance as per ERP");
		assert.equal(summaries[1].value, 4000);
		assert.equal(summaries[2].value, 11000);
	});

	it("BUG-001: Bank Statement Import download_template opens dialog and fetches template", async () => {
		const bsiSource = fs.readFileSync(
			path.resolve(__dirname, "../../accounts/doctype/bank_statement_import/bank_statement_import.js"),
			"utf8"
		);
		const bsiHandlers = {};
		const dialogs = [];
		const fetchCalls = [];
		const clickedLinks = [];
		const ctx = {
			__: (t) => t,
			URLSearchParams,
			URL: {
				createObjectURL: () => "blob:mock",
				revokeObjectURL() {},
			},
			document: {
				createElement: () => ({
					click() {
						clickedLinks.push(this.download);
					},
					remove() {},
				}),
				body: { appendChild() {} },
			},
			fetch: async (url, opts) => {
				fetchCalls.push({ url, opts });
				return { ok: true, blob: async () => new Blob(["Date,Deposit\n"]) };
			},
			frappe: {
				csrf_token: "tok-1",
				ui: {
					form: {
						on(dt, h) {
							bsiHandlers[dt] = h;
						},
					},
					Dialog: class {
						constructor(opts) {
							this.opts = opts;
							dialogs.push(this);
						}
						show() {
							this.shown = true;
						}
						hide() {
							this.shown = false;
						}
					},
				},
			},
		};
		vm.createContext(ctx);
		vm.runInContext(bsiSource, ctx);
		bsiHandlers["Bank Statement Import"].download_template({
			doc: { name: "BSI-001" },
			is_new: () => false,
		});
		assert.equal(dialogs.length, 1);
		assert.equal(dialogs[0].shown, true);
		dialogs[0].opts.primary_action({ file_type: "CSV" });
		await new Promise((r) => setTimeout(r, 10));
		assert.match(fetchCalls[0].url, /bank_statement_import\.download_template$/);
		assert.deepEqual(clickedLinks, ["Bank_Statement_Template.csv"]);
	});
});
