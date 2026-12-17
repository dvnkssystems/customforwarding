# Copyright (c) 2026, DVNKS Systems and contributors
"""C11: the app can tell which drafts a submit sends to ZATCA.

Nothing is submitted here: a test site may hold live ZATCA settings. Rows are
written with db_insert, so no hook runs, and rolled back."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.api import zatca


class TestZatcaNotice(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		self.company = frappe.db.get_value("Company", {}, "name")
		patcher = patch.object(zatca, "reporting_companies", return_value=[self.company])
		self.companies = patcher.start()
		self.addCleanup(patcher.stop)

	def row(self, doctype="Sales Invoice", **values):
		doc = frappe.new_doc(doctype)
		doc.update({"name": f"_T-C11-{frappe.generate_hash(length=8)}", "company": self.company, "docstatus": 0, **values})
		doc.db_insert()
		return doc.name

	def reported(self, names, doctype="Sales Invoice"):
		return zatca.submit_notice(doctype, frappe.as_json(names))["reported"]

	def test_drafts_of_a_reporting_company(self):
		a, b = self.row(), self.row()
		self.assertEqual(self.reported([b, a, a]), [b, a])

	def test_submitted_consolidated_and_other_company_are_left_out(self):
		names = [self.row(docstatus=1), self.row(is_consolidated=1), self.row(company="_Not a company"), "missing"]
		self.assertEqual(self.reported(names), [])

	def test_zatca_off(self):
		self.companies.return_value = []
		self.assertEqual(self.reported([self.row()]), [])

	def test_only_prepayment_payments(self):
		if not frappe.get_meta("Payment Entry").has_field("custom_prepayment_invoice"):
			self.skipTest("ksa_compliance is not installed")
		plain = self.row("Payment Entry")
		prepaid = self.row("Payment Entry", custom_prepayment_invoice=1)
		self.assertEqual(self.reported([plain, prepaid], "Payment Entry"), [prepaid])

	def test_other_doctypes_are_never_reported(self):
		self.assertEqual(self.reported(["X"], "Purchase Invoice"), [])

	def test_needs_read_permission(self):
		name = self.row()
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, zatca.submit_notice, "Sales Invoice", [name])


class TestReportingCompanies(IntegrationTestCase):
	def test_active_and_switched_on_only(self):
		if not frappe.db.exists("DocType", zatca.SETTINGS):
			self.assertEqual(zatca.reporting_companies(), [])
			return
		frappe.db.delete(zatca.SETTINGS)
		for company, status, on in (("A", "Active", 1), ("B", "Active", 0), ("C", "Revoked", 1)):
			doc = frappe.new_doc(zatca.SETTINGS)
			doc.update({"name": f"_T-C11-{company}", "company": company, "status": status, "enable_zatca_integration": on})
			doc.db_insert()
		self.assertEqual(zatca.reporting_companies(), ["A"])
