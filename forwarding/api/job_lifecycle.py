# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""Cancel, delete, amend and resume a job (Round 2: R2-09, R2-11, R2-34; H6).

The job page's More menu calls these instead of frappe.client.cancel /
delete_doc, so the rules about what is linked to the job live in one place:

cancel_job   A submitted job is cancelled only once the user has dealt with
             what is linked to it (H10). Nothing linked is cancelled or
             deleted for them. It waits for:
             - submitted invoices, payments, vouchers, waybills and sales
               orders: cancel each one;
             - draft invoices, payments and vouchers: a draft has no Cancel
               in ERPNext, so the user deletes it, or submits and then
               cancels it;
             - a Transportation or Custom Clearance (never submitted) whose
               status is not Cancelled: Cancel Service on it.
             The job's own before_cancel asks the same (refuse_if_linked), so
             the desk and the bulk actions are held to it too.
delete_job   A draft or cancelled job is deleted only when no invoice,
             payment, Transportation or Custom Clearance (draft or submitted)
             still points at it.
amend_job    A cancelled job, not amended yet, as a new unsaved draft linked
             through amended_from: Frappe's own amend, done on the server so
             the page opens the copy in the job form.
resume_job   A job on hold goes back to the status it had before the hold.
reopen_job   A closed job goes back to the status it had before it was
             closed (H11).

