# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""What has really been paid and received on each of a job's cost rows (H14).

Cost Table's paid_amount / received_amount were only ever added to by a hook
that needed Update Cost ticked, a field the invoices hide, so a paid bill still
showed "Not paid" on the job. They are worked out here from the job's submitted
invoices, from scratch each time one of them or a payment changes, so a second
run or a cancellation leaves the right figure.

A row's figure is its invoice lines net of VAT in company currency, like the
estimate beside it, times the part of the invoice that is settled. Credit and
debit notes net off. An invoice line belongs to the row it was made from, else
to the job's first row for the same item; a line for something not in the
estimate has no row here and only counts in the job's actual cost.
"""

import frappe
from frappe import _
from frappe.utils import flt

from forwarding import party_360
from forwarding.job_events import clear_job_cache

# invoice doctype: (settled so far, still open, the estimate it is held against)
FIELDS = {
	"Purchase Invoice": ("paid_amount", "pending_amount", "cost"),
	"Sales Invoice": ("received_amount", "pending_amount_to_receive", "rate"),
}

REPORT_AMOUNTS = ("cost", "rate", "actual_cost", "actual_income", "paid_amount", "received_amount")


# -- Hooks -----------------------------------------------------------------------------


def on_invoice_change(doc, method=None):
	"""Sales / Purchase Invoice submitted, changed after submit, or cancelled."""
	before = doc.get_doc_before_save()
	update(doc.doctype, doc.get("operations"), before.get("operations") if before else None)


def on_payment_change(doc, method=None):
	"""Payment Entry / Journal Entry submitted or cancelled, or Unreconcile
	Payment submitted: the jobs of the invoices it settles."""
	_update_invoices(_settled(doc))


def on_payment_reconciled(doc, method=None):
	"""A submitted payment saved again, as Payment Reconciliation does to match
	an advance to a bill. ERPNext updates the bill's outstanding after this
	save, with no hook, so wait until the request is about to commit."""
	settled = _settled(doc)
	if settled:
		frappe.db.before_commit.add(lambda: _update_invoices(settled))


def reset_copied(doc, method=None):
	"""Operations before_insert: a job duplicated or amended from another has
	been paid nothing yet, and gets its own Project (Operations.ensure_project).
	With the other job's, its bills and payments were booked to that job. A
	Project that is not a job's is kept."""
	if doc.get("project") and frappe.db.exists("Operations", doc.project):
		doc.project = None
	for row in doc.get("cost_table") or []:
		for settled_field, open_field, estimate_field in FIELDS.values():
			if flt(row.get(settled_field)):
				row.update({settled_field: 0, open_field: flt(row.get(estimate_field))})


def keep_current(doc, method=None):
	"""Operations validate / before_update_after_submit: a payment updates the
	cost rows without changing the job's modified time, so a job form opened
	before it still saves. Its old figures must not go back over the new ones
	(a draft), nor be refused as a change after submit (a submitted job).

	A draft's rows and estimate may have changed, so with submitted invoices
	its figures are worked out again. Otherwise they are read as stored."""
	rows = doc.get("cost_table") or []
	if not rows:
		return
	if doc.is_new():
		_open_from_estimate(rows)
		return
	fields = [f for settled, still_open, _estimate in FIELDS.values() for f in (settled, still_open)]
	stored = {
		r.name: r for r in frappe.get_all("Cost Table", filters={"parent": doc.name}, fields=["name", *fields])
	}
	for doctype, (settled_field, open_field, _estimate) in FIELDS.items():
		if method != "before_update_after_submit" and frappe.db.exists(
			doctype, {"operations": doc.name, "docstatus": 1}
		):
			for row, values in _figures(doctype, doc.name, rows):
				row.update(values)
			continue
		for row in rows:
			was = stored.get(row.name)
			if was and flt(row.get(settled_field)) != flt(was[settled_field]):
				row.update({settled_field: was[settled_field]})
	# What is still open follows the estimate as it is now: a line changed from
	# SAR 700 to USD 50 is open SAR 188.50, not 700 (S20 retest, 23 Dec).
	_open_from_estimate(rows)


def _open_from_estimate(rows):
	for settled_field, open_field, estimate_field in FIELDS.values():
		for row in rows:
			row.set(open_field, flt(flt(row.get(estimate_field)) - flt(row.get(settled_field)), 2))


def _update_invoices(settled):
	for doctype, names in settled.items():
		filters = {"name": ("in", names), "operations": ("is", "set")}
		jobs = frappe.get_all(doctype, filters=filters, pluck="operations")
		update(doctype, *jobs)


def payment_project(doc, method=None):
	"""before_validate: a payment for one job's bills carries that job's
	Project, so the job lists it. One for several jobs' bills, or with a
	reference whose job is not known, carries no job's Project: ERPNext fills in
	the first bill's, which stayed when another job's bill was added.

	A Project that is not a job's is the user's and is kept, and so is a job
	picked on a payment whose references name no job."""
	if not doc.meta.has_field("project"):
		return
	projects = _reference_projects(doc)
	if not any(projects):
		return
	if doc.get("project") and not frappe.db.exists("Operations", doc.project):
		return
	doc.project = projects.pop() if len(projects) == 1 else None


