# Copyright (c) 2026, DVNKS Systems and contributors
"""Quotations are the app's own Quote (QT...), not ERPNext's Quotation.

- The Customer page counted ERPNext's Quotation, which nobody uses here, so it
  always said 0.
- The job's "Get items from > Quotation" button, a site Client Script, searched
  the same empty list. It now offers the customer's submitted quotes and adds
  their charges to the estimate.

Only the button's own call is replaced; a site whose script has no such button
is left alone. Running this twice changes nothing.
"""

import re

import frappe

OLD_METHOD = "forwarding.custom_methods.make_operations"
BUTTON = re.compile(
	r"erpnext\.utils\.map_current_doc\(\{\s*method:\s*['\"]" + re.escape(OLD_METHOD) + r"['\"].*?\n\s*\}\);", re.S
)
NEW_CALL = """erpnext.utils.map_current_doc({
                    method: "forwarding.quote_to_job.add_quote_charges",
                    source_doctype: "Quote",
                    target: frm,
                    setters: [{
                        label: "Customer",
                        fieldname: "customer",
                        fieldtype: "Link",
                        options: "Customer",
                        default: frm.doc.customer
                    }],
                    get_query_filters: {
                        docstatus: 1
                    }
                });"""


def fixed_script(script):
	return BUTTON.sub(lambda _m: NEW_CALL, script) if script and OLD_METHOD in script else script


def execute():
	link = {"parent": "Customer", "parenttype": "DocType", "link_doctype": "Quotation", "custom": 1}
	for name in frappe.get_all("DocType Link", filters=link, pluck="name"):
		frappe.db.set_value("DocType Link", name, {"link_doctype": "Quote", "link_fieldname": "customer"})
	for name, script in frappe.get_all(
		"Client Script", filters={"dt": "Operations"}, fields=["name", "script"], as_list=True
	):
		new = fixed_script(script)
		if new != script:
			frappe.db.set_value("Client Script", name, "script", new)
	frappe.clear_cache(doctype="Customer")
	frappe.clear_cache(doctype="Operations")
