# Copyright (c) 2026, DVNKS Systems and contributors
"""Amounts and quantities on two prints (Simran, 18 Dec).

- Purchase Auditing Voucher, the Purchase Invoice print: amounts printed as
  "500.0" and it had a Received Qty column freight charges never use. The
  app's file now carries the fix; Frappe reads a standard format's HTML from
  the file of the module the record names, so a record still under ERPNext's
  Accounts module is moved back to the app's copy.
- Modern Quote (only in the sites' databases): Units printed "1.0". Only the
  exact old expression is replaced; a format edited since is left alone.

Running it again changes nothing.
"""

import json

import frappe

PAV = "Purchase Auditing Voucher"
OLD_UNITS = "{{ row.units or 0 }}"
NEW_UNITS = "{{ print_qty(row.units) }}"


def execute():
	fix_purchase_voucher()
	fix_modern_quote_units()


def fix_purchase_voucher():
	module = frappe.db.get_value("Print Format", PAV, "module")
	if module != "Forwarding":
		frappe.reload_doc("forwarding", "print_format", "purchase_auditing_voucher", force=True)


def fix_modern_quote_units():
	row = frappe.db.get_value("Print Format", "Modern Quote", ["doc_type", "format_data"], as_dict=True)
	if not row or row.doc_type != "Quote" or not row.format_data:
		return
	blocks = json.loads(row.format_data)
	changed = False
	for block in blocks:
		html = block.get("options")
		if block.get("fieldname") == "_custom_html" and html and OLD_UNITS in html:
			block["options"] = html.replace(OLD_UNITS, NEW_UNITS)
			changed = True
	if changed:
		frappe.db.set_value("Print Format", "Modern Quote", "format_data", json.dumps(blocks))
	else:
		print("r3_print_amounts: Modern Quote has no {0}; left as it is".format(OLD_UNITS))