linked_records() is what all three read; the page asks it first so it can
name the records in its confirmation before anything is changed.
"""

import frappe
from frappe import _
from frappe.utils import cint

from forwarding.api.service_status import FLOWS, is_cancelled

JOB = "Operations"
ON_HOLD = "On Hold"
CLOSED = "Closed"
# Never what a reopened job goes back to: it would not be open (a job closed
# while on hold goes back on hold, its reason kept).
NOT_REOPENED_TO = (CLOSED, "Cancelled", "Draft")

# Per shipment: never carried onto a duplicate (H6), made no_copy by
# patches.v1_0.r4_job_duplicate_no_copy. The app's Duplicate leaves out the
# same fields (job360.js NOT_COPIED); Amend keeps them (amend_job).
NOT_COPIED = (
	# The job's own date: a duplicate starts today.
	"date",
	"posting_date",
	# The source shipment's schedule and free time (R5).
	"etd_date",
	"eta_date",
	"free_time_expiry",
	# What actually happened to the source shipment.
	"atd_date",
	"atd_delay_reason",
	"ata_date",
	"ata_delay_reason",
	# The quote it was made from.
	"from_quotation",
	# Its state.
	"operations_status",
	"hold_reason",
	"billing_status",
	"is_trashed",
	# Its BL (H16: one BL, one shipment).
	"awb_number",
	"awb_date",
	"house_number",
	"bl_receive_date",
	# Its customs events.
	"docs_copy_received_date",
	"original_docs_received_date",
	"saber_certificate_date",
	"bayan_no",
	"bayan_date",
	"do_no",
	"do_date",
	"clearance_date",
	"demurrage_date",
	"lab_submission_date",
	"lab_undertaking_start_date",
	"lab_cleared_status",
	"lab_cleared_date",
	"wh_shipment_received",
	# Its own service records, which the job's save writes to.
	"custom_clearance_id",
	"freight",
	"transportation",
)

INVOICES = ("Sales Invoice", "Purchase Invoice")
# Linked by `operations`, and not submittable: one that exists is a live record.
SERVICES = ("Transportation", "Custom Clearance")
# Other submittable records that name the job: {DocType: link field}. A site
# without the DocType or the field skips it.
OTHERS = {"Freight Voucher": "freight_job", "Sales Order": "operations", "Freight Waybill": "freight_job"}
# A draft of these holds up the cancel too: it is money someone meant to book.
FINANCIAL = ("Payment Entry", "Freight Voucher", *INVOICES)


def linked_records(job):
	"""Every record linked to the job whose document is not cancelled, in the
	order a user would deal with them (payments, invoices, other documents,
	services):

	[{"doctype", "name", "docstatus"}], a service with its "status" too.

	Not limited to what the user may read: a record they cannot see still
	holds the job, and they need its name to ask someone who can."""
	invoices = {dt: _linked(dt, "operations", job) for dt in INVOICES}
	out = [dict(r, doctype="Payment Entry") for r in _payments(job, invoices)]
	for dt in INVOICES:
		out.extend(dict(r, doctype=dt) for r in invoices[dt])
	for dt, field in OTHERS.items():
		if frappe.db.exists("DocType", dt) and frappe.get_meta(dt).has_field(field):
			out.extend(dict(r, doctype=dt) for r in _linked(dt, field, job))
	rows = [{"doctype": r["doctype"], "name": r["name"], "docstatus": cint(r["docstatus"])} for r in out]
	for dt in SERVICES:
		field = FLOWS[dt]["field"]
		rows.extend(
			{"doctype": dt, "name": r.name, "docstatus": 0, "status": r.get(field) or FLOWS[dt]["steps"][0]}
			for r in _linked(dt, "operations", job, field)
		)
	return rows


def _linked(doctype, field, job, *extra):
	return frappe.get_all(
		doctype,
		filters={field: job, "docstatus": ["<", 2]},
		fields=["name", "docstatus", *extra],
		order_by="creation asc",
	)


def _payments(job, invoices):
	"""Payment Entries (not cancelled) settling the job's invoices, or booked
	against its Project, which is named after the job."""
	pe = frappe.qb.DocType("Payment Entry")
	ref = frappe.qb.DocType("Payment Entry Reference")
	found = {}
	for dt in INVOICES:
		names = [r.name for r in invoices[dt]]
		if not names:
			continue
		rows = (
			frappe.qb.from_(pe)
			.join(ref)
			.on(ref.parent == pe.name)
			.select(pe.name, pe.docstatus, pe.creation)
			.where((ref.reference_doctype == dt) & ref.reference_name.isin(names) & (pe.docstatus < 2))
			.run(as_dict=True)
		)
		for r in rows:
			found[r.name] = r
	for r in frappe.get_all(
		"Payment Entry",
		filters={"project": job, "docstatus": ["<", 2]},
		fields=["name", "docstatus", "creation"],
	):
		found[r.name] = r
	return sorted(found.values(), key=lambda r: (r.creation, r.name))


def cancel_blockers(links):
	"""What the user has to deal with before the job can be cancelled, each
	row with the `action` it needs:

	cancel           submitted: cancel it
	draft            a draft invoice, payment or voucher: no Cancel in ERPNext,
	                 so delete it, or submit and then cancel it
	cancel_service   a Transportation / Custom Clearance: Cancel Service

	A draft waybill or sales order books nothing and does not hold the job."""
	blockers = []
	for row in links:
		if row["doctype"] in SERVICES:
			field = FLOWS[row["doctype"]]["field"]
			if not is_cancelled({"doctype": row["doctype"], field: row["status"]}):
				blockers.append(dict(row, action="cancel_service"))
		elif row["docstatus"] == 1:
			blockers.append(dict(row, action="cancel"))
		elif row["doctype"] in FINANCIAL:
			blockers.append(dict(row, action="draft"))
	return blockers


def refuse_if_linked(job):
	"""Throw, listing them by what to do, while records linked to the job
	still have to be handled."""
	blockers = cancel_blockers(linked_records(job))
	if not blockers:
		return
	wording = {
		"cancel": _("Cancel these first: {0}."),
		"draft": _(
			"These are drafts, which cannot be cancelled. Delete each one yourself, or submit and then cancel it: {0}."
		),
		"cancel_service": _("Use Cancel Service on these: {0}."),
	}
	lines = [_("Job {0} has linked records to deal with before it can be cancelled.").format(frappe.bold(job))]
	for action, text in wording.items():
		rows = [r for r in blockers if r["action"] == action]
		if rows:
			lines.append(text.format(_list(rows)))
	frappe.throw("<br>".join(lines), title=_("Linked records"))


def _list(rows):
	"""Payment Entry PE-0001, Sales Invoice JSI-26-0003"""
	return ", ".join(f"{_(r['doctype'])} {frappe.bold(r['name'])}" for r in rows)


@frappe.whitelist(methods=["GET"])
def check(job):
	"""What cancelling or deleting the job would run into, for the page's
	confirmation: {docstatus, links, cancel: {blockers, drafts},
	delete: {blockers}, amended_to}. `drafts` is the blockers that are drafts
	(H10: they used to be deleted with the cancel)."""
	doc = frappe.get_doc(JOB, job)
	doc.check_permission("read")
	links = linked_records(job)
	blockers = cancel_blockers(links)
	return {
		"docstatus": doc.docstatus,
		"links": links,
		"cancel": {"blockers": blockers, "drafts": [r for r in blockers if r["action"] == "draft"]},
		"delete": {"blockers": links},
		"amended_to": _amended_to(job),
	}


@frappe.whitelist(methods=["POST"])
def cancel_job(job):
	"""Cancel a submitted job, once everything linked to it has been handled
	(Operations.before_cancel refuses it otherwise). Nothing linked is changed.

	An older page may still send `delete_drafts`; Frappe drops an argument the
	method does not take, so it deletes nothing."""
	_see_latest()
	# Locked, so no invoice or service can be added while the links are read
	# (forwarding.invoice_guard takes the same lock).
	doc = frappe.get_doc(JOB, job, for_update=True)
	doc.check_permission("cancel")
	if doc.docstatus != 1:
		frappe.throw(_("Only a submitted job can be cancelled."), title=_("Cannot cancel"))
	doc.cancel()
	return {"name": job, "docstatus": doc.docstatus}


def _see_latest():
	"""Start the transaction afresh if it has written nothing yet. Under
	REPEATABLE READ its reads are fixed at the first one, so a record
	committed while this request waited for the job's lock would be missed."""
	if not frappe.db.transaction_writes:
		frappe.db.rollback()


