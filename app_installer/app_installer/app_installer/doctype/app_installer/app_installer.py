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
from frappe.utils import get_bench_path, now_datetime

ALLOWED_REPO_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?/?$")
APP_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9_./-]+$")
VERSION_RE = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")
SSH_GITHUB_RE = re.compile(r"^git@github\.com:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?)$")
PROTECTED_CORE_APPS = frozenset({"frappe", "erpnext", "hrms", "payments", "webshop", "app_installer"})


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

	if doc.status in ("Installing", "Uninstalling") or doc.update_status == "Updating":
		frappe.throw(_("Installation, update, or uninstall is already in progress for {0}.").format(doc.app_name))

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
	if success:
		installed_ver = _read_local_app_version(app_dir, app_name)
		doc.installed_version = installed_ver
		doc.available_version = installed_ver
		doc.update_status = "Up to Date"
		doc.commits_behind = 0
		doc.last_checked = now_datetime()
	doc.log = "\n".join(part for part in logs if part)
	doc.save(ignore_permissions=True)
	frappe.db.commit()


def _parse_version_from_init(content: str) -> str:
	"""Extract __version__ string from an __init__.py file."""
	match = VERSION_RE.search(content or "")
	return match.group(1).strip() if match else ""


def _read_local_app_version(app_dir: str, app_name: str) -> str:
	"""Read local __version__ from apps/<app_name>/<app_name>/__init__.py or imported module."""
	init_path = os.path.join(app_dir, app_name, "__init__.py")
	if os.path.isfile(init_path):
		try:
			with open(init_path, encoding="utf-8") as handle:
				version = _parse_version_from_init(handle.read())
			if version:
				return version
		except OSError:
			pass
	try:
		mod = frappe.get_module(app_name)
		return str(getattr(mod, "__version__", "") or "")
	except Exception:
		return ""


def _normalize_github_url(remote_url: str) -> str:
	"""Convert SSH or trailing-slash GitHub remote URLs into allowlisted HTTPS format."""
	clean = (remote_url or "").strip().rstrip("/")
	ssh_match = SSH_GITHUB_RE.match(clean)
	if ssh_match:
		clean = f"https://github.com/{ssh_match.group(1)}"
	return clean


