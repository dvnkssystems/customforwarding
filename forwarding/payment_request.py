# Copyright (c) 2026, DVNKS Systems and contributors
"""Which Shipment Payment Requests a Direct Payment may still pay (C5)."""

import frappe
from frappe.utils import cint


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def unpaid_requests(doctype, txt, searchfield, start, page_len, filters):
	"""Link query: submitted requests of the company that no submitted Direct
	Payment and no live Purchase Invoice has taken up.

	Shipment Payment Request has no status field, so "Pending" is worked out
	from the records that pay it.
	"""
	frappe.has_permission("Shipment Payment Request", "read", throw=True)
	filters = filters or {}
	conditions = [["docstatus", "=", 1]]
	if filters.get("company"):
		conditions.append(["company", "=", filters["company"]])
	taken = paid_requests(exclude=filters.get("direct_payment"))
	if taken:
		conditions.append(["name", "not in", taken])
	like = f"%{txt or ''}%"
	# get_list: the user's own permissions on the requests apply.
	return frappe.get_list(
		"Shipment Payment Request",
		filters=conditions,
		or_filters=[["name", "like", like], ["paid_to", "like", like], ["bl_no", "like", like]],
		fields=["name", "paid_to", "total_amount"],
		order_by="creation desc",
		limit_start=cint(start),
		limit_page_length=cint(page_len) or 20,
		as_list=True,
	)


def paid_requests(exclude=None):
	"""Names of the requests already on a submitted Direct Payment (other than
	`exclude`) or on a Purchase Invoice that is not cancelled."""
	row = frappe.qb.DocType("Shipping Payment Request Table")
	payment = frappe.qb.DocType("Direct Payment")
	query = (
		frappe.qb.from_(row)
		.join(payment)
		.on(payment.name == row.parent)
		.select(row.shipment_payment_request)
		.distinct()
		.where((row.parenttype == "Direct Payment") & (payment.docstatus == 1) & row.shipment_payment_request.isnotnull())
	)
	if exclude:
		query = query.where(payment.name != exclude)
	taken = set(query.run(pluck=True))
	# Site fields: only where the site has them.
	meta = frappe.get_meta("Purchase Invoice")
	for field in ("shipment_payment_request", "custom_shipment_payment_request"):
		if meta.has_field(field):
			taken.update(
				frappe.get_all(
					"Purchase Invoice", filters={field: ["is", "set"], "docstatus": ["<", 2]}, pluck=field
				)
			)
	taken.discard("")
	return sorted(t for t in taken if t)
