frappe.pages["chairman-crm-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Chairman's CRM Dashboard"),
		single_column: true,
	});

	new ChairmanCRMDashboard(page);
};

const FILTER_DEFS = [
	{ key: "sales_rep", label: "Sales Representative" },
	{ key: "sales_staff_category", label: "Sales Staff Category" },
	{ key: "lead_type", label: "Lead Type" },
	{ key: "product", label: "Product Type" },
	{ key: "segment", label: "Segment" },
	{ key: "lead_status", label: "Lead Status" },
];

class ChairmanCRMDashboard {
	constructor(page) {
		this.page = page;
		this.mode = "auto";
		this.active_tab = "overview";
		this.last_data = null;
		this.filters = {
			sales_rep: [],
			sales_staff_category: [],
			lead_type: [],
			product: [],
			segment: [],
			lead_status: [],
			from_date: "",
			to_date: "",
		};
		this.charts = [];
		this.setup_container();
		this.load_data();

		$(document).on("click.crm_multiselect", (e) => {
			if (!$(e.target).closest(".crm-filter-field").length) {
				this.$root.find(".crm-multiselect-menu").removeClass("open");
			}
		});
	}

	setup_container() {
		this.page.main.html('<div class="chairman-crm-dashboard"></div>');
		this.$root = this.page.main.find(".chairman-crm-dashboard");
	}

	format_currency(val) {
		const num = Number(val || 0);
		return num.toLocaleString("en-US", {
			minimumFractionDigits: 2,
			maximumFractionDigits: 2,
		});
	}

	load_data() {
		frappe.call({
			method: "chairman_crm_dashboard.chairman_crm_dashboard.page.chairman_crm_dashboard.chairman_crm_dashboard.get_dashboard_data",
			args: {
				mode: this.mode,
				filters: JSON.stringify(this.filters),
			},
			freeze: true,
			callback: (r) => {
				if (r.message) {
					this.render(r.message);
				}
			},
		});
	}

	export_excel() {
		const url =
			"/api/method/chairman_crm_dashboard.chairman_crm_dashboard.page.chairman_crm_dashboard.chairman_crm_dashboard.export_excel";
		open_url_post(url, {
			mode: this.mode,
			filters: JSON.stringify(this.filters),
		});
	}

	multiselect_html(def, options) {
		const selected = this.filters[def.key] || [];
		const btnText =
			selected.length === 0
				? __("All")
				: selected.length === 1
					? selected[0]
					: __("{0} selected", [selected.length]);

		const optsHtml = (options || [])
			.map((opt) => {
				const checked = selected.includes(opt) ? "checked" : "";
				const escaped = frappe.utils.escape_html(opt);
				return `
					<label class="crm-multiselect-option">
						<input type="checkbox" data-filter-key="${def.key}" value="${escaped}" ${checked} />
						<span>${escaped}</span>
					</label>
				`;
			})
			.join("");

		return `
			<div class="crm-filter-field">
				<label class="crm-filter-label">${__(def.label)}</label>
				<button type="button" class="crm-multiselect-btn" data-toggle-menu="${def.key}">
					<span>${frappe.utils.escape_html(btnText)}</span>
					<span>▾</span>
				</button>
				<div class="crm-multiselect-menu" data-menu="${def.key}">
					${optsHtml || `<div class="text-muted small p-2">${__("No options")}</div>`}
				</div>
			</div>
		`;
	}

