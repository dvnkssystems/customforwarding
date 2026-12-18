# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's round 4 on quotes: Units print "1" on every Quote format, the
Purchase Invoice voucher keeps "SAR 500.00" on one line, and Lead > Create >
Quotation makes the freight Quote. Everything is rolled back."""

import json
import re

import frappe
from frappe.tests import IntegrationTestCase

from forwarding import hooks
from forwarding.patches.v1_0 import r3_print_amounts, r4_quote_print_units
from forwarding.quote import make_quote_from_lead, set_party

APP = frappe.get_app_path("forwarding")
PAV = "Purchase Auditing Voucher"


def _units_cells(html):
	"""The text of each Units cell: the third column of the charges table rows."""
	return re.findall(r">\s*(\d+(?:\.\d+)?)\s*<", html)


def _quote():
	doc = frappe.new_doc("Quote")
	doc.update({"name": "QT-TEST-R4", "mode": "SEA", "party_name": "Test Party", "date": "2026-12-18"})
	doc.append("items", {"description": "Freight", "units": 1, "rate": 1234, "currency": "USD", "ex_rate": 1, "amount": 1234, "vat": 0})
	doc.append("items", {"description": "Handling", "units": 2.5, "rate": 10, "currency": "USD", "ex_rate": 1, "amount": 25, "vat": 0})
	doc.sub_total = doc.total = 1259
	return doc


def _format_sources(name):
	row = frappe.db.get_value("Print Format", name, ["html", "format_data"], as_dict=True)
	blocks = json.loads(row.format_data or "[]")
	return (row.html or "") + "".join(b.get("options") or "" for b in blocks if b.get("fieldname") == "_custom_html")


class TestQuoteUnits(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_fixture_quote_format_prints_whole_units(self):
		with open(f"{APP}/fixtures/print_format.json") as f:
			html = next(d for d in json.load(f) if d["name"] == "Quote")["html"]
		self.assertNotIn(r4_quote_print_units.OLD_UNITS, html)
		self.assertIn(r4_quote_print_units.NEW_UNITS, html)

	def test_every_quote_format_prints_whole_units(self):
		names = frappe.get_all("Print Format", {"doc_type": "Quote"}, pluck="name")
		if not names:
			self.skipTest("no Quote print formats on this site")
		r3_print_amounts.execute()
		r4_quote_print_units.execute()
		for name in names:
			self.assertNotIn(r4_quote_print_units.OLD_UNITS, _format_sources(name), name)
			html = frappe.get_print("Quote", "QT-TEST-R4", name, doc=_quote())
			cells = _units_cells(html)
			self.assertNotIn("1.0", cells, name)
			if "print_qty(row.units)" in _format_sources(name):
				self.assertIn("1", cells, name)
				self.assertIn("2.5", cells, name)

	def test_quote_print_changed_and_repeatable(self):
		if not frappe.db.exists("Print Format", "Quote Print"):
			self.skipTest("Quote Print is not on this site")
		before = _format_sources("Quote Print")
		r4_quote_print_units.execute()
		after = _format_sources("Quote Print")
		if r4_quote_print_units.OLD_UNITS in before:
			self.assertIn(r4_quote_print_units.NEW_UNITS, after)
		r4_quote_print_units.execute()
		self.assertEqual(_format_sources("Quote Print"), after)

	def test_edited_format_left_alone(self):
		name = frappe.get_all("Print Format", {"doc_type": "Quote"}, pluck="name", limit=1)
		if not name:
			self.skipTest("no Quote print formats on this site")
		frappe.db.set_value("Print Format", name[0], {"html": "<p>{{ row.units }}</p>", "format_data": "[]"})
		r4_quote_print_units.execute()
		self.assertEqual(frappe.db.get_value("Print Format", name[0], "html"), "<p>{{ row.units }}</p>")


class TestPurchaseVoucherMoney(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_money_cells_do_not_wrap_and_rejected_qty_kept(self):
		name = frappe.db.get_value("Purchase Invoice", {"docstatus": 1, "currency": "SAR"}, "name")
		if not name:
			self.skipTest("no submitted SAR purchase invoice on this site")
		r3_print_amounts.execute()
		bill = frappe.get_doc("Purchase Invoice", name)
		html = frappe.get_print("Purchase Invoice", bill.name, PAV, doc=bill)
		self.assertIn("Rejected Qty", html)
		cells = re.findall(r"<td([^>]*)>\s*(?:<strong>)?\s*SAR [\d,.]+", html)
		self.assertTrue(cells)
		for attrs in cells:
			self.assertIn("white-space: nowrap", attrs)
		gl = frappe.get_all("GL Entry", {"voucher_no": bill.name, "voucher_type": "Purchase Invoice"}, pluck="debit")
		debit = frappe.utils.fmt_money(max(gl))
		self.assertRegex(html, rf'<td class="text-right" style="white-space: nowrap;">SAR {re.escape(debit)}</td>')


class TestLeadToQuote(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def _lead(self, **values):
		return frappe.get_doc(
			{"doctype": "Lead", "first_name": "R4 Test", "company_name": "R4 Test Trading", **values}
		).insert(ignore_permissions=True)

	def test_erpnext_quotation_mapper_is_replaced(self):
		self.assertEqual(
			hooks.override_whitelisted_methods["erpnext.crm.doctype.lead.lead.make_quotation"],
			"forwarding.quote.make_quote_from_lead",
		)
		self.assertIs(frappe.get_attr("forwarding.quote.make_quote_from_lead"), make_quote_from_lead)

	def test_new_quote_for_the_lead(self):
		lead = self._lead()
		quote = make_quote_from_lead(lead.name)
		self.assertEqual(quote.doctype, "Quote")
		self.assertTrue(quote.is_new())
		self.assertEqual([quote.quote_to, quote.lead, quote.customer], ["Prospect", lead.name, None])
		self.assertEqual(quote.party_name, "R4 Test Trading")
		set_party(quote)
		self.assertEqual([quote.quote_to, quote.lead, quote.party_name], ["Prospect", lead.name, "R4 Test Trading"])

	def test_converted_lead_quotes_its_customer(self):
		customer = frappe.db.get_value("Customer", {"disabled": 0}, "name")
		if not customer:
			self.skipTest("no customer on this site")
		lead = self._lead()
		frappe.db.set_value("Customer", customer, "lead_name", lead.name)
		quote = make_quote_from_lead(lead.name)
		self.assertEqual([quote.quote_to, quote.customer, quote.lead], ["Customer", customer, None])

	def test_disabled_lead_refused(self):
		lead = self._lead(disabled=1)
		self.assertRaises(frappe.ValidationError, make_quote_from_lead, lead.name)
