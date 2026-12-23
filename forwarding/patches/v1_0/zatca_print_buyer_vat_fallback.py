# Copyright (c) 2026, DVNKS Systems and contributors
"""Buyer VAT on the ZATCA Phase 2 print and on customers (Royal Eagle #2, 23 Dec).

- "ZATCA Phase 2 Print Format" prints the buyer VAT stored on the invoice's
  e-invoice record. An invoice reported while the customer's "VAT
  Registration Number" was empty has none there, so the print showed a blank
  although the customer's Tax ID holds the number (RSI-0573). It now falls
  back to invoice_buyer_vat(doc): the invoice's / customer's Tax ID, else the
  customer's VAT Registration Number.
- ksa_compliance reports the customer's "VAT Registration Number"
  (custom_vat_registration_number). A customer with that empty and a 15-digit
  VAT number (3..........3) in Tax ID gets it copied over, so its next
  invoices are reported with the buyer's VAT. Nothing already set is changed.

Exact text replacements only; data only; idempotent.
"""

import re

import frappe

PRINT_FALLBACK = (
	(
		'{{ details.siaf.buyer_vat_registration_number or "" }}',
		"{{ details.siaf.buyer_vat_registration_number or invoice_buyer_vat(doc) }}",
	),
	(
		"{{ details.siaf.buyer_vat_registration_number }}",
		"{{ details.siaf.buyer_vat_registration_number or invoice_buyer_vat(doc) }}",
	),
)

KSA_VAT = re.compile(r"^3\d{13}3$")


def with_fallback(html):
	for old, new in PRINT_FALLBACK:
		html = html.replace(old, new)
	return html


def customers_to_fill():
	"""[(customer, vat)] whose VAT Registration Number is empty and whose Tax
	ID is a Saudi VAT number."""
	meta = frappe.get_meta("Customer")
	if not (meta.has_field("custom_vat_registration_number") and meta.has_field("tax_id")):
		return []
	rows = frappe.get_all(
		"Customer",
		filters={"tax_id": ["is", "set"]},
		fields=["name", "tax_id", "custom_vat_registration_number"],
	)
	out = []
	for row in rows:
		vat = (row.tax_id or "").replace(" ", "")
		if not (row.custom_vat_registration_number or "").strip() and KSA_VAT.match(vat):
			out.append((row.name, vat))
	return out


def execute():
	for pf in frappe.get_all("Print Format", filters={"doc_type": "Sales Invoice"}, fields=["name", "html"]):
		html = with_fallback(pf.html or "")
		if html != (pf.html or ""):
			frappe.db.set_value("Print Format", pf.name, "html", html, update_modified=False)
	for customer, vat in customers_to_fill():
		frappe.db.set_value("Customer", customer, "custom_vat_registration_number", vat, update_modified=False)
