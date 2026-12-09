from __future__ import annotations

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from app_installer import has_app_permission
from app_installer.app_installer.doctype.app_installer.app_installer import (
	enqueue_install,
	validate_app_inputs,
)


class TestAppInstaller(FrappeTestCase):
	"""Unit tests for App Installer input validation and System Manager permission enforcement."""

	def test_valid_github_urls_and_inputs(self) -> None:
		valid_urls = [
			"https://github.com/frappe/hrms",
			"https://github.com/frappe/hrms.git",
			"https://github.com/my-org.1/my_app-2/",
		]
		for url in valid_urls:
			app_name, repo_link, branch = validate_app_inputs("my_custom_app_1", url, "feature/v16-test")
			self.assertEqual(app_name, "my_custom_app_1")
			self.assertEqual(repo_link, url)
			self.assertEqual(branch, "feature/v16-test")

	def test_rejects_invalid_repo_links(self) -> None:
		invalid_urls = [
			"https://gitlab.com/owner/repo.git",
			"https://bitbucket.org/owner/repo",
			"http://github.com/owner/repo.git",
			"file:///tmp/evil-repo",
			"ssh://git@github.com/owner/repo.git",
			"https://github.com/owner/repo;rm -rf /",
			"https://github.com/owner/repo$(id)",
			"https://github.com/owner/repo | cat /etc/passwd",
			"https://github.com/owner/repo\n",
			"https://github.com/owner",
		]
		for url in invalid_urls:
			with self.subTest(url=url):
				with self.assertRaises(frappe.ValidationError):
					validate_app_inputs("valid_app", url, "main")

	def test_rejects_invalid_app_names(self) -> None:
		invalid_names = [
			"",
			"MyApp",
			"1app",
			"my-app",
			"my app",
			"app;ls",
			"_app",
			"app\n",
		]
		for name in invalid_names:
			with self.subTest(app_name=name):
				with self.assertRaises(frappe.ValidationError):
					validate_app_inputs(name, "https://github.com/owner/repo.git", "main")

	def test_rejects_invalid_branches(self) -> None:
		invalid_branches = [
			"",
			"../main",
			"feat..ure",
			"main;id",
			"main && ls",
			"main$(whoami)",
			"main branch",
			"main\n",
		]
		for branch in invalid_branches:
			with self.subTest(branch=branch):
				with self.assertRaises(frappe.ValidationError):
					validate_app_inputs("valid_app", "https://github.com/owner/repo.git", branch)

	def test_enqueue_install_requires_system_manager(self) -> None:
		with patch.object(frappe, "only_for", side_effect=frappe.PermissionError("Not permitted")) as only_for_mock:
			with self.assertRaises(frappe.PermissionError):
				enqueue_install("valid_app")
			only_for_mock.assert_called_once_with("System Manager")

	def test_has_app_permission_checks_system_manager(self) -> None:
		with patch.dict(frappe.session, {"user": "guest@example.com"}):
			with patch.object(frappe, "get_roles", return_value=["Desk User"]):
				self.assertFalse(has_app_permission())

			with patch.object(frappe, "get_roles", return_value=["System Manager"]):
				self.assertTrue(has_app_permission())

		with patch.dict(frappe.session, {"user": "Administrator"}):
			self.assertTrue(has_app_permission())


if __name__ == "__main__":
	unittest.main()
