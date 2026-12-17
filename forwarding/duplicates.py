# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""Warn about a customer or a BL that is already in the system (H16).

ERPNext saves a second customer of the same name as "Name - 1", and nothing
looked at the CR No, the VAT number or a job's BL. These are warnings, not
refusals: a company served by two branches can have a customer record for each,
and one master BL can cover several house BLs, each with its own job.
"""

import re

import frappe
from frappe import _
from frappe.query_builder.functions import Replace, Upper

# The fields that should belong to one record only.
CHECKED = {
	"Customer": ("cr_no", "custom_vat_registration_number", "customer_name"),
	"Operations": ("awb_number", "house_number"),
}
SEPARATORS = (" ", "-", "/", ".")
SHOWN = 3


def plain(value):
	"""The number without spaces and dashes: 065-4625 6534 is 06546256534."""
	value = str(value or "").upper()
	for separator in SEPARATORS:
		value = value.replace(separator, "")
	return value


def is_number(value):
	"""A real reference, not a placeholder such as TBA, N/A or 0000."""
	value = plain(value)
	return len(value) >= 5 and bool(re.search(r"[1-9]", value))


def find(doctype, values, name=None):
	"""[{fieldname, value, names, message}] for each checked field of `values`
	that another record already has. Cancelled jobs do not count."""
	meta = frappe.get_meta(doctype)
	found = []
	for fieldname in CHECKED[doctype]:
		value = str(values.get(fieldname) or "").strip()
		if not value or not meta.has_field(fieldname):
			continue
		if fieldname != "customer_name" and not is_number(value):
			continue
		names = _others(doctype, fieldname, value, values, name)
		if names:
			found.append(
				{"fieldname": fieldname, "value": value, "names": names, "message": _message(doctype, fieldname, value, names)}
			)
	return found


def _others(doctype, fieldname, value, values, name):
	table = frappe.qb.DocType(doctype)
	column = table[fieldname]
	query = frappe.qb.from_(table).select(table.name).orderby(table.creation).limit(50)
	if fieldname == "customer_name":
		query = query.where(column == value)
	else:
		for separator in SEPARATORS:
			column = Replace(column, separator, "")
		query = query.where(Upper(column) == plain(value))
	if name:
		query = query.where(table.name != name)
	if doctype == "Operations":
		query = query.select(table.house_number).where(table.docstatus < 2)
	rows = query.run(as_dict=True)
	if fieldname == "awb_number" and plain(values.get("house_number")):
		# One master BL, a different house BL on each job: a consolidation.
		house = plain(values.get("house_number"))
		rows = [r for r in rows if plain(r.house_number) in ("", house)]
	return [r.name for r in rows]


def _message(doctype, fieldname, value, names):
	label = _(frappe.get_meta(doctype).get_label(fieldname)).strip()
	what = _("job") if doctype == "Operations" else _("customer")
	# Only the records this user may open are named.
	readable = [n for n in names if frappe.has_permission(doctype, "read", n)]
	if not readable:
		return _("{0} {1} is already on another {2}.").format(label, value, what)
	listed = ", ".join(readable[:SHOWN])
	if len(readable) > SHOWN:
		listed = _("{0} and {1} more").format(listed, len(readable) - SHOWN)
	return _("{0} {1} is already on {2} {3}.").format(label, value, what, listed)


def warn(doc, method=None):
	"""validate: a new record, or one whose number was just changed."""
	if frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_patch or frappe.flags.in_import:
		return
	changed = [f for f in CHECKED[doc.doctype] if doc.get(f) and (doc.is_new() or doc.has_value_changed(f))]
	if not changed:
		return
	found = [row for row in find(doc.doctype, doc, None if doc.is_new() else doc.name) if row["fieldname"] in changed]
	if found:
		frappe.msgprint(
			"<br>".join(frappe.utils.escape_html(row["message"]) for row in found),
			title=_("Possible duplicate"),
			indicator="orange",
		)


@frappe.whitelist()
def duplicate_notice(doctype, values, name=None):
	"""The same check for a form still being filled in: the messages to show."""
	if doctype not in CHECKED:
		frappe.throw(_("Not available for {0}").format(doctype))
	frappe.has_permission(doctype, "read", throw=True)
	values = frappe.parse_json(values)
	if not isinstance(values, dict):
		frappe.throw(_("Values must be an object"))
	return [row["message"] for row in find(doctype, values, name)]
