# Copyright (c) 2026, DVNKS Systems and contributors
"""Correct the "Quote Print" and "Modern Quote" formats (H2).

They live only in the sites' databases. Both printed the port of discharge
beside "Cargo" and the Incoterms beside "POD", "VAT @ 15%" whatever the VAT,
and the currency twice. Only those parts are replaced, so a site's own
changes to the layout stay. Running it again changes nothing.
"""

import json
import re

import frappe

FORMATS = ("Quote Print", "Modern Quote")

REPLACEMENTS = [
	(r'(Cargo :</td>\s*<td>)\{\{\s*doc\.pod or ""\s*\}\}', r'\1{{ doc.cargo or "" }}'),
	(r'(POD :</td>\s*<td>)\{\{\s*doc\.shipping_terms or ""\s*\}\}', r"\1{{ port_label(doc.pod) }}"),
	(r'(POL :</td>\s*<td>)\{\{\s*doc\.pol or ""\s*\}\}', r"\1{{ port_label(doc.pol) }}"),
	(
		r'<div>\{\{\s*row\.currency\s*\}\}</div>\s*<div>\{\{\s*row\.get_formatted\("rate", doc\)\s*\}\}</div>',
		"{{ quote_money(row.rate, row.currency) }}",
	),
	(
		r'\{\{\s*row\.currency or ""\s*\}\}\s*\{\{\s*row\.get_formatted\("rate", doc\)\s*\}\}',
		"{{ quote_money(row.rate, row.currency) }}",
	),
	(r'\{\{\s*row\.get_formatted\("amount", doc\)\s*\}\}', "{{ quote_money(row.amount) }}"),
	(
		r'<td>(\s*)\{\{\s*doc\.get_formatted\("total_vat"(?:, doc)?\)\s*\}\}',
		r'<td class="text-right">\1{{ quote_money(doc.total_vat) }}',
	),
	(
		r'\{\{\s*doc\.get_formatted\("(sub_total|total_vat|total)"(?:, doc)?\)\s*\}\}',
		r"{{ quote_money(doc.\1) }}",
	),
	(r"VAT @ 15%", "{{ quote_vat_label(doc) }}"),
	(r"(Prepared By : )\{\{\s*doc\.prepared_by_name or doc\.prepared_by\s*\}\}", r'\1{{ doc.prepared_by_name or doc.prepared_by or "" }}'),
	(r"(Phone : )\{\{\s*doc\.prepared_by_phone\s*\}\}", r'\1{{ doc.prepared_by_phone or "" }}'),
]


def corrected(html):
	for pattern, replacement in REPLACEMENTS:
		html = re.sub(pattern, replacement, html)
	return html


def execute():
	for name in FORMATS:
		row = frappe.db.get_value("Print Format", name, ["doc_type", "format_data"], as_dict=True)
		if not row or row.doc_type != "Quote" or not row.format_data:
			continue
		blocks = json.loads(row.format_data)
		for block in blocks:
			if block.get("fieldname") == "_custom_html" and block.get("options"):
				block["options"] = corrected(block["options"])
		format_data = json.dumps(blocks)
		if blocks != json.loads(row.format_data):
			frappe.db.set_value("Print Format", name, "format_data", format_data)
			frappe.clear_document_cache("Print Format", name)
