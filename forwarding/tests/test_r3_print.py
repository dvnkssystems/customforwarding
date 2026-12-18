# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's 18 Dec prints: the Purchase Invoice voucher prints amounts as
"SAR 500.00" and has no Received Qty; the Modern Quote's Units print "1",
not "1.0"."""

import json
import re

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.patches.v1_0 import r3_print_amounts
from forwarding.quote_print import print_qty

PAV = "Purchase Auditing Voucher"


def _text(html):
	return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class TestPrintQty(IntegrationTestCase):
	def test_no_needless_decimals(self):
		for value, shown in ((1, "1"), (1.0, "1"), (2.5, "2.5"), (0.125, "0.125"), (None, "0"), (0, "0"), (12000, "12000")):
			self.assertEqual(print_qty(value), shown)


class TestPurchaseVoucher(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def _bill(self):
		name = frappe.db.get_value("Purchase Invoice", {"docstatus": 1, "currency": "SAR"}, "name")
		if not name:
			self.skipTest("no submitted SAR purchase invoice on this site")
		return frappe.get_doc("Purchase Invoice", name)

	def test_amounts_in_the_bills_currency_and_no_received_qty(self):
		r3_print_amounts.execute()
		self.assertEqual(frappe.db.get_value("Print Format", PAV, "module"), "Forwarding")
		bill = self._bill()
		html = frappe.get_print("Purchase Invoice", bill.name, PAV, doc=bill)
		text = _text(html)
		self.assertNotIn("Received Qty", text)
		self.assertIn(f"Net Payable: SAR {frappe.utils.fmt_money(bill.grand_total)}", text)
		self.assertIn(f"SAR {frappe.utils.fmt_money(bill.items[0].amount)}", text)
		self.assertNotRegex(text, rf"(?<!SAR )\b{re.escape(str(bill.grand_total))}\b")  # no bare "500.0"
		self.assertNotIn("ر.س", text)
		gl_total = sum(frappe.get_all("GL Entry", {"voucher_no": bill.name, "voucher_type": "Purchase Invoice"}, pluck="debit"))
		self.assertIn(f"Total SAR {frappe.utils.fmt_money(gl_total)} SAR {frappe.utils.fmt_money(gl_total)}", text)
		self.assertNotIn("None", text)

	def test_quantity_prints_whole(self):
		bill = self._bill()
		bill.items[0].qty = 1
		html = frappe.get_print("Purchase Invoice", bill.name, PAV, doc=bill)
		self.assertNotIn(">1.0<", html.replace(" ", ""))

	def test_record_under_erpnext_moves_back(self):
		frappe.db.set_value("Print Format", PAV, "module", "Accounts")
		r3_print_amounts.execute()
		self.assertEqual(frappe.db.get_value("Print Format", PAV, "module"), "Forwarding")


class TestModernQuoteUnits(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def _format_html(self):
		blocks = json.loads(frappe.db.get_value("Print Format", "Modern Quote", "format_data") or "[]")
		return next((b["options"] for b in blocks if b.get("fieldname") == "_custom_html"), "")

	def test_units_whole_and_patch_repeatable(self):
		if not frappe.db.exists("Print Format", "Modern Quote") or r3_print_amounts.OLD_UNITS not in self._format_html():
			self.skipTest("Modern Quote with the old Units cell is not on this site")
		r3_print_amounts.execute()
		html = self._format_html()
		self.assertNotIn(r3_print_amounts.OLD_UNITS, html)
		self.assertIn(r3_print_amounts.NEW_UNITS, html)
		r3_print_amounts.execute()
		self.assertEqual(self._format_html(), html)

		name = frappe.db.get_value("Quote", {}, "name")
		quote = frappe.get_doc("Quote", name)
		quote.items = quote.items[:2]
		quote.items[0].units = 1
		quote.items[0].description = "R3UNITONE"
		if len(quote.items) > 1:
			quote.items[1].units = 2.5
			quote.items[1].description = "R3UNITHALF"
		for row in quote.items:
			row.show_in_print = 1
		out = frappe.get_print("Quote", name, "Modern Quote", doc=quote).replace("\n", " ")
		cells = re.findall(r'<td class="text-right">\s*([^<]*?)\s*</td>', out)
		self.assertIn("1", cells)
		self.assertNotIn("1.0", cells)
		if len(quote.items) > 1:
			self.assertIn("2.5", cells)

	def test_edited_format_left_alone(self):
		if not frappe.db.exists("Print Format", "Modern Quote"):
			self.skipTest("no Modern Quote")
		blocks = [{"fieldname": "_custom_html", "fieldtype": "HTML", "options": "<td>{{ row.units|int }}</td>"}]
		frappe.db.set_value("Print Format", "Modern Quote", "format_data", json.dumps(blocks))
		r3_print_amounts.execute()
		self.assertEqual(self._format_html(), "<td>{{ row.units|int }}</td>")
