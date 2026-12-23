# Copyright (c) 2026, DVNKS Systems and contributors
import frappe
from frappe.tests import IntegrationTestCase

from forwarding.forwarding.doctype.internal_payment_request.internal_payment_request import (
	approve_request,
	default_expense,
	pay_request,
	reject_request,
)

PAYEE = "IPR Test Payee"


def _company():
	return frappe.defaults.get_global_default("company")


def _expense_account(company):
	"""A leaf Expense account in the company currency."""
	currency = frappe.get_cached_value("Company", company, "default_currency")
	return frappe.db.get_value(
		"Account",
		{"company": company, "root_type": "Expense", "is_group": 0, "account_currency": currency},
		"name",
	)


def _employee(company):
	name = frappe.db.get_value("Employee", {"first_name": "IPR Tester"}, "name")
	if name:
		return name
	emp = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": "IPR Tester",
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2020-01-01",
			"company": company,
			"status": "Active",
		}
	)
	emp.flags.ignore_mandatory = True
	emp.insert(ignore_permissions=True)
	return emp.name


def make(**kw):
	company = _company()
	if not frappe.db.exists("Paid To", PAYEE):
		frappe.get_doc({"doctype": "Paid To", "paid_to_name": PAYEE}).insert(ignore_permissions=True)
	doc = frappe.get_doc(
		{
			"doctype": "Internal Payment Request",
			"company": company,
			"branch": frappe.db.get_value("Branch", {"name": ["!=", "ALL"]}, "name"),
			"requested_by": _employee(company),
			"purpose": "Courier charges",
			"paid_to": PAYEE,
			"amount": 150,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"pay_by": "Cash",
			"expense_account": _expense_account(company),
			"approver": "Administrator",
			**kw,
		}
	)
	doc.insert()
	return doc


class TestInternalPaymentRequest(IntegrationTestCase):
	def test_draft_gets_series_accounts_and_company_amount(self):
		doc = make()
		self.assertTrue(doc.name.startswith("IPR-"))
		self.assertEqual(doc.status, "Draft")
		self.assertEqual(doc.base_amount, 150)
		self.assertTrue(doc.pay_from_account, "a cash account is filled in")
		self.assertEqual(frappe.db.get_value("Account", doc.pay_from_account, "account_type"), "Cash")

	def test_submit_approve_pay_then_cancel_payment(self):
		doc = make()
		doc.submit()
		self.assertEqual(frappe.db.get_value(doc.doctype, doc.name, "status"), "Pending")

		with self.assertRaises(frappe.ValidationError):
			pay_request(doc.name)  # not approved yet

		approve_request(doc.name)
		doc.reload()
		self.assertEqual(doc.status, "Approved")
		self.assertEqual(doc.approved_by, "Administrator")

		je = pay_request(doc.name)
		doc.reload()
		self.assertEqual(doc.status, "Paid")
		self.assertEqual(doc.journal_entry, je)
		rows = frappe.get_all(
			"Journal Entry Account", filters={"parent": je}, fields=["account", "debit", "credit"]
		)
		self.assertIn({"account": doc.expense_account, "debit": 150, "credit": 0}, rows)
		self.assertIn({"account": doc.pay_from_account, "debit": 0, "credit": 150}, rows)
		self.assertEqual(frappe.db.get_value("Journal Entry", je, "docstatus"), 1)

		with self.assertRaises(frappe.ValidationError):
			pay_request(doc.name)  # paid once only

		frappe.get_doc("Journal Entry", je).cancel()
		doc.reload()
		self.assertEqual(doc.status, "Approved")
		self.assertFalse(doc.journal_entry)

	def test_cancelling_a_paid_request_cancels_its_payment(self):
		doc = make()
		doc.submit()
		approve_request(doc.name)
		je = pay_request(doc.name)
		frappe.get_doc(doc.doctype, doc.name).cancel()
		self.assertEqual(frappe.db.get_value("Journal Entry", je, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value(doc.doctype, doc.name, "status"), "Cancelled")

	def test_rejected_request_cannot_be_paid(self):
		doc = make()
		doc.submit()
		with self.assertRaises(frappe.ValidationError):
			reject_request(doc.name, "")  # a reason is needed
		reject_request(doc.name, "No bill attached")
		doc.reload()
		self.assertEqual(doc.status, "Rejected")
		self.assertEqual(doc.rejection_reason, "No bill attached")
		with self.assertRaises(frappe.ValidationError):
			pay_request(doc.name)
		with self.assertRaises(frappe.ValidationError):
			approve_request(doc.name)  # only a pending request

	def test_requested_by_is_the_user_when_there_is_no_employee(self):
		doc = make(requested_by=None)
		self.assertEqual(doc.requested_by_user, "Administrator")
		self.assertEqual(doc.requested_by_name, frappe.utils.get_fullname("Administrator"))
		with_employee = make()
		self.assertEqual(with_employee.requested_by_name, "IPR Tester")

	def test_only_the_approver_approves(self):
		doc = make(approver="Guest")
		doc.submit()
		user = "ipr.clerk@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				{"doctype": "User", "email": user, "first_name": "IPR Clerk", "send_welcome_email": 0,
				 "roles": [{"role": "Accounts User"}]}
			).insert(ignore_permissions=True)
		frappe.set_user(user)
		try:
			with self.assertRaises(frappe.PermissionError):
				approve_request(doc.name)
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(doc.doctype, doc.name, "status"), "Pending")

	def test_foreign_amount_converts_and_needs_a_rate(self):
		with self.assertRaises(frappe.ValidationError):
			make(currency="USD", exchange_rate=0)
		doc = make(currency="USD", amount=100, exchange_rate=3.75)
		self.assertEqual(doc.base_amount, 375)
		doc.submit()
		approve_request(doc.name)
		je = pay_request(doc.name)  # SAR accounts: posted at 375
		self.assertEqual(frappe.db.get_value("Journal Entry", je, "total_debit"), 375)

	def test_default_expense_skips_an_account_in_another_currency(self):
		company = _company()
		account = frappe.get_cached_value("Company", company, "default_expense_account")
		currency = frappe.get_cached_value("Account", account, "account_currency") if account else None
		expected = account if currency in (None, "", frappe.get_cached_value("Company", company, "default_currency")) else None
		self.assertEqual(default_expense(company), expected)


