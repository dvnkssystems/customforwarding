# Copyright (c) 2026, DVNKS Systems and contributors
"""Royal Eagle quote and print fixes: H15 (validity and zero lines), H2 (price
list rates, automatic VAT), H1 (quote header), H4 (buyer VAT never "None"),
H12 (V3 estimates from the cost sheet), H13 (finance cards from the ledger).

Builds its own records (no demo data needed); everything is rolled back."""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from forwarding import quote as quote_module
from forwarding.quote import (
	before_update_after_submit,
	fill_rates,
	item_price,
	line_vat_rate,
	set_amounts,
)

APP = frappe.get_app_path("forwarding")


def a_lead():
	return frappe.get_doc(
		{"doctype": "Lead", "lead_name": f"S20 {frappe.generate_hash(length=6)}", "company_name": "S20 Trading"}
	).insert(ignore_permissions=True)


def new_quote(items=None, **values):
	doc = frappe.new_doc("Quote")
	doc.update(
		{
			"quote_to": "Prospect",
			"lead": a_lead().name,
			"date": nowdate(),
			"validity": add_days(nowdate(), 10),
			"mode": "SEA",
			**values,
		}
	)
	for row in items if items is not None else [{"description": "Freight", "rate": 100, "units": 1}]:
		doc.append("items", row)
	return doc


def an_item():
	name = f"_S20 Charge {frappe.generate_hash(length=5)}"
	group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
	return frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": name,
			"item_name": name,
			"item_group": group,
			"is_stock_item": 0,
			"stock_uom": frappe.db.get_value("UOM", {}, "name"),
		}
	).insert(ignore_permissions=True).name


def a_price_list(currency=None):
	return frappe.get_doc(
		{
			"doctype": "Price List",
			"price_list_name": f"_S20 Selling {frappe.generate_hash(length=5)}",
			"currency": currency or frappe.db.get_default("currency") or "SAR",
			"selling": 1,
			"enabled": 1,
		}
	).insert(ignore_permissions=True).name


def a_price(item, price_list, rate, **values):
	return frappe.get_doc(
		{"doctype": "Item Price", "item_code": item, "price_list": price_list, "price_list_rate": rate, **values}
	).insert(ignore_permissions=True)


class S20Case(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.db.rollback)


class TestQuoteValidity(S20Case):
	"""H15: no past validity, no validity before the quote date, no 0 lines."""

	def test_validity_before_quote_date_is_refused(self):
		doc = new_quote(date=add_days(nowdate(), 5), validity=add_days(nowdate(), 2))
		with self.assertRaisesRegex(frappe.ValidationError, "before the quote date"):
			doc.insert(ignore_permissions=True)

	def test_past_validity_is_refused(self):
		doc = new_quote(date=add_days(nowdate(), -10), validity=add_days(nowdate(), -1))
		with self.assertRaisesRegex(frappe.ValidationError, "in the past"):
			doc.insert(ignore_permissions=True)

	def test_today_is_valid(self):
		doc = new_quote(validity=nowdate()).insert(ignore_permissions=True)
		self.assertEqual(getdate(doc.validity), getdate(nowdate()))

	def test_zero_rate_line_is_refused(self):
		doc = new_quote(items=[{"description": "Freight", "rate": 100}, {"description": "Handling", "rate": 0}])
		with self.assertRaisesRegex(frappe.ValidationError, "Row 2: .*Handling.* rate or amount of 0"):
			doc.insert(ignore_permissions=True)

	def test_every_problem_in_one_message(self):
		doc = new_quote(
			date=add_days(nowdate(), -10),
			validity=add_days(nowdate(), -1),
			items=[{"description": "Freight", "rate": 0}],
		)
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.insert(ignore_permissions=True)
		self.assertIn("in the past", str(caught.exception))
		self.assertIn("Row 1", str(caught.exception))

	def test_old_draft_with_lapsed_validity_still_saves_untouched(self):
		doc = new_quote().insert(ignore_permissions=True)
		frappe.db.set_value("Quote", doc.name, "validity", add_days(nowdate(), -3))
		doc.reload()
		doc.cargo_details = "changed"
		doc.save(ignore_permissions=True)  # dates not changed: no error
		doc.validity = add_days(nowdate(), -2)
		with self.assertRaisesRegex(frappe.ValidationError, "before the quote date"):
			doc.save(ignore_permissions=True)

	def test_submitted_validity_cannot_move_into_the_past(self):
		doc = new_quote()
		doc.validity = add_days(nowdate(), -1)
		doc._doc_before_save = frappe._dict(validity=add_days(nowdate(), 5), date=doc.date)
		doc.date = add_days(nowdate(), -10)
		with patch.object(type(doc), "has_value_changed", lambda self, f: f == "validity"):
			with self.assertRaisesRegex(frappe.ValidationError, "in the past"):
				before_update_after_submit(doc)
			doc.validity = add_days(nowdate(), 30)
			before_update_after_submit(doc)  # extending is fine

	def test_hook_is_registered(self):
		from forwarding import hooks

		self.assertEqual(
			hooks.doc_events["Quote"]["before_update_after_submit"], "forwarding.quote.before_update_after_submit"
		)
		validate = hooks.doc_events["Quote"]["validate"]
		self.assertEqual(validate[0], "forwarding.quote.validate")


