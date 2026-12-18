# Copyright (c) 2026, DVNKS Systems and contributors
"""Direct Payment: its Journal Entry shows under Connections (R4).

Direct Payment lists Journal Entries by `Journal Entry.direct_payment_id`,
and fills it on submit, but that field is a Custom Field only some sites had:
where it is missing the value is dropped, and Connections showed
"Journal Entry 0" for a payment that made one.

The field is added where it is missing, and each submitted Direct Payment's
Journal Entry is tied to it: the one it names in Reference ID, else the one
whose remark is the payment's name (what on_submit writes), when there is
exactly one. Running it again changes nothing.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

FIELD = "direct_payment_id"


def execute():
	ensure_field()
	link_journal_entries()


def ensure_field():
	if frappe.get_meta("Journal Entry").has_field(FIELD):
		return
	create_custom_field(
		"Journal Entry",
		{
			"fieldname": FIELD,
			"label": "Direct Payment",
			"fieldtype": "Data",
			"insert_after": "user_remark",
			"read_only": 1,
			"no_copy": 1,
			"print_hide": 1,
			"search_index": 1,
		},
	)
	frappe.clear_cache(doctype="Journal Entry")


def link_journal_entries():
	for dp in frappe.get_all(
		"Direct Payment",
		filters={"docstatus": 1},
		fields=["name", "company", "reference_doctype", "reference_id"],
	):
		journal = journal_of(dp)
		if not journal:
			continue
		if not dp.reference_id:
			frappe.db.set_value(
				"Direct Payment",
				dp.name,
				{"reference_doctype": "Journal Entry", "reference_id": journal},
				update_modified=False,
			)
		if not frappe.db.get_value("Journal Entry", journal, FIELD):
			frappe.db.set_value("Journal Entry", journal, FIELD, dp.name, update_modified=False)


def journal_of(dp):
	if dp.reference_doctype == "Journal Entry" and dp.reference_id:
		return dp.reference_id if frappe.db.exists("Journal Entry", dp.reference_id) else None
	if dp.reference_id:
		return None
	names = frappe.get_all(
		"Journal Entry",
		filters={"user_remark": dp.name, "company": dp.company, "docstatus": ["!=", 2]},
		pluck="name",
	)
	return names[0] if len(names) == 1 else None