	render(data) {
		this.last_data = data;
		this.charts = [];
		const k = data.kpis;
		const cur = frappe.utils.escape_html(data.currency || "LKR");
		const modeLabel =
			data.source_mode === "live" ? __("Live ERPNext Data") : __("Illustrative Sample (PDF)");

		const filterBarHtml = `
			<div class="crm-filters-bar">
				${FILTER_DEFS.map((d) => this.multiselect_html(d, data.filter_options?.[d.key])).join("")}
				<div class="crm-filter-field">
					<label class="crm-filter-label">${__("Date Range")}</label>
					<div class="crm-date-range">
						<input type="date" class="crm-date-input" data-date-key="from_date" value="${frappe.utils.escape_html(this.filters.from_date || "")}" title="${__("From Date")}" />
						<input type="date" class="crm-date-input" data-date-key="to_date" value="${frappe.utils.escape_html(this.filters.to_date || "")}" title="${__("To Date")}" />
					</div>
				</div>
				<div class="crm-filter-actions">
					<button class="btn btn-default btn-sm" data-action="clear-filters">${__("Clear Filters")}</button>
				</div>
			</div>
		`;

		const tabs = [
			{ id: "overview", label: __("Consolidated Dashboard") },
			{ id: "rep", label: __("1. Sales Rep") },
			{ id: "product", label: __("2. Product") },
			{ id: "segment", label: __("3. Segment") },
			{ id: "lead_type", label: __("4. Lead Type") },
			{ id: "rep_x_type", label: __("5. Salesperson × Lead Type") },
			{ id: "type_x_product", label: __("6. Lead Type × Product") },
		];

		const tabsHtml = `
			<div class="crm-tabs">
				${tabs
					.map(
						(t) =>
							`<button type="button" class="crm-tab-btn ${this.active_tab === t.id ? "active" : ""}" data-tab="${t.id}">${t.label}</button>`
					)
					.join("")}
			</div>
		`;

		let tabBodyHtml = "";
		if (this.active_tab === "overview") {
			tabBodyHtml = this.render_overview_html(data, k, cur);
		} else if (this.active_tab === "rep") {
			tabBodyHtml = this.render_perf_report_html(
				__("Sales representative performance"),
				__("Sales Rep"),
				data.sales_rep_performance,
				cur
			);
		} else if (this.active_tab === "product") {
			tabBodyHtml =
				this.render_perf_report_html(
					__("Product performance"),
					__("Product Category"),
					data.product_performance,
					cur
				) +
				this.render_stage_report_html(
					__("Current stage by product category"),
					__("Product Category"),
					data.product_stage
				);
		} else if (this.active_tab === "segment") {
			tabBodyHtml =
				this.render_perf_report_html(
					__("Segment performance"),
					__("Segment"),
					data.segment_performance,
					cur
				) +
				this.render_stage_report_html(
					__("Current stage by segment"),
					__("Segment"),
					data.segment_stage
				);
		} else if (this.active_tab === "lead_type") {
			tabBodyHtml =
				this.render_perf_report_html(
					__("Lead type performance"),
					__("Lead Type"),
					data.lead_type_performance,
					cur
				) +
				this.render_stage_report_html(
					__("Current stage by lead type"),
					__("Lead Type"),
					data.lead_type_stage
				);
		} else if (this.active_tab === "rep_x_type") {
			tabBodyHtml = this.render_matrix_report_html(
				__("Salesperson by lead type"),
				__("Sales Rep"),
				data.salesperson_by_lead_type,
				cur
			);
		} else if (this.active_tab === "type_x_product") {
			tabBodyHtml = this.render_matrix_report_html(
				__("Lead type by product"),
				__("Lead Type"),
				data.lead_type_by_product,
				cur
			);
		}

		this.$root.html(`
			<div class="crm-dash-header">
				<div>
					<h1 class="crm-dash-title">${__("Chairman's CRM dashboard")}</h1>
					<p class="crm-dash-subtitle">
						${frappe.utils.escape_html(data.company)} | ${k.leads} ${__("matching CRM records")} | ${cur}
					</p>
				</div>
				<div class="crm-dash-controls">
					<span class="crm-mode-badge">${modeLabel}</span>
					<button class="btn btn-default btn-sm" data-action="toggle-mode">
						${data.source_mode === "sample" ? __("Use Live Data") : __("View Sample (PDF)")}
					</button>
					<button class="btn btn-default btn-sm" data-action="export-excel">
						${__("Export Excel (Filtered)")}
					</button>
					<button class="btn btn-primary btn-sm" data-action="refresh">
						${__("Refresh")}
					</button>
				</div>
			</div>

			${filterBarHtml}
			${tabsHtml}
			${tabBodyHtml}
		`);

		this.bind_actions();
		if (this.active_tab === "overview") {
			this.render_charts(data);
		}
	}

