# Copyright (c) 2026, DVNKS Systems and contributors
"""Due Date on a Sales or Purchase Invoice that is still a draft.

ERPNext moves an invoice's posting date to today each time it is saved or
submitted, unless "Edit Posting Date and Time" is ticked, but leaves the due
date behind. A draft raised yesterday and due the same day was then refused on
submit: "Due Date cannot be before Supplier Invoice Date".

It also takes the due date from the Payment Schedule, so a new Due Date typed
on the form was put back by the schedule's old one.
"""

import frappe
from frappe.utils import getdate, nowdate


def keep_due_date(doc, method=None):
	"""before_validate, on save and on submit."""
	if doc.get("is_return") or not doc.get("due_date"):
		return
	_schedule_follows_due_date(doc)
	_not_before_new_posting_date(doc)


def _schedule_follows_due_date(doc):
	"""The only row of the schedule takes a Due Date changed on the form. Left
	alone: a row changed too, several rows, and a Payment Terms Template."""
	rows = doc.get("payment_schedule") or []
	before = doc.get_doc_before_save()
	if len(rows) != 1 or not before or doc.get("payment_terms_template"):
		return
	old_rows = before.get("payment_schedule") or []
	due_date_changed = getdate(doc.due_date) != getdate(before.due_date)
	row_changed = len(old_rows) != 1 or getdate(rows[0].due_date) != getdate(old_rows[0].due_date)
	if due_date_changed and not row_changed:
		rows[0].due_date = doc.due_date


def _not_before_new_posting_date(doc):
	"""A due date that has passed only because the posting date moves to today
	becomes today. One that was already before its invoice date is a mistake,
	and stays for ERPNext to refuse."""
	if doc.get("set_posting_time") or frappe.flags.in_import or not doc.get("posting_date"):
		return
	if doc.doctype == "Purchase Invoice" and doc.get("bill_date"):
		return
	today, due_date = getdate(nowdate()), getdate(doc.due_date)
	if not getdate(doc.posting_date) <= due_date < today:
		return
	rows = [row for row in doc.get("payment_schedule") or [] if row.due_date]
	if rows:
		last = max(rows, key=lambda row: getdate(row.due_date))
		if getdate(last.due_date) < today:
			last.due_date = today
	doc.due_date = today
