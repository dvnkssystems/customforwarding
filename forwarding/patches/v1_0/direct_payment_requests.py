# Copyright (c) 2026, DVNKS Systems and contributors
"""Direct Payment: the Shipment Payment Request picker lists requests (C5).

The site's "Direct Payment-Form" Client Script limits the picker to requests
whose status is "Pending". Shipment Payment Request has no status field, so the
server refused the search (403) and the list stayed empty. The picker now asks
`forwarding.payment_request.unpaid_requests`.

The same script added up the amount before the picked request's rows had
arrived, which left it 0. It is added up once they are in.

Only those two parts are replaced; a site whose script has neither is left
alone, and running this twice changes nothing.
"""

import re

import frappe

SCRIPT_DOCTYPE = "Direct Payment"
MARKER = "C5: unpaid requests"

OLD_QUERY = re.compile(
	r"cur_frm\.set_query\(\s*['\"]shipment_payment_request['\"]\s*,\s*['\"]shipping_payment['\"]\s*,"
	r"\s*function\s*\([^)]*\)\s*\{(?:(?!set_query|get_query).)*?['\"]status['\"]\s*:\s*['\"]Pending['\"]"
	r"[\s}]*?;\s*\}\s*\}\s*\)",
	re.S,
)
NEW_QUERY = """cur_frm.set_query("shipment_payment_request", "shipping_payment", function(doc) {
		// C5: unpaid requests - submitted, of this company, not paid yet.
		return {
			query: "forwarding.payment_request.unpaid_requests",
			filters: { company: cur_frm.doc.company || "", direct_payment: cur_frm.doc.name || "" }
		};
	})"""

# The end of the loop that copies the request's rows, inside with_doc's callback.
OLD_COPY = re.compile(
	r"(?m)^(?P<indent>[ \t]*)cur_frm\.refresh_field\('shipping_payment_request_details'\)[ \t]*$"
)
NEW_TOTAL = """
{indent}cur_frm.set_value("amt", (cur_frm.doc.shipping_payment_request_details || []).reduce((sum, d) => sum + (parseFloat(d.amount) || 0), 0));"""


def fixed_script(script):
	if not script or MARKER in script:
		return script
	fixed, count = OLD_QUERY.subn(lambda _m: NEW_QUERY, script, count=1)
	if not count:
		return script
	return OLD_COPY.sub(lambda m: m.group(0) + NEW_TOTAL.format(indent=m.group("indent")), fixed, count=1)


def execute():
	changed = False
	for name, script in frappe.get_all(
		"Client Script", filters={"dt": SCRIPT_DOCTYPE}, fields=["name", "script"], as_list=True
	):
		new = fixed_script(script)
		if new != script:
			frappe.db.set_value("Client Script", name, "script", new)
			changed = True
	if changed:
		frappe.clear_cache(doctype=SCRIPT_DOCTYPE)
