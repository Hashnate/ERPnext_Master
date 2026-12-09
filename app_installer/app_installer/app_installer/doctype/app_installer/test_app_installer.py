# Copyright (c) 2026, Hashnate and contributors
# For license information, please see license.txt

import frappe

try:
	from frappe.tests.utils import FrappeTestCase
except ImportError:
	import unittest

	FrappeTestCase = unittest.TestCase

from app_installer.app_installer.doctype.app_installer.app_installer import (
	PROTECTED_CORE_APPS,
	_normalize_github_url,
	_parse_version_from_init,
	add_new_app,
	check_updates,
	enqueue_install,
	enqueue_uninstall,
	enqueue_update,
	sync_installed_apps,
	validate_install_inputs,
)


class TestAppInstaller(FrappeTestCase):
	def test_valid_inputs(self):
		app_name, repo, branch = validate_install_inputs(
			"erpnext_sri_lanka",
			"https://github.com/sivathees/erpnext_sri_lanka/",
			"main",
		)
		self.assertEqual(app_name, "erpnext_sri_lanka")
		self.assertEqual(repo, "https://github.com/sivathees/erpnext_sri_lanka")
		self.assertEqual(branch, "main")

	def test_accepts_any_github_owner(self):
		app_name, repo, branch = validate_install_inputs(
			"sl_bank_reconciliation",
			"https://github.com/JeeshanAakila/sl_bank_reconciliation.git",
			"main",
		)
		self.assertEqual(app_name, "sl_bank_reconciliation")
		self.assertEqual(repo, "https://github.com/JeeshanAakila/sl_bank_reconciliation.git")
		self.assertEqual(branch, "main")

	def test_rejects_non_github_or_shell_chars(self):
		for bad_repo in (
			"https://gitlab.com/owner/repo",
			"http://github.com/sivathees/repo",
			"https://github.com/sivathees/repo;rm -rf /",
			"file:///tmp/repo",
		):
			with self.assertRaises(frappe.ValidationError):
				validate_install_inputs("valid_app", bad_repo, "main")

	def test_rejects_invalid_app_name_and_branch(self):
		with self.assertRaises(frappe.ValidationError):
			validate_install_inputs("Invalid-App", "https://github.com/sivathees/repo", "main")
		with self.assertRaises(frappe.ValidationError):
			validate_install_inputs("valid_app", "https://github.com/sivathees/repo", "main;id")
		with self.assertRaises(frappe.ValidationError):
			validate_install_inputs("valid_app", "https://github.com/sivathees/repo", "../evil")

	def test_enqueue_requires_system_manager(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				enqueue_install("nonexistent")
		finally:
			frappe.set_user("Administrator")

	def test_add_new_app_requires_permission(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				add_new_app("valid_app", "https://github.com/sivathees/repo", "main")
		finally:
			frappe.set_user("Administrator")

	def test_add_new_app_creates_record(self):
		app_name = "test_sample_app"
		if frappe.db.exists("App Installer", app_name):
			frappe.delete_doc("App Installer", app_name, force=True)

		result = add_new_app(
			app_name=app_name,
			repo_link="https://github.com/sivathees/test_sample_app/",
			branch="main",
			install_now=0,
		)
		self.assertEqual(result["name"], app_name)
		self.assertEqual(result["status"], "Not Installed")
		self.assertTrue(frappe.db.exists("App Installer", app_name))
		frappe.delete_doc("App Installer", app_name, force=True)

	def test_parse_version_and_normalize_github_url(self):
		self.assertEqual(_parse_version_from_init('__version__ = "1.2.3"\n'), "1.2.3")
		self.assertEqual(_parse_version_from_init("__version__ = '0.0.1'"), "0.0.1")
		self.assertEqual(_parse_version_from_init("no version here"), "")
		self.assertEqual(
			_normalize_github_url("git@github.com:JeeshanAakila/erpnext_master.git"),
			"https://github.com/JeeshanAakila/erpnext_master.git",
		)

	def test_update_endpoints_require_permission(self):
		frappe.set_user("Guest")
		try:
			for fn in (check_updates, sync_installed_apps):
				with self.assertRaises(frappe.PermissionError):
					fn()
			with self.assertRaises(frappe.PermissionError):
				enqueue_update("nonexistent")
			with self.assertRaises(frappe.PermissionError):
				enqueue_uninstall("nonexistent")
		finally:
			frappe.set_user("Administrator")

	def test_protected_core_apps_cannot_be_uninstalled(self):
		for core_app in ("frappe", "erpnext", "app_installer"):
			self.assertIn(core_app, PROTECTED_CORE_APPS)
			created = False
			if not frappe.db.exists("App Installer", core_app):
				add_new_app(core_app, f"https://github.com/frappe/{core_app}.git", "main", install_now=0)
				created = True
			try:
				with self.assertRaises(frappe.ValidationError):
					enqueue_uninstall(core_app)
			finally:
				if created:
					frappe.delete_doc("App Installer", core_app, force=True)