def _reference_projects(doc):
	"""The Project of each document the payment settles; None for one without."""
	names = {}
	for ref in doc.get("references") or []:
		if ref.reference_doctype and ref.reference_name:
			names.setdefault(ref.reference_doctype, set()).add(ref.reference_name)
	projects = set()
	for doctype, found in names.items():
		if frappe.get_meta(doctype).has_field("project"):
			projects.update(frappe.get_all(doctype, filters={"name": ("in", found)}, pluck="project"))
		else:
			projects.add(None)
	return {project or None for project in projects}


def _settled(doc):
	if doc.doctype == "Payment Entry":
		refs = [(r.reference_doctype, r.reference_name) for r in doc.get("references") or []]
	elif doc.doctype == "Unreconcile Payment":
		refs = [(r.reference_doctype, r.reference_name) for r in doc.get("allocations") or []]
	else:
		refs = [(r.reference_type, r.reference_name) for r in doc.get("accounts") or []]
	out = {}
	for doctype, name in refs:
		if doctype in FIELDS and name:
			out.setdefault(doctype, set()).add(name)
	return {doctype: sorted(names) for doctype, names in out.items()}


# -- The figures ---------------------------------------------------------------------------


def update(doctype, *jobs):
	settled_field, open_field, estimate_field = FIELDS[doctype]
	for job in {j for j in jobs if j}:
		# Its invoices and payments changed, whether or not it has cost rows.
		clear_job_cache(job)
		rows = frappe.get_all(
			"Cost Table",
			filters={"parent": job, "parenttype": "Operations", "parentfield": "cost_table"},
			fields=["name", "item", estimate_field, settled_field, open_field],
			order_by="idx asc",
		)
		if not rows:
			continue
		for row, values in _figures(doctype, job, rows):
			if any(flt(row[f], 2) != v for f, v in values.items()):
				frappe.db.set_value("Cost Table", row.name, values, update_modified=False)


def _figures(doctype, job, rows):
	"""[(cost row, {settled field: amount, open field: amount})]"""
	settled_field, open_field, estimate_field = FIELDS[doctype]
	settled = settled_by_row(doctype, job, rows)
	out = []
	for row in rows:
		amount = flt(settled.get(row.name), 2)
		out.append((row, {settled_field: amount, open_field: flt(flt(row.get(estimate_field)) - amount, 2)}))
	return out


def settled_by_row(doctype, job, rows):
	"""{cost row name: settled amount} over the job's submitted invoices."""
	return _by_row(doctype, {job: rows}, settled_share)


def billed_by_row(doctype, jobs):
	"""{cost row name: billed amount}, paid or not (H13). jobs: {job: its
	cost rows}, all read at once."""
	return _by_row(doctype, jobs, lambda invoice: 1)


def _by_row(doctype, jobs, share):
	invoices = {
		i.name: i
		for i in frappe.get_all(
			doctype,
			filters={"operations": ("in", list(jobs)), "docstatus": 1},
			fields=[
				"name",
				"operations",
				"company",
				"outstanding_amount",
				"party_account_currency",
				"conversion_rate",
				"base_grand_total",
				"base_rounded_total",
			],
		)
	}
	if not invoices:
		return {}
	lines = frappe.get_all(
		f"{doctype} Item",
		filters={"parent": ("in", list(invoices)), "parenttype": doctype},
		fields=["parent", "item_code", "cost_table", "base_net_amount"],
	)
	names = {job: {r.name for r in rows} for job, rows in jobs.items()}
	by_item = {}
	for job, rows in jobs.items():
		for r in rows:
			if r.item:
				by_item.setdefault((job, r.item), r.name)
	copies = _job_copies({line.cost_table for line in lines if line.cost_table} - set().union(*names.values()))

	out = {}
	for line in lines:
		invoice = invoices[line.parent]
		job = invoice.operations
		row = line.cost_table if line.cost_table in names[job] else copies.get(line.cost_table)
		if row not in names[job]:
			row = by_item.get((job, line.item_code))
		if row:
			out[row] = out.get(row, 0) + flt(line.base_net_amount) * share(invoice)
	return out


def _job_copies(source_rows):
	"""A bill made from a Transportation or Custom Clearance names that
	record's row, whose ref_id is the job's copy of it."""
	if not source_rows:
		return {}
	found = frappe.get_all("Cost Table", filters={"name": ("in", list(source_rows))}, fields=["name", "ref_id"])
	return {r.name: r.ref_id for r in found if r.ref_id}


def settled_share(invoice):
	"""How much of the invoice is settled, 0 to 1."""
	total = flt(invoice.base_rounded_total) or flt(invoice.base_grand_total)
	if not total:
		return 0
	currency = frappe.get_cached_value("Company", invoice.company, "default_currency")
	return min(max(1 - party_360.base_outstanding(invoice, currency) / total, 0), 1)


# -- Job reports -----------------------------------------------------------------------------