class TestQuotePriceList(S20Case):
	"""H2: an empty rate takes the Item Price; a typed rate is never replaced."""

	def setUp(self):
		super().setUp()
		self.item = an_item()
		self.price_list = a_price_list()
		a_price(self.item, self.price_list, 250)

	def test_empty_rate_takes_the_price_list_rate(self):
		doc = new_quote(items=[{"item": self.item, "rate": 0, "units": 2}])
		with patch.object(quote_module, "selling_price_list", return_value=self.price_list):
			doc.insert(ignore_permissions=True)
		self.assertEqual(doc.items[0].rate, 250)
		self.assertEqual(doc.items[0].amount, 500)

	def test_manual_rate_is_kept(self):
		doc = new_quote(items=[{"item": self.item, "rate": 90, "units": 1}])
		with patch.object(quote_module, "selling_price_list", return_value=self.price_list):
			doc.insert(ignore_permissions=True)
		self.assertEqual(doc.items[0].rate, 90)

	def test_no_price_leaves_the_rate_for_the_user(self):
		other = an_item()
		doc = new_quote(items=[{"item": other, "rate": 0}])
		with patch.object(quote_module, "selling_price_list", return_value=self.price_list):
			fill_rates(doc)
		self.assertFalse(doc.items[0].rate)

	def test_price_list_from_selling_settings(self):
		doc = new_quote(items=[{"item": self.item, "rate": 0}])
		with patch.object(frappe.db, "get_single_value", return_value=self.price_list):
			self.assertEqual(quote_module.selling_price_list(doc), self.price_list)

	def test_expired_price_is_ignored_and_latest_wins(self):
		item = an_item()
		a_price(item, self.price_list, 10, valid_from=add_days(nowdate(), -30), valid_upto=add_days(nowdate(), -20))
		self.assertIsNone(item_price(item, self.price_list))
		a_price(item, self.price_list, 20, valid_from=add_days(nowdate(), -10))
		self.assertEqual(item_price(item, self.price_list).rate, 20)

	def test_line_defaults_for_the_form(self):
		with patch.object(quote_module, "line_vat_rate", return_value=15.0):
			out = quote_module.line_defaults(self.item, price_list=self.price_list)
		self.assertEqual(out["rate"], 250)
		self.assertEqual(out["vat_rate"], 15.0)


