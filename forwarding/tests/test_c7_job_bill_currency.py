# Copyright (c) 2026, DVNKS Systems and contributors
"""C7: a foreign supplier's bill made from a job books to that supplier's
payable account. Everything is rolled back."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.forwarding.doctype.operations.operations import make_purchase_invoice
from forwarding.party_accounts import credit_to_in_bill_currency
from forwarding.tests.test_job_360 import ensure_submitted, make


class TestC7JobBillCurrency(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		patcher = patch("frappe.model.document.run_server_script_for_doc_event")
		patcher.start()
		self.addCleanup(patcher.stop)

		self.company = frappe.db.get_value("Company", {}, "name")
		self.home = frappe.db.get_value("Company", self.company, "default_currency")
		self.default_payable = frappe.db.get_value("Company", self.company, "default_payable_account")
		self.usd_payable = self.payable("USD")
		if self.home == "USD" or not self.default_payable or not self.usd_payable:
			self.skipTest("needs a default payable and a USD payable account")
		self.item = frappe.db.get_value(
			"Item", {"disabled": 0, "is_purchase_item": 1, "is_stock_item": 0, "has_variants": 0}, "name"
		)
		if not self.item:
			self.skipTest("needs a purchasable service item")

	def payable(self, currency):
		return frappe.db.get_value(
			"Account",
			{"account_type": "Payable", "company": self.company, "account_currency": currency, "is_group": 0, "disabled": 0},
			"name",
		)

	def supplier(self, currency):
		return frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": f"_Test C7 {currency} {frappe.generate_hash(length=6)}",
				"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
				"default_currency": currency,
				"tax_id": "310123456700003",
				"branch": frappe.db.get_value("Branch", {"payable_account": ["is", "set"]}, "name")
				or frappe.db.get_value("Branch", {}, "name"),
			}
		).insert(ignore_permissions=True)

	def job(self):
		job = make()
		job.set("cost_table", [])
		job.append("cost_table", {"item": self.item, "cost": 500, "rate": 800})
		job.save(ignore_permissions=True)
		ensure_submitted(job)
		return job

	def bill(self, **values):
		"""The job's bill as the form saves it once a USD supplier is chosen."""
		doc = make_purchase_invoice(self.job().name)
		doc.update({"supplier": self.supplier("USD").name, "currency": "USD", "conversion_rate": 3.75, "bill_no": frappe.generate_hash(length=8)})
		doc.items[0].rate = 133.33
		# Mandatory on this site; a bare test job has none.
		doc.cost_center = frappe.db.get_value("Cost Center", {"company": self.company, "is_group": 0}, "name")
		doc.update(values)
		return doc

	def currency_of(self, account):
		return frappe.db.get_value("Account", account, "account_currency")

	def test_mapped_bill_leaves_the_account_to_the_supplier(self):
		doc = make_purchase_invoice(self.job().name)
		self.assertFalse(doc.supplier)
		self.assertFalse(doc.credit_to)
		self.assertEqual((doc.currency, doc.items[0].rate), (self.home, 500))

	def test_mapping_onto_a_bill_keeps_its_supplier_account(self):
		target = frappe.new_doc("Purchase Invoice")
		target.update({"company": self.company, "supplier": self.supplier("USD").name, "credit_to": self.usd_payable})
		doc = make_purchase_invoice(self.job().name, target_doc=target)
		self.assertEqual(doc.credit_to, self.usd_payable)

	def test_usd_bill_saves_and_submits_to_the_usd_payable(self):
		doc = self.bill().insert(ignore_permissions=True)
		self.assertEqual(self.currency_of(doc.credit_to), "USD")
		self.assertEqual(doc.party_account_currency, "USD")
		self.assertEqual((doc.currency, doc.conversion_rate), ("USD", 3.75))
		self.assertEqual((doc.items[0].rate, doc.net_total, doc.base_net_total), (133.33, 133.33, 499.99))

		doc.submit()
		entry = frappe.get_all(
			"GL Entry",
			filters={"voucher_no": doc.name, "party": doc.supplier, "is_cancelled": 0},
			fields=["account", "account_currency", "credit", "credit_in_account_currency"],
		)
		self.assertEqual(len(entry), 1)
		self.assertEqual((entry[0].account, entry[0].account_currency), (doc.credit_to, "USD"))
		self.assertEqual(entry[0].credit_in_account_currency, doc.grand_total)
		self.assertAlmostEqual(entry[0].credit, doc.base_grand_total, places=2)

	def test_account_left_by_the_company_default_is_replaced(self):
		"""What a form opened before this fix, or an API call, still sends."""
		doc = self.bill(credit_to=self.default_payable).insert(ignore_permissions=True)
		self.assertEqual(self.currency_of(doc.credit_to), "USD")

	def test_company_currency_bill_drops_a_foreign_account(self):
		doc = self.bill(
			supplier=self.supplier(self.home).name, currency=self.home, conversion_rate=1, credit_to=self.usd_payable
		).insert(ignore_permissions=True)
		self.assertEqual(self.currency_of(doc.credit_to), self.home)

	def test_account_that_fits_and_returns_are_left_alone(self):
		other = frappe.db.get_value(
			"Account",
			{"account_type": "Payable", "company": self.company, "account_currency": self.home, "is_group": 0, "name": ["!=", self.default_payable]},
			"name",
		) or self.default_payable
		fits = frappe._dict(
			docstatus=0, company=self.company, supplier=self.supplier(self.home).name, currency=self.home, credit_to=other
		)
		credit_to_in_bill_currency(fits)
		self.assertEqual(fits.credit_to, other)

		returned = frappe._dict(fits, supplier=self.supplier("USD").name, currency="USD", is_return=1)
		credit_to_in_bill_currency(returned)
		self.assertEqual(returned.credit_to, other)
