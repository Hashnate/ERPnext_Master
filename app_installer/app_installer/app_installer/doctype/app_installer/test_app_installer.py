# Copyright (c) 2026, Hashnate and contributors
# For license information, please see license.txt

import frappe

try:
	from frappe.tests.utils import FrappeTestCase
except ImportError:
	import unittest

	FrappeTestCase = unittest.TestCase

from app_installer.app_installer.doctype.app_installer.app_installer import (
	add_new_app,
	enqueue_install,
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