class TestQuoteVat(S20Case):
	"""H2: VAT follows the charge's tax template / the company default, not a tick."""

	def test_item_template_overrides_the_default_account_rate(self):
		with patch.object(quote_module, "_sales_tax_rates", return_value={"VAT - X": 15.0}), patch.object(
			quote_module, "_item_tax_rates", return_value={"VAT - X": 0.0}
		):
			self.assertEqual(line_vat_rate("Ocean Freight", "Co"), 0.0)
		with patch.object(quote_module, "_sales_tax_rates", return_value={"VAT - X": 15.0}), patch.object(
			quote_module, "_item_tax_rates", return_value=None
		):
			self.assertEqual(line_vat_rate("Handling", "Co"), 15.0)
		with patch.object(quote_module, "_sales_tax_rates", return_value=None), patch.object(
			quote_module, "_item_tax_rates", return_value={"VAT - X": 5.0}
		):
			self.assertEqual(line_vat_rate("Handling", "Co"), 5.0)
		with patch.object(quote_module, "_sales_tax_rates", return_value=None), patch.object(
			quote_module, "_item_tax_rates", return_value=None
		):
			self.assertIsNone(line_vat_rate("Handling", "Co"))

	def test_lines_take_vat_automatically(self):
		rates = {"_zero": 0.0, "_std": 15.0}
		doc = new_quote(
			items=[
				{"item": "_zero", "description": "Ocean freight", "rate": 1000, "has_vat": 1},
				{"item": "_std", "description": "Clearance", "rate": 200, "has_vat": 0},
				{"description": "Free text", "rate": 100, "has_vat": 1},
			]
		)
		with patch.object(quote_module, "line_vat_rate", side_effect=lambda item, *a, **k: rates[item]):
			set_amounts(doc)
		zero, std, free = doc.items
		self.assertEqual((zero.has_vat, zero.vat), (0, 0))
		self.assertEqual((std.has_vat, std.vat), (1, 30))
		# A line with no charge Item keeps its own tick (15%).
		self.assertEqual(free.vat, 15)
		self.assertEqual(doc.total_vat, 45)
		self.assertEqual(doc.total, 1345)

	def test_no_template_anywhere_keeps_the_tick(self):
		doc = new_quote(items=[{"item": "_none", "description": "X", "rate": 100, "has_vat": 1}])
		with patch.object(quote_module, "line_vat_rate", return_value=None):
			set_amounts(doc)
		self.assertEqual(doc.items[0].vat, 15)

	def test_real_templates_on_this_site(self):
		company = quote_module._company()
		if not company or not frappe.db.exists("Sales Taxes and Charges Template", {"company": company, "is_default": 1}):
			self.skipTest("no default sales taxes template on this site")
		self.assertIsNotNone(quote_module._sales_tax_rates(company))
		self.assertIsNotNone(line_vat_rate(an_item(), company))

	def test_fixture_has_the_new_fields(self):
		with open(f"{APP}/fixtures/doctype.json") as f:
			doctypes = {d["name"]: d for d in json.load(f)}
		quote_fields = {f["fieldname"]: f for f in doctypes["Quote"]["fields"]}
		item_fields = {f["fieldname"]: f for f in doctypes["Quote Item"]["fields"]}
		self.assertEqual(quote_fields["selling_price_list"]["options"], "Price List")
		self.assertEqual(item_fields["vat_rate"]["fieldtype"], "Percent")
		self.assertTrue(item_fields["vat_rate"]["read_only"])


class TestQuoteHeader(S20Case):
	"""H1: the quote always carries the company's logo, address and VAT No."""

	CO = frappe._dict(name="RE Co", address="1 King Road, Riyadh", tax_id="310000000000003", logo="/files/re.png")

	def header(self, letter_head="", no_letterhead=False, fallback=""):
		from forwarding import quote_print

		with patch.object(quote_print, "letterhead_company", return_value=self.CO), patch.object(
			quote_print, "company_letterhead", return_value=frappe._dict(header=fallback, footer="")
		), patch("forwarding.invoice_print._existing_file", side_effect=lambda url: url):
			return quote_print.quote_header(frappe._dict(), letter_head, no_letterhead)

	def test_no_letter_head_prints_logo_name_address_vat(self):
		h = self.header()
		self.assertEqual((h.logo, h.name, h.address, h.tax_id), (self.CO.logo, "RE Co", self.CO.address, self.CO.tax_id))
		self.assertFalse(h.letter_head)

	def test_picture_letter_head_gets_only_the_missing_vat(self):
		h = self.header('<img src="/files/lh.png">')
		self.assertEqual((h.logo, h.name, h.address, h.tax_id), ("", "", "", self.CO.tax_id))

	def test_letter_head_with_vat_adds_nothing(self):
		h = self.header(f'<img src="/files/lh.png"><div>VAT No. {self.CO.tax_id}</div>')
		self.assertFalse(h.tax_id or h.address or h.logo)

	def test_text_letter_head_gets_address_and_vat(self):
		h = self.header("<div><b>RE Co</b></div>")
		self.assertEqual((h.address, h.tax_id), (self.CO.address, self.CO.tax_id))

	def test_company_default_letter_head_when_frappe_gave_none(self):
		h = self.header(fallback=f"<div>RE Co {self.CO.address} {self.CO.tax_id}</div>")
		self.assertIn("RE Co", h.letter_head)
		self.assertFalse(h.tax_id or h.address)

	def test_no_letterhead_ticked_prints_the_block(self):
		h = self.header('<img src="/files/lh.png">', no_letterhead=True)
		self.assertEqual(h.name, "RE Co")
		self.assertEqual(h.tax_id, self.CO.tax_id)

	def test_fixture_print_renders_the_header(self):
		from forwarding import quote_print

		with open(f"{APP}/fixtures/print_format.json") as f:
			pf = next(d for d in json.load(f) if d["name"] == "Quote")
		self.assertGreater(pf["modified"], "2026-12-17")
		doc = frappe.get_doc(new_quote(items=[{"description": "Freight", "rate": 100, "units": 1, "amount": 100}]).as_dict())
		with patch.object(quote_print, "letterhead_company", return_value=self.CO), patch.object(
			quote_print, "company_letterhead", return_value=frappe._dict(header="", footer="")
		), patch("forwarding.invoice_print._existing_file", side_effect=lambda url: url):
			html = frappe.render_template(
				pf["html"],
				{
					"doc": doc,
					"letter_head": "",
					"no_letterhead": 0,
					"quote_header": quote_print.quote_header,
					"quote_money": quote_print.quote_money,
					"print_qty": quote_print.print_qty,
					"quote_vat_label": quote_print.quote_vat_label,
					"port_label": lambda v: v or "",
				},
			)
		self.assertIn('src="/files/re.png"', html)
		self.assertIn("1 King Road, Riyadh", html)
		self.assertIn("VAT No. 310000000000003", html)