def _run_git(app_dir: str, args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
	"""Execute a git command in app_dir without shell interpolation."""
	return subprocess.run(
		["git", *args],
		cwd=app_dir,
		capture_output=True,
		text=True,
		check=False,
		timeout=timeout,
	)


def _read_remote_app_version(app_dir: str, app_name: str, ref: str) -> str:
	"""Read __version__ from a fetched git ref (e.g. origin/main) without modifying working tree."""
	res = _run_git(app_dir, ["show", f"{ref}:{app_name}/__init__.py"])
	if res.returncode == 0 and res.stdout:
		return _parse_version_from_init(res.stdout)
	return ""


def _check_app_update(doc: Document) -> dict:
	"""Fetch remote branch for an app and update version/update fields on its App Installer doc."""
	app_name, _repo, branch = validate_install_inputs(doc.app_name, doc.repo_link, doc.branch)
	app_dir = os.path.join(get_bench_path(), "apps", app_name)

	installed_ver = _read_local_app_version(app_dir, app_name)
	doc.installed_version = installed_ver
	doc.last_checked = now_datetime()

	if not os.path.isdir(os.path.join(app_dir, ".git")):
		doc.available_version = installed_ver
		doc.commits_behind = 0
		doc.update_status = "Unknown"
		doc.save(ignore_permissions=True)
		return {"name": doc.name, "update_status": doc.update_status, "installed_version": installed_ver}

	fetch_res = _run_git(app_dir, ["fetch", "origin", branch], timeout=45)
	if fetch_res.returncode != 0:
		doc.update_status = "Unknown"
		doc.save(ignore_permissions=True)
		return {
			"name": doc.name,
			"update_status": doc.update_status,
			"installed_version": installed_ver,
			"error": (fetch_res.stderr or fetch_res.stdout or "").strip(),
		}

	remote_ref = f"origin/{branch}"
	count_res = _run_git(app_dir, ["rev-list", "--count", f"HEAD..{remote_ref}"])
	commits_behind = int(count_res.stdout.strip()) if count_res.returncode == 0 and count_res.stdout.strip().isdigit() else 0

	log_res = _run_git(app_dir, ["log", "-1", "--format=%h %s", remote_ref])
	latest_summary = log_res.stdout.strip() if log_res.returncode == 0 else ""

	remote_ver = _read_remote_app_version(app_dir, app_name, remote_ref) or installed_ver
	has_update = commits_behind > 0 or (bool(remote_ver) and bool(installed_ver) and remote_ver != installed_ver)

	doc.available_version = remote_ver
	doc.commits_behind = commits_behind
	doc.latest_commit_summary = latest_summary[:500]
	doc.update_status = "Update Available" if has_update else "Up to Date"
	doc.save(ignore_permissions=True)

	return {
		"name": doc.name,
		"installed_version": doc.installed_version,
		"available_version": doc.available_version,
		"commits_behind": doc.commits_behind,
		"update_status": doc.update_status,
		"latest_commit_summary": doc.latest_commit_summary,
	}


@frappe.whitelist(methods=["POST"])
def check_updates(name: str | None = None) -> dict:
	"""Check GitHub for updates on a single App Installer record or all installed records."""
	_ensure_access("write")
	results = []
	if name:
		doc = frappe.get_doc("App Installer", name)
		_ensure_access("write", doc=doc)
		results.append(_check_app_update(doc))
	else:
		names = frappe.get_all("App Installer", filters={"status": ["!=", "Installing"]}, pluck="name")
		for doc_name in names:
			doc = frappe.get_doc("App Installer", doc_name)
			if os.path.isdir(os.path.join(get_bench_path(), "apps", doc.app_name)):
				results.append(_check_app_update(doc))

	frappe.db.commit()
	updates_available = sum(1 for r in results if r.get("update_status") == "Update Available")
	return {"checked": len(results), "updates_available": updates_available, "results": results}


@frappe.whitelist(methods=["POST"])
def sync_installed_apps() -> dict:
	"""Register all installed bench apps in App Installer with their current versions."""
	_ensure_access("create")
	bench_dir = get_bench_path()
	synced = 0
	skipped = []

	for app_name in frappe.get_installed_apps():
		if not APP_NAME_RE.match(app_name):
			skipped.append(app_name)
			continue
		app_dir = os.path.join(bench_dir, "apps", app_name)
		version = _read_local_app_version(app_dir, app_name)

		if frappe.db.exists("App Installer", app_name):
			doc = frappe.get_doc("App Installer", app_name)
			doc.installed_version = version
			if not doc.available_version:
				doc.available_version = version
			if doc.status != "Installed":
				doc.status = "Installed"
			doc.save(ignore_permissions=True)
			synced += 1
			continue

		remote_res = _run_git(app_dir, ["remote", "get-url", "origin"]) if os.path.isdir(app_dir) else None
		branch_res = _run_git(app_dir, ["rev-parse", "--abbrev-ref", "HEAD"]) if os.path.isdir(app_dir) else None
		repo_url = _normalize_github_url(remote_res.stdout if remote_res and remote_res.returncode == 0 else "")
		branch = (branch_res.stdout.strip() if branch_res and branch_res.returncode == 0 else "") or "main"
		if branch == "HEAD":
			branch = "main"

		if not ALLOWED_REPO_RE.match(repo_url) or not BRANCH_RE.match(branch) or ".." in branch:
			skipped.append(app_name)
			continue

		doc = frappe.get_doc(
			{
				"doctype": "App Installer",
				"app_name": app_name,
				"repo_link": repo_url,
				"branch": branch,
				"status": "Installed",
				"installed_version": version,
				"available_version": version,
				"update_status": "Unknown",
			}
		)
		doc.insert(ignore_permissions=True)
		synced += 1

	frappe.db.commit()
	return {"synced": synced, "skipped": skipped}


@frappe.whitelist(methods=["POST"])
def enqueue_update(name: str) -> dict:
	"""Queue background git pull + migrate + build + clear-cache for an App Installer record."""
	_ensure_access("write")
	doc = frappe.get_doc("App Installer", name)
	_ensure_access("write", doc=doc)
	app_name, repo_link, branch = validate_install_inputs(doc.app_name, doc.repo_link, doc.branch)

	if doc.status in ("Installing", "Uninstalling") or doc.update_status == "Updating":
		frappe.throw(_("Installation, update, or uninstall is already in progress for {0}.").format(app_name))

	app_dir = os.path.join(get_bench_path(), "apps", app_name)
	if not os.path.isdir(os.path.join(app_dir, ".git")):
		frappe.throw(_("App directory {0} is not a git repository; please install it first.").format(app_dir))

	doc.update_status = "Updating"
	doc.log = _("Queued update for {0} ({1} @ {2})...\n").format(app_name, repo_link, branch)
	doc.save(ignore_permissions=True)
	frappe.db.commit()

	frappe.enqueue(
		"app_installer.app_installer.doctype.app_installer.app_installer._run_update_job",
		queue="long",
		timeout=1800,
		app_doc_name=doc.name,
	)
	return {"update_status": doc.update_status, "name": doc.name}


def _run_update_job(app_doc_name: str) -> None:
	"""Background worker: backup, git pull, migrate, build, and clear-cache."""
	doc = frappe.get_doc("App Installer", app_doc_name)
	app_name, _repo, branch = validate_install_inputs(doc.app_name, doc.repo_link, doc.branch)

	bench_dir = get_bench_path()
	bench_bin = _get_bench_executable()
	site = frappe.local.site
	app_dir = os.path.join(bench_dir, "apps", app_name)
	logs: list[str] = [doc.log or ""]

	steps: list[tuple[list[str], str]] = [
		([bench_bin, "--site", site, "backup"], bench_dir),
		(["git", "fetch", "origin", branch], app_dir),
		(["git", "pull", "--ff-only", "origin", branch], app_dir),
		([bench_bin, "--site", site, "migrate"], bench_dir),
		([bench_bin, "build", "--app", app_name], bench_dir),
		([bench_bin, "--site", site, "clear-cache"], bench_dir),
	]

	success = True
	try:
		for cmd, cwd in steps:
			if not _run_step(cmd, cwd, logs):
				success = False
				break
	except Exception as exc:
		logs.append(f"Unexpected error: {exc}")
		success = False

	if success:
		logs.append(
			"Update completed. Restart bench (e.g. Ctrl+C and re-run `bench start`, or `bench restart` on production) to load the updated code."
		)

	doc.reload()
	if success:
		new_ver = _read_local_app_version(app_dir, app_name)
		doc.status = "Installed"
		doc.installed_version = new_ver
		doc.available_version = new_ver
		doc.commits_behind = 0
		doc.update_status = "Up to Date"
		doc.last_checked = now_datetime()
	else:
		doc.update_status = "Update Available"
	doc.log = "\n".join(part for part in logs if part)
	doc.save(ignore_permissions=True)
	frappe.db.commit()


@frappe.whitelist(methods=["POST"])
def enqueue_uninstall(name: str, remove_from_bench: int | bool = 0) -> dict:
	"""Queue background uninstall for a non-core feature app (protected core apps are blocked)."""
	_ensure_access("write")
	doc = frappe.get_doc("App Installer", name)
	_ensure_access("write", doc=doc)
	app_name, _repo, _branch = validate_install_inputs(doc.app_name, doc.repo_link, doc.branch)

	if app_name in PROTECTED_CORE_APPS:
		frappe.throw(_("Core app '{0}' cannot be uninstalled.").format(app_name))

	if doc.status in ("Installing", "Uninstalling") or doc.update_status == "Updating":
		frappe.throw(_("Installation, update, or uninstall is already in progress for {0}.").format(app_name))

	doc.status = "Uninstalling"
	doc.log = _("Queued uninstall for {0}...\n").format(app_name)
	doc.save(ignore_permissions=True)
	frappe.db.commit()

	frappe.enqueue(
		"app_installer.app_installer.doctype.app_installer.app_installer._run_uninstall_job",
		queue="long",
		timeout=1800,
		app_doc_name=doc.name,
		remove_from_bench=bool(frappe.utils.cint(remove_from_bench)),
	)
	return {"status": doc.status, "name": doc.name}


def _run_uninstall_job(app_doc_name: str, remove_from_bench: bool = False) -> None:
	"""Background worker: backup, uninstall-app, optional remove-app, and clear-cache."""
	doc = frappe.get_doc("App Installer", app_doc_name)
	app_name, _repo, _branch = validate_install_inputs(doc.app_name, doc.repo_link, doc.branch)

	if app_name in PROTECTED_CORE_APPS:
		doc.status = "Installed"
		doc.log = _("Refused to uninstall protected core app '{0}'.").format(app_name)
		doc.save(ignore_permissions=True)
		frappe.db.commit()
		return

	bench_dir = get_bench_path()
	bench_bin = _get_bench_executable()
	site = frappe.local.site
	app_dir = os.path.join(bench_dir, "apps", app_name)
	logs: list[str] = [doc.log or ""]

	steps: list[list[str]] = [
		[bench_bin, "--site", site, "backup"],
	]

	if app_name in frappe.get_installed_apps():
		steps.append([bench_bin, "--site", site, "uninstall-app", app_name, "--yes"])
	else:
		logs.append(f"App '{app_name}' is not installed on site '{site}'; skipping uninstall-app.\n")

	if remove_from_bench:
		if os.path.exists(app_dir):
			steps.append([bench_bin, "remove-app", app_name])
		else:
			logs.append(f"App directory {app_dir} does not exist; skipping remove-app.\n")

	steps.append([bench_bin, "--site", site, "clear-cache"])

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
			"Uninstall completed. Restart bench (e.g. Ctrl+C and re-run `bench start`, or `bench restart` on production) to apply changes."
		)

	doc.reload()
	if success:
		doc.status = "Not Installed"
		doc.installed_version = ""
		doc.available_version = ""
		doc.commits_behind = 0
		doc.update_status = "Unknown"
	else:
		doc.status = "Failed"
	doc.log = "\n".join(part for part in logs if part)
	doc.save(ignore_permissions=True)
	frappe.db.commit()


