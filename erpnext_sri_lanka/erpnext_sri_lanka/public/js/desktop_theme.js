/* Enhance existing Desktop (/desk) tiles into Workspaces & Modules cards without adding extra items. */
(function () {
	const ARROW_SVG =
		'<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="5" y1="12" x2="19" y2="12"></line><polyline points="12 5 19 12 12 19"></polyline></svg>';

	function getExistingSubtitle(tile) {
		const label = tile.getAttribute("data-id") || tile.querySelector(".icon-title")?.textContent?.trim();
		if (!label || !Array.isArray(frappe.desktop_icons)) return "";

		const match = frappe.desktop_icons.find((icon) => icon.label === label);
		if (!match) return "";

		if (match.icon_type === "Folder" && Array.isArray(match.child_icons)) {
			const count = match.child_icons.filter((child) => !child.hidden).length;
			if (count > 0) {
				return __("{0} Workspaces", [count]);
			}
		}

		return match.description ? __(match.description) : "";
	}

	function enhanceDesktopPage() {
		if (!document.body.classList.contains("desktop-page")) return;

		const container = document.querySelector(".desktop-container > .icons-container");
		if (!container) return;

		if (!container.querySelector(".desktop-workspaces-header")) {
			const header = document.createElement("div");
			header.className = "desktop-workspaces-header";

			const title = document.createElement("h2");
			title.className = "desktop-workspaces-title";
			title.textContent = __("Workspaces & Modules");

			const subtitle = document.createElement("p");
			subtitle.className = "desktop-workspaces-subtitle";
			subtitle.textContent = __(
				"Select a module to manage business operations, workflows, and reports."
			);

			header.appendChild(title);
			header.appendChild(subtitle);
			container.prepend(header);
		}

		const tiles = container.querySelectorAll(":scope > .icons > .desktop-icon");
		tiles.forEach((tile) => {
			if (tile.classList.contains("add-new-icon")) return;

			const caption = tile.querySelector(".icon-caption");
			if (caption && !caption.querySelector(".icon-subtitle")) {
				const subText = getExistingSubtitle(tile);
				if (subText) {
					const sub = document.createElement("div");
					sub.className = "icon-subtitle";
					sub.textContent = subText;
					caption.appendChild(sub);
				}
			}

			if (!tile.querySelector(".desktop-card-arrow")) {
				const arrow = document.createElement("span");
				arrow.className = "desktop-card-arrow";
				arrow.innerHTML = ARROW_SVG;
				tile.appendChild(arrow);
			}
		});
	}

	function observeDesktop() {
		if (!document.body) return;
		const observer = new MutationObserver(() => {
			enhanceDesktopPage();
		});
		observer.observe(document.body, { childList: true, subtree: true });
		enhanceDesktopPage();
	}

	if (document.readyState === "loading") {
		document.addEventListener("DOMContentLoaded", observeDesktop);
	} else {
		observeDesktop();
	}

	$(document).on("desktop_screen", enhanceDesktopPage);
})();
