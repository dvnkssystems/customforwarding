# Copyright (c) 2026, DVNKS Systems and contributors
"""Finish the "Quote Print" and "Modern Quote" formats (H2 retest, 17 Dec).

Both left the customer out and printed "Phone :" with nothing after it, and
Modern Quote printed the quote number and date twice. Only those parts change,
so a site's own layout stays. Running it again changes nothing.
"""

import json
import re

import frappe

from forwarding.patches.v1_0.quote_prints import FORMATS

CUSTOMER_ROW = """<tr>
        <td class="qlabel">Customer :</td>
        <td colspan="3">{{ doc.party_name or doc.customer or "" }}</td>
    </tr>
    """
CONSIGNEE_ROW = re.compile(r'<tr>\s*<td class="qlabel">Consignee :</td>')
PHONE = re.compile(r"<br>(\s*)Phone : \{\{[^}]*prepared_by_phone[^}]*\}\}")


def corrected(html):
	if 'class="qlabel">Customer :' not in html:
		html = CONSIGNEE_ROW.sub(lambda m: CUSTOMER_ROW + m.group(0), html, count=1)
	if "{% if doc.prepared_by_phone %}" not in html:
		html = PHONE.sub(
			r"{% if doc.prepared_by_phone %}<br>\1Phone : {{ doc.prepared_by_phone }}{% endif %}", html
		)
	return html


def execute():
	for name in FORMATS:
		row = frappe.db.get_value("Print Format", name, ["doc_type", "format_data"], as_dict=True)
		if not row or row.doc_type != "Quote" or not row.format_data:
			continue
		blocks = json.loads(row.format_data)
		body = "".join(b.get("options") or "" for b in blocks if b.get("fieldname") == "_custom_html")
		for block in blocks:
			if not block.get("options"):
				continue
			if block.get("fieldname") == "_custom_html":
				block["options"] = corrected(block["options"])
			elif block.get("fieldname") == "print_heading_template" and "doc.name" in body:
				# The layout has its own heading. An empty one here would bring
				# back Frappe's default heading, so it is a blank element.
				block["options"] = "<div></div>"
		if blocks != json.loads(row.format_data):
			frappe.db.set_value("Print Format", name, "format_data", json.dumps(blocks))
			frappe.clear_document_cache("Print Format", name)