def _notify_update_available(doc: Document) -> None:
	"""Send a Desk notification to System Managers when a new app update is detected."""
	managers = frappe.get_all(
		"Has Role",
		filters={"role": "System Manager", "parenttype": "User"},
		pluck="parent",
	)
	subject = _("Update available for {0}: {1} → {2}").format(
		doc.app_name,
		doc.installed_version or "?",
		doc.available_version or "?",
	)
	for user in set(managers):
		if user in ("Guest",) or frappe.db.exists(
			"Notification Log",
			{"for_user": user, "document_type": "App Installer", "document_name": doc.name, "subject": subject},
		):
			continue
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": user,
				"type": "Alert",
				"document_type": "App Installer",
				"document_name": doc.name,
				"subject": subject,
				"email_content": doc.latest_commit_summary or "",
			}
		).insert(ignore_permissions=True)


def check_all_updates_scheduled() -> None:
	"""Hourly scheduler job: check for GitHub updates on installed apps and notify System Managers."""
	names = frappe.get_all("App Installer", filters={"status": "Installed"}, pluck="name")
	for name in names:
		doc = frappe.get_doc("App Installer", name)
		prev_summary = doc.latest_commit_summary
		res = _check_app_update(doc)
		if res.get("update_status") == "Update Available" and doc.latest_commit_summary != prev_summary:
			_notify_update_available(doc)
	frappe.db.commit()