	render_overview_html(data, k, cur) {
		return `
			<div class="crm-kpi-strip">
				<div class="crm-kpi-card">
					<div class="crm-kpi-value">${k.leads}</div>
					<div class="crm-kpi-label">${__("Leads")}</div>
				</div>
				<div class="crm-kpi-card">
					<div class="crm-kpi-value">${k.open}</div>
					<div class="crm-kpi-label">${__("Open")}</div>
				</div>
				<div class="crm-kpi-card">
					<div class="crm-kpi-value">${k.won}</div>
					<div class="crm-kpi-label">${__("Won")}</div>
				</div>
				<div class="crm-kpi-card">
					<div class="crm-kpi-value">${k.lost}</div>
					<div class="crm-kpi-label">${__("Lost")}</div>
				</div>
				<div class="crm-kpi-card">
					<div class="crm-kpi-value">${Number(k.win_rate || 0).toFixed(1)}%</div>
					<div class="crm-kpi-label">${__("Win rate on closed leads")}</div>
				</div>
			</div>

			<div class="crm-value-bar">
				<div class="crm-value-col">
					<div class="crm-value-head">${__("Total estimated value")} (${cur})</div>
					<div class="crm-value-num">${this.format_currency(k.total_estimated_value)}</div>
				</div>
				<div class="crm-value-col">
					<div class="crm-value-head">${__("Open estimated value")} (${cur})</div>
					<div class="crm-value-num">${this.format_currency(k.open_estimated_value)}</div>
				</div>
				<div class="crm-value-col">
					<div class="crm-value-head">${__("Confirmed value")} (${cur})</div>
					<div class="crm-value-num">${this.format_currency(k.confirmed_value)}</div>
				</div>
				<div class="crm-value-col">
					<div class="crm-value-head">${__("Invoiced value")} (${cur})</div>
					<div class="crm-value-num">${this.format_currency(k.invoiced_value)}</div>
				</div>
			</div>

			<h3 class="crm-section-heading">${__("Management Review Charts (6 Reports)")}</h3>
			<div class="crm-charts-grid">
				${this.chart_card_html("chart-sales-rep", __("1. Sales representative performance"), __("Open, Won & Lost by rep"))}
				${this.chart_card_html("chart-product", __("2. Product performance"), __("Open, Won & Lost by product category"))}
				${this.chart_card_html("chart-segment", __("3. Segment performance"), __("Lead distribution by segment"))}
				${this.chart_card_html("chart-lead-type", __("4. Lead type performance"), __("Open, Won & Lost by lead type"))}
				${this.chart_card_html("chart-rep-lead-type", __("5. Salesperson by lead type"), __("Cross-tabulation of lead counts"))}
				${this.chart_card_html("chart-lead-type-product", __("6. Lead type by product"), __("Cross-tabulation of lead counts"))}
			</div>

			<h3 class="crm-section-heading">${__("Summary Breakdown Tables")}</h3>
			<div class="crm-tables-grid">
				${this.summary_table_html(__("Sales representative performance"), data.sales_rep_performance, cur)}
				${this.summary_table_html(__("Product performance"), data.product_performance, cur)}
				${this.summary_table_html(__("Segment performance"), data.segment_performance, cur)}
				${this.summary_table_html(__("Lead type performance"), data.lead_type_performance, cur)}
			</div>

			<h3 class="crm-section-heading">${__("Detailed Matching Leads")} (${data.detailed_leads.length})</h3>
			${this.detailed_leads_table_html(data.detailed_leads, cur)}
		`;
	}

