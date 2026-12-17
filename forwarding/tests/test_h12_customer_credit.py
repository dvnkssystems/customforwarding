# Copyright (c) 2026, DVNKS Systems and contributors
"""H12: a blocked customer takes no new work, and the credit limit holds.

No invoice is ever submitted here: a test site may hold live ZATCA settings.
Invoices are rows written with db_insert, so no hook runs, and the handlers
are called on them directly. Everything is rolled back."""

import random
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding import customer_credit
from forwarding.api import zatca
from forwarding.tests.test_customer_360 import make_customer
from forwarding.tests.test_job_360 import add_estimate, make


class TestCustomerCredit(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		self.customer = make_customer(cr_no=str(random.randint(10**9, 10**10 - 1)))
		self.company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
		frappe.clear_messages()

	def set(self, **values):
		self.customer.db_set(values)

	def invoice(self, amount, docstatus=0, **values):
		doc = frappe.new_doc("Sales Invoice")
		doc.update(
			{
				"name": f"_T-H12-{frappe.generate_hash(length=8)}",
				"company": self.company,
				"customer": self.customer.name,
				"outstanding_amount": amount,
				"docstatus": docstatus,
				**values,
			}
		)
		doc.db_insert()
		return frappe.get_doc("Sales Invoice", doc.name)

	def refused(self, fn, *says):
		with self.assertRaises(frappe.ValidationError) as caught:
			fn()
		for text in says:
			self.assertIn(text, str(caught.exception))

	def as_approver(self, yes):
		patcher = patch.object(customer_credit, "can_approve", return_value=yes)
		patcher.start()
		self.addCleanup(patcher.stop)

	def warnings(self):
		return [m for m in frappe.get_message_log() if m.get("title") == "Over the credit limit"]

	# -- Blocked

	def test_no_new_job_for_a_blocked_customer(self):
		self.set(is_blocked=1)
		self.refused(lambda: make(customer=self.customer.name), self.customer.name, "is blocked")

	def test_a_draft_job_is_not_submitted_once_blocked_but_can_be_edited(self):
		job = add_estimate(make(customer=self.customer.name))
		self.set(is_blocked=1)
		job.cargo_description = "Still editable"
		job.save()
		self.refused(job.submit, "is blocked")

	def test_a_submitted_job_goes_on(self):
		job = add_estimate(make(customer=self.customer.name))
		job.submit()
		self.set(is_blocked=1)
		job.reload()
		job.save()

	def test_a_job_is_not_moved_to_a_blocked_customer(self):
		job = make()
		self.set(is_blocked=1)
		job.customer = self.customer.name
		self.refused(job.save, "is blocked")

	def test_no_invoice_for_a_blocked_customer_but_a_credit_note(self):
		self.set(is_blocked=1)
		new = frappe.get_doc({"doctype": "Sales Invoice", "customer": self.customer.name, "company": self.company})
		self.refused(lambda: customer_credit.validate_blocked(new), "is blocked")
		self.refused(lambda: customer_credit.refuse_blocked(self.invoice(10)), "is blocked")
		new.is_return = 1
		customer_credit.validate_blocked(new)

	# -- Credit limit

	def test_job_over_the_limit_saves_with_a_warning(self):
		self.set(credit_limit_flcs=100)
		job = make(customer=self.customer.name)
		self.assertFalse(self.warnings())
		job = add_estimate(job, selling=500)
		self.assertFalse(self.warnings())
		job.submit()
		self.assertEqual(job.docstatus, 1)
		self.assertIn("over the credit limit", self.warnings()[0]["message"])

	def test_invoice_over_the_limit_needs_an_approver(self):
		self.set(credit_limit_flcs=1000)
		currency = frappe.get_cached_value("Company", self.company, "default_currency")
		self.invoice(700, docstatus=1)
		self.as_approver(False)
		customer_credit.check_invoice_limit(self.invoice(300))
		self.refused(lambda: customer_credit.check_invoice_limit(self.invoice(301)), f"would owe {currency} 1,001.00, over the credit limit of {currency} 1,000.00.", "Ask a manager")

	def test_an_approval_is_recorded(self):
		self.set(credit_limit_flcs=100)
		self.as_approver(True)
		invoice = self.invoice(500)
		customer_credit.check_invoice_limit(invoice)
		comment = frappe.get_all("Comment", {"reference_name": invoice.name}, pluck="content")
		self.assertIn("over the credit limit", " ".join(comment))

	def test_drafts_credit_notes_and_foreign_bills_count_right(self):
		self.set(credit_limit_flcs=1000)
		self.invoice(5000)
		self.invoice(400, docstatus=1)
		self.invoice(-100, docstatus=1, is_return=1)
		self.invoice(100, docstatus=1, party_account_currency="USD", conversion_rate=3.75)
		self.assertEqual(customer_credit.credit_used(self.customer.name, self.company), 675)
		self.assertIsNone(customer_credit.invoice_over_limit(self.invoice(5000, is_return=1)))

	def test_no_limit_and_erpnexts_own_limit(self):
		self.assertIsNone(customer_credit.over_limit(self.customer.name, self.company, 10**9))
		self.set(credit_limit_flcs=100)
		self.assertTrue(customer_credit.over_limit(self.customer.name, self.company, 500))
		self.customer.append("credit_limits", {"company": self.company, "credit_limit": 9999}).db_insert()
		self.assertIsNone(customer_credit.over_limit(self.customer.name, self.company, 500))

	def test_the_app_is_told_what_a_manager_approves(self):
		self.set(credit_limit_flcs=100)
		over, under = self.invoice(500), self.invoice(50)
		ask = lambda: [r["name"] for r in zatca.submit_notice("Sales Invoice", [under.name, over.name])["over_limit"]]
		self.assertEqual(ask(), [over.name])
		self.as_approver(False)
		self.assertEqual(ask(), [])

	def test_checked_before_anything_else_on_submit(self):
		hooks = frappe.get_hooks("doc_events")["Sales Invoice"]["before_submit"]
		self.assertIn("forwarding.customer_credit.check_invoice_limit", hooks)
		self.assertIn("forwarding.customer_credit.refuse_blocked", hooks)
