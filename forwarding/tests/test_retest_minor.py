# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's 17 Dec retest, minor items: one-page prints, the quote's Lead
label, a second Terminal Management for a job."""

import json

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.patches.v1_0 import one_page_prints, quote_lead_label

MODERN = """<style>
.page-break {
    page-break-before: always;
}

/* Reserve space for footer */
body:after {
    content: "";
    display: block;
    height: 20mm;
}
</style>
<table class="quote-inner-table">totals</table>
<!-- TERMS -->
<div class="page-break"></div>

<table class="quote-inner-table" style="margin-top:8px;">terms</table>


<!-- FOOTER SPACE -->
<div style="height:20mm;"></div>


<!-- PREPARED BY -->
<table class="quote-main-table">by</table>"""


class TestOnePagePrints(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_modern_quote_loses_forced_break_and_spacers(self):
		fixed = one_page_prints.without_terms_break(MODERN)
		self.assertNotIn('<div class="page-break"></div>', fixed)
		self.assertNotIn("height:20mm;\"></div>", fixed)
		self.assertNotIn("body:after", fixed)
		for kept in ("totals", "terms", "by", ".page-break {"):
			self.assertIn(kept, fixed)
		self.assertEqual(one_page_prints.without_terms_break(fixed), fixed)

	def test_modern_quote_in_database(self):
		if not frappe.db.exists("Print Format", "Modern Quote"):
			frappe.get_doc(
				{
					"doctype": "Print Format", "name": "Modern Quote", "doc_type": "Quote", "standard": "No",
					"print_format_type": "Jinja", "module": frappe.db.get_value("DocType", "Quote", "module"),
				}
			).insert(ignore_permissions=True)
		blocks = [{"fieldname": "_custom_html", "fieldtype": "HTML", "options": MODERN}]
		frappe.db.set_value("Print Format", "Modern Quote", "format_data", json.dumps(blocks))
		one_page_prints.execute()
		html = json.loads(frappe.db.get_value("Print Format", "Modern Quote", "format_data"))[0]["options"]
		self.assertNotIn('<div class="page-break"></div>', html)

	def test_defaults_set_but_a_site_choice_kept(self):
		for doctype in one_page_prints.DEFAULTS:
			frappe.db.delete("Property Setter", {"doc_type": doctype, "property": "default_print_format"})
			frappe.clear_cache(doctype=doctype)
		one_page_prints.execute()
		for doctype, (name, _folder) in one_page_prints.DEFAULTS.items():
			self.assertEqual(frappe.get_meta(doctype).default_print_format, name)
		frappe.db.set_value("Property Setter", {"doc_type": "Payment Entry", "property": "default_print_format"}, "value", "Standard")
		frappe.clear_cache(doctype="Payment Entry")
		one_page_prints.execute()
		self.assertEqual(frappe.get_meta("Payment Entry").default_print_format, "Standard")


class TestQuoteLeadLabel(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_label(self):
		quote_lead_label.execute()
		field = frappe.get_meta("Quote").get_field("lead")
		self.assertEqual((field.label, field.options), ("Lead", "Lead"))
		quote_lead_label.execute()
		self.assertEqual(frappe.db.count("Property Setter", {"doc_type": "Quote", "field_name": "lead", "property": "label"}), 1)


class TestSecondTerminalManagement(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_plain_message(self):
		from forwarding.tests.test_job_360 import make as make_job

		job = make_job()
		frappe.get_doc({"doctype": "Terminal Management", "operations": job.name}).insert(ignore_permissions=True, ignore_mandatory=True)
		with self.assertRaisesRegex(frappe.DuplicateEntryError, "already has its Terminal Management"):
			frappe.get_doc({"doctype": "Terminal Management", "operations": job.name}).insert(ignore_permissions=True, ignore_mandatory=True)
