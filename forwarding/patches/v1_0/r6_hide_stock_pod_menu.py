# Copyright (c) 2026, DVNKS Systems and contributors
"""H22: the menu's "Delivery Notes (POD)" opened ERPNext's stock Delivery
Note (price list, warehouse, taxes), which a freight POD is not.

A job's Proof of Delivery is the job's own print (Print / Send > Proof of
Delivery, forwarding.pod_print), which replaced the Job Delivery Note
(ONE Freight, 2 Nov); there is no freight POD DocType. So the entry is
switched off (is_active 0, not deleted, like b5_sidebar_cleanup) where it
opens Delivery Note and the site has no Delivery Note at all. A site that
does keep Delivery Notes keeps the entry, and switching it back on in Custom
UI Sidebar Item undoes this.

The entries are custom_ui's records, which no app ships, so the one meant is
found by what it opens and a label that names the POD.
"""

import frappe

ITEM = "Custom UI Sidebar Item"


def pod_entries():
	if not frappe.db.exists("DocType", ITEM):
		return []
	return [
		row.name
		for row in frappe.get_all(
			ITEM,
			filters={"item_type": "Link", "target_doctype": "Delivery Note", "is_active": 1},
			fields=["name", "item_label"],
		)
		if "POD" in (row.item_label or "").upper() or "PROOF OF DELIVERY" in (row.item_label or "").upper()
	]


def execute():
	if frappe.db.count("Delivery Note"):
		return
	for name in pod_entries():
		frappe.db.set_value(ITEM, name, "is_active", 0)
