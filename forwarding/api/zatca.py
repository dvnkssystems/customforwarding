# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""Which drafts ZATCA receives once they are submitted (C11).

ksa_compliance reports an invoice from its on_submit hook, with no further
step, and from then on refuses to cancel it. The app warns before such a
submit. Only a System Manager can read ZATCA Business Settings, so the app
asks here. Nothing here calls ZATCA.
"""

import frappe
from frappe import _

from forwarding import customer_credit
from forwarding.api.bulk import MAX_ROWS

SETTINGS = "ZATCA Business Settings"
# What ksa_compliance reports on submit, and the field that decides it for a
# record: a consolidated invoice is skipped, a payment must be a prepayment.
REPORTED = {
	"Sales Invoice": ("is_consolidated", 0),
	"POS Invoice": (None, None),
	"Payment Entry": ("custom_prepayment_invoice", 1),
}


@frappe.whitelist()
def submit_notice(doctype, names):
	"""What to ask before submitting `names`: {reported: [...]} those sent to
	ZATCA, and {over_limit: [{name, message}]} those the user would be approving
	over the customer's credit limit (H12)."""
	names = frappe.parse_json(names) if isinstance(names, str) else names
	if not isinstance(names, list):
		frappe.throw(_("Names must be a list"))
	names = list(dict.fromkeys(str(n) for n in names))
	if len(names) > MAX_ROWS:
		frappe.throw(_("Bulk actions take up to {0} rows at a time").format(MAX_ROWS))
	frappe.has_permission(doctype, "read", throw=True)
	return {
		"reported": reported_names(doctype, names),
		"over_limit": customer_credit.approvals_needed(names) if doctype == "Sales Invoice" else [],
	}


def reported_names(doctype, names):
	if doctype not in REPORTED or not names:
		return []

	companies = reporting_companies()
	if not companies:
		return []
	filters = {"name": ("in", names), "docstatus": 0, "company": ("in", companies)}
	fieldname, wanted = REPORTED[doctype]
	if fieldname and frappe.get_meta(doctype).has_field(fieldname):
		filters[fieldname] = wanted
	elif wanted:
		return []
	# get_list, so a record the user cannot read is not confirmed to exist.
	found = set(frappe.get_list(doctype, filters=filters, pluck="name", limit=0))
	return [n for n in names if n in found]


def reporting_companies():
	"""Companies whose ZATCA integration is active and switched on."""
	if not frappe.db.exists("DocType", SETTINGS):
		return []
	return frappe.get_all(SETTINGS, filters={"status": "Active", "enable_zatca_integration": 1}, pluck="company")