@frappe.whitelist(methods=["POST"])
def delete_job(job):
	"""Delete a draft or cancelled job, once nothing live points at it."""
	doc = frappe.get_doc(JOB, job)
	if doc.docstatus == 1:
		frappe.throw(_("A submitted job cannot be deleted. Cancel it first."), title=_("Cannot delete"))
	if not frappe.has_permission(JOB, "delete", doc):
		frappe.throw(_("You are not allowed to delete job {0}.").format(frappe.bold(job)), frappe.PermissionError)

	links = linked_records(job)
	if links:
		frappe.throw(
			_("Job {0} cannot be deleted while these are linked to it: {1}. Delete them first (cancel a submitted one before that).").format(
				frappe.bold(job), _list(links)
			),
			title=_("Linked records"),
		)
	amended = _amended_to(job)
	if amended:
		frappe.throw(
			_("Job {0} was amended as {1}. Delete {1} first.").format(frappe.bold(job), frappe.bold(amended)),
			title=_("Linked records"),
		)

	frappe.delete_doc(JOB, job)
	return {"name": job, "deleted": True}


@frappe.whitelist(methods=["POST"])
def amend_job(job):
	"""The cancelled job as a new unsaved draft, amended_from set; the page
	opens it in the job form, where saving gives it the next amended name
	(R-IM-S-26-07024-1)."""
	doc = frappe.get_doc(JOB, job)
	doc.check_permission("read")
	if not frappe.has_permission(JOB, "create") or not frappe.has_permission(JOB, "amend", doc):
		frappe.throw(_("You are not allowed to amend job {0}.").format(frappe.bold(job)), frappe.PermissionError)
	if doc.docstatus != 2:
		frappe.throw(_("Only a cancelled job can be amended."), title=_("Cannot amend"))
	amended = _amended_to(job)
	if amended:
		frappe.throw(
			_("Job {0} has already been amended as {1}.").format(frappe.bold(job), frappe.bold(amended)),
			title=_("Cannot amend"),
		)

	# no_copy fields left out (the Shipment Request link), the rest kept. An
	# amendment is the same shipment: unlike a duplicate, it keeps its date,
	# actual dates, quote, BL and customs events (r4_job_duplicate_no_copy).
	copy = frappe.copy_doc(doc, ignore_no_copy=False)
	copy.update({f: doc.get(f) for f in NOT_COPIED if doc.meta.has_field(f)})
	copy.amended_from = job
	copy.docstatus = 0
	for row in copy.get_all_children():
		row.docstatus = 0
		row.parent = None
	return copy.as_dict(convert_dates_to_str=True)


@frappe.whitelist(methods=["POST"])
def resume_job(job):
	"""Take a job off hold (H6): back to the status it had before, so one that
	was Delivered is not set back to Open, and one that was Closed is not
	re-opened this way. The reason is cleared; the job's history keeps it."""
	doc = frappe.get_doc(JOB, job)
	doc.check_permission("write")
	if doc.docstatus == 2 or doc.operations_status != ON_HOLD:
		frappe.throw(_("Job {0} is not on hold.").format(frappe.bold(job)), title=_("Cannot resume"))
	doc.operations_status = _status_before_hold(job)
	doc.hold_reason = None
	doc.save()
	return {"name": job, "operations_status": doc.operations_status}


def _status_before_hold(job):
	"""What the job's history says it was when it was last put on hold, else Open."""
	return _status_before(job, ON_HOLD, allowed=lambda old: True)


@frappe.whitelist(methods=["POST"])
def reopen_job(job):
	"""Reopen a closed job (H11): back to the status it had before it was
	closed (Delivered, Ops Completed, On Hold ...), else Open. Whoever may
	close a job may reopen it: closing is a write to the job's status, so
	reopening asks for write permission on the job too."""
	doc = frappe.get_doc(JOB, job)
	if not frappe.has_permission(JOB, "write", doc):
		frappe.throw(_("You are not allowed to reopen job {0}.").format(frappe.bold(job)), frappe.PermissionError)
	if doc.docstatus != 1 or doc.operations_status != CLOSED:
		frappe.throw(_("Job {0} is not closed.").format(frappe.bold(job)), title=_("Cannot reopen"))
	doc.operations_status = _status_before(job, CLOSED, allowed=lambda old: old not in NOT_REOPENED_TO)
	doc.save()
	return {"name": job, "operations_status": doc.operations_status}


def _status_before(job, status, allowed):
	"""What the job's history says it was when it was last set to `status`,
	else Open. A status that no longer exists, or one `allowed` refuses,
	gives Open too."""
	for data in frappe.get_all(
		"Version",
		filters={"ref_doctype": JOB, "docname": job, "data": ["like", "%operations_status%"]},
		pluck="data",
		order_by="creation desc",
	):
		for fieldname, old, new in frappe.parse_json(data).get("changed") or []:
			if fieldname == "operations_status" and new == status:
				if old and allowed(old) and frappe.db.exists("Operations Status", old):
					return old
				return "Open"
	return "Open"


def _amended_to(job):
	"""The job's live amendment (draft or submitted), if any."""
	return frappe.db.get_value(JOB, {"amended_from": job, "docstatus": ["<", 2]}, "name")
