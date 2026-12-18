# Copyright (c) 2026, DVNKS Systems and contributors
"""Payment Entry: Cheque/Reference No and Date back beside the accounts (R4).

ERPNext needs both on a bank payment, but a site's saved field order (a
Property Setter written from Customize Form on an older ERPNext) put them
after sections that ERPNext 16 no longer has. They ended up in the Tax
Withholding Entry section, which shows only when TDS applies, so a Wire
Transfer payment asked for two fields nobody could see, and would not save.

They are put where ERPNext 16 has them: Reference No under the Paid From
account, Reference Date (and Clearance Date) under the Paid To account. A
site with no saved order, or with the fields already in the accounts
section, is left alone. Running it again changes nothing.
"""

import json

import frappe

DOCTYPE = "Payment Entry"
SECTION = "payment_accounts_section"
BREAKS = ("Section Break", "Tab Break")
# Each field, and the fields it goes before (first one present wins), then
# after, in ERPNext 16's order.
PLACES = (
	("reference_no", ("column_break_18",), ("paid_from_account_balance", "paid_from_account_currency")),
	("reference_date", ("payment_amounts_section",), ("paid_to_account_balance", "paid_to_account_currency")),
	("clearance_date", ("payment_amounts_section",), ("reference_date",)),
)


def execute():
	setter = frappe.db.get_value(
		"Property Setter",
		{"doc_type": DOCTYPE, "property": "field_order", "doctype_or_field": "DocType"},
		["name", "value"],
		as_dict=True,
	)
	if not setter or not setter.value:
		return
	order = json.loads(setter.value)
	new = fixed_order(order, field_types())
	if new == order:
		return
	frappe.db.set_value("Property Setter", setter.name, "value", json.dumps(new), update_modified=False)
	frappe.clear_cache(doctype=DOCTYPE)


def field_types():
	"""Fieldname → fieldtype, standard and custom fields alike."""
	types = {df.fieldname: df.fieldtype for df in frappe.get_meta(DOCTYPE).fields}
	for row in frappe.get_all("Custom Field", filters={"dt": DOCTYPE}, fields=["fieldname", "fieldtype"]):
		types.setdefault(row.fieldname, row.fieldtype)
	return types


def section_of(order, fieldname, types):
	"""The Section or Tab Break a field falls under in order."""
	if fieldname not in order:
		return None
	for name in reversed(order[: order.index(fieldname)]):
		if types.get(name) in BREAKS:
			return name
	return None


def fixed_order(order, types):
	"""order with the reference fields moved into the accounts section, when
	they are not there and the section is."""
	if SECTION not in order or "reference_no" not in order:
		return order
	if section_of(order, "reference_no", types) == SECTION and section_of(order, "reference_date", types) == SECTION:
		return order
	new = [name for name in order if name not in {field for field, _before, _after in PLACES}]
	for field, before, after in PLACES:
		if field not in order:
			continue
		at = next((new.index(name) for name in before if name in new and new.index(name) > new.index(SECTION)), None)
		if at is None:
			anchor = next((name for name in after if name in new), None)
			at = new.index(anchor) + 1 if anchor else None
		if at is None:
			return order
		new.insert(at, field)
	return new
