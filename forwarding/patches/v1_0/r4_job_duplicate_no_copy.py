# Copyright (c) 2026, DVNKS Systems and contributors
"""A duplicated job is a new shipment (H6, Simran 18 Dec).

Duplicate copied the source job's ATD / ATA, its quote (From Quotation), its
date and its status, and the links to the source job's own Freight, Custom
Clearance and Transportation records, which the copy's save then wrote back
into. These fields are now `no_copy`, through Property Setters, so the desk's
Duplicate leaves them out and the copy opens with the field's default (Date:
today, Operations Status: Open). The app's Duplicate leaves out the same list
(job360.js NOT_COPIED). Amend still keeps them (api.job_lifecycle.amend_job).
"""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

from forwarding.api.job_lifecycle import JOB, NOT_COPIED


def execute():
	meta = frappe.get_meta(JOB)
	for fieldname in NOT_COPIED:
		field = meta.get_field(fieldname)
		if field and not field.no_copy:
			make_property_setter(JOB, fieldname, "no_copy", 1, "Check", validate_fields_for_doctype=False)
	frappe.clear_cache(doctype=JOB)
