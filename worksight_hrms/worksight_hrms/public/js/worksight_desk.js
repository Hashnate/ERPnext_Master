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
					'.filter-popover.popover.show, .filter-popover.show, .popover.show .filter-popover, .filter-popover, .es-popover.filter-popover[data-state="open"], .es-popover[data-state="open"]'
				)
			).filter(isElementVisible);
			if (!candidates.length) {
				return;
			}
			const panel = candidates[candidates.length - 1];
			const popoverWrapper = panel.closest(".es-popover, .popover") || panel;
			const visibleTriggers = Array.from(
				document.querySelectorAll(
					'.filter-button[aria-expanded="true"], .filter-section .filter-button, .filter-button'
				)
			).filter(isElementVisible);
			const trigger =
				(popoverWrapper.id &&
					document.querySelector(
						`[aria-describedby="${popoverWrapper.id}"], [aria-controls="${popoverWrapper.id}"]`
					)) ||
				(panel.id &&
					document.querySelector(
						`[aria-describedby="${panel.id}"], [aria-controls="${panel.id}"]`
					)) ||
				visibleTriggers[visibleTriggers.length - 1] ||
				document.querySelector(".filter-button");

			event.preventDefault();
			event.stopPropagation();
			if (typeof event.stopImmediatePropagation === "function") {
				event.stopImmediatePropagation();
			}

			if (window.jQuery && window.jQuery.fn && typeof window.jQuery.fn.popover === "function") {
				if (trigger) {
					window.jQuery(trigger).popover("hide");
				}
				window.jQuery(popoverWrapper).popover("hide");
			}
			if (popoverWrapper.hasAttribute("data-state")) {
				popoverWrapper.setAttribute("data-state", "closed");
			}
			popoverWrapper.classList.remove("show");
			if (panel !== popoverWrapper) {
				panel.classList.add("hide");
			}
			if (isElementVisible(popoverWrapper) && trigger) {
				trigger.click();
			}
			if (isElementVisible(popoverWrapper)) {
				popoverWrapper.style.display = "none";
			}
			if (trigger && typeof trigger.focus === "function") {
				trigger.focus({ preventScroll: true });
				setTimeout(() => trigger.focus({ preventScroll: true }), 0);
				setTimeout(() => trigger.focus({ preventScroll: true }), 80);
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
		if (
			navbarSearch &&
			!navbarSearch.getAttribute("aria-label") &&
			!navbarSearch.getAttribute("aria-labelledby")
		) {
			navbarSearch.setAttribute("aria-label", "Search or type a command");
		}

		const commentEditors = root.querySelectorAll('.ql-editor[contenteditable="true"], .comment-box .ql-editor, .ql-editor');
		commentEditors.forEach((editor) => {
			if (!editor.getAttribute("role")) {
				editor.setAttribute("role", "textbox");
			}
			if (!editor.getAttribute("aria-label") && !editor.getAttribute("aria-labelledby")) {
				editor.setAttribute("aria-label", "Add a comment");
			}
		});

		const route =
			((window.frappe && frappe.get_route_str && frappe.get_route_str()) || "") +
			" " +
			(window.location?.pathname || "");
		if (route.toLowerCase().includes("worksight")) {
			root.querySelectorAll(".page-head h3.title-text").forEach((titleHeading) => {
				if (titleHeading.parentNode) {
					const h1 = document.createElement("h1");
					for (const attr of titleHeading.attributes) {
						h1.setAttribute(attr.name, attr.value);
					}
					h1.setAttribute("role", "heading");
					h1.setAttribute("aria-level", "1");
					h1.innerHTML = titleHeading.innerHTML;
					titleHeading.parentNode.replaceChild(h1, titleHeading);
				}
			});
			root.querySelectorAll(".page-head .title-area").forEach((titleArea) => {
				if (!titleArea.querySelector('h1, [role="heading"][aria-level="1"]')) {
					const titleEl =
						titleArea.querySelector('[aria-current="page"], .breadcrumb-item:last-child, .title-text') ||
						titleArea.firstElementChild;
					if (titleEl && !titleEl.classList.contains("page-indicator-pill")) {
						titleEl.setAttribute("role", "heading");
						titleEl.setAttribute("aria-level", "1");
					}
				}
			});
			root.querySelectorAll(".section-head").forEach((el) => {
				if (!el.getAttribute("role")) {
					el.setAttribute("role", "heading");
				}
				if (!el.getAttribute("aria-level")) {
					el.setAttribute("aria-level", "2");
				}
			});
			root
				.querySelectorAll(
					".form-footer h4, .timeline-head h4, .comment-box h4, .new-timeline h4, .form-section h4, .layout-main-section h4"
				)
				.forEach((el) => {
					if (el.parentNode) {
						const h3 = document.createElement("h3");
						for (const attr of el.attributes) {
							h3.setAttribute(attr.name, attr.value);
						}
						h3.innerHTML = el.innerHTML;
						el.parentNode.replaceChild(h3, el);
					}
				});
		}
	}

	function runDomEnhancements() {
		sanitizeListSidebarFieldtypes();
		enhanceWorkspaceShortcuts();
		enhanceGlobalAccessibility();
	}

	function bindRouterHooks() {
		if (window.frappe && frappe.router && typeof frappe.router.on === "function" && !window.__ws_router_bound) {
			window.__ws_router_bound = true;
			frappe.router.on("change", () => {
				setTimeout(runDomEnhancements, 150);
				setTimeout(runDomEnhancements, 600);
			});
		}
	}

	if (document.readyState === "loading") {
		document.addEventListener("DOMContentLoaded", () => {
			runDomEnhancements();
			bindRouterHooks();
		});
	} else {
		runDomEnhancements();
		bindRouterHooks();
	}
	window.addEventListener("load", () => {
		runDomEnhancements();
		bindRouterHooks();
	});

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
