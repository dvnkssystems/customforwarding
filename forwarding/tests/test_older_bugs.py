# Copyright (c) 2026, DVNKS Systems and contributors
"""Older open items: page numbers on emailed tax invoices, Customer Ledger
Summary with a Sales Partner, Detailed Job Report with one Account."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from forwarding import ledger_summary_fix
from forwarding.party_360 import default_company


class TestEmailedPageNumbers(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def invoice(self):
		name = frappe.get_all("Sales Invoice", {"docstatus": ["<", 2]}, pluck="name", limit=1)
		if not name:
			self.skipTest("no sales invoice on this site")
		return name[0]

	def send(self, print_format):
		from unittest.mock import patch

		from forwarding import print_pdf

		sent, made = {}, {}

		def fake_make(**kwargs):
			sent.update(kwargs)
			return {"name": "COMM-TEST"}

		def fake_pdf(doctype, name, fmt, **kwargs):
			made.update(doctype=doctype, name=name, format=fmt, options=print_pdf.page_header(name))
			return b"%PDF-test"

		with patch("frappe.core.doctype.communication.email.make", fake_make), patch.object(print_pdf, "page_numbered_pdf", fake_pdf):
			print_pdf.email_print("Sales Invoice", self.invoice(), "x@example.com", "Invoice", "Hi", print_format=print_format)
		return sent, made

	def test_tax_invoice_mail_carries_page_numbers(self):
		sent, made = self.send("Freight Tax Invoice")
		self.assertIsNone(sent["print_format"])
		self.assertEqual(sent["attachments"][0]["fcontent"], b"%PDF-test")
		self.assertTrue(sent["attachments"][0]["fname"].endswith(".pdf"))
		self.assertIn("Page [page] of [topage]", made["options"]["header-right"])
		self.assertEqual((sent["recipients"], sent["send_email"]), ("x@example.com", 1))

	def test_other_formats_go_through_frappe(self):
		sent, made = self.send("Standard")
		self.assertEqual(sent["print_format"], "Standard")
		self.assertNotIn("attachments", sent)
		self.assertEqual(made, {})


class TestLedgerSummarySalesPartner(IntegrationTestCase):
	def test_runs_with_a_sales_partner(self):
		ledger_summary_fix.apply()
		from erpnext.accounts.report.customer_ledger_summary.customer_ledger_summary import execute

		partner = frappe.get_all("Sales Partner", pluck="name", limit=1)
		partner = partner[0] if partner else "No Such Partner"
		filters = frappe._dict(company=default_company(), from_date=add_days(nowdate(), -30), to_date=nowdate(), sales_partner=partner)
		execute(filters)  # stopped with "Unknown column 'lft'" before

	def test_trees_still_expand(self):
		ledger_summary_fix.apply()
		from erpnext.accounts.report.customer_ledger_summary import customer_ledger_summary as report

		root = frappe.db.get_value("Customer Group", {"is_group": 1}, "name")
		self.assertIn(root, report.get_children("Customer Group", root))
		self.assertEqual(report.get_children("Sales Partner", "A, B"), ["A", "B"])
		self.assertEqual(report.get_children("Sales Partner", ["A"]), ["A"])


class TestDetailedJobReportAccount(IntegrationTestCase):
	def test_one_account_as_text(self):
		try:
			from custom_reports.custom_reports.report.detailed_job_report.detailed_job_report import as_list, execute
		except ImportError:
			self.skipTest("custom_reports is not installed")
		self.assertEqual(as_list("1100 - Bank - X"), ["1100 - Bank - X"])
		self.assertEqual(as_list('["A", "B"]'), ["A", "B"])
		self.assertEqual(as_list(["A", ""]), ["A"])
		self.assertEqual(as_list(""), [])
		company = default_company()
		account = frappe.db.get_value("Account", {"company": company, "is_group": 0, "account_type": "Bank"}, "name")
		if not account:
			self.skipTest("no bank account")
		execute(frappe._dict(company=company, from_date=add_days(nowdate(), -30), to_date=nowdate(), account=account, group_by="Group by Voucher (Consolidated)"))
