# Copyright (c) 2026, DVNKS Systems and contributors
"""H6: a job on hold can be resumed, to the status it had. Rolled back."""

import frappe

from forwarding.api import job_360, job_lifecycle
from forwarding.tests.test_r2_job_lifecycle import LifecycleCase, submitted


class TestResumeJob(LifecycleCase):
	def set_status(self, job, status, reason=None):
		doc = frappe.get_doc("Operations", job.name)
		doc.operations_status = status
		doc.hold_reason = reason
		# Frappe records no history in tests unless told to.
		doc.save(ignore_version=False)

	def state(self, job):
		return frappe.db.get_value("Operations", job.name, ["operations_status", "hold_reason"])

	def test_back_to_open_and_reason_cleared(self):
		job = submitted()
		self.set_status(job, "On Hold", "Waiting for payment")
		shown = [b["message"] for b in job_360.get(job.name)["banners"]]
		self.assertIn("Job is on hold: Waiting for payment", shown)
		self.assertEqual(job_lifecycle.resume_job(job.name)["operations_status"], "Open")
		self.assertEqual(self.state(job), ("Open", None))
		self.assertFalse([b for b in job_360.get(job.name)["banners"] if b["rule_code"] == "B8"])

	def test_back_to_the_status_before_the_hold(self):
		job = submitted()
		self.set_status(job, "Delivered")
		self.set_status(job, "On Hold", "Dispute")
		job_lifecycle.resume_job(job.name)
		self.assertEqual(self.state(job)[0], "Delivered")

	def test_only_a_job_on_hold(self):
		job = submitted()
		self.assertThrowsNaming(lambda: job_lifecycle.resume_job(job.name), job.name, "not on hold")

	def test_needs_write_permission(self):
		job = submitted()
		self.set_status(job, "On Hold", "x")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, job_lifecycle.resume_job, job.name)
