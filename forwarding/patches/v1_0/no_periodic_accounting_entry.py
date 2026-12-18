# Copyright (c) 2026, DVNKS Systems and contributors
"""Journal Entry's Entry Type no longer offers Periodic Accounting Entry
(ONE Freight retest, Dec 2026): it is ERPNext's stock-reconciliation entry
for companies without perpetual inventory, which a freight forwarder never
books, and picking it asks for stock difference accounts.

A Property Setter on the field's options, so the desk and the app (which
builds the Select from the DocType's meta) both leave it out. A Journal Entry
already of that type still opens and cancels: Frappe checks a Select's value
against its options only on save and submit, not on cancel.
"""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

DOCTYPE, FIELD = "Journal Entry", "voucher_type"
REMOVED = ("Periodic Accounting Entry",)


def execute():
	meta = frappe.get_meta(DOCTYPE)
	df = meta.get_field(FIELD)
	if not df:
		return
	options = [o for o in (df.options or "").split("\n") if o not in REMOVED]
	value = "\n".join(options)
	if value == df.options:
		return
	existing = frappe.db.get_value(
		"Property Setter", {"doc_type": DOCTYPE, "field_name": FIELD, "property": "options"}
	)
	if existing:
		frappe.db.set_value("Property Setter", existing, "value", value)
	else:
		make_property_setter(DOCTYPE, FIELD, "options", value, "Text", validate_fields_for_doctype=False)
	frappe.clear_cache(doctype=DOCTYPE)
