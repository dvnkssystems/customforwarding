# Copyright (c) 2026, DVNKS Systems and contributors
"""The quote's Lead box offers only leads not converted yet (Simran, R3).

A converted lead has become a customer: a new quote for it is made for the
Customer. The filter is a Property Setter on the field's link_filters, which
the desk and the app's link search both apply. A quote already naming a lead
converted since is not touched: link filters only narrow the picker.
"""

import json

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

LEAD_FILTERS = json.dumps([["Lead", "status", "!=", "Converted"]])


def execute():
	if not frappe.db.exists("DocType", "Quote") or not frappe.get_meta("Quote").has_field("lead"):
		return
	field = frappe.get_meta("Quote").get_field("lead")
	if field.options != "Lead" or field.get("link_filters") == LEAD_FILTERS:
		return
	make_property_setter("Quote", "lead", "link_filters", LEAD_FILTERS, "JSON", validate_fields_for_doctype=False)
	frappe.clear_cache(doctype="Quote")
