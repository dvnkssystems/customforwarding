# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""A blocked customer takes no new work, and the credit limit holds (H12).

Is Blocked and the Freight credit limit (credit_limit_flcs) were only shown on
the Customer. Wired up as doc_events, so they hold on every path that saves a
job or an invoice -- the app, the desk, imports and the make_* mappers.

Blocked: no new job or invoice, and no draft of either is submitted. Records
already submitted go on as before, and a credit note is always allowed.

Credit limit: a job over it is saved with a warning; an invoice over it is
submitted only by an approver, and a comment on the invoice says so. Credit
used is the figure the Customer page shows. Where ERPNext's own Customer Credit
Limit row is set, ERPNext applies that one on submit and this stays out of it.
"""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from forwarding import party_360

APPROVER_ROLES = ("Freight Manager", "Freight Admin", "Accounts Manager", "System Manager")


def _skip():
	return frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_patch


# -- Blocked customer ----------------------------------------------------------------


def validate_blocked(doc, method=None):
	"""validate: a new record, or one moved to another customer."""
	if doc.is_new() or doc.has_value_changed("customer"):
		refuse_blocked(doc)


def refuse_blocked(doc, method=None):
	if _skip() or not doc.get("customer") or doc.get("is_return"):
		return
	if not frappe.db.get_value("Customer", doc.customer, "is_blocked"):
		return
	what = _("job") if doc.doctype == "Operations" else _("invoice")
	frappe.throw(
		_("Customer {0} is blocked, so this {1} cannot be saved or submitted. Untick Is Blocked on the customer first.").format(
			frappe.bold(doc.customer), what
		),
		title=_("Customer is blocked"),
	)


# -- Credit limit --------------------------------------------------------------------


def credit_used(customer, company):
	"""Owed on the customer's submitted invoices, in company currency."""
	currency = frappe.get_cached_value("Company", company, "default_currency")
	rows = frappe.get_all(
		"Sales Invoice",
		filters={"customer": customer, "company": company, "docstatus": 1},
		fields=["outstanding_amount", "party_account_currency", "conversion_rate"],
	)
	return sum(party_360.base_outstanding(r, currency) for r in rows)


def over_limit(customer, company, amount):
	"""{limit, used, total} when `amount` more takes the customer over the
	Freight credit limit, else None."""
	if not customer or not company:
		return None
	if frappe.db.get_value(
		"Customer Credit Limit", {"parent": customer, "parenttype": "Customer", "company": company}, "credit_limit"
	):
		return None
	limit = flt(frappe.db.get_value("Customer", customer, "credit_limit_flcs"), 2)
	if limit <= 0:
		return None
	used = credit_used(customer, company)
	total = flt(used + flt(amount), 2)
	return {"limit": limit, "used": flt(used, 2), "total": total} if total > limit else None


def invoice_over_limit(doc):
	"""over_limit for an invoice about to be submitted, or None."""
	if doc.get("is_return"):
		return None
	currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	return over_limit(doc.customer, doc.company, party_360.base_outstanding(doc, currency))


def over_limit_message(doc, over):
	currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	# The code, not the symbol: the Arabic riyal sign reorders an English line.
	return _("{0} would owe {1} {2}, over the credit limit of {1} {3}.").format(
		doc.get("customer_name") or doc.customer, currency, fmt_money(over["total"], 2), fmt_money(over["limit"], 2)
	)


def can_approve(user=None):
	return bool(set(APPROVER_ROLES) & set(frappe.get_roles(user)))


def warn_job_over_limit(doc, method=None):
	"""A new job, or one being submitted, whose estimate takes the customer over."""
	if _skip() or not (doc.is_new() or doc.get("_action") == "submit"):
		return
	over = over_limit(doc.customer, doc.company, sum(flt(r.rate) for r in doc.get("cost_table") or []))
	if over:
		frappe.msgprint(
			_("{0} A manager has to submit the invoice.").format(over_limit_message(doc, over)),
			title=_("Over the credit limit"),
			indicator="orange",
		)


def check_invoice_limit(doc, method=None):
	"""before_submit, so a refused invoice never reaches ZATCA."""
	if _skip():
		return
	over = invoice_over_limit(doc)
	if not over:
		return
	message = over_limit_message(doc, over)
	if not can_approve():
		frappe.throw(
			_("{0} Ask a manager to submit this invoice, or record a payment first.").format(message),
			title=_("Over the credit limit"),
		)
	doc.add_comment("Info", _("approved this invoice over the credit limit. {0}").format(message))


def approvals_needed(names):
	"""[{name, message}]: the draft invoices among `names` the user can read and
	would be approving over the credit limit by submitting them."""
	if not names or not can_approve():
		return []
	found = []
	for name in frappe.get_list("Sales Invoice", filters={"name": ("in", names), "docstatus": 0}, pluck="name", limit=0):
		doc = frappe.get_doc("Sales Invoice", name)
		over = invoice_over_limit(doc)
		if over:
			found.append({"name": name, "message": over_limit_message(doc, over)})
	return sorted(found, key=lambda row: names.index(row["name"]))
