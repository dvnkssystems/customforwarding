# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's R4 payment bugs: a bank Payment Entry's Reference No / Date out of
sight, a Freight Voucher cash account with no Mode of Payment, and a Direct
Payment's Journal Entry missing from Connections. Everything is rolled back."""

import json

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.forwarding.doctype.freight_voucher.freight_voucher import account_modes, bank_cash_accounts
from forwarding.party_360 import default_company
from forwarding.patches.v1_0 import r4_direct_payment_journal_link as dp_patch
from forwarding.patches.v1_0 import r4_payment_reference_fields as pe_patch
from forwarding.tests.test_freight_voucher import make as make_voucher, make_mode_of_payment


def section_in_meta(fieldname):
	"""The Section Break a Payment Entry field is drawn under."""
	section = None
	for df in frappe.get_meta("Payment Entry").fields:
		if df.fieldtype in ("Section Break", "Tab Break"):
			section = df.fieldname
		if df.fieldname == fieldname:
			return section


class TestPaymentReferenceFields(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache(doctype="Payment Entry")

	def test_order_moves_fields_from_hidden_section(self):
		types = {
			"payment_accounts_section": "Section Break",
			"column_break_18": "Column Break",
			"payment_amounts_section": "Section Break",
			"section_tax_withholding_entry": "Section Break",
		}
		order = [
			"payment_accounts_section", "paid_from", "paid_from_account_currency", "column_break_18",
			"paid_to", "paid_to_account_currency", "payment_amounts_section", "paid_amount",
			"section_tax_withholding_entry", "transaction_references", "reference_no", "column_break_23",
			"reference_date", "clearance_date",
		]
		self.assertEqual(
			pe_patch.fixed_order(order, types),
			[
				"payment_accounts_section", "paid_from", "paid_from_account_currency", "reference_no", "column_break_18",
				"paid_to", "paid_to_account_currency", "reference_date", "clearance_date", "payment_amounts_section",
				"paid_amount", "section_tax_withholding_entry", "transaction_references", "column_break_23",
			],
		)

	def test_order_already_right_left_alone(self):
		types = {"payment_accounts_section": "Section Break", "payment_amounts_section": "Section Break"}
		order = ["payment_accounts_section", "paid_from", "reference_no", "paid_to", "reference_date", "payment_amounts_section"]
		self.assertIs(pe_patch.fixed_order(order, types), order)

	def test_patch_puts_fields_in_accounts_section(self):
		pe_patch.execute()
		frappe.clear_cache(doctype="Payment Entry")
		self.assertEqual(
			[section_in_meta("reference_no"), section_in_meta("reference_date")],
			["payment_accounts_section", "payment_accounts_section"],
		)
		before = frappe.db.get_value(
			"Property Setter", {"doc_type": "Payment Entry", "property": "field_order"}, "value"
		)
		pe_patch.execute()
		after = frappe.db.get_value(
			"Property Setter", {"doc_type": "Payment Entry", "property": "field_order"}, "value"
		)
		self.assertEqual(before, after)
		if before:
			# Nothing dropped from the saved order.
			self.assertIn("reference_no", json.loads(before))


class TestVoucherModeOfPayment(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def account_without_mode(self, company, exclude=None):
		accounts = frappe.get_all(
			"Account",
			filters={"company": company, "account_type": ["in", ["Cash", "Bank"]], "is_group": 0, "disabled": 0},
			pluck="name",
		)
		accounts = [a for a in accounts if a != exclude]
		free = [a for a in accounts if not account_modes(company, a)]
		if free:
			return free[0]
		frappe.db.delete("Mode of Payment Account", {"default_account": accounts[0], "company": company})
		return accounts[0]

	def test_save_names_the_account(self):
		company = default_company()
		voucher = make_voucher()
		account = self.account_without_mode(company)
		voucher.bank_cash_account = account
		with self.assertRaises(frappe.ValidationError) as ctx:
			voucher.insert(ignore_permissions=True)
		self.assertIn(account, str(ctx.exception))
		self.assertIn("no Mode of Payment", str(ctx.exception))

	def test_journal_voucher_needs_no_mode(self):
		company = default_company()
		voucher = make_voucher(voucher_type="TV")
		account = self.account_without_mode(company)
		voucher.update({"bank_cash_account": account, "contra_account": account})
		voucher.insert(ignore_permissions=True)
		self.assertTrue(voucher.name)

	def test_picker_lists_only_accounts_with_a_mode(self):
		company = default_company()
		with_mode = make_voucher().bank_cash_account
		make_mode_of_payment(with_mode)
		free = self.account_without_mode(company, exclude=with_mode)
		found = [row[0] for row in bank_cash_accounts("Account", "", "name", 0, 500, {"company": company})]
		self.assertIn(with_mode, found)
		self.assertNotIn(free, found)
		self.assertTrue(all(account_modes(company, a) for a in found))


class TestDirectPaymentJournal(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def draft_journal(self, remark):
		company = default_company()
		accounts = frappe.get_all(
			"Account", filters={"company": company, "account_type": "Cash", "is_group": 0}, pluck="name", limit=2
		)
		return frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": company,
				"posting_date": frappe.utils.nowdate(),
				"user_remark": remark,
				"accounts": [
					{"account": accounts[0], "debit_in_account_currency": 1},
					{"account": accounts[-1], "credit_in_account_currency": 1},
				],
			}
		).insert(ignore_permissions=True)

	def test_field_on_journal_entry(self):
		dp_patch.ensure_field()
		self.assertTrue(frappe.get_meta("Journal Entry").has_field("direct_payment_id"))

	def test_journal_found_by_reference_then_remark(self):
		company = default_company()
		je = self.draft_journal("DP-R4-TEST-1")
		named = frappe._dict(name="DP-X", company=company, reference_doctype="Journal Entry", reference_id=je.name)
		self.assertEqual(dp_patch.journal_of(named), je.name)
		by_remark = frappe._dict(name="DP-R4-TEST-1", company=company, reference_doctype=None, reference_id=None)
		self.assertEqual(dp_patch.journal_of(by_remark), je.name)
		self.draft_journal("DP-R4-TEST-1")
		# Two candidates: not guessed.
		self.assertIsNone(dp_patch.journal_of(by_remark))
