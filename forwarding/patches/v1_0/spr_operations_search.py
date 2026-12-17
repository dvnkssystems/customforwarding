# Copyright (c) 2026, DVNKS Systems and contributors
"""Shipment Payment Request: the Operations search finds the job (C5).

On a new request, the Operations column (the row's `project`) answered "No
results" for every job. The site's "Shipment Payment Request-Form" Client
Script limits that search to Projects whose Cost Center is the row's, and a
new row has no Cost Center yet, so the search asked for Projects with an empty
Cost Center. Every job's Project has one, so none matched.

The search now:

- offers the open (not Completed) Projects of the request's company;
- narrows to the row's Cost Center only once the row has one, as before.

Picking a job fills an empty row Cost Center from the job's Project, so the
row is complete without picking the Cost Center by hand.

Only the Operations query in the Client Script is replaced, and the handler is
added once, so running this twice changes nothing. A site whose script has no
such query is left alone.
"""

import re

import frappe

SCRIPT_DOCTYPE = "Shipment Payment Request"
MARKER = "C5: Operations search"

OLD_QUERY = re.compile(
	r"(?P<head>grid\.get_field\(\s*['\"]project['\"]\s*\)\.get_query\s*=\s*function\s*\(\s*doc\s*,\s*cdt\s*,\s*cdn\s*\)\s*\{)"
	r"(?P<body>(?:(?!get_query).)*?child\.cost_center(?:(?!get_query).)*?\]\s*\]\s*\}\s*\})",
	re.S,
)

NEW_QUERY = """grid.get_field('project').get_query = function(doc, cdt, cdn) {
        // C5: Operations search - an open job of this company; narrowed to the
        // row's Cost Center only once the row has one.
        var child = (locals[cdt] && locals[cdt][cdn]) || (doc && doc.doctype === cdt ? doc : {});
        var filters = [["Project", "status", "!=", "Completed"]];
        if (cur_frm.doc.company) filters.push(["Project", "company", "=", cur_frm.doc.company]);
        if (child.cost_center) filters.push(["Project", "cost_center", "=", child.cost_center]);
        return { "filters": filters };
    }"""

PROJECT_HANDLER = """

// C5: Operations search - picking a job fills the row's empty Cost Center.
frappe.ui.form.on('Shipment Payment Request Details', {
	project(frm, cdt, cdn) {
		const child = locals[cdt][cdn];
		if (!child.project || child.cost_center) return;
		frappe.db.get_value("Project", child.project, "cost_center").then((r) => {
			const cost_center = r && r.message && r.message.cost_center;
			if (cost_center && !child.cost_center) frappe.model.set_value(cdt, cdn, "cost_center", cost_center);
		});
	}
});
"""


def fixed_script(script):
	"""The script with the Operations query replaced and the handler added;
	unchanged when it is already fixed or has no such query."""
	if not script or MARKER in script:
		return script
	fixed, count = OLD_QUERY.subn(lambda _m: NEW_QUERY, script, count=1)
	if not count:
		return script
	return fixed.rstrip() + "\n" + PROJECT_HANDLER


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
