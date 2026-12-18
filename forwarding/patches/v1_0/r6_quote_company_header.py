# Copyright (c) 2026, DVNKS Systems and contributors
"""The company's logo, name, address, VAT and CR on every Quote print (Simran, H1).

"Quote Print" and "Modern Quote" live only in the sites' databases and differ
between sites, so the header call is put in front of an exact, known line of
their custom HTML. A format without that line, or one that has the header
already, is left alone with a message. The "Quote" format is a fixture and
has it already.

`quote_company_header` (forwarding/quote_print.py) leaves out what the printed
Letter Head already shows, so nothing is printed twice.

Running it again changes nothing.
"""

import json

import frappe

HEADER = "{{ quote_company_header(doc) }}\n"
# The first line of each format's body, the header goes just above it.
ANCHORS = {
	"Quote Print": "{# --- CONSIGNEE / SHIPMENT INFO BLOCK --- #}",
	"Modern Quote": "<!-- HEADER -->",
}


def execute():
	for name, anchor in ANCHORS.items():
		add_header(name, anchor)


def add_header(name, anchor):
	row = frappe.db.get_value("Print Format", name, ["doc_type", "format_data"], as_dict=True)
	if not row or row.doc_type != "Quote":
		return
	try:
		blocks = json.loads(row.format_data or "[]")
	except ValueError:
		blocks = []
	html_blocks = [
		b for b in blocks if isinstance(b, dict) and b.get("fieldname") == "_custom_html" and b.get("options")
	]
	if any("quote_company_header(" in b["options"] for b in html_blocks):
		return
	for block in html_blocks:
		if anchor in block["options"]:
			block["options"] = block["options"].replace(anchor, HEADER + anchor, 1)
			frappe.db.set_value("Print Format", name, "format_data", json.dumps(blocks))
			return
	print(f"r6_quote_company_header: {name} has no {anchor!r}; company header not added")
