# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's 17 Dec evening retest of ONE Freight: debit notes, SAR on
foreign-currency invoices, the branch of an invoice with no job, Direct
Payment and Freight Voucher. Everything is rolled back."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate

from forwarding import credit_note, purchase_invoice
from forwarding.forwarding.doctype.direct_payment.direct_payment import expense_account
from forwarding.invoice_print import company_currency_totals
from forwarding.party_360 import default_company
from forwarding.tests.test_freight_voucher import cash_account, make as make_voucher, make_mode_of_payment
from forwarding.tests.test_job_360 import ITEM, ensure_submitted, make as make_job
from forwarding.tests.test_supplier_360 import make_supplier


def submitted_job():
	job = make_job()
	ensure_submitted(job)
	return frappe.get_doc("Operations", job.name)


def submitted_bill(job, amount=1000):
	bill = frappe.get_doc(
		{
			"doctype": "Purchase Invoice",
			"company": job.company,
			"supplier": make_supplier().name,
			"operations": job.name,
			"bill_no": frappe.generate_hash(length=8),
			"bill_date": nowdate(),
			"posting_date": nowdate(),
			"due_date": nowdate(),
			"cost_center": frappe.get_cached_value("Company", job.company, "cost_center"),
			"items": [{"item_code": ITEM, "qty": 2, "rate": amount / 2}],
		}
	).insert(ignore_permissions=True)
	bill.submit()
	return bill


class TestDebitNote(IntegrationTestCase):
	def setUp(self):
		self.job = submitted_job()
		self.bill = submitted_bill(self.job)

	def tearDown(self):
		frappe.db.rollback()

	def note(self, *args):
		return frappe.get_doc("Purchase Invoice", credit_note.make_debit_note(self.bill.name, *args))

	def test_full(self):
		note = self.note("Billed twice")
		self.assertEqual((note.is_return, note.return_against, note.docstatus), (1, self.bill.name, 0))
		self.assertEqual((note.operations, note.credit_to, note.remarks), (self.job.name, self.bill.credit_to, "Billed twice"))
		note.submit()
		self.assertAlmostEqual(flt(frappe.db.get_value("Purchase Invoice", self.bill.name, "outstanding_amount")), 0, places=2)

	def test_part_reduces_what_is_owed(self):
		self.note("Overcharged", 250).submit()
		self.assertAlmostEqual(
			flt(frappe.db.get_value("Purchase Invoice", self.bill.name, "outstanding_amount")),
			flt(self.bill.grand_total) - 250,
			delta=0.05,
		)

	def test_part_after_a_part_payment_reduces_the_bill(self):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		from forwarding.forwarding.doctype.freight_voucher.freight_voucher import payment_abb

		payment = get_payment_entry("Purchase Invoice", self.bill.name, party_amount=400)
		mode = make_mode_of_payment(payment.paid_from, "Bank")
		payment.update({"mode_of_payment": mode.name, "type": "Bank", "abb": payment_abb("Pay", "Bank")})
		payment.reference_no, payment.reference_date = "RT", nowdate()
		try:
			payment.insert(ignore_permissions=True).submit()
		except frappe.ValidationError as e:
			self.fail(f"cannot pay the test bill: {e}")
		note = self.note("Overcharged", 100)
		self.assertEqual((note.update_outstanding_for_self, flt(note.grand_total)), (0, -100))
		note.submit()
		self.assertAlmostEqual(
			flt(frappe.db.get_value("Purchase Invoice", self.bill.name, "outstanding_amount")),
			flt(self.bill.grand_total) - 500,
			delta=0.05,
		)

	def test_refusals(self):
		for args in (("  ",), ("Too much", flt(self.bill.grand_total) + 10)):
			with self.assertRaises(frappe.ValidationError):
				credit_note.make_debit_note(self.bill.name, *args)
		self.note("First", 100)
		with self.assertRaisesRegex(frappe.ValidationError, "already has debit note"):
			self.note("Second", 100)


class TestInvoiceBranch(IntegrationTestCase):
	"""branch_from_party, on unsaved invoices."""

	def setUp(self):
		self.company = default_company()
		self.default = frappe.get_cached_value("Company", self.company, "cost_center")
		self.other = frappe.get_doc(
			{
				"doctype": "Cost Center",
				"cost_center_name": f"RT {frappe.generate_hash(length=6)}",
				"company": self.company,
				"parent_cost_center": frappe.db.get_value("Cost Center", {"company": self.company, "is_group": 1}, "name"),
			}
		).insert(ignore_permissions=True).name
		self.customer = frappe.get_all("Customer", pluck="name", limit=1)[0]
		branch = frappe.get_all("Branch", pluck="name", limit=1)[0]
		frappe.db.set_value("Branch", branch, "cost_center", self.other)
		frappe.db.set_value("Customer", self.customer, "branch", branch)
		self.branch = branch

	def tearDown(self):
		frappe.db.rollback()

	def invoice(self, row_cc=None, **values):
		doc = frappe.new_doc("Sales Invoice")
		doc.update({"company": self.company, "customer": self.customer, "cost_center": None, "branch": None, **values})
		doc.append("items", {"item_code": ITEM, "qty": 1, "rate": 1}).cost_center = row_cc
		purchase_invoice.fill_from_job(doc)
		return doc.branch, doc.cost_center, doc.get("items")[0].cost_center

	def test_customers_branch(self):
		self.assertEqual(self.invoice(self.default), (self.branch, self.other, self.other))
		self.assertEqual(self.invoice(None), (self.branch, self.other, self.other))

	def test_users_choice_is_kept(self):
		self.assertEqual(self.invoice(self.default, cost_center=self.default)[1:], (self.default, self.default))
		third = frappe.get_all("Cost Center", filters={"name": ["not in", [self.default, self.other]]}, pluck="name", limit=1)[0]
		self.assertEqual(self.invoice(third)[2], third)


