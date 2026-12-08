# Copyright (c) 2026, Hashnate and contributors
# For license information, please see license.txt

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_bench_path

ALLOWED_REPO_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?/?$")
APP_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9_./-]+$")


def has_app_permission() -> bool:
	"""Allow App Installer Desk access for System Manager or roles with App Installer read permission."""
	if "System Manager" in frappe.get_roles():
		return True
	return bool(frappe.has_permission("App Installer", "read"))


def _ensure_access(ptype: str = "write", doc: Document | None = None) -> None:
	"""Ensure the current user is System Manager or has the requested App Installer permission."""
	if frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles():
		return
	if not frappe.has_permission("App Installer", ptype, doc=doc):
		frappe.throw(_("You do not have permission to {0} App Installer.").format(ptype), frappe.PermissionError)


def validate_install_inputs(app_name: str, repo_link: str, branch: str) -> tuple[str, str, str]:
	"""Validate and normalize app_name, repo_link, and branch against strict allowlists."""
	clean_app = (app_name or "").strip()
	clean_repo = (repo_link or "").strip().rstrip("/")
	clean_branch = (branch or "").strip()

	if not APP_NAME_RE.match(clean_app):
		frappe.throw(
			_("App Name must start with a lowercase letter and contain only lowercase letters, numbers, or underscores.")
		)

	if not ALLOWED_REPO_RE.match(clean_repo):
		frappe.throw(
			_("Repo Link must be a valid https://github.com/<owner>/<repo> URL.")
		)

	if not BRANCH_RE.match(clean_branch) or ".." in clean_branch:
		frappe.throw(_("Branch contains invalid characters."))

	return clean_app, clean_repo, clean_branch


class AppInstaller(Document):
	def validate(self):
		self.app_name, self.repo_link, self.branch = validate_install_inputs(
			self.app_name, self.repo_link, self.branch
		)


@frappe.whitelist(methods=["POST"])
def add_new_app(
	app_name: str,
	repo_link: str,
	branch: str = "main",
	install_now: int | bool = 0,
	force_install: int | bool = 0,
) -> dict:
	"""Create (or update) an App Installer record and optionally queue installation."""
	_ensure_access("create")
	clean_app, clean_repo, clean_branch = validate_install_inputs(app_name, repo_link, branch or "main")
	force_flag = 1 if frappe.utils.cint(force_install) else 0

	if frappe.db.exists("App Installer", clean_app):
		doc = frappe.get_doc("App Installer", clean_app)
		_ensure_access("write", doc=doc)
		if doc.status == "Installing":
			frappe.throw(_("Installation is already in progress for {0}.").format(doc.app_name))
		doc.repo_link = clean_repo
		doc.branch = clean_branch
		doc.force_install = force_flag
		doc.save()
	else:
		doc = frappe.get_doc(
			{
				"doctype": "App Installer",
				"app_name": clean_app,
				"repo_link": clean_repo,
				"branch": clean_branch,
				"force_install": force_flag,
				"status": "Not Installed",
			}
		)
		doc.insert()

	frappe.db.commit()

	if frappe.utils.cint(install_now):
		return enqueue_install(doc.name)

	return {"status": doc.status, "name": doc.name}


@frappe.whitelist(methods=["POST"])
def enqueue_install(name: str) -> dict:
	"""Queue background installation for an App Installer record."""
	_ensure_access("write")

	doc = frappe.get_doc("App Installer", name)
	_ensure_access("write", doc=doc)
	doc.app_name, doc.repo_link, doc.branch = validate_install_inputs(
		doc.app_name, doc.repo_link, doc.branch
	)

	if doc.status == "Installing":
		frappe.throw(_("Installation is already in progress for {0}.").format(doc.app_name))

	doc.status = "Installing"
	doc.log = _("Queued installation for {0} ({1} @ {2})...\n").format(
		doc.app_name, doc.repo_link, doc.branch
	)
	doc.save(ignore_permissions=True)
	frappe.db.commit()

	frappe.enqueue(
		"app_installer.app_installer.doctype.app_installer.app_installer._run_install_job",
		queue="long",
		timeout=1800,
		app_doc_name=doc.name,
	)
	return {"status": doc.status, "name": doc.name}


def _get_bench_executable() -> str:
	"""Locate the bench CLI binary inside the active virtualenv, PATH, or common locations."""
	candidates = [
		os.path.join(os.path.dirname(sys.executable), "bench"),
		shutil.which("bench"),
		os.path.expanduser("~/.local/bin/bench"),
		"/usr/local/bin/bench",
		"/usr/bin/bench",
	]
	for candidate in candidates:
		if candidate and os.path.isfile(candidate):
			return candidate
	return "bench"


def _run_step(cmd: list[str], cwd: str, logs: list[str]) -> bool:
	"""Execute a single bench command without shell interpolation and append its output."""
	logs.append(f"$ {' '.join(cmd)}")
	result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
	if result.stdout:
		logs.append(result.stdout.strip())
	if result.stderr:
		logs.append(result.stderr.strip())
	logs.append(f"[exit {result.returncode}]\n")
	return result.returncode == 0


def _run_install_job(app_doc_name: str) -> None:
	"""Background worker: backup, get-app, install-app, migrate, build, and clear-cache."""
	doc = frappe.get_doc("App Installer", app_doc_name)
	app_name, repo_link, branch = validate_install_inputs(doc.app_name, doc.repo_link, doc.branch)

	bench_dir = get_bench_path()
	bench_bin = _get_bench_executable()
	site = frappe.local.site
	logs: list[str] = [doc.log or ""]

	steps: list[list[str]] = [
		[bench_bin, "--site", site, "backup"],
	]

	app_dir = os.path.join(bench_dir, "apps", app_name)
	if os.path.exists(app_dir):
		logs.append(f"App directory already exists at {app_dir}; skipping get-app.\n")
	else:
		steps.append([bench_bin, "get-app", app_name, repo_link, "--branch", branch, "--skip-assets"])

	if app_name in frappe.get_installed_apps():
		logs.append(f"App '{app_name}' is already installed on site '{site}'; skipping install-app.\n")
	else:
		install_cmd = [bench_bin, "--site", site, "install-app", app_name]
		if frappe.utils.cint(getattr(doc, "force_install", 0)):
			install_cmd.append("--force")
		steps.append(install_cmd)

	steps.extend(
		[
			[bench_bin, "--site", site, "migrate"],
			[bench_bin, "build", "--app", app_name],
			[bench_bin, "--site", site, "clear-cache"],
		]
	)

	success = True
	try:
		for cmd in steps:
			if not _run_step(cmd, bench_dir, logs):
				success = False
				break
	except Exception as exc:
		logs.append(f"Unexpected error: {exc}")
		success = False

	if success:
		logs.append(
			"Install completed. Restart bench (e.g. Ctrl+C and re-run `bench start`, or `bench restart` on production) to load the new app."
		)

	doc.reload()
	doc.status = "Installed" if success else "Failed"
	doc.log = "\n".join(part for part in logs if part)
	doc.save(ignore_permissions=True)
	frappe.db.commit()
