(() => {
	"use strict";

	// BUG-001: Ensure Escape closes open Frappe filter popovers and restores focus to trigger
	function isElementVisible(el) {
		if (!el) return false;
		const style = window.getComputedStyle(el);
		return style.display !== "none" && style.visibility !== "hidden" && el.getClientRects().length > 0;
	}

	document.addEventListener(
		"keydown",
		(event) => {
			if (event.key !== "Escape") {
				return;
			}
			// Don't steal Escape if a nested popup inside the panel is open
			if (document.querySelector(".datepicker.active, .awesomplete > ul:not([hidden])")) {
				return;
			}
			const candidates = Array.from(
				document.querySelectorAll(
					'.es-popover.filter-popover[data-state="open"], .es-popover[data-state="open"], .popover.show .filter-popover, .filter-popover:not(.hide)'
				)
			).filter(isElementVisible);
			if (!candidates.length) {
				return;
			}
			const panel = candidates[candidates.length - 1];
			const popoverWrapper = panel.closest(".es-popover, .popover") || panel;
			const trigger =
				(popoverWrapper.id && document.querySelector(`[aria-controls="${popoverWrapper.id}"]`)) ||
				(panel.id && document.querySelector(`[aria-controls="${panel.id}"]`)) ||
				document.querySelector('.filter-button[aria-expanded="true"], .filter-section .filter-button');

			event.preventDefault();
			event.stopPropagation();

			if (popoverWrapper.hasAttribute("data-state")) {
				popoverWrapper.setAttribute("data-state", "closed");
			}
			popoverWrapper.classList.remove("show");
			if (panel !== popoverWrapper) {
				panel.classList.add("hide");
			}
			if (trigger && trigger.getAttribute("aria-expanded") === "true") {
				trigger.click();
			}
			if (isElementVisible(popoverWrapper)) {
				popoverWrapper.style.display = "none";
			}
			if (trigger && typeof trigger.focus === "function") {
				setTimeout(() => trigger.focus({ preventScroll: true }), 0);
			}
		},
		true
	);

	// BUG-003: Replace data-fieldtype="undefined" rendered by Frappe group-by sidebar items
	function sanitizeListSidebarFieldtypes(root = document) {
		const broken = root.querySelectorAll('.list-sidebar [data-fieldtype="undefined"]');
		broken.forEach((el) => {
			const fieldname = el.getAttribute("data-fieldname");
			if (fieldname === "owner" || fieldname === "assigned_to") {
				el.setAttribute("data-fieldtype", "Link");
			} else {
				el.removeAttribute("data-fieldtype");
			}
		});
	}

	// BUG-001 & BUG-002: Ensure workspace shortcut cards can receive keyboard focus cleanly
	function enhanceWorkspaceShortcuts(root = document) {
		const cards = root.querySelectorAll(".widget.shortcut-widget-box");
		cards.forEach((card) => {
			const focusable = card.querySelector("a, button, [tabindex]");
			if (!focusable && !card.hasAttribute("tabindex")) {
				card.setAttribute("tabindex", "0");
			}
		});
	}

	// BUG-002: Ensure global navbar search, Comments editor, and WorkSight page headings are accessible
	function enhanceGlobalAccessibility(root = document) {
		const navbarSearch = root.querySelector("#navbar-search");
		if (navbarSearch && !navbarSearch.getAttribute("aria-label")) {
			navbarSearch.setAttribute("aria-label", "Search or type a command");
		}

		const commentEditors = root.querySelectorAll('.ql-editor[contenteditable="true"], .comment-box .ql-editor');
		commentEditors.forEach((editor) => {
			if (!editor.getAttribute("aria-label")) {
				editor.setAttribute("aria-label", "Add a comment");
			}
		});

		const route = (window.frappe && frappe.get_route_str && frappe.get_route_str()) || "";
		if (route.toLowerCase().includes("worksight")) {
			const titleHeading = root.querySelector(".page-head h3.title-text");
			if (titleHeading && titleHeading.parentNode) {
				const h1 = document.createElement("h1");
				for (const attr of titleHeading.attributes) {
					h1.setAttribute(attr.name, attr.value);
				}
				h1.innerHTML = titleHeading.innerHTML;
				titleHeading.parentNode.replaceChild(h1, titleHeading);
			}
			root.querySelectorAll(".form-section .section-head, .timeline-head h4, .comment-box h4").forEach((el) => {
				if (el.tagName === "H4") {
					el.setAttribute("role", "heading");
					el.setAttribute("aria-level", "3");
				}
			});
		}
	}

	function runDomEnhancements() {
		sanitizeListSidebarFieldtypes();
		enhanceWorkspaceShortcuts();
		enhanceGlobalAccessibility();
	}

	if (document.readyState === "loading") {
		document.addEventListener("DOMContentLoaded", runDomEnhancements);
	} else {
		runDomEnhancements();
	}

	if (window.frappe && frappe.router && typeof frappe.router.on === "function") {
		frappe.router.on("change", () => {
			setTimeout(runDomEnhancements, 150);
		});
	}

	if (typeof MutationObserver !== "undefined") {
		const observer = new MutationObserver((mutations) => {
			for (const m of mutations) {
				if (m.addedNodes && m.addedNodes.length) {
					runDomEnhancements();
					break;
				}
			}
		});
		const startObserver = () => {
			if (document.body) {
				observer.observe(document.body, { childList: true, subtree: true });
			}
		};
		if (document.body) {
			startObserver();
		} else {
			document.addEventListener("DOMContentLoaded", startObserver);
		}
	}
})();
