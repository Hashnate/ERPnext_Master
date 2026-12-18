(function () {
	function hideChairmanDashboardLink() {
		if (!window.frappe || !frappe.user) return;
		if (frappe.user.has_role("Chairman") || frappe.user.has_role("System Manager")) return;

		document.querySelectorAll('a[href*="chairman-crm-dashboard"], [data-label="Chairman\'s CRM Dashboard"]').forEach((el) => {
			const item = el.closest(".sidebar-item-container, .standard-sidebar-item, li") || el;
			item.style.display = "none";
		});
	}

	if (document.readyState === "loading") {
		document.addEventListener("DOMContentLoaded", hideChairmanDashboardLink);
	} else {
		hideChairmanDashboardLink();
	}

	const observer = new MutationObserver(hideChairmanDashboardLink);
	if (document.body) {
		observer.observe(document.body, { childList: true, subtree: true });
	}
})();
