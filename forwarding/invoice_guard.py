# Copyright (c) 2026, DVNKS Systems and contributors
"""A job is invoiced only once it is submitted (R3-03).

Sales and Purchase Invoices reach a job through their `operations` field.
Raising one against a draft job billed work nobody had confirmed yet (QA:
JSI-26-0003 on the draft R-IM-A-26-07014), and against a cancelled job it
bills a job that no longer stands. Wired up as a validate doc_event on both
invoice DocTypes, so it holds for every path that saves one -- the desk, the
Vue app, frappe.client and the make_* mappers -- and on submit too, since
submit runs validate.

No new Sales Invoice is raised on a job that is On Hold (H5): the hold is
there to stop the work, billing included. The job's make_sales_invoice says
so before the form opens, and the invoice's validate refuses a new one (or one
moved onto the held job). An invoice already linked before the hold still
saves and submits; Purchase Invoices are not held, since suppliers' bills
still arrive.

A Transportation or Custom Clearance may be opened on a draft job, but not on
a cancelled one (H10).

A record newly linked to a job reads the job's docstatus with a row lock, held
until it commits. Cancelling the job takes the same lock, so the two cannot
cross: either the cancel waits and then finds the record, or the record waits
and then finds the job cancelled.
"""

import frappe
from frappe import _
from frappe.utils import cint

INVOICE_DOCTYPES = ("Sales Invoice", "Purchase Invoice")


def _skip():
	return frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_patch


def job_not_submitted_message(job, doctype, docstatus):
	if cint(docstatus) == 2:
		return _("Job {0} is cancelled. A {1} can only be raised against a submitted job.").format(
			frappe.bold(job), _(doctype)
		)
	return _("Job {0} is still a draft. Submit the job before raising a {1} against it.").format(
		frappe.bold(job), _(doctype)
	)


def newly_linked(doc):
	"""Whether this save links the record to its job: a new record, or one
	moved to another job. One already linked is found by the job's cancel."""
	if not doc.get("operations"):
		return False
	before = doc.get_doc_before_save()
	return doc.is_new() or not before or before.get("operations") != doc.operations


def assert_job_submitted(job, doctype, lock=False):
	"""Throw unless `job` is a submitted Operations job."""
	if not job:
		return
	docstatus = frappe.db.get_value("Operations", job, "docstatus", for_update=lock)
	if docstatus is None or cint(docstatus) == 1:
		# A job that does not exist is the Link validation's to report.
		return
	frappe.throw(job_not_submitted_message(job, doctype, docstatus), title=_("Job not submitted"))


ON_HOLD = "On Hold"


def assert_job_not_on_hold(job, doctype="Sales Invoice"):
	"""Throw when `job` is On Hold, naming the job and its hold reason."""
	if not job:
		return
	held = frappe.db.get_value("Operations", job, ["operations_status", "hold_reason"], as_dict=True)
	if not held or held.operations_status != ON_HOLD:
		return
	reason = (held.hold_reason or "").strip()
	if reason:
		message = _("Job {0} is on hold ({1}). Resume the job before raising a {2} against it.").format(
			frappe.bold(job), reason, _(doctype)
		)
	else:
		message = _("Job {0} is on hold. Resume the job before raising a {1} against it.").format(
			frappe.bold(job), _(doctype)
		)
	frappe.throw(message, title=_("Job on hold"))


def validate(doc, method=None):
	"""validate on Sales Invoice / Purchase Invoice."""
	if _skip() or doc.doctype not in INVOICE_DOCTYPES:
		return
	linking = newly_linked(doc)
	assert_job_submitted(doc.get("operations"), doc.doctype, lock=linking)
	if linking and doc.doctype == "Sales Invoice":
		assert_job_not_on_hold(doc.operations, doc.doctype)


def refuse_cancelled_job(doc):
	"""validate on Transportation / Custom Clearance: no new one on a
	cancelled job. One already there still saves."""
	if _skip() or not newly_linked(doc):
		return
	if cint(frappe.db.get_value("Operations", doc.operations, "docstatus", for_update=True)) == 2:
		frappe.throw(
			_("Job {0} is cancelled. A {1} cannot be added to it.").format(frappe.bold(doc.operations), _(doc.doctype)),
			title=_("Job cancelled"),
		)


def require_items(doc, method=None):
	"""An invoice with no lines is refused in plain words: ERPNext's own
	validate failed on it with "bad operand type for abs()" (Simran, 17 Dec)."""
	if not any(row.get("item_code") or row.get("item_name") for row in doc.get("items") or []):
		frappe.throw(
			_("Add at least one item to {0} before saving it.").format(_(doc.doctype)),
			title=_("No items"),
		)
