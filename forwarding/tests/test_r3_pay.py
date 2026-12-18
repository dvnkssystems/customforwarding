# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's R3 retest of ONE Freight, payments: a Freight Voucher's payment on
its job, the Direct Payment paid-from account, the debit note's default
amount on a part-paid bill, and Periodic Accounting Entry gone from Journal
Entry. Everything is rolled back."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate

from forwarding import credit_note
from forwarding.api import job_360
from forwarding.forwarding.doctype.direct_payment.direct_payment import paid_from_account
from forwarding.forwarding.doctype.freight_voucher.freight_voucher import payment_abb
from forwarding.tests.test_freight_voucher import cash_account, make as make_voucher, make_mode_of_payment
from forwarding.tests.test_job_360 import ITEM
from forwarding.tests.test_retest_invoicing import submitted_bill, submitted_job


def pay_bill(bill, amount):
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	payment = get_payment_entry("Purchase Invoice", bill.name, party_amount=amount)
	mode = make_mode_of_payment(payment.paid_from, "Bank")
	payment.update({"mode_of_payment": mode.name, "type": "Bank", "abb": payment_abb("Pay", "Bank")})
	payment.reference_no, payment.reference_date = "RT", nowdate()
	return payment.insert(ignore_permissions=True).submit() or payment


class TestVoucherPaymentOnJob(IntegrationTestCase):
	def setUp(self):
		self.job = submitted_job()

	def tearDown(self):
		frappe.db.rollback()
		frappe.cache.delete_value(job_360.cache_key(self.job.name))

	def test_voucher_payment_listed_with_bill_payment(self):
		bill = submitted_bill(self.job, 400)
		by_bill = pay_bill(bill, 200)
		voucher = make_voucher(freight_job=self.job.name, amount=40).insert(ignore_permissions=True)
		make_mode_of_payment(voucher.bank_cash_account)
		job_360.get(self.job.name)  # cached before the voucher is submitted
		voucher.submit()
		pe = voucher.internal_voucher
		self.assertTrue(frappe.db.get_value("Payment Entry", pe, "project"))

		payments = {p["name"]: p for p in job_360.get(self.job.name)["invoices"]["payments"]}
		self.assertIn(by_bill.name, payments)
		self.assertEqual(payments[by_bill.name]["against_invoice"], bill.name)
		self.assertIn(pe, payments, "the voucher's payment shows, and the cached page was dropped")
		self.assertEqual(
			(payments[pe]["against_invoice"], payments[pe]["allocated_amount"], flt(payments[pe]["paid_amount"])),
			(None, None, 40),
		)
		self.assertEqual(len(payments), 2)

		voucher.cancel()
		names = [p["name"] for p in job_360.get(self.job.name)["invoices"]["payments"]]
		self.assertNotIn(pe, names)

	def test_other_jobs_payment_not_listed(self):
		other = submitted_job()
		voucher = make_voucher(freight_job=other.name).insert(ignore_permissions=True)
		make_mode_of_payment(voucher.bank_cash_account)
		voucher.submit()
		names = [p["name"] for p in job_360.build(self.job.name)["invoices"]["payments"]]
		self.assertNotIn(voucher.internal_voucher, names)


class TestDirectPaymentAccount(IntegrationTestCase):
	def setUp(self):
		self.job = submitted_job()
		self.company = self.job.company

	def tearDown(self):
		frappe.db.rollback()

	def test_default_by_voucher_type(self):
		cash, bank = frappe.get_cached_value("Company", self.company, ["default_cash_account", "default_bank_account"])
		self.assertEqual(paid_from_account(self.company, "Cash Entry"), cash)
		self.assertEqual(paid_from_account(self.company, None), cash)
		self.assertEqual(paid_from_account(self.company, "Bank Entry"), bank)

	def test_request_account_wins(self):
		account = cash_account(self.company)
		request = frappe.get_all("Shipment Payment Request", filters={"company": self.company}, pluck="name", limit=1)
		if not request:
			self.skipTest("no Shipment Payment Request on this site")
		frappe.db.set_value("Shipment Payment Request", request[0], "credit_account", account)
		self.assertEqual(paid_from_account(self.company, "Bank Entry", frappe.as_json([None, request[0]])), account)

	def test_blank_paid_from_line_filled_on_save(self):
		cash = frappe.get_cached_value("Company", self.company, "default_cash_account")
		if not cash:
			self.skipTest("company has no default cash account")
		cost_center = frappe.get_cached_value("Company", self.company, "cost_center")
		payment = frappe.get_doc(
			{
				"doctype": "Direct Payment",
				"company": self.company,
				"date": nowdate(),
				"voucher_type": "Cash Entry",
				"cost_center": cost_center,
				"shipping_payment_request_details": [
					{"item": ITEM, "project": self.job.name, "cost_center": cost_center, "amount": 300}
				],
				"account": [{"credit_amount": 300}],
			}
		).insert(ignore_permissions=True)
		self.assertEqual(payment.account[0].account, cash)
		payment.submit()
		entry = frappe.db.get_value("Direct Payment", payment.name, "reference_id")
		self.assertTrue(frappe.db.exists("Journal Entry Account", {"parent": entry, "account": cash, "credit": 300}))


