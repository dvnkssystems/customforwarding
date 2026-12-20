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
from forwarding.tests.test_customer_360 import make_customer, make_quote
from forwarding.quote_to_job import duplicate_quote, make_operations_from_quote
from forwarding.tests.test_job_360 import add_estimate, any_service_scope, make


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
		self.assertEqual(len(self.warnings()), 1)
		frappe.clear_messages()
		job.cargo_description = "Nothing about the money"
		job.save()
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

	# -- Quotes

	def item(self):
		return frappe.db.get_value("Item", {"disabled": 0, "has_variants": 0}, "name", order_by="name")

	def quote(self, rate=500, **values):
		# The line's VAT would follow the site's tax templates (H2); these
		# tests are about the limit, so lines carry only the VAT they tick.
		with patch("forwarding.quote.line_vat_rate", return_value=None):
			return make_quote(self.customer.name, items=[{"item": self.item(), "rate": rate, "units": 1}], **values)

	def test_no_new_quote_for_a_blocked_customer(self):
		quote = self.quote(submit=True)
		self.set(is_blocked=1)
		self.refused(self.quote, self.customer.name, "is blocked", "new quote")
		self.refused(lambda: duplicate_quote(quote.name), "is blocked")

	def test_a_draft_quote_is_not_submitted_once_blocked(self):
		quote = self.quote(validity_in_days=30)
		self.set(is_blocked=1)
		self.refused(quote.submit, "is blocked")
		self.assertEqual(frappe.db.get_value("Quote", quote.name, "docstatus"), 0)

	def test_no_job_from_a_quote_once_blocked(self):
		quote = self.quote(submit=True)
		self.set(is_blocked=1)
		job = make_operations_from_quote(quote.name)
		job.scope_of_work = any_service_scope()
		self.refused(job.insert, "is blocked")

	def test_quote_over_the_limit_saves_and_submits_with_a_warning(self):
		self.set(credit_limit_flcs=100)
		quote = self.quote(validity_in_days=30)
		self.assertIn("500.00, over the credit limit", self.warnings()[0]["message"])
		frappe.clear_messages()
		quote.submit()
		self.assertEqual(quote.docstatus, 1)
		self.assertEqual(len(self.warnings()), 1)

	def test_quote_counts_vat_and_exchange_rate(self):
		self.set(credit_limit_flcs=431)
		item = {"item": self.item(), "rate": 100, "units": 1, "has_vat": 1, "currency": "USD", "ex_rate": 3.75}
		with patch("forwarding.quote.line_vat_rate", return_value=None):
			make_quote(self.customer.name, items=[item])
		self.assertIn("431.25", self.warnings()[0]["message"])

	def test_a_quote_within_the_limit_is_quiet(self):
		self.set(credit_limit_flcs=500)
		self.quote()
		self.assertFalse(self.warnings())

	# -- The form's notice, before anything is saved

	def test_notice_says_it_before_saving(self):
		ask = lambda doctype="Operations", amount=500: customer_credit.credit_notice(doctype, self.customer.name, amount=amount)
		self.assertEqual(ask(), {"blocked": None, "over_limit": None})
		self.set(credit_limit_flcs=100)
		self.assertIn("over the credit limit", ask()["over_limit"])
		self.assertIn("over the credit limit", ask("Quote")["over_limit"])
		self.assertIsNone(ask(amount=100)["over_limit"])
		self.assertIsNone(ask("Sales Invoice")["over_limit"])
		self.set(is_blocked=1)
		for doctype in ("Operations", "Quote", "Sales Invoice"):
			answer = ask(doctype)
			self.assertIn("is blocked", answer["blocked"])
			self.assertIsNone(answer["over_limit"])

	def test_notice_needs_read_on_the_customer(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			customer_credit.credit_notice("Operations", self.customer.name)
