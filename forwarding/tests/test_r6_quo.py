# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's round 6 on quotes. H1: every Quote print shows the company's
logo, name, address, VAT and CR (what the Letter Head does not show already).
H15: a draft quote is not saved with a validity already passed, nor with a
charge line that has no Item or a 0 amount. Everything is rolled back."""

import json

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from forwarding.patches.v1_0 import r6_quote_company_header
from forwarding.print_letterhead import _default_company
from forwarding.quote_print import quote_company_header

ITEM = "Air Freight"


def _customer():
	return frappe.get_all("Customer", {"disabled": 0}, pluck="name", limit=1)[0]


def _quote(**values):
	return frappe.get_doc(
		{
			"doctype": "Quote",
			"customer": _customer(),
			"date": nowdate(),
			"validity": add_days(nowdate(), 10),
			"mode": "SEA",
			"items": [{"item": ITEM, "rate": 100, "units": 1}],
			**values,
		}
	)


def _print_doc():
	doc = frappe.new_doc("Quote")
	doc.update({"name": "QT-TEST-R6", "mode": "SEA", "party_name": "Test Party", "date": nowdate()})
	doc.append("items", {"description": "Freight", "units": 1, "rate": 100, "currency": "SAR", "ex_rate": 1, "amount": 100})
	doc.sub_total = doc.total = 100
	return doc


def _sources(name):
	row = frappe.db.get_value("Print Format", name, ["html", "format_data"], as_dict=True)
	blocks = json.loads(row.format_data or "[]")
	return (row.html or "") + "".join(b.get("options") or "" for b in blocks if b.get("fieldname") == "_custom_html")


class TestQuoteCompanyHeader(IntegrationTestCase):
	def setUp(self):
		self.company = _default_company()
		if not self.company:
			self.skipTest("no default company")
		frappe.db.set_value("Company", self.company, "tax_id", "300000000000003")
		if frappe.get_meta("Company").has_field("cr_number"):
			frappe.db.set_value("Company", self.company, "cr_number", "4030000001")
		frappe.clear_cache(doctype="Company")

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache(doctype="Company")

	def test_without_letter_head_everything_shows(self):
		html = quote_company_header(_print_doc(), "", 1)
		name = frappe.db.get_value("Company", self.company, "company_name") or self.company
		self.assertIn(frappe.utils.escape_html(name), html)
		self.assertIn("VAT No. 300000000000003", html)
		if frappe.get_meta("Company").has_field("cr_number"):
			self.assertIn("CR No. 4030000001", html)

	def test_what_the_letter_head_shows_is_not_repeated(self):
		name = frappe.db.get_value("Company", self.company, "company_name") or self.company
		html = quote_company_header(_print_doc(), f"<div><b>{name}</b></div>", 0)
		self.assertNotIn(frappe.utils.escape_html(name), html)
		self.assertIn("300000000000003", html)
		lh = f"<div>{name}<br>VAT: 300 000 000 000 003 CR 4030000001</div>"
		html = quote_company_header(_print_doc(), lh, 0)
		self.assertNotIn("300000000000003", html)
		self.assertNotIn("4030000001", html)

	def test_fixture_quote_format_has_the_header(self):
		with open(frappe.get_app_path("forwarding", "fixtures", "print_format.json")) as f:
			html = next(d for d in json.load(f) if d["name"] == "Quote")["html"]
		self.assertIn("quote_company_header(doc", html)

	def test_patch_adds_header_once_and_every_print_shows_vat(self):
		# The site's cached hooks may predate quote_company_header (migrate clears them).
		frappe.cache.delete_value("app_hooks")
		frappe.local.jenv = None
		r6_quote_company_header.execute()
		after = {n: _sources(n) for n in r6_quote_company_header.ANCHORS if frappe.db.exists("Print Format", n)}
		r6_quote_company_header.execute()
		for name, html in after.items():
			self.assertEqual(_sources(name), html, "second run changes nothing")
			self.assertEqual(html.count("quote_company_header("), 1, name)
		if frappe.db.exists("Print Format", "Quote"):
			with open(frappe.get_app_path("forwarding", "fixtures", "print_format.json")) as f:
				html = next(d for d in json.load(f) if d["name"] == "Quote")["html"]
			frappe.db.set_value("Print Format", "Quote", "html", html)
		for name in frappe.get_all("Print Format", {"doc_type": "Quote", "disabled": 0}, pluck="name"):
			if "quote_company_header(" not in _sources(name):
				continue
			for no_lh in (0, 1):
				html = frappe.get_print("Quote", "QT-TEST-R6", name, doc=_print_doc(), no_letterhead=no_lh)
				self.assertIn("300000000000003", html, f"{name} no_letterhead={no_lh}")
				self.assertEqual(html.count("300000000000003"), 1, f"{name} no_letterhead={no_lh}: VAT printed once")

	def test_format_without_anchor_left_alone(self):
		if not frappe.db.exists("Print Format", "Modern Quote"):
			self.skipTest("Modern Quote is not on this site")
		blocks = [{"fieldname": "_custom_html", "fieldtype": "Custom HTML", "options": "<p>{{ doc.name }}</p>"}]
		frappe.db.set_value("Print Format", "Modern Quote", "format_data", json.dumps(blocks))
		r6_quote_company_header.execute()
		self.assertNotIn("quote_company_header", _sources("Modern Quote"))


class TestQuoteSaveChecks(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_past_validity_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "has already passed"):
			_quote(date=add_days(nowdate(), -30), validity=add_days(nowdate(), -17)).insert(ignore_permissions=True)

	def test_validity_before_quote_date_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "is before the quote date"):
			_quote(date=add_days(nowdate(), 5), validity=add_days(nowdate(), 2)).insert(ignore_permissions=True)

	def test_today_and_no_validity_are_fine(self):
		_quote(validity=nowdate()).insert(ignore_permissions=True)
		_quote(validity=None).insert(ignore_permissions=True)

	def test_zero_and_empty_lines_are_refused_by_row(self):
		doc = _quote(items=[{"item": ITEM, "rate": 100}, {"item": ITEM, "rate": 0, "description": "Docs"}, {"description": ""}])
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.insert(ignore_permissions=True)
		message = str(caught.exception)
		self.assertIn("Charge line 2 (Docs): the amount is 0", message)
		self.assertIn("Charge line 3: choose an Item", message)
		self.assertNotIn("Charge line 1", message)

	def test_edited_draft_is_checked(self):
		doc = _quote().insert(ignore_permissions=True)
		doc.items[0].rate = 0
		with self.assertRaisesRegex(frappe.ValidationError, "the amount is 0"):
			doc.save()

	def test_old_expired_draft_still_prints(self):
		doc = _quote().insert(ignore_permissions=True)
		frappe.db.set_value("Quote", doc.name, {"date": add_days(nowdate(), -30), "validity": add_days(nowdate(), -20)})
		html = frappe.get_print("Quote", doc.name, "Quote")
		self.assertIn(doc.name, html)

	def test_submitted_quote_validity_can_still_be_extended(self):
		doc = _quote().insert(ignore_permissions=True)
		doc.submit()
		frappe.db.set_value("Quote", doc.name, "validity", add_days(nowdate(), -3))
		doc.reload()
		doc.validity = add_days(nowdate(), 30)
		doc.save()

	def test_lead_and_request_quotes_have_no_lines_and_save(self):
		quote = _quote(items=[])
		quote.insert(ignore_permissions=True)
		self.assertEqual(quote.docstatus, 0)

	def test_duplicate_of_expired_quote_works(self):
		from forwarding.quote_to_job import duplicate_quote

		# An older quote: a line with no Item and an empty line, saved before H15.
		old = _quote(items=[{"item": ITEM, "rate": 100}, {"description": "Old line", "rate": 50}, {}])
		old.flags.keep_charge_lines = True
		old.insert(ignore_permissions=True)
		frappe.db.set_value("Quote", old.name, {"date": add_days(nowdate(), -40), "validity": add_days(nowdate(), -26)})
		copy = frappe.get_doc("Quote", duplicate_quote(old.name))
		self.assertEqual(str(copy.validity), add_days(nowdate(), 14))
		self.assertEqual([r.description for r in copy.items], [ITEM, "Old line"], "the empty line is dropped")
		with self.assertRaisesRegex(frappe.ValidationError, "Charge line 2: choose an Item"):
			copy.save()

	def test_amended_quote_needs_a_current_validity(self):
		doc = _quote().insert(ignore_permissions=True)
		doc.submit()
		doc.cancel()
		frappe.db.set_value("Quote", doc.name, {"date": add_days(nowdate(), -10), "validity": add_days(nowdate(), -3)})
		amended = frappe.copy_doc(frappe.get_doc("Quote", doc.name))
		amended.amended_from = doc.name
		amended.docstatus = 0
		with self.assertRaisesRegex(frappe.ValidationError, "has already passed"):
			amended.insert(ignore_permissions=True)
		amended.validity = add_days(nowdate(), 7)
		amended.insert(ignore_permissions=True)
