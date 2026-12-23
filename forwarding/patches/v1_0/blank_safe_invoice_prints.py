# Copyright (c) 2026, DVNKS Systems and contributors
"""Invoice prints show a blank, never "None" (Royal Eagle H4, 23 Dec retest).

- The site's own formats ("With Letterhead", "WIth Letterhead Zatca 2" and
  copies) print ATTN#, Phone No. and the buyer VAT straight from fields that
  may be empty. They now go through invoice_buyer_vat / invoice_contact_phone
  or fall back to "". The buyer VAT also reads the customer's VAT
  Registration Number, which is where Royal Eagle keeps it.
- "ZATCA Phase 2 Print Format" (ksa_compliance) prints the buyer VAT stored
  on the e-invoice record; when that record has none it now prints blank. The
  value itself is left as reported to ZATCA.

Exact text replacements only, so formats edited differently are untouched.
Data only; idempotent.
"""

import frappe

REPLACEMENTS = (
	("{{doc.tax_id}}", "{{ invoice_buyer_vat(doc) }}"),
	("{{ doc.tax_id }}", "{{ invoice_buyer_vat(doc) }}"),
	("{{doc.contact_display}}", "{{ doc.contact_display or '' }}"),
	("{{ doc.contact_display }}", "{{ doc.contact_display or '' }}"),
	(
		"{{ frappe.db.get_value('Contact', doc.contact_person, 'mobile_no')}}",
		"{{ invoice_contact_phone(doc) }}",
	),
	(
		"{{ frappe.db.get_value('Contact', doc.contact_person, 'mobile_no') }}",
		"{{ invoice_contact_phone(doc) }}",
	),
	(
		"{{ details.siaf.buyer_vat_registration_number }}",
		'{{ details.siaf.buyer_vat_registration_number or "" }}',
	),
)


def blank_safe(html):
	for old, new in REPLACEMENTS:
		html = html.replace(old, new)
	return html


def execute():
	for pf in frappe.get_all("Print Format", filters={"doc_type": "Sales Invoice"}, fields=["name", "html"]):
		html = blank_safe(pf.html or "")
		if html != (pf.html or ""):
			frappe.db.set_value("Print Format", pf.name, "html", html, update_modified=False)
