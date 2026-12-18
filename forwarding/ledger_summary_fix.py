# Copyright (c) 2026, DVNKS Systems and contributors
"""Customer / Supplier Ledger Summary with a Sales Partner filter.

ERPNext (v16, still in 16.64) expands every filter in TREE_DOCTYPES to its
descendants, and lists Sales Partner there, but Sales Partner is not a tree:
the report stopped with "Unknown column 'lft'" (Simran, H-series retest).

ERPNext's files are not edited. On the first request or background job of a
process, its module's `get_children` is wrapped so a DocType that is not a
tree keeps the values it was given; trees go through ERPNext's own code.
Remove once ERPNext drops Sales Partner from TREE_DOCTYPES.
"""

import frappe

_applied = False


def apply(*args, **kwargs):
	global _applied
	if _applied:
		return
	try:
		from erpnext.accounts.report.customer_ledger_summary import customer_ledger_summary as report
	except ImportError:
		return
	report.get_children = wrapped(report.get_children)
	_applied = True


def wrapped(original):
	if getattr(original, "_forwarding_wrapped", False):
		return original

	def get_children(doctype, value):
		if frappe.get_meta(doctype).is_tree:
			return original(doctype, value)
		if isinstance(value, (list, tuple)):
			return [v for v in value if v]
		return [v.strip() for v in str(value or "").split(",") if v.strip()]

	get_children._forwarding_wrapped = True
	return get_children
