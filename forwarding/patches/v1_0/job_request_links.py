# Copyright (c) 2026, DVNKS Systems and contributors
"""Fields tying a portal request to the quote or job made from it.

Custom fields: Quote is a custom DocType, and a job form some sites customise.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

SOURCE = {
	"fieldname": "freight_job_request",
	"fieldtype": "Link",
	"label": "Shipment Request",
	"options": "Freight Job Request",
	"read_only": 1,
	"no_copy": 1,
	"print_hide": 1,
	"depends_on": "eval:doc.freight_job_request",
}


def execute():
	fields = {"Operations": [{**SOURCE, "insert_after": "customer"}]}
	if frappe.db.exists("DocType", "Quote"):
		fields["Quote"] = [{**SOURCE, "insert_after": "party_name"}]
		fields["Freight Job Request"] = [
			{
				"fieldname": "linked_quote",
				"fieldtype": "Link",
				"label": "Linked Quote",
				"options": "Quote",
				"insert_after": "linked_job",
				"read_only": 1,
				"no_copy": 1,
			}
		]
	create_custom_fields(fields)