class TestBuyerVat(S20Case):
	"""H4: a buyer with no VAT number prints blank, never "None"."""

	def test_vat_or_blank(self):
		from forwarding.invoice_print import vat_or_blank

		self.assertEqual(vat_or_blank(None, "None", "", "0", "000"), "")
		self.assertEqual(vat_or_blank("None", "300000000000003"), "300000000000003")
		self.assertEqual(vat_or_blank(" 310123456700003 "), "310123456700003")

	def test_prints_leave_a_missing_buyer_vat_blank(self):
		for name in ("bilingual_tax_invoice", "freight_tax_invoice"):
			with open(f"{APP}/forwarding/print_format/{name}/{name}.json") as f:
				pf = json.load(f)
			self.assertIn('c.buyer.tax_id or ""', pf["html"], name)
			self.assertNotIn('c.buyer.tax_id or "-"', pf["html"], name)
			self.assertGreaterEqual(pf["modified"], "2026-12-20", name)


class TestV3Estimates(S20Case):
	"""H12: V3's estimate is the job's cost sheet, not the orphan total_rate column."""

	def test_estimates_come_from_the_cost_table(self):
		from forwarding.forwarding.report.estimation_vs_actual_summary_v3 import (
			estimation_vs_actual_summary_v3 as v3,
		)

		name = f"_S20-JOB-{frappe.generate_hash(length=6)}"
		company = frappe.db.get_value("Company", {}, "name")
		job = frappe.new_doc("Operations")
		job.update({"name": name, "company": company, "date": nowdate(), "docstatus": 0})
		job.db_insert()
		if frappe.db.has_column("Operations", "total_rate"):
			frappe.db.set_value("Operations", name, {"total_rate": "", "total_cost": ""}, update_modified=False)
		for idx, (rate, cost) in enumerate(((1000, 600), (250, 100)), start=1):
			row = frappe.new_doc("Cost Table")
			row.update(
				{"parent": name, "parenttype": "Operations", "parentfield": "cost_table", "idx": idx, "rate": rate, "cost": cost}
			)
			row.db_insert()
		_columns, rows = v3.execute({"company": company, "operations": name, "from_date": nowdate(), "to_date": nowdate()})
		self.assertEqual(len(rows), 1)
		self.assertEqual((rows[0].est_income, rows[0].est_expense, rows[0].est_pnl), (1250, 700, 550))


class TestFinanceOutstanding(S20Case):
	"""H13: the dashboard's AR / AP read the Payment Ledger, per company."""

	def test_sums_the_payment_ledger(self):
		from forwarding.api import finance

		company = frappe.db.get_value("Company", {}, "name")
		calls = []

		def fake(company_, account_type, party_type, report_date):
			calls.append((company_, account_type, party_type))
			return {"Receivable": 1234.567, "Payable": 89.1}[account_type]

		with patch.object(finance, "ledger_outstanding", side_effect=fake):
			out = finance.outstanding(company)
		self.assertEqual((out["receivable"], out["payable"]), (1234.57, 89.1))
		self.assertIn((company, "Receivable", "Customer"), calls)
		self.assertIn((company, "Payable", "Supplier"), calls)

	def test_query_runs(self):
		from forwarding.api import finance

		company = frappe.db.get_value("Company", {}, "name")
		self.assertIsInstance(finance.ledger_outstanding(company, "Receivable", "Customer", getdate()), float)

	def test_matches_the_accounts_receivable_summary(self):
		from forwarding.api import finance

		company = frappe.db.get_value("Company", {}, "name")
		if not frappe.db.exists("Payment Ledger Entry", {"company": company, "delinked": 0}):
			self.skipTest("no ledger on this site")
		from erpnext.accounts.report.accounts_receivable_summary.accounts_receivable_summary import execute

		_cols, data = execute(
			frappe._dict(company=company, report_date=nowdate(), ageing_based_on="Due Date", range="30, 60, 90, 120")
		)[:2]
		total = sum(r.get("outstanding") or 0 for r in data)
		self.assertAlmostEqual(finance.outstanding(company)["receivable"], total, places=0)
