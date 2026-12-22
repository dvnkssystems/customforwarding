# Copyright (c) 2026, DVNKS Systems and contributors
"""A customer that is also a consignee (ONE Freight, 22 Dec).

The customer form has an "Is Consignee" box. Saving a customer with it ticked
makes sure a Consignee of the same name exists, so the customer can be picked
as a job's consignee. The consignee's details that are still empty are filled
from the customer: Arabic name, VAT and CR numbers, phone and address. What
the consignee already has is never overwritten, and unticking the box leaves
the consignee as it is (jobs may name it).

The consignee's detail fields are site customisations (ONE Freight has them),
so only the ones the site has are filled.
"""

import frappe

from forwarding.invoice_print import _render_address, address_lines


def customer_details(customer):
	"""Consignee field -> the customer's value, for the fields a consignee keeps."""
	address = _render_address(customer.get("customer_primary_address"))
	return {
		"name_ar": customer.get("customer_name_in_arabic"),
		"vat_number": customer.get("custom_vat_registration_number") or customer.get("tax_id"),
		"cr_number": customer.get("cr_no"),
		"phone": customer.get("mobile_no"),
		"address": "\n".join(address_lines(address)),
	}


def missing_values(details, current, fields):
	"""The details to write: fields the site has, empty on the consignee, known on the customer."""
	return {
		field: value
		for field, value in details.items()
		if field in fields and value and not (current.get(field) or "").strip()
	}


def sync_consignee(doc, method=None):
	"""Customer on_update: keep a Consignee for a customer marked as one."""
	if not doc.get("is_consignee"):
		return
	name = (doc.get("customer_name") or doc.name or "").strip()
	if not name:
		return
	fields = {f.fieldname for f in frappe.get_meta("Consignee").fields}
	details = customer_details(doc)
	if frappe.db.exists("Consignee", name):
		consignee = frappe.get_doc("Consignee", name)
		values = missing_values(details, consignee.as_dict(), fields)
		if values:
			consignee.update(values)
			consignee.save(ignore_permissions=True)
		return
	consignee = frappe.new_doc("Consignee")
	consignee.consignee = name
	consignee.update(missing_values(details, {}, fields))
	consignee.insert(ignore_permissions=True)
	frappe.msgprint(frappe._("Consignee {0} created.").format(frappe.bold(name)), alert=True)
