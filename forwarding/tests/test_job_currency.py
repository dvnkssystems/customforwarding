# Copyright (c) 2026, DVNKS Systems and contributors
"""A job priced in its own currency, as a Sales Invoice is
(forwarding.job_currency). Est. Selling / Est. Cost stay in company currency;
the job-currency figures sit beside them. Everything is rolled back."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from forwarding import job_currency
from forwarding.forwarding.doctype.operations.operations import make_sales_invoice
from forwarding.patches.v1_0 import job_currency_backfill
from forwarding.quote_to_job import make_operations_from_quote
from forwarding.tests.test_job_360 import CUSTOMER, ITEM, ensure_submitted, make
from forwarding.tests.test_job_360 import make_sales_invoice as make_direct_invoice

FOREIGN = "USD"
RATE = 3.75


class JobCurrencyCase(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		patcher = patch("frappe.model.document.run_server_script_for_doc_event")
		patcher.start()
		self.addCleanup(patcher.stop)
		company = frappe.db.get_value("Company", {}, "name")
		self.home = frappe.db.get_value("Company", company, "default_currency")
		if not self.home or self.home == FOREIGN or not frappe.db.exists("Currency", FOREIGN):
			self.skipTest(f"needs a company not in {FOREIGN}, and {FOREIGN} enabled")

	def usd_job(self, selling=100, cost=40):
		return make(
			currency=FOREIGN,
			conversion_rate=RATE,
			cost_table=[{"item": ITEM, "rate_in_currency": selling, "cost_in_currency": cost}],
		)

	def quote(self, *lines):
		doc = frappe.get_doc(
			{
				"doctype": "Quote",
				"customer": CUSTOMER,
				"mode": "AIR",
				"date": nowdate(),
				"validity": add_days(nowdate(), 10),
				"items": list(lines),
			}
		).insert(ignore_permissions=True)
		doc.submit()
		return doc


class TestJobCurrency(JobCurrencyCase):
	def test_fields(self):
		meta = frappe.get_meta("Operations")
		self.assertEqual(meta.get_field("currency").options, "Currency")
		self.assertEqual(meta.get_field("conversion_rate").label, "Exchange Rate")
		rows = frappe.get_meta("Cost Table")
		self.assertEqual(rows.get_field("rate_in_currency").fieldtype, "Currency")
		self.assertEqual(rows.get_field("cost_in_currency").fieldtype, "Currency")

	def test_company_currency_job_mirrors(self):
		job = make(cost_table=[{"item": ITEM, "rate": 456, "cost": 123}])
		job.reload()
		self.assertEqual((job.currency, job.conversion_rate), (self.home, 1))
		row = job.cost_table[0]
		self.assertEqual((row.rate_in_currency, row.cost_in_currency), (456, 123))
		self.assertEqual((row.rate, row.cost), (456, 123))

	def test_company_currency_job_ignores_a_typed_rate(self):
		job = make(currency=self.home, conversion_rate=4, cost_table=[{"item": ITEM, "rate": 10}])
		self.assertEqual(job.conversion_rate, 1)

	def test_usd_job_works_out_company_figures(self):
		job = self.usd_job()
		job.reload()
		row = job.cost_table[0]
		self.assertEqual((job.currency, job.conversion_rate), (FOREIGN, RATE))
		self.assertEqual((row.rate_in_currency, row.cost_in_currency), (100, 40))
		self.assertEqual((row.rate, row.cost), (375, 150))
		if job.meta.has_field("custom_total_cost"):
			# Totals still add up company figures.
			self.assertEqual(job.custom_total_cost, 150)

	def test_usd_job_follows_a_new_rate(self):
		job = self.usd_job()
		job.conversion_rate = 3.8
		job.save(ignore_permissions=True)
		self.assertEqual(job.cost_table[0].rate, 380)

	def test_company_figure_alone_is_worked_back(self):
		"""Old rows and a desk edit of Est. Selling: the job-currency figure
		follows, and the typed company figure is kept through later saves."""
		job = self.usd_job()
		row = job.cost_table[0]
		row.rate = 100
		job.save(ignore_permissions=True)
		self.assertEqual((row.rate, row.rate_in_currency), (100, 26.67))
		job.save(ignore_permissions=True)
		job.reload()
		self.assertEqual((job.cost_table[0].rate, job.cost_table[0].rate_in_currency), (100, 26.67))

		job.append("cost_table", {"item": ITEM, "rate": 750})
		job.save(ignore_permissions=True)
		self.assertEqual((job.cost_table[1].rate, job.cost_table[1].rate_in_currency), (750, 200))

	def test_zero_rate_is_refused(self):
		# No Currency Exchange rate to fall back on.
		with patch("forwarding.line_currency.lookup_rate", return_value=0):
			with self.assertRaisesRegex(frappe.ValidationError, "more than 0"):
				make(currency=FOREIGN, conversion_rate=0, cost_table=[{"item": ITEM, "rate_in_currency": 10}])

	def test_rate_1_for_a_new_foreign_job_is_refused_without_a_rate(self):
		with patch("forwarding.line_currency.lookup_rate", return_value=0):
			with self.assertRaisesRegex(frappe.ValidationError, "not 1 for another currency"):
				make(currency=FOREIGN, conversion_rate=1, cost_table=[{"item": ITEM, "rate_in_currency": 10}])

	def test_rate_1_for_a_new_foreign_job_takes_the_days_rate(self):
		with patch("forwarding.line_currency.lookup_rate", return_value=3.75):
			job = make(currency=FOREIGN, conversion_rate=1, cost_table=[{"item": ITEM, "rate_in_currency": 10}])
		self.assertEqual(job.conversion_rate, 3.75)
		self.assertEqual(job.cost_table[0].rate, 37.5)

	def test_rate_is_fixed_once_invoiced(self):
		job = self.usd_job()
		make_direct_invoice(job, amount=100)
		job.reload()
		job._doc_before_save = frappe.copy_doc(job)
		job._doc_before_save.name = job.name
		job.conversion_rate = 4
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel it"):
			job_currency.refuse_change_after_invoice(job)
		job.conversion_rate = RATE
		job_currency.refuse_change_after_invoice(job)


class TestJobCurrencyFromQuote(JobCurrencyCase):
	def test_all_usd_quote_makes_a_usd_job(self):
		quote = self.quote(
			{"item": ITEM, "rate": 100, "units": 2, "est_cost": 60, "currency": FOREIGN, "ex_rate": RATE},
			{"item": ITEM, "rate": 10, "units": 1, "currency": FOREIGN, "ex_rate": RATE},
		)
		job = make_operations_from_quote(quote.name)
		self.assertEqual((job.currency, job.conversion_rate), (FOREIGN, RATE))
		self.assertEqual(
			[(r.rate_in_currency, r.cost_in_currency, r.rate, r.cost) for r in job.cost_table],
			[(200, 120, 750, 450), (10, 0, 37.5, 0)],
		)
		self.assertIn("rate_in_currency", job.as_dict()["cost_table"][0])

	def test_mixed_quote_makes_a_company_currency_job(self):
		quote = self.quote(
			{"item": ITEM, "rate": 100, "units": 1, "currency": FOREIGN, "ex_rate": RATE},
			{"item": ITEM, "rate": 50, "units": 1, "currency": self.home, "ex_rate": 1},
		)
		job = make_operations_from_quote(quote.name)
		self.assertEqual((job.currency, job.conversion_rate), (self.home, 1))
		# Each row keeps its quote line's currency (S20, forwarding.line_currency).
		self.assertEqual(
			[(r.currency, r.exchange_rate, r.rate, r.rate_in_currency) for r in job.cost_table],
			[(FOREIGN, RATE, 375, 100), (self.home, 1, 50, 50)],
		)

	def test_company_currency_quote_is_as_before(self):
		quote = self.quote({"item": ITEM, "rate": 100, "units": 3})
		job = make_operations_from_quote(quote.name)
		self.assertEqual((job.currency, job.conversion_rate), (self.home, 1))
		self.assertEqual((job.cost_table[0].rate, job.cost_table[0].rate_in_currency), (300, 300))


class TestJobCurrencyInvoice(JobCurrencyCase):
	def test_invoice_from_usd_job_is_in_usd(self):
		job = self.usd_job()
		ensure_submitted(job)
		si = make_sales_invoice(job.name)
		self.assertEqual((si.currency, si.conversion_rate), (FOREIGN, RATE))
		self.assertEqual([i.rate for i in si.items], [100])
		self.assertEqual(si.base_net_total, 375)

	def test_invoice_from_company_currency_job_is_unchanged(self):
		job = make(cost_table=[{"item": ITEM, "rate": 456, "cost": 123}])
		ensure_submitted(job)
		si = make_sales_invoice(job.name)
		self.assertEqual([i.rate for i in si.items], [456])

	def test_bill_from_usd_job_stays_in_company_figures(self):
		from forwarding.forwarding.doctype.operations.operations import make_purchase_invoice

		job = self.usd_job()
		ensure_submitted(job)
		bill = make_purchase_invoice(job.name)
		self.assertNotEqual(bill.currency, FOREIGN)
		self.assertEqual([i.rate for i in bill.items], [150])


class TestJobCurrencyBackfill(JobCurrencyCase):
	def test_patch_backfills_old_jobs(self):
		job = make(cost_table=[{"item": ITEM, "rate": 456, "cost": 123}])
		frappe.db.set_value("Operations", job.name, {"currency": None, "conversion_rate": 0}, update_modified=False)
		frappe.db.set_value(
			"Cost Table", job.cost_table[0].name, {"rate_in_currency": 0, "cost_in_currency": 0}, update_modified=False
		)
		job_currency_backfill.execute()
		job_currency_backfill.execute()  # again: nothing changes
		self.assertEqual(
			frappe.db.get_value("Operations", job.name, ["currency", "conversion_rate"]), (self.home, 1)
		)
		self.assertEqual(
			frappe.db.get_value("Cost Table", job.cost_table[0].name, ["rate_in_currency", "cost_in_currency"]),
			(456, 123),
		)


class TestLineCurrency(JobCurrencyCase):
	"""S20: a currency on every estimate line (forwarding.line_currency).
	Needs the migrate that adds Cost Table.currency / exchange_rate."""

	def setUp(self):
		super().setUp()
		if not frappe.get_meta("Cost Table").has_field("currency"):
			self.skipTest("Cost Table has no currency yet: run bench migrate")

	def test_fields(self):
		rows = frappe.get_meta("Cost Table")
		self.assertEqual(rows.get_field("currency").options, "Currency")
		self.assertEqual(rows.get_field("exchange_rate").fieldtype, "Float")

	def test_company_currency_job_with_a_usd_line(self):
		job = make(
			cost_table=[
				{"item": ITEM, "currency": FOREIGN, "exchange_rate": RATE, "rate_in_currency": 100, "cost_in_currency": 40},
				{"item": ITEM, "rate": 200, "cost": 50},
			]
		)
		job.reload()
		self.assertEqual(
			[(r.currency, r.exchange_rate, r.rate, r.cost) for r in job.cost_table],
			[(FOREIGN, RATE, 375, 150), (self.home, 1, 200, 50)],
		)
		if job.meta.has_field("custom_total_cost"):
			self.assertEqual(job.custom_total_cost, 200)

	def test_invoice_from_usd_job_converts_a_company_currency_line(self):
		job = make(
			currency=FOREIGN,
			conversion_rate=RATE,
			cost_table=[
				{"item": ITEM, "rate_in_currency": 100},
				{"item": ITEM, "currency": self.home, "rate": 75},
			],
		)
		ensure_submitted(job)
		si = make_sales_invoice(job.name)
		self.assertEqual(si.currency, FOREIGN)
		self.assertEqual([i.rate for i in si.items], [100, 20])
