# Copyright (c) 2026, DVNKS Systems and contributors
"""The quote's "Prospect" box picks a Lead (R3-43), while the sidebar's
Prospects menu opens ERPNext's Prospect list, so users searched it for their
prospects (Simran, 17 Dec). Its label now says Lead. Only the label and help
text change, through Property Setters; the field and its data stay."""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

LABEL = "Lead"
HELP = "Pick the Lead (Leads menu). Convert it to a customer before creating a job from the quote."


def execute():
	if not frappe.db.exists("DocType", "Quote") or not frappe.get_meta("Quote").has_field("lead"):
		return
	field = frappe.get_meta("Quote").get_field("lead")
	if field.options != "Lead":
		return
	for prop, value in (("label", LABEL), ("description", HELP)):
		if field.get(prop) != value:
			make_property_setter("Quote", "lead", prop, value, "Data" if prop == "label" else "Text", validate_fields_for_doctype=False)
	frappe.clear_cache(doctype="Quote")
