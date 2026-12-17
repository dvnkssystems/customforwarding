# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""A blocked customer takes no new work, and the credit limit holds (H12).

Is Blocked and the Freight credit limit (credit_limit_flcs) were only shown on
the Customer. Wired up as doc_events, so they hold on every path that saves a
quote, a job or an invoice -- the app, the desk, imports and the make_* mappers.

Blocked: no new quote, job or invoice, and no draft of one is submitted. Records
already submitted go on as before, and a credit note is always allowed. A quote
to a prospect has no Customer yet; the job made from it is checked.

Credit limit: a quote or job over it is saved with a warning; an invoice over it
is submitted only by an approver, and a comment on the invoice says so. Credit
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
	frappe.throw(blocked_message(doc.doctype, frappe.bold(doc.customer)), title=_("Customer is blocked"))


def blocked_message(doctype, customer):
	what = {"Operations": _("job"), "Quote": _("quote")}.get(doctype, _("invoice"))
	return _("Customer {0} is blocked: a new {1} cannot be saved and a draft cannot be submitted. Untick Is Blocked on the customer first.").format(
		customer, what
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


def estimated(doc):
	"""What a quote or job expects to bill, in company currency. A quote's total
	has its VAT; a job's estimate has none."""
	if doc.doctype == "Quote":
		return flt(doc.get("total"), 2)
	return flt(sum(flt(r.rate) for r in doc.get("cost_table") or []), 2)


def estimate_warning(customer, company, amount):
	"""The warning for a quote or job of `amount` that takes the customer over,
	or None. A quote has no company of its own: the default one is used."""
	company = company or party_360.default_company()
	over = over_limit(customer, company, amount)
	if not over:
		return None
	name = frappe.db.get_value("Customer", customer, "customer_name")
	party = frappe._dict(customer=customer, customer_name=name, company=company)
	return _("{0} A manager has to submit the invoice.").format(over_limit_message(party, over))


def warn_over_limit(doc, method=None):
	"""validate on a quote or job: when it is new, being submitted, or a draft
	whose customer or value changed. Other edits do not repeat the warning."""
	if _skip():
		return
	before = doc.get_doc_before_save()
	if before and doc.get("_action") != "submit" and (before.get("customer"), estimated(before)) == (doc.customer, estimated(doc)):
		return
	message = estimate_warning(doc.get("customer"), doc.get("company"), estimated(doc))
	if message:
		frappe.msgprint(message, title=_("Over the credit limit"), indicator="orange")


@frappe.whitelist()
def credit_notice(doctype, customer, company=None, amount=0):
	"""What saving would say, for a form still being filled in:
	{blocked: message | None, over_limit: message | None}. `amount` is the
	quote's or job's value in company currency; an invoice is only checked for
	a blocked customer, its limit is asked about on submit (submit_notice)."""
	if doctype not in ("Quote", "Operations", "Sales Invoice"):
		frappe.throw(_("Not available for {0}").format(doctype))
	frappe.has_permission("Customer", "read", customer, throw=True)
	if company and company != party_360.default_company():
		frappe.has_permission("Company", "read", company, throw=True)
	blocked = frappe.db.get_value("Customer", customer, "is_blocked")
	return {
		"blocked": blocked_message(doctype, customer) if blocked else None,
		"over_limit": None if blocked or doctype == "Sales Invoice" else estimate_warning(customer, company, flt(amount)),
	}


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
