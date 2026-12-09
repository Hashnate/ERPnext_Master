from __future__ import annotations

import os
import re
import subprocess

import frappe
from frappe import _
from frappe.model.document import Document

APP_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*\Z")
REPO_LINK_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?/?\Z")
BRANCH_RE = re.compile(r"^[A-Za-z0-9_./-]+\Z")


def validate_app_inputs(app_name: str | None, repo_link: str | None, branch: str | None) -> tuple[str, str, str]:
	"""Validate app_name, repo_link, and branch against strict allowlists."""
	raw_values = (app_name or "", repo_link or "", branch or "")
	if any("\n" in v or "\r" in v for v in raw_values):
		frappe.throw(_("Inputs must not contain newline characters."), frappe.ValidationError)

	clean_app_name = raw_values[0].strip()
	clean_repo_link = raw_values[1].strip()
	clean_branch = raw_values[2].strip()

	if not APP_NAME_RE.match(clean_app_name):
		frappe.throw(
			_("App Name must start with a lowercase letter and contain only lowercase letters, digits, and underscores."),
			frappe.ValidationError,
		)

	if not REPO_LINK_RE.match(clean_repo_link):
		frappe.throw(
			_("Repo Link must be a valid HTTPS GitHub repository URL (https://github.com/owner/repo[.git])."),
			frappe.ValidationError,
		)

	if not BRANCH_RE.match(clean_branch) or ".." in clean_branch:
		frappe.throw(
			_("Branch contains invalid characters or '..'."),
			frappe.ValidationError,
		)

	return clean_app_name, clean_repo_link, clean_branch


class AppInstaller(Document):
	"""DocType controller for installing standalone Frappe apps from GitHub."""

	def validate(self) -> None:
		self.app_name, self.repo_link, self.branch = validate_app_inputs(
			self.app_name,
			self.repo_link,
			self.branch,
		)


@frappe.whitelist(methods=["POST"])
def enqueue_install(name: str) -> dict[str, str]:
	"""Validate permissions and inputs, mark Installing, and enqueue the background install job."""
	frappe.only_for("System Manager")

	doc = frappe.get_doc("App Installer", name)
	if doc.status == "Installing":
		frappe.throw(_("Installation is already in progress for {0}.").format(doc.app_name))

	validate_app_inputs(doc.app_name, doc.repo_link, doc.branch)

	doc.status = "Installing"
	doc.log = _("Queued installation for {0} ({1} @ {2})...\n").format(
		doc.app_name,
		doc.repo_link,
		doc.branch,
	)
	doc.save(ignore_permissions=True)
	frappe.db.commit()

	frappe.enqueue(
		"app_installer.app_installer.doctype.app_installer.app_installer._run_install_job",
		queue="long",
		timeout=1800,
		app_doc_name=doc.name,
	)

	return {"status": "Installing", "name": doc.name}


def _run_bench_step(cmd_list: list[str], bench_dir: str, logs: list[str]) -> bool:
	"""Run a single bench command without shell=True and append output to logs."""
	logs.append(f"$ {' '.join(cmd_list)}")
	result = subprocess.run(
		cmd_list,
		cwd=bench_dir,
		capture_output=True,
		text=True,
		check=False,
	)
	if result.stdout:
		logs.append(result.stdout.rstrip())
	if result.stderr:
		logs.append(result.stderr.rstrip())

	if result.returncode != 0:
		logs.append(f"[ERROR] Command exited with code {result.returncode}")
		return False
	return True


def _run_install_job(app_doc_name: str) -> None:
	"""Background worker that executes bench backup, get-app, install-app, migrate, build, and clear-cache."""
	doc = frappe.get_doc("App Installer", app_doc_name)
	logs: list[str] = []

	try:
		app_name, repo_link, branch = validate_app_inputs(doc.app_name, doc.repo_link, doc.branch)
		bench_dir = frappe.utils.get_bench_path()
		site = frappe.local.site
		app_dir = os.path.join(bench_dir, "apps", app_name)

		steps: list[tuple[str, list[str] | None, str | None]] = [
			("Site backup", ["bench", "--site", site, "backup"], None),
			(
				"Download repository",
				None
				if os.path.exists(app_dir)
				else ["bench", "get-app", "--branch", branch, "--skip-assets", repo_link],
				f"Skipping get-app: {app_dir} already exists." if os.path.exists(app_dir) else None,
			),
			(
				"Install app on site",
				None
				if app_name in (frappe.get_installed_apps() or [])
				else ["bench", "--site", site, "install-app", app_name],
				f"Skipping install-app: {app_name} is already installed on {site}."
				if app_name in (frappe.get_installed_apps() or [])
				else None,
			),
			("Migrate site", ["bench", "--site", site, "migrate"], None),
			("Build app assets", ["bench", "build", "--app", app_name], None),
			("Clear site cache", ["bench", "--site", site, "clear-cache"], None),
		]

		for label, cmd, skip_msg in steps:
			logs.append(f"=== {label} ===")
			if cmd is None:
				if skip_msg:
					logs.append(skip_msg)
				continue
			if not _run_bench_step(cmd, bench_dir, logs):
				doc.status = "Failed"
				doc.log = "\n".join(logs)
				doc.save(ignore_permissions=True)
				frappe.db.commit()
				return

		doc.status = "Installed"
		logs.append("=== Installation completed successfully ===")
		doc.log = "\n".join(logs)
		doc.save(ignore_permissions=True)
		frappe.db.commit()
	except Exception as exc:
		logs.append(f"[EXCEPTION] {exc}")
		doc.status = "Failed"
		doc.log = "\n".join(logs)
		doc.save(ignore_permissions=True)
		frappe.db.commit()