class TestNoteDefaultsToOutstanding(IntegrationTestCase):
	def setUp(self):
		self.job = submitted_job()
		self.bill = submitted_bill(self.job, 500)

	def tearDown(self):
		frappe.db.rollback()

	def test_part_paid_bill_debits_what_is_owed(self):
		total = flt(self.bill.grand_total)
		pay_bill(self.bill, 200)
		self.bill.reload()
		owed = flt(self.bill.outstanding_amount)
		self.assertAlmostEqual(owed, total - 200, delta=0.05)
		self.assertEqual(credit_note.default_amount(self.bill), owed)
		note = frappe.get_doc("Purchase Invoice", credit_note.make_debit_note(self.bill.name, "Overcharged"))
		self.assertAlmostEqual(flt(note.grand_total), -owed, delta=0.05)
		self.assertEqual(note.update_outstanding_for_self, 0)
		note.submit()
		self.assertAlmostEqual(flt(frappe.db.get_value("Purchase Invoice", self.bill.name, "outstanding_amount")), 0, delta=0.05)

	def test_unpaid_and_fully_paid_bills_debit_the_total(self):
		total = flt(self.bill.grand_total)
		self.assertEqual(credit_note.default_amount(self.bill), total)
		pay_bill(self.bill, total)
		self.bill.reload()
		self.assertEqual(credit_note.default_amount(self.bill), total)

	def test_explicit_amount_up_to_total_still_allowed(self):
		pay_bill(self.bill, 200)
		total = flt(self.bill.grand_total)
		note = frappe.get_doc("Purchase Invoice", credit_note.make_debit_note(self.bill.name, "All of it", total))
		self.assertAlmostEqual(flt(note.grand_total), -total, delta=0.05)


class TestNoPeriodicAccountingEntry(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache(doctype="Journal Entry")

	def options(self):
		return frappe.get_meta("Journal Entry").get_field("voucher_type").options.split("\n")

	def test_option_removed_and_existing_entry_cancels(self):
		from forwarding.patches.v1_0 import no_periodic_accounting_entry

		company = frappe.db.get_value("Company", {}, "name")
		cash = cash_account(company)
		other = frappe.db.get_value(
			"Account", {"company": company, "root_type": "Expense", "is_group": 0}, "name"
		)
		cost_center = frappe.get_cached_value("Company", company, "cost_center")
		je = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": company,
				"posting_date": nowdate(),
				"voucher_type": "Journal Entry",
				"accounts": [
					{"account": other, "debit_in_account_currency": 10, "cost_center": cost_center},
					{"account": cash, "credit_in_account_currency": 10, "cost_center": cost_center},
				],
			}
		).insert(ignore_permissions=True)
		je.submit()
		# One booked as a Periodic Accounting Entry before the option went.
		je.db_set("voucher_type", "Periodic Accounting Entry")

		self.assertIn("Periodic Accounting Entry", self.options())
		no_periodic_accounting_entry.execute()
		no_periodic_accounting_entry.execute()  # twice is harmless
		options = self.options()
		self.assertNotIn("Periodic Accounting Entry", options)
		self.assertIn("Journal Entry", options)
		self.assertIn("Exchange Gain Or Loss", options)
		self.assertEqual(
			frappe.db.count("Property Setter", {"doc_type": "Journal Entry", "field_name": "voucher_type", "property": "options"}),
			1,
		)

		je = frappe.get_doc("Journal Entry", je.name)
		je.cancel()
		self.assertEqual(frappe.db.get_value("Journal Entry", je.name, "docstatus"), 2)
