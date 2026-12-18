# Copyright (c) 2026, DVNKS Systems and contributors
"""Units on the other Quote prints (Simran, 18 Dec, round 4).

"Quote Print" (and the older "Quote" format) still printed Units as "1.0";
Modern Quote was fixed by r3_print_amounts. These formats live only in the
sites' databases and differ between sites, so only the exact old expression is
replaced, in a format's own HTML and in its custom HTML blocks. A format edited
since is left alone with a message.

Running it again changes nothing.
"""

import json

import frappe

OLD_UNITS = "{{ row.units or 0 }}"
NEW_UNITS = "{{ print_qty(row.units) }}"


def execute():
	for name in frappe.get_all("Print Format", {"doc_type": "Quote"}, pluck="name"):
		fix_units(name)


def fix_units(name):
	row = frappe.db.get_value("Print Format", name, ["html", "format_data"], as_dict=True)
	changes = {}
	if row.html and OLD_UNITS in row.html:
		changes["html"] = row.html.replace(OLD_UNITS, NEW_UNITS)
	if row.format_data:
		try:
			blocks = json.loads(row.format_data)
		except ValueError:
			blocks = []
		changed = False
		for block in blocks if isinstance(blocks, list) else []:
			html = block.get("options") if isinstance(block, dict) else None
			if block.get("fieldname") == "_custom_html" and html and OLD_UNITS in html:
				block["options"] = html.replace(OLD_UNITS, NEW_UNITS)
				changed = True
		if changed:
			changes["format_data"] = json.dumps(blocks)
	if changes:
		frappe.db.set_value("Print Format", name, changes)
	else:
		print(f"r4_quote_print_units: {name} has no {OLD_UNITS}; left as it is")
