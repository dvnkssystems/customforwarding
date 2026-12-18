# Copyright (c) 2026, DVNKS Systems and contributors
"""The Freight Job Statement prints from the server with the company Letter
Head (ONE Freight, Dec 2026)."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.api import job_statement
from forwarding.tests.test_customer_360 import make_customer

EXECUTE = "forwarding.forwarding.report.freight_job_statement.freight_job_statement.execute"


def rows(customer):
	return [
		{"job": "J-TEST-00001", "customer": customer, "date": "2026-12-16", "mode_of_shipment": "Air",
		 "awb_number": "065-1", "income": 2800, "cost": 2100, "balance": 700, "billing_status": "No Invoice"},
		{"job": "J-TEST-00002", "customer": customer, "date": "2026-12-16", "mode_of_shipment": "Air",
		 "awb_number": "065-2", "income": 1500, "cost": 1600, "balance": -100, "billing_status": "Invoiced"},
	]


class TestJobStatementPrint(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.customer = make_customer(tax_id="300000000000003", cr_no="1010123456")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def html(self, **filters):
		with patch(EXECUTE, return_value=([], rows(self.customer.name))) as run:
			out = job_statement.get_html(frappe.as_json(filters))["html"]
		return out, run

	def test_prints_customer_rows_and_totals(self):
		html, run = self.html(customer=self.customer.name, branch="JEDDAH")
		# The report runs with the filters the page sent.
		self.assertEqual(run.call_args.args[0].customer, self.customer.name)
		for text in (self.customer.customer_name, "300000000000003", "JEDDAH", "J-TEST-00001", "J-TEST-00002", "Job Statement"):
			self.assertIn(text, html)
		self.assertIn("4,300.00", html)  # income
		self.assertIn("600.00", html)  # balance
		# One customer: no Customer column.
		self.assertNotIn(">Customer<", html)

	def test_letter_head_is_on_the_print(self):
		with patch.object(job_statement, "company_letterhead", return_value=frappe._dict(header="<div>LH-HEADER</div>", footer="<div>LH-FOOTER</div>")):
			html, _run = self.html(customer=self.customer.name)
		self.assertIn("LH-HEADER", html)
		self.assertIn("LH-FOOTER", html)

	def test_no_customer_lists_the_customer_column(self):
		html, _run = self.html()
		self.assertIn("All Customers", html)
		self.assertIn(">Customer<", html)

	def heads(self, columns):
		import re

		with patch(EXECUTE, return_value=([], rows(self.customer.name))):
			html = job_statement.get_html(frappe.as_json({"customer": self.customer.name}), columns=columns)["html"]
		return re.findall(r"<th[^>]*>([^<]*)</th>", html), re.sub(r"\s+", " ", html.split('class="total"')[1])

	def test_only_the_picked_columns_print(self):
		heads, total = self.heads('["balance", "job", "customer"]')
		self.assertEqual(heads, ["#", "Job", "Customer", "Balance"])
		self.assertIn('<td colspan="2">Total (2 jobs)</td>', total)
		self.assertIn("600.00", total)
		self.assertNotIn("4,300.00", total)
		# Amounts first: "Total" moves beside them.
		heads, total = self.heads('["income", "billing_status"]')
		self.assertEqual(heads, ["#", "Income", "Billing Status"])
		self.assertIn("<td>Total</td>", total)
		self.assertRaisesRegex(frappe.ValidationError, "at least one column", self.heads, '["nope"]')

	def test_pdf(self):
		with patch(EXECUTE, return_value=([], rows(self.customer.name))):
			job_statement.download_pdf(frappe.as_json({"customer": self.customer.name}), "Portrait")
		self.assertTrue(frappe.local.response.filecontent.startswith(b"%PDF"))
		self.assertTrue(frappe.local.response.filename.endswith(".pdf"))
		self.assertEqual(frappe.local.response.type, "download")

	def test_needs_report_access(self):
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, job_statement.get_html, "{}")
