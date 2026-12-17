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
	"""Operations before_insert: a job duplicated from another has been paid
	nothing yet."""
	for row in doc.get("cost_table") or []:
		for settled_field, open_field, estimate_field in FIELDS.values():
			if flt(row.get(settled_field)):
				row.update({settled_field: 0, open_field: flt(row.get(estimate_field))})


def _update_invoices(settled):
	for doctype, names in settled.items():
		filters = {"name": ("in", names), "operations": ("is", "set")}
		jobs = frappe.get_all(doctype, filters=filters, pluck="operations")
		update(doctype, *jobs)


def payment_project(doc, method=None):
	"""before_validate: a payment for one job's invoices carries its Project,
	so the job lists it. One left empty only."""
	if doc.get("project") or not doc.meta.has_field("project"):
		return
	projects = set()
	for doctype, names in _settled(doc).items():
		projects.update(frappe.get_all(doctype, filters={"name": ("in", names)}, pluck="project"))
	if len(projects) == 1:
		doc.project = projects.pop()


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
		rows = frappe.get_all(
			"Cost Table",
			filters={"parent": job, "parenttype": "Operations", "parentfield": "cost_table"},
			fields=["name", "item", estimate_field, settled_field, open_field],
			order_by="idx asc",
		)
		if not rows:
			continue
		settled = settled_by_row(doctype, job, rows)
		for row in rows:
			amount = flt(settled.get(row.name), 2)
			values = {settled_field: amount, open_field: flt(flt(row[estimate_field]) - amount, 2)}
			if any(flt(row[f], 2) != v for f, v in values.items()):
				frappe.db.set_value("Cost Table", row.name, values, update_modified=False)
		clear_job_cache(job)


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


def report_totals(rows):
	return {field: flt(sum(flt(row.get(field)) for row in rows), 2) for field in REPORT_AMOUNTS}


def with_profit(row):
	"""A report row with its estimated and actual profit."""
	if "cost" in row:
		row["estimated_pnl"] = flt(row["rate"]) - flt(row["cost"])
		row["pnl"] = flt(row["actual_income"]) - flt(row["actual_cost"])
	return row
