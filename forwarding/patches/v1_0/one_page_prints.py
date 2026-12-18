# Copyright (c) 2026, DVNKS Systems and contributors
"""One-line documents print on one page (Simran, 17 Dec, item 11).

- "Modern Quote" (only in the sites' databases) always started its terms on
  a new page and added 20mm of blank "footer space" twice, so every quote
  ran to two. Those go; its terms table already keeps itself whole, so long
  terms still move over.
- Purchase Invoice and Payment Entry had no default format, so they printed
  ERPNext's generic Standard layout over two pages. The app's own one-page
  formats become their defaults, as Freight Tax Invoice is for Sales Invoice.

Only those parts change; running it again changes nothing.
"""

import json
import re

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

TERMS_BREAK = re.compile(r'<div class="page-break"></div>(\s*<table class="quote-inner-table")')
# Room "for the footer" in the page itself: Frappe already keeps the footer in
# the page margin, so these only pushed a blank second page.
FOOTER_SPACE = re.compile(r'<!-- FOOTER SPACE -->\s*<div style="height:20mm;"></div>\s*')
BODY_AFTER = re.compile(r'/\* Reserve space for footer \*/\s*body:after\s*\{[^}]*\}\s*')

DEFAULTS = {
	"Purchase Invoice": ("Purchase Auditing Voucher", "purchase_auditing_voucher"),
	"Payment Entry": ("Bank and Cash Payment Voucher", "bank_and_cash_payment_voucher"),
}


def without_terms_break(html):
	html = TERMS_BREAK.sub(r"\1", html)
	html = FOOTER_SPACE.sub("", html)
	return BODY_AFTER.sub("", html)


def execute():
	fix_modern_quote()
	for doctype, (name, folder) in DEFAULTS.items():
		if not frappe.db.exists("Print Format", name):
			frappe.reload_doc("forwarding", "print_format", folder)
		if not frappe.db.exists("Print Format", name) or frappe.get_meta(doctype).default_print_format:
			continue  # a site that chose its own default keeps it
		make_property_setter(
			doctype, None, "default_print_format", name, "Data", for_doctype=True, validate_fields_for_doctype=False
		)
		frappe.clear_cache(doctype=doctype)


def fix_modern_quote():
	row = frappe.db.get_value("Print Format", "Modern Quote", ["doc_type", "format_data"], as_dict=True)
	if not row or row.doc_type != "Quote" or not row.format_data:
		return
	blocks = json.loads(row.format_data)
	changed = False
	for block in blocks:
		if block.get("fieldname") == "_custom_html" and block.get("options"):
			fixed = without_terms_break(block["options"])
			changed = changed or fixed != block["options"]
			block["options"] = fixed
	if changed:
		frappe.db.set_value("Print Format", "Modern Quote", "format_data", json.dumps(blocks))
