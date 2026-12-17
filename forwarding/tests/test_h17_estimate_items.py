# Copyright (c) 2026, DVNKS Systems and contributors
"""H17: a job is not submitted with an estimate row that names no charge item.
Everything is rolled back."""

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.forwarding.doctype.operations.operations import make_sales_invoice
from forwarding.tests.test_job_360 import charge_item, make


class TestEstimateItems(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.db.rollback)

	def test_a_row_without_an_item_is_refused_and_named(self):
		job = make(cost_table=[{"item": charge_item(), "cost": 100, "rate": 200}, {"cost": 400, "rate": 600}])
		with self.assertRaises(frappe.ValidationError) as caught:
			job.submit()
		message = str(caught.exception)
		self.assertIn("Item is required in row 2 of", message)
		self.assertNotIn("row 1 ", message)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 0)

	def test_a_name_alone_is_not_an_item(self):
		# An older quote's line: free text in Item Name, Item left to fill in.
		job = make(cost_table=[{"item_name": "Trucking", "cost": 400, "rate": 600}])
		self.assertEqual(len(job.estimate_rows_without_item()), 1)

	def test_every_row_is_named_at_once(self):
		job = make(cost_table=[{"rate": 600}, {"rate": 50}])
		self.assertEqual(len(job.submit_problems()), 2 + len(job.missing_ports()))

	def test_the_draft_still_saves(self):
		job = make(cost_table=[{"cost": 400, "rate": 600}])
		job.cost_table[0].cost = 450
		job.save()
		self.assertEqual(job.docstatus, 0)

	def test_filled_in_it_submits_and_bills_the_item(self):
		job = make(cost_table=[{"cost": 400, "rate": 600}])
		job.cost_table[0].item = charge_item()
		job.submit()
		self.assertEqual(job.docstatus, 1)
		invoice = make_sales_invoice(job.name)
		self.assertEqual([r.item_code for r in invoice.items], [charge_item()])