def report_rows(jobs):
	"""{job: its cost rows} with actual_cost / actual_income on each, for the
	job reports (H13). What the ledger holds beyond the rows (a charge outside
	the estimate, a journal entry) goes on a line of its own, so a job's lines
	add up to its figures in Estimation vs Actual."""
	from forwarding.estimation import get_actuals

	out = {job: [] for job in jobs}
	if not out:
		return out
	for row in frappe.get_all(
		"Cost Table",
		filters={"parent": ("in", list(out)), "parenttype": "Operations", "parentfield": "cost_table"},
		fields=["name", "parent", "item", "item_name", "account", "cost", "rate", "paid_amount", "received_amount"],
		order_by="idx asc",
	):
		out[row.pop("parent")].append(row)

	actuals = get_actuals(list(out), {})
	booked = {job: out[job] for job in out if job in actuals}
	cost = billed_by_row("Purchase Invoice", booked) if booked else {}
	income = billed_by_row("Sales Invoice", booked) if booked else {}
	# A Direct Payment's line goes on the job's first row for its item.
	for line in direct_payment_lines(list(booked)):
		row = next((r.name for r in booked[line.job] if line.item and r.item == line.item), None)
		if row:
			cost[row] = cost.get(row, 0) + flt(line.amount)
	for job, rows in out.items():
		for row in rows:
			row.actual_cost = flt(cost.get(row.name), 2)
			row.actual_income = flt(income.get(row.name), 2)
		actual = actuals.get(job) or {}
		other = {
			"actual_cost": flt(flt(actual.get("expense")) - sum(r.actual_cost for r in rows), 2),
			"actual_income": flt(flt(actual.get("income")) - sum(r.actual_income for r in rows), 2),
		}
		if any(other.values()):
			label = _("Other, not in the estimate")
			rows.append(frappe._dict(dict.fromkeys(REPORT_AMOUNTS, 0), item_name=label, account=label, **other))
	return out


def direct_payment_lines(jobs):
	"""The charge lines of submitted Direct Payments booked to the jobs, by
	their Project (a job's Project is named after it): [{job, item, amount}].
	A Direct Payment books them straight to expense through its own Journal
	Entry, with no Purchase Invoice, so they count once, beside the bills; a
	cancelled one counts no more."""
	jobs = [j for j in jobs or [] if j]
	if not jobs:
		return []
	dp = frappe.qb.DocType("Direct Payment")
	line = frappe.qb.DocType("Shipment Request Details")
	return (
		frappe.qb.from_(line)
		.join(dp)
		.on(dp.name == line.parent)
		.select(line.project.as_("job"), line.item, line.amount)
		.where(
			(line.parenttype == "Direct Payment")
			& (line.parentfield == "shipping_payment_request_details")
			& (dp.docstatus == 1)
			& line.project.isin(jobs)
		)
		.orderby(line.idx)
		.run(as_dict=True)
	)


def direct_payment_cost(jobs):
	"""{job: what its submitted Direct Payments paid}, jobs with none left out."""
	out = {}
	for line in direct_payment_lines(jobs):
		out[line.job] = flt(out.get(line.job, 0) + flt(line.amount), 2)
	return {job: amount for job, amount in out.items() if amount}


def internal_payment_cost(jobs):
	"""{job: what its paid Internal Payment Requests paid}, in the company
	currency. Only a request charged to an expense account is job cost (one
	charged to an advance or a liability is not); it counts while its Journal
	Entry stands."""
	jobs = [j for j in jobs or [] if j]
	if not jobs or not frappe.db.table_exists("Internal Payment Request"):
		return {}
	if not frappe.get_meta("Internal Payment Request").has_field("operations"):
		return {}
	ipr = frappe.qb.DocType("Internal Payment Request")
	acc = frappe.qb.DocType("Account")
	rows = (
		frappe.qb.from_(ipr)
		.join(acc)
		.on(acc.name == ipr.expense_account)
		.select(ipr.operations.as_("job"), ipr.base_amount)
		.where(
			(ipr.docstatus == 1)
			& (ipr.status == "Paid")
			& ipr.journal_entry.isnotnull()
			& (acc.root_type == "Expense")
			& ipr.operations.isin(jobs)
		)
		.run(as_dict=True)
	)
	out = {}
	for row in rows:
		out[row.job] = flt(out.get(row.job, 0) + flt(row.base_amount), 2)
	return {job: amount for job, amount in out.items() if amount}


def paid_out_cost(jobs):
	"""{job: cost paid straight out, with no Purchase Invoice}: Direct
	Payments and paid Internal Payment Requests."""
	out = dict(direct_payment_cost(jobs))
	for job, amount in internal_payment_cost(jobs).items():
		out[job] = flt(out.get(job, 0) + amount, 2)
	return out


def report_totals(rows):
	return {field: flt(sum(flt(row.get(field)) for row in rows), 2) for field in REPORT_AMOUNTS}


def with_profit(row):
	"""A report row with its estimated and actual profit."""
	if "cost" in row:
		row["estimated_pnl"] = flt(row["rate"]) - flt(row["cost"])
		row["pnl"] = flt(row["actual_income"]) - flt(row["actual_cost"])
	return row
