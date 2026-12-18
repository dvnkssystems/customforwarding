# Copyright (c) 2026, DVNKS Systems and contributors
"""Freight Voucher: local_amount and the Payment Entry it books.

ONE Freight (Dec 2026): a CPV for 50 SAR at rate 1 failed to save with
"Out of range value for column 'local_amount'". The form sent the
exchange rate's default as the text "1", and before_save computed
50 * "1", which Python repeats into fifty 1s. Submitting then failed too:
its Payment Entry had no Mode of Payment or Type, both required there.

Uses the site's company and a cash account; everything is rolled back.
"""

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.party_360 import default_company
from forwarding.tests.test_supplier_360 import make_supplier


def cash_account(company):
	return frappe.db.get_value(
		"Account", {"company": company, "account_type": "Cash", "is_group": 0}, "name"
	)


def make_mode_of_payment(account, mode_type="Cash"):
	"""A Mode of Payment whose default account, for the company, is account."""
	return frappe.get_doc(
		{
			"doctype": "Mode of Payment",
			"mode_of_payment": f"FV Test {frappe.generate_hash(length=6)}",
			"type": mode_type,
			"enabled": 1,
			# Required by ksa_compliance; 10 is "in cash" (UN/ECE 4461).
			"custom_zatca_payment_means_code": "10",
			"accounts": [{"company": default_company(), "default_account": account}],
		}
	).insert(ignore_permissions=True)


def make(**values):
	"""An unsaved CPV: pay a supplier 50 in the company's currency from cash.
	The cash account is given a Mode of Payment when it has none: a payment
	voucher's account must have one to be saved (R4)."""
	from forwarding.forwarding.doctype.freight_voucher.freight_voucher import account_modes

	company = default_company()
	account = cash_account(company)
	if not account_modes(company, account):
		make_mode_of_payment(account)
	return frappe.get_doc(
		{
			"doctype": "Freight Voucher",
			"voucher_type": "CPV",
			"company": company,
			"party_type": "Supplier",
			"supplier": make_supplier().name,
			"amount": 50,
			"currency": frappe.get_cached_value("Company", company, "default_currency"),
			"exchange_rate": 1,
			"bank_cash_account": account,
			**values,
		}
	)


class TestFreightVoucher(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_rate_sent_as_text_saves(self):
		# Exactly what the form sent on ONE Freight.
		voucher = make(exchange_rate="1").insert(ignore_permissions=True)
		self.assertEqual(voucher.local_amount, 50)
		self.assertEqual(frappe.db.get_value("Freight Voucher", voucher.name, "local_amount"), 50)

	def test_amount_and_rate_as_text(self):
		voucher = make(amount="10", exchange_rate="3.75").insert(ignore_permissions=True)
		self.assertEqual(voucher.local_amount, 37.5)

	def test_blank_rate_counts_as_one(self):
		voucher = make(exchange_rate=None).insert(ignore_permissions=True)
		self.assertEqual(voucher.local_amount, 50)

	def test_submit_books_and_cancel_reverses(self):
		from forwarding.forwarding.doctype.freight_voucher.freight_voucher import account_modes, payment_abb

		voucher = make(exchange_rate="1").insert(ignore_permissions=True)
		mode = account_modes(voucher.company, voucher.bank_cash_account)[0]
		mode_type = frappe.db.get_value("Mode of Payment", mode, "type")
		voucher.submit()
		self.assertEqual(voucher.internal_voucher_type, "Payment Entry")
		pe = frappe.get_doc("Payment Entry", voucher.internal_voucher)
		self.assertEqual(
			(pe.docstatus, pe.payment_type, pe.party, pe.paid_amount, pe.mode_of_payment, pe.type, pe.abb),
			(1, "Pay", voucher.supplier, 50, mode, mode_type, payment_abb("Pay", mode_type)),
		)
		self.assertTrue(frappe.db.exists("GL Entry", {"voucher_no": pe.name, "is_cancelled": 0}))

		voucher.cancel()
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "docstatus"), 2)

	def test_account_without_mode_of_payment_says_so(self):
		voucher = make().insert(ignore_permissions=True)
		frappe.db.delete("Mode of Payment Account", {"default_account": voucher.bank_cash_account})
		# Caught by validate, which submit runs first (R4).
		with self.assertRaisesRegex(frappe.ValidationError, "no Mode of Payment has it"):
			voucher.submit()

	def test_naming_code(self):
		from forwarding.forwarding.doctype.freight_voucher.freight_voucher import payment_abb

		self.assertEqual(
			[payment_abb("Pay", "Cash"), payment_abb("Pay", "Bank"), payment_abb("Receive", "Cash"), payment_abb("Receive", "Bank")],
			["CPV", "BPV", "CRV", "BRV"],
		)