	render_perf_report_html(title, dimLabel, rows, cur) {
		const totals = (rows || []).reduce(
			(acc, r) => {
				acc.leads += r.leads;
				acc.open += r.open;
				acc.won += r.won;
				acc.lost += r.lost;
				acc.invoiced_leads += r.invoiced_leads;
				acc.estimated_value += r.estimated_value;
				acc.confirmed_value += r.confirmed_value;
				acc.invoiced_value += r.invoiced_value;
				return acc;
			},
			{ leads: 0, open: 0, won: 0, lost: 0, invoiced_leads: 0, estimated_value: 0, confirmed_value: 0, invoiced_value: 0 }
		);
		const closed = totals.won + totals.lost;
		const totalWinRate = closed > 0 ? `${Math.round((totals.won / closed) * 100)}%` : "N/A";

		const bodyRows = (rows || [])
			.map((r) => {
				const wr = r.win_rate === null || r.win_rate === undefined ? "N/A" : `${Math.round(r.win_rate)}%`;
				return `
					<tr>
						<td>${frappe.utils.escape_html(r.name)}</td>
						<td class="num">${r.leads}</td>
						<td class="num">${r.open}</td>
						<td class="num">${r.won}</td>
						<td class="num">${r.lost}</td>
						<td class="num">${wr}</td>
						<td class="num">${r.invoiced_leads}</td>
						<td class="num">${this.format_currency(r.estimated_value)}</td>
						<td class="num">${this.format_currency(r.confirmed_value)}</td>
						<td class="num">${this.format_currency(r.invoiced_value)}</td>
					</tr>
				`;
			})
			.join("");

		return `
			<div class="crm-report-block">
				<h2 class="crm-report-title">${title}</h2>
				<p class="crm-report-note">${__("Counts are by lead. Values are {0}. Win rate is Won ÷ (Won + Lost); N/A indicates zero closed leads.", [cur])}</p>
				<div class="crm-table-card">
					<table class="crm-table">
						<thead>
							<tr>
								<th>${dimLabel}</th>
								<th class="num">${__("Leads")}</th>
								<th class="num">${__("Open")}</th>
								<th class="num">${__("Won")}</th>
								<th class="num">${__("Lost")}</th>
								<th class="num">${__("Win rate")}</th>
								<th class="num">${__("Invoiced leads")}</th>
								<th class="num">${__("Estimated value (all leads)")}</th>
								<th class="num">${__("Confirmed value")}</th>
								<th class="num">${__("Invoiced value")}</th>
							</tr>
						</thead>
						<tbody>${bodyRows || `<tr><td colspan="10" class="text-muted">${__("No matching records")}</td></tr>`}</tbody>
						<tfoot>
							<tr>
								<td>${__("Total")}</td>
								<td class="num">${totals.leads}</td>
								<td class="num">${totals.open}</td>
								<td class="num">${totals.won}</td>
								<td class="num">${totals.lost}</td>
								<td class="num">${totalWinRate}</td>
								<td class="num">${totals.invoiced_leads}</td>
								<td class="num">${this.format_currency(totals.estimated_value)}</td>
								<td class="num">${this.format_currency(totals.confirmed_value)}</td>
								<td class="num">${this.format_currency(totals.invoiced_value)}</td>
							</tr>
						</tfoot>
					</table>
				</div>
			</div>
		`;
	}

	render_stage_report_html(title, dimLabel, stageData) {
		const cols = stageData?.columns || [];
		const rows = stageData?.rows || [];
		const bodyRows = rows
			.map(
				(r) => `
				<tr>
					<td>${frappe.utils.escape_html(r.name)}</td>
					${cols.map((c) => `<td class="num">${r.stages[c] || 0}</td>`).join("")}
				</tr>
			`
			)
			.join("");

		return `
			<div class="crm-report-block">
				<h3 class="crm-report-subhead">${title}</h3>
				<div class="crm-table-card">
					<table class="crm-table">
						<thead>
							<tr>
								<th>${dimLabel}</th>
								${cols.map((c) => `<th class="num">${__(c)}</th>`).join("")}
							</tr>
						</thead>
						<tbody>${bodyRows || `<tr><td colspan="${cols.length + 1}" class="text-muted">${__("No matching records")}</td></tr>`}</tbody>
					</table>
				</div>
			</div>
		`;
	}