class TestHomeCurrency(IntegrationTestCase):
	def doc(self, **values):
		company = default_company()
		home = frappe.get_cached_value("Company", company, "default_currency")
		return home, frappe.new_doc("Sales Invoice").update(
			{"company": company, "currency": home, "conversion_rate": 1, **values}
		)

	def test_foreign_invoice_states_vat_in_company_currency(self):
		home, doc = self.doc(
			currency="EUR", conversion_rate=4, base_net_total=400, base_total_taxes_and_charges=60,
			base_grand_total=460, base_rounded_total=460,
		)
		totals = company_currency_totals(doc)
		self.assertEqual(
			(totals.currency, totals.rate, totals.net_total, totals.total_vat, totals.grand_total), (home, "4", 400, 60, 460)
		)

	def test_not_on_an_invoice_in_company_currency(self):
		self.assertIsNone(company_currency_totals(self.doc()[1]))


class TestDirectPayment(IntegrationTestCase):
	def setUp(self):
		self.job = submitted_job()

	def tearDown(self):
		frappe.db.rollback()

	def payment(self, credit=500, **values):
		company = self.job.company
		cost_center = frappe.get_cached_value("Company", company, "cost_center")
		return frappe.get_doc(
			{
				"doctype": "Direct Payment",
				"company": company,
				"date": nowdate(),
				"voucher_type": "Cash Entry",
				"cost_center": cost_center,
				"shipping_payment_request_details": [
					{"item": ITEM, "project": self.job.name, "cost_center": cost_center, "amount": 500}
				],
				"account": [{"account": cash_account(company), "credit_amount": credit}],
				**values,
			}
		)

	def test_saves_submits_and_cancels(self):
		payment = self.payment().insert(ignore_permissions=True)
		self.assertRegex(payment.name, r"CDP-\d\d-\d{4}$")
		self.assertTrue(payment.shipping_payment_request_details[0].account)
		self.assertEqual((payment.amt, payment.total_debit_amount, payment.total_credit_amount), (500, 500, 500))
		payment.submit()
		entry = frappe.db.get_value("Direct Payment", payment.name, "reference_id")
		self.assertEqual(frappe.db.get_value("Journal Entry", entry, ["docstatus", "total_debit"]), (1, 500))
		self.assertTrue(frappe.db.exists("Journal Entry Account", {"parent": entry, "project": self.job.name}))
		payment.reload()
		payment.cancel()
		self.assertEqual(frappe.db.get_value("Journal Entry", entry, "docstatus"), 2)

	def test_branch_is_the_jobs(self):
		payment = self.payment().insert(ignore_permissions=True)
		self.assertTrue(self.job.branch)
		self.assertEqual(payment.branch, self.job.branch)
		abbreviation = frappe.db.get_value("Branch", self.job.branch, "abbreviation") or ""
		self.assertTrue(payment.name.startswith(f"{abbreviation}CDP-"))

	def test_bank_is_numbered_apart(self):
		payment = self.payment(voucher_type="Bank Entry")
		payment.run_method("before_naming")
		self.assertTrue(payment.naming_series.endswith("BDP-.YY.-.####"))

	def test_unbalanced_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "the requests come to"):
			self.payment(credit=400).insert(ignore_permissions=True)

	def test_account_comes_from_the_jobs_cost_row(self):
		row = next((r for r in self.job.cost_table if r.item and r.account), None)
		if not row:
			self.skipTest("the test job has no cost row with an account")
		self.assertEqual(expense_account(row.item, self.job.name, self.job.company), row.account)


class TestFreightVoucherJob(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_payment_carries_the_job(self):
		job = submitted_job()
		voucher = make_voucher(freight_job=job.name).insert(ignore_permissions=True)
		make_mode_of_payment(voucher.bank_cash_account)
		voucher.submit()
		self.assertTrue(job.project)
		self.assertEqual(frappe.db.get_value("Payment Entry", voucher.internal_voucher, "project"), job.project)

	def test_party_alone_is_enough(self):
		supplier, other = make_supplier().name, make_supplier().name
		voucher = make_voucher(supplier=None, party=supplier).insert(ignore_permissions=True)
		self.assertEqual(voucher.supplier, supplier)
		voucher.party = other
		voucher.save(ignore_permissions=True)
		self.assertEqual((voucher.party, voucher.supplier), (other, other))
		voucher.supplier = supplier
		voucher.save(ignore_permissions=True)
		self.assertEqual((voucher.party, voucher.supplier), (supplier, supplier))
