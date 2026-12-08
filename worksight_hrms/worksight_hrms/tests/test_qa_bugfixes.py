from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
import types
import unittest
from datetime import datetime, time as dt_time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
	sys.path.insert(0, str(REPO_ROOT))

try:
	import frappe  # noqa: F401
	HAS_REAL_FRAPPE = True
except ImportError:
	HAS_REAL_FRAPPE = False

if not HAS_REAL_FRAPPE:
	from worksight_hrms.tests.frappe_stub import install_frappe_stub


class TestQABugFixes(unittest.TestCase):
	def setUp(self):
		if not HAS_REAL_FRAPPE:
			self.db = install_frappe_stub()
			import frappe

			self.db.set_single("System Settings", {"time_zone": "UTC"})
			self.settings = self.db.set_single(
				"WorkSight Settings",
				{
					"enabled": 1,
					"api_base_url": "https://worksight.example.com/api/v1",
					"api_key": "ws_live_test",
					"default_company": "Hashnate",
					"away_after_minutes": 15,
					"auto_create_missing_employees": 1,
					"webhook_secret": "super-secret-key",
					"bearer_token": "bearer-123",
					"signature_header": "X-WorkSight-Signature",
					"timestamp_tolerance_seconds": 300,
					"deduplication_window_seconds": 60,
					"default_timezone": "UTC",
					"employee_match_field": "attendance_device_id",
					"default_log_type_mode": "Use Payload or Alternate",
					"auto_trigger_shift_sync": 1,
					"enable_late_tracking": 1,
					"late_grace_minutes": 10,
					"late_deduction_mode": "Hourly Rate",
					"late_hourly_multiplier": 1.0,
					"late_salary_component": "Late Deduction",
					"require_approval_for_late": 0,
					"enable_overtime_tracking": 1,
					"overtime_threshold_minutes": 30,
					"overtime_rounding_minutes": 15,
					"overtime_rate_mode": "From Base Salary Hourly Rate",
					"overtime_multiplier": 1.5,
					"holiday_overtime_multiplier": 2.0,
					"overtime_salary_component": "Overtime Pay",
					"require_approval_for_overtime": 1,
					"standard_working_days_per_month": 26,
					"standard_working_hours_per_day": 8.0,
					"auto_submit_additional_salary": 0,
					"overwrite_salary_structure_amount": 1,
				},
			)
			self.db.insert_doc(
				frappe.get_doc(
					{
						"doctype": "Company",
						"name": "Hashnate",
						"default_holiday_list": "",
					}
				)
			)
			self.db.insert_doc(
				frappe.get_doc(
					{
						"doctype": "Employee",
						"name": "HR-EMP-00010",
						"employee_name": "Test Employee",
						"company": "Hashnate",
						"attendance_device_id": "EMP-010",
						"employee_number": "EMP-010",
						"status": "Active",
					}
				)
			)
			self.db.insert_doc(
				frappe.get_doc(
					{
						"doctype": "Salary Structure Assignment",
						"employee": "HR-EMP-00010",
						"base": 52000.0,
						"from_date": "2026-01-01",
						"docstatus": 1,
					}
				)
			)

	def test_bug_010_013_webhook_token_json_and_size(self):
		if HAS_REAL_FRAPPE:
			self.skipTest("Runs with standalone in-memory stub")

		import frappe
		from worksight_hrms.api.webhook import receive_checkin

		# BUG-010: X-WorkSight-Token header authenticates without Authorization: Bearer
		raw_ok = json.dumps({"id": "evt-token-1", "event": "webhook.test", "data": {}}).encode("utf-8")
		frappe.request = types.SimpleNamespace(
			headers={"X-WorkSight-Token": "bearer-123"},
			get_data=lambda as_text=False: raw_ok.decode("utf-8") if as_text else raw_ok,
		)
		res = receive_checkin()
		self.assertTrue(res["ok"])
		self.assertEqual(res["results"][0]["status"], "test_acknowledged")

		# BUG-013: Invalid JSON raises ValidationError instead of JSONDecodeError (500)
		bad_json = b"{bad-json"
		now_ts = int(time.time())
		sig = hmac.new(b"super-secret-key", f"{now_ts}.".encode("utf-8") + bad_json, hashlib.sha256).hexdigest()
		frappe.request = types.SimpleNamespace(
			headers={"X-WorkSight-Signature": f"t={now_ts},v1={sig}"},
			get_data=lambda as_text=False: bad_json.decode("utf-8") if as_text else bad_json,
		)
		with self.assertRaises(frappe.ValidationError):
			receive_checkin()

		# BUG-013: Oversized payload (> 128KB) rejected with ValidationError
		big_body = b"x" * (130 * 1024)
		frappe.request = types.SimpleNamespace(
			headers={"X-WorkSight-Token": "bearer-123"},
			get_data=lambda as_text=False: big_body.decode("utf-8") if as_text else big_body,
		)
		with self.assertRaises(frappe.ValidationError):
			receive_checkin()

	def test_bug_011_012_sync_missing_code_and_inactive_employee(self):
		if HAS_REAL_FRAPPE:
			self.skipTest("Runs with standalone in-memory stub")

		from worksight_hrms.worksight_hrms.services.worksight_client import sync_work_schedules_and_employees

		class FakeClient:
			def list_departments(self):
				return []

			def list_work_schedules(self):
				return []

			def list_employees(self, updated_since=None):
				return [
					{"employeeCode": "EMP-P1", "fullName": "Page One", "isActive": True},
					{"fullName": "Missing Code"},
					{"employeeCode": "EMP-P2", "fullName": "Page Two", "isActive": False},
				]

		res = sync_work_schedules_and_employees(settings=self.settings, client=FakeClient())
		self.assertEqual(res["employees_created"], 2)
		self.assertEqual(res["employees_skipped"], 1)
		p2 = [e for e in self.db.get_all("Employee") if e.get("employee_number") == "EMP-P2"][0]
		self.assertEqual(p2["status"], "Left")
		self.assertTrue(p2.get("relieving_date"))

	def test_bug_014_shift_grace_precedence(self):
		if HAS_REAL_FRAPPE:
			self.skipTest("Runs with standalone in-memory stub")

		import frappe
		from worksight_hrms.worksight_hrms.services.attendance_processor import evaluate_attendance

		self.db.insert_doc(
			frappe.get_doc(
				{
					"doctype": "Shift Type",
					"name": "QA-SH2-G5",
					"start_time": dt_time(9, 0),
					"end_time": dt_time(17, 0),
					"enable_late_entry_marking": 0,
					"late_entry_grace_period": 5,
				}
			)
		)
		att = frappe.get_doc(
			{
				"doctype": "Attendance",
				"name": "HR-ATT-G5",
				"employee": "HR-EMP-00010",
				"company": "Hashnate",
				"attendance_date": "2026-12-01",
				"status": "Present",
				"shift": "QA-SH2-G5",
				"in_time": datetime(2026, 12, 1, 9, 6),
				"out_time": datetime(2026, 12, 1, 17, 0),
				"working_hours": 7.9,
				"docstatus": 1,
			}
		)
		res = evaluate_attendance(att, settings=self.settings)
		self.assertIsNotNone(res["late_record"])
		late_doc = frappe.get_doc("WorkSight Late Record", res["late_record"])
		self.assertEqual(late_doc.grace_minutes, 5)
		self.assertEqual(late_doc.billable_late_minutes, 1)

	def test_bug_015_016_017_payroll_sync(self):
		if HAS_REAL_FRAPPE:
			self.skipTest("Runs with standalone in-memory stub")

		import frappe
		from worksight_hrms.worksight_hrms.services.payroll_sync import (
			cancel_linked_additional_salary,
			sync_record_to_additional_salary,
		)

		late_doc = frappe.get_doc(
			{
				"doctype": "WorkSight Late Record",
				"employee": "HR-EMP-00010",
				"company": "Hashnate",
				"attendance_date": "2026-12-01",
				"deduction_amount": 125.0,
				"status": "Approved",
				"docstatus": 1,
			}
		).insert()

		add_sal_name = sync_record_to_additional_salary(late_doc, settings=self.settings)
		self.assertIsNotNone(add_sal_name)
		add_sal = frappe.get_doc("Additional Salary", add_sal_name)

		self.assertEqual(add_sal.docstatus, 0)
		self.assertEqual(late_doc.status, "Approved")
		self.assertEqual(add_sal.overwrite_salary_structure_amount, 1)

		cancel_linked_additional_salary(late_doc)
		self.assertIsNone(late_doc.additional_salary)
		self.assertEqual(late_doc.status, "Cancelled")
		self.assertFalse(frappe.db.exists("Additional Salary", add_sal_name))