	render_matrix_report_html(title, rowLabel, matrix, cur) {
		const cols = matrix?.columns || [];
		const rows = matrix?.rows || [];

		const countColTotals = cols.map((c) => rows.reduce((s, r) => s + (r.counts[c] || 0), 0));
		const countGrandTotal = countColTotals.reduce((a, b) => a + b, 0);
		const countRowsHtml = rows
			.map((r) => {
				const rowSum = cols.reduce((s, c) => s + (r.counts[c] || 0), 0);
				return `
					<tr>
						<td>${frappe.utils.escape_html(r.name)}</td>
						${cols.map((c) => `<td class="num">${r.counts[c] || 0}</td>`).join("")}
						<td class="num"><strong>${rowSum}</strong></td>
					</tr>
				`;
			})
			.join("");

		const valColTotals = cols.map((c) => rows.reduce((s, r) => s + (r.values[c] || 0), 0));
		const valGrandTotal = valColTotals.reduce((a, b) => a + b, 0);
		const valRowsHtml = rows
			.map((r) => {
				const rowSum = cols.reduce((s, c) => s + (r.values[c] || 0), 0);
				return `
					<tr>
						<td>${frappe.utils.escape_html(r.name)}</td>
						${cols.map((c) => `<td class="num">${this.format_currency(r.values[c] || 0)}</td>`).join("")}
						<td class="num"><strong>${this.format_currency(rowSum)}</strong></td>
					</tr>
				`;
			})
			.join("");

		return `
			<div class="crm-report-block">
				<h2 class="crm-report-title">${title}</h2>
				<p class="crm-report-note">${__("Cross-tabulation of matching leads. Financial values are in {0}.", [cur])}</p>

				<h3 class="crm-report-subhead">${__("Lead count")}</h3>
				<div class="crm-table-card">
					<table class="crm-table">
						<thead>
							<tr>
								<th>${rowLabel}</th>
								${cols.map((c) => `<th class="num">${frappe.utils.escape_html(c)}</th>`).join("")}
								<th class="num">${__("Total")}</th>
							</tr>
						</thead>
						<tbody>${countRowsHtml || `<tr><td colspan="${cols.length + 2}" class="text-muted">${__("No matching records")}</td></tr>`}</tbody>
						<tfoot>
							<tr>
								<td>${__("Total")}</td>
								${countColTotals.map((t) => `<td class="num">${t}</td>`).join("")}
								<td class="num">${countGrandTotal}</td>
							</tr>
						</tfoot>
					</table>
				</div>

				<h3 class="crm-report-subhead">${__("Estimated value across all leads")}</h3>
				<div class="crm-table-card">
					<table class="crm-table">
						<thead>
							<tr>
								<th>${rowLabel}</th>
								${cols.map((c) => `<th class="num">${frappe.utils.escape_html(c)}</th>`).join("")}
								<th class="num">${__("Total")}</th>
							</tr>
						</thead>
						<tbody>${valRowsHtml || `<tr><td colspan="${cols.length + 2}" class="text-muted">${__("No matching records")}</td></tr>`}</tbody>
						<tfoot>
							<tr>
								<td>${__("Total")}</td>
								${valColTotals.map((t) => `<td class="num">${this.format_currency(t)}</td>`).join("")}
								<td class="num">${this.format_currency(valGrandTotal)}</td>
							</tr>
						</tfoot>
					</table>
				</div>
			</div>
		`;
	}

	chart_card_html(id, title, subtitle) {
		return `
			<div class="crm-chart-card">
				<div class="crm-chart-card-head">
					<h4 class="crm-chart-title">${title}</h4>
					<span class="crm-chart-sub">${subtitle}</span>
				</div>
				<div id="${id}"></div>
			</div>
		`;
	}

