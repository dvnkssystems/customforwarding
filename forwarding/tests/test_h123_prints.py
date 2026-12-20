# Copyright (c) 2026, DVNKS Systems and contributors
"""ONE Freight site test, the prints: Quote header, "None" and currency (H1),
the fields and VAT label on Quote Print / Modern Quote (H2), and the job's
customer-safe default print (H3). Everything is rolled back."""

import json
import re
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.patches.v1_0 import quote_prints
from forwarding.quote_print import quote_money, quote_vat_label

APP = frappe.get_app_path("forwarding")


def _text(html):
	html = re.sub(r"<style.*?</style>|<!--.*?-->", " ", html, flags=re.S)
	return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _quote(mode="SEA", vat=(150, 0), **values):
	doc = frappe.new_doc("Quote")
	doc.update({"name": "QT-TEST-H1", "mode": mode, "party_name": "Test Party", "date": "2026-12-17", "cargo": "Dg Goods", "pod": "Test Discharge Port", "pol": "Test Loading Port", "shipping_terms": "CIF", **values})
	for v in vat:
		doc.append("items", {"description": "Freight", "units": 1, "rate": 1000, "currency": "USD", "ex_rate": 1, "amount": 1000, "vat": v, "est_cost": 777, "cost_amount": 777})
	doc.sub_total = 1000 * len(vat)
	doc.total_vat = sum(vat)
	doc.total = doc.sub_total + doc.total_vat
	return doc


def _fixture_quote_html():
	with open(f"{APP}/fixtures/print_format.json") as f:
		return next(d for d in json.load(f) if d["name"] == "Quote")["html"]


def _render(html, doc, **context):
	return frappe.render_template(html, {"doc": doc, "letter_head": "", "footer": "", "no_letterhead": 0, **context})


class TestQuotePrint(IntegrationTestCase):
	def test_header_is_the_company_not_the_demo_one(self):
		html = _fixture_quote_html()
		self.assertNotIn("Demo Freight", html)
		self.assertIn("LETTER HEAD", _render(html, _quote(), letter_head="LETTER HEAD"))
		company = frappe.defaults.get_user_default("Company")
		# No Letter Head at all (not even the company's own): the built header.
		with patch("forwarding.quote_print.company_letterhead", return_value=frappe._dict(header="", footer="")):
			text = frappe.utils.strip_html(_render(html, _quote()))
		self.assertIn(frappe.db.get_value("Company", company, "company_name"), text)

	def test_no_none_and_one_currency(self):
		for mode in ("SEA", "AIR", "LAND"):
			text = _text(_render(_fixture_quote_html(), _quote(mode)))
			self.assertNotIn("None", text)
			self.assertIn("USD 1,000.00", text)
			self.assertNotIn("ر.س", text)
			self.assertNotIn("777", text)
		self.assertIn("SEA FCL", _text(_render(_fixture_quote_html(), _quote(sea_shipment_type="FCL"))))
		self.assertNotIn("AIR FCL", _text(_render(_fixture_quote_html(), _quote("AIR", sea_shipment_type="FCL"))))

	def test_vat_label_is_what_was_charged(self):
		self.assertEqual(quote_vat_label(_quote(vat=(0, 0))), "VAT @ 0%")
		self.assertEqual(quote_vat_label(_quote(vat=(150, 150))), "VAT @ 15%")
		self.assertEqual(quote_vat_label(_quote(vat=(150, 0))), "VAT @ 15% on taxable items")

	def test_money(self):
		self.assertEqual(quote_money(None, "USD"), "USD 0.00")


class TestSiteQuoteFormats(IntegrationTestCase):
	"""Quote Print and Modern Quote live in the database, not in the app."""

	def test_patch_corrects_the_fields_and_is_repeatable(self):
		old = """<td>Cargo :</td> <td>{{ doc.pod or "" }}</td> <td>POD :</td> <td>{{ doc.shipping_terms or "" }}</td>
		<td>Terms :</td><td>{{ doc.shipping_terms or "" }}</td>
		{% for row in doc.items %}<td><div>{{ row.currency }}</div>
		<div>{{ row.get_formatted("rate", doc) }}</div></td>{% endfor %}<b>VAT @ 15%</b>
		Phone : {{ doc.prepared_by_phone }}"""
		new = quote_prints.corrected(old)
		text = _text(_render(new, _quote(vat=(0,))))
		self.assertIn("Cargo : Dg Goods POD : Test Discharge Port Terms : CIF", text)
		self.assertIn("USD 1,000.00 VAT @ 0%", text)
		self.assertNotIn("None", text)
		self.assertEqual(quote_prints.corrected(new), new)

	def test_patch_on_this_sites_formats(self):
		names = [n for n in quote_prints.FORMATS if frappe.db.exists("Print Format", n)]
		if not names:
			self.skipTest("neither format is on this site")
		quote_prints.execute()
		for name in names:
			blocks = json.loads(frappe.db.get_value("Print Format", name, "format_data"))
			html = next(b["options"] for b in blocks if b.get("fieldname") == "_custom_html")
			text = _text(_render(html, _quote(vat=(0,))))
			self.assertIn("Cargo : Dg Goods POD : Test Discharge Port", text, name)
			self.assertIn("VAT @ 0%", text, name)
			self.assertNotIn("None", text, name)


class TestJobSheet(IntegrationTestCase):
	def test_is_the_jobs_default_print(self):
		with open(f"{APP}/forwarding/doctype/operations/operations.json") as f:
			self.assertEqual(json.load(f)["default_print_format"], "Job Sheet")

	def test_shows_the_shipment_and_nothing_internal(self):
		with open(f"{APP}/forwarding/print_format/job_sheet/job_sheet.json") as f:
			html = json.load(f)["html"]
		job = frappe.new_doc("Operations")
		job.update({"name": "J-TEST-H3", "creation": "2026-12-17", "mode_of_shipment": "Sea", "awb_number": "BL-123", "port_of_destination": "Test Discharge Port", "eta_date": "2026-12-20",
			"supplier_ref_no": "SECRET-SUP", "handling_agent": "SECRET-AGENT", "hold_reason": "SECRET-HOLD", "do_remarks": "SECRET-DO", "clearance_remarks": "SECRET-CL", "duty_amount_company": 987654, "salesman": "SECRET-SALES"})
		job.append("cost_table", {"description": "SECRET-COST", "cost": 987654, "selling_price": 987654})
		job.append("container_details", {"container_no": "MSCU1234567", "size": "40", "remarks": "SECRET-BOX"})
		text = _text(_render(html, job))
		for shown in ("J-TEST-H3 · Draft", "BL-123", "Test Discharge Port", "MSCU1234567", "40'"):
			self.assertIn(shown, text)
		for hidden in ("SECRET", "987", "None", "Cost"):
			self.assertNotIn(hidden, text)
