# Copyright (c) 2026, DVNKS Systems and contributors
"""The Job search on a Sales Invoice: the invoice's customer's own jobs."""

import frappe
from frappe.desk.search import search_widget


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def search(
	doctype: str,
	txt: str,
	searchfield: str,
	start: int,
	page_len: int,
	filters: dict | None = None,
	**kwargs,
):
	"""Submitted, open jobs where the customer is the job's Customer or one of
	its Secondary Customers. The desk's own search does the rest, permissions
	included."""
	conditions = [["docstatus", "=", 1], ["operations_status", "not in", ["Closed", "Cancelled"]]]
	customer = (filters or {}).get("customer")
	if customer:
		shared = frappe.get_all(
			"Operations Secondary Customer",
			filters={"customer": customer, "parenttype": "Operations"},
			pluck="parent",
		)
		if shared:
			own = frappe.get_all("Operations", filters=[*conditions, ["customer", "=", customer]], pluck="name")
			conditions.append(["name", "in", own + shared])
		else:
			conditions.append(["customer", "=", customer])
	return search_widget("Operations", txt, searchfield=searchfield, start=start, page_length=page_len, filters=conditions)