	summary_table_html(heading, rows, cur) {
		const bodyRows = (rows || [])
			.map(
				(r) => `
				<tr>
					<td>${frappe.utils.escape_html(r.name)}</td>
					<td class="num">${r.leads}</td>
					<td class="num">${this.format_currency(r.open_estimated_value)}</td>
				</tr>`
			)
			.join("");

		return `
			<div class="crm-table-card">
				<table class="crm-table">
					<thead>
						<tr>
							<th>${heading}</th>
							<th class="num">${__("Leads")}</th>
							<th class="num">${__("Open est.")} (${cur})</th>
						</tr>
					</thead>
					<tbody>${bodyRows || `<tr><td colspan="3" class="text-muted">${__("No matching records")}</td></tr>`}</tbody>
				</table>
			</div>
		`;
	}

	detailed_leads_table_html(rows, cur) {
		const bodyRows = (rows || [])
			.map(
				(r) => `
				<tr>
					<td>${frappe.utils.escape_html(r.name)}</td>
					<td>${frappe.utils.escape_html(r.lead_name || "")}</td>
					<td>${frappe.utils.escape_html(r.lead_date || "")}</td>
					<td>${frappe.utils.escape_html(r.sales_rep)}</td>
					<td>${frappe.utils.escape_html(r.sales_staff_category)}</td>
					<td>${frappe.utils.escape_html(r.lead_type)}</td>
					<td>${frappe.utils.escape_html(r.product)}</td>
					<td>${frappe.utils.escape_html(r.segment)}</td>
					<td>${frappe.utils.escape_html(r.lead_status)}</td>
					<td class="num">${this.format_currency(r.estimated_value)}</td>
					<td class="num">${this.format_currency(r.confirmed_value)}</td>
					<td class="num">${this.format_currency(r.invoiced_value)}</td>
				</tr>`
			)
			.join("");

		return `
			<div class="crm-table-card">
				<table class="crm-table">
					<thead>
						<tr>
							<th>${__("Lead ID")}</th>
							<th>${__("Lead Name")}</th>
							<th>${__("Date")}</th>
							<th>${__("Sales Rep")}</th>
							<th>${__("Staff Category")}</th>
							<th>${__("Lead Type")}</th>
							<th>${__("Product")}</th>
							<th>${__("Segment")}</th>
							<th>${__("Status")}</th>
							<th class="num">${__("Est. Value")} (${cur})</th>
							<th class="num">${__("Confirmed")} (${cur})</th>
							<th class="num">${__("Invoiced")} (${cur})</th>
						</tr>
					</thead>
					<tbody>${bodyRows || `<tr><td colspan="12" class="text-muted">${__("No matching records")}</td></tr>`}</tbody>
				</table>
			</div>
		`;
	}

	bind_actions() {
		this.$root.find("[data-tab]").on("click", (e) => {
			this.active_tab = $(e.currentTarget).attr("data-tab");
			if (this.last_data) this.render(this.last_data);
		});

		this.$root.find('[data-action="refresh"]').on("click", () => this.load_data());
		this.$root.find('[data-action="export-excel"]').on("click", () => this.export_excel());
		this.$root.find('[data-action="toggle-mode"]').on("click", () => {
			this.mode = this.mode === "sample" ? "live" : "sample";
			this.load_data();
		});
		this.$root.find('[data-action="clear-filters"]').on("click", () => {
			this.filters = {
				sales_rep: [],
				sales_staff_category: [],
				lead_type: [],
				product: [],
				segment: [],
				lead_status: [],
				from_date: "",
				to_date: "",
			};
			this.load_data();
		});

		this.$root.find("[data-toggle-menu]").on("click", (e) => {
			const key = $(e.currentTarget).attr("data-toggle-menu");
			const $menu = this.$root.find(`[data-menu="${key}"]`);
			const isOpen = $menu.hasClass("open");
			this.$root.find(".crm-multiselect-menu").removeClass("open");
			if (!isOpen) $menu.addClass("open");
		});

		this.$root.find("input[data-filter-key]").on("change", (e) => {
			const key = $(e.currentTarget).attr("data-filter-key");
			const vals = [];
			this.$root.find(`input[data-filter-key="${key}"]:checked`).each((_, el) => {
				vals.push($(el).val());
			});
			this.filters[key] = vals;
			this.load_data();
		});

		this.$root.find("input[data-date-key]").on("change", (e) => {
			const key = $(e.currentTarget).attr("data-date-key");
			this.filters[key] = $(e.currentTarget).val();
			this.load_data();
		});
	}