class TestInternalPaymentJobCost(IntegrationTestCase):
	"""A paid request for a job is that job's actual cost, like a Direct Payment."""

	def setUp(self):
		from forwarding.tests.test_job_360 import make as make_job

		self.job = make_job(company=_company())

	def paid(self, **kw):
		doc = make(operations=self.job.name, **kw)
		doc.submit()
		approve_request(doc.name)
		return doc, pay_request(doc.name)

	def test_paid_request_counts_in_job_cost(self):
		from forwarding import job_actuals
		from forwarding.api.job_360 import _actuals
		from forwarding.estimation import get_actuals, get_costed

		doc, je = self.paid()
		self.assertEqual(job_actuals.internal_payment_cost([self.job.name]), {self.job.name: 150})
		self.assertEqual(job_actuals.paid_out_cost([self.job.name]).get(self.job.name), 150)
		self.assertEqual(_actuals({"sales": [], "purchase": []}, self.job.name)["actual_cost"], 150)
		self.assertIn(self.job.name, get_costed([self.job.name]))
		# The ledger-based report (Estimation vs Actual) sees the same expense.
		project = frappe.db.get_value("Operations", self.job.name, "project") or self.job.name
		self.assertEqual(frappe.db.get_value("Journal Entry Account", {"parent": je, "debit": [">", 0]}, "project"), project)
		self.assertEqual(flt_or_0(get_actuals([project], frappe._dict()).get(project, {}).get("expense")), 150)

	def test_cancelled_payment_no_longer_counts(self):
		from forwarding import job_actuals

		doc, je = self.paid()
		frappe.get_doc("Journal Entry", je).cancel()
		self.assertEqual(job_actuals.internal_payment_cost([self.job.name]), {})

	def test_request_charged_to_a_non_expense_account_is_not_job_cost(self):
		from forwarding import job_actuals

		company = _company()
		advance = frappe.db.get_value(
			"Account",
			{
				"company": company,
				"root_type": "Asset",
				"is_group": 0,
				"account_type": ["not in", ["Cash", "Bank", "Receivable", "Stock"]],
				"account_currency": frappe.get_cached_value("Company", company, "default_currency"),
			},
			"name",
		)
		if not advance:
			self.skipTest("no plain asset account on this site")
		self.paid(expense_account=advance)
		self.assertEqual(job_actuals.internal_payment_cost([self.job.name]), {})


def flt_or_0(value):
	return float(value or 0)


class TestZatcaPrintBuyerVat(IntegrationTestCase):
	def test_phase2_print_falls_back_to_the_customer_vat(self):
		from forwarding.patches.v1_0.zatca_print_buyer_vat_fallback import with_fallback

		for old in (
			'{{ details.siaf.buyer_vat_registration_number or "" }}',
			"{{ details.siaf.buyer_vat_registration_number }}",
		):
			html = with_fallback(f"<td>{old}</td>")
			self.assertEqual(html, "<td>{{ details.siaf.buyer_vat_registration_number or invoice_buyer_vat(doc) }}</td>")
			self.assertEqual(with_fallback(html), html)  # idempotent

	def test_customer_vat_copied_from_a_saudi_tax_id_only(self):
		from forwarding.patches.v1_0 import zatca_print_buyer_vat_fallback as patch

		if not frappe.get_meta("Customer").has_field("custom_vat_registration_number"):
			self.skipTest("no VAT Registration Number field on this site")
		names = {}
		for key, tax_id, vat in (
			("copy", "312160565700003", None),
			("keep", "312160565700003", "300000000000003"),
			("short", "3121605657", None),
		):
			c = frappe.new_doc("Customer")
			c.customer_name = f"_T-IPRVAT-{key}-{frappe.generate_hash(length=5)}"
			c.tax_id = tax_id
			c.custom_vat_registration_number = vat
			c.flags.ignore_mandatory = c.flags.ignore_validate = True
			c.insert(ignore_permissions=True)
			names[key] = c.name
		todo = dict(patch.customers_to_fill())
		self.assertEqual(todo.get(names["copy"]), "312160565700003")
		self.assertNotIn(names["keep"], todo)
		self.assertNotIn(names["short"], todo)