	render_charts(data) {
		const statusColors = ["#11374d", "#0d745a", "#dc2626"];
		const palette = ["#11374d", "#0d745a", "#2b8cbe", "#f59e0b", "#64748b", "#8b5cf6"];

		if (!data.sales_rep_performance.length) return;

		this.make_chart("#chart-sales-rep", {
			data: {
				labels: data.sales_rep_performance.map((r) => r.name),
				datasets: [
					{ name: __("Open"), values: data.sales_rep_performance.map((r) => r.open) },
					{ name: __("Won"), values: data.sales_rep_performance.map((r) => r.won) },
					{ name: __("Lost"), values: data.sales_rep_performance.map((r) => r.lost) },
				],
			},
			type: "bar",
			height: 260,
			colors: statusColors,
			barOptions: { stacked: true, spaceRatio: 0.45 },
		});

		this.make_chart("#chart-product", {
			data: {
				labels: data.product_performance.map((r) => r.name),
				datasets: [
					{ name: __("Open"), values: data.product_performance.map((r) => r.open) },
					{ name: __("Won"), values: data.product_performance.map((r) => r.won) },
					{ name: __("Lost"), values: data.product_performance.map((r) => r.lost) },
				],
			},
			type: "bar",
			height: 260,
			colors: statusColors,
			barOptions: { stacked: true, spaceRatio: 0.45 },
		});

		this.make_chart("#chart-segment", {
			data: {
				labels: data.segment_performance.map((r) => r.name),
				datasets: [{ name: __("Leads"), values: data.segment_performance.map((r) => r.leads) }],
			},
			type: "donut",
			height: 260,
			colors: ["#11374d", "#64748b", "#0d745a"],
		});

		this.make_chart("#chart-lead-type", {
			data: {
				labels: data.lead_type_performance.map((r) => r.name),
				datasets: [
					{ name: __("Open"), values: data.lead_type_performance.map((r) => r.open) },
					{ name: __("Won"), values: data.lead_type_performance.map((r) => r.won) },
					{ name: __("Lost"), values: data.lead_type_performance.map((r) => r.lost) },
				],
			},
			type: "bar",
			height: 260,
			colors: statusColors,
			barOptions: { stacked: true, spaceRatio: 0.45 },
		});

		const repMatrix = data.salesperson_by_lead_type;
		this.make_chart("#chart-rep-lead-type", {
			data: {
				labels: repMatrix.rows.map((r) => r.name),
				datasets: repMatrix.columns.map((col) => ({
					name: col,
					values: repMatrix.rows.map((r) => r.counts[col] || 0),
				})),
			},
			type: "bar",
			height: 260,
			colors: palette,
			barOptions: { stacked: true, spaceRatio: 0.45 },
		});

		const prodMatrix = data.lead_type_by_product;
		this.make_chart("#chart-lead-type-product", {
			data: {
				labels: prodMatrix.rows.map((r) => r.name),
				datasets: prodMatrix.columns.map((col) => ({
					name: col,
					values: prodMatrix.rows.map((r) => r.counts[col] || 0),
				})),
			},
			type: "bar",
			height: 260,
			colors: palette,
			barOptions: { stacked: true, spaceRatio: 0.45 },
		});
	}

	make_chart(selector, options) {
		const el = this.$root.find(selector)[0];
		if (!el) return;
		this.charts.push(new frappe.Chart(el, options));
	}
}
