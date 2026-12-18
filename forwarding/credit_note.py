# Copyright (c) 2026, DVNKS Systems and contributors
"""Credit notes against a submitted Sales Invoice (Addendum A-11), and debit
notes against a submitted Purchase Invoice.

A credit note is ERPNext's return invoice (is_return, return_against), so
ZATCA, the ledger and the original invoice's outstanding amount treat it as
one. It keeps the original's customer, job and items; a partial credit scales
every row's rate down to the amount asked for, at the same (negative) qty —
charge items are counted in whole Nos, so a fraction of a row cannot be
returned by quantity.

ERPNext caps what can be returned by quantity, so once a credit note exists
for an invoice every row's quantity is spent: a second partial one is refused
here with that explanation rather than by ERPNext's quantity message.
"""

import frappe
from frappe import _
from frappe.utils import flt

REASON_FIELD = "custom_return_reason"  # ksa_compliance's Return/Debit Reason
TOLERANCE = 0.01


def credited_total(invoice, exclude=None):
	"""What the credit notes not cancelled against the invoice credit, as a
	positive amount."""
	filters = {"return_against": invoice, "is_return": 1, "docstatus": ["<", 2]}
	if exclude:
		filters["name"] = ["!=", exclude]
	return abs(flt(sum(frappe.get_all("Sales Invoice", filters=filters, pluck="grand_total"))))


@frappe.whitelist()
def make_credit_note(source_name, reason, amount=None):
	"""A draft credit note against source_name for amount (incl. VAT), else
	for what is still owed on it (default_amount). Returns the draft's name;
	it is submitted from its form like any invoice."""
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

	source, reason, amount = _checked("Sales Invoice", source_name, reason, amount, _("credit note"))
	note = _scaled(make_sales_return(source.name), source, amount)
	note.set(REASON_FIELD, reason)
	note.insert()
	return note.name


@frappe.whitelist()
def make_debit_note(source_name, reason, amount=None):
	"""The same for a supplier's bill: a draft debit note against a submitted
	Purchase Invoice. The reason goes in its Remarks; a bill has no field for
	it."""
	from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note as make_return

	source, reason, amount = _checked("Purchase Invoice", source_name, reason, amount, _("debit note"))
	note = _scaled(make_return(source.name), source, amount)
	note.remarks = reason
	note.insert()
	return note.name


def _checked(doctype, source_name, reason, amount, label):
	"""(source, reason, amount) once a return can be made from the source."""
	source = frappe.get_doc(doctype, source_name)
	source.check_permission("read")
	frappe.has_permission(doctype, "create", throw=True)

	if source.docstatus != 1 or source.get("is_return"):
		frappe.throw(
			_("A {0} can only be made from a submitted invoice.").format(label), title=_("Not a submitted invoice")
		)
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Enter the reason for the {0}.").format(label), title=_("Reason missing"))

	existing = frappe.get_all(
		doctype,
		filters={"return_against": source.name, "is_return": 1, "docstatus": ["<", 2]},
		pluck="name",
	)
	if existing:
		frappe.throw(
			_(
				"{0} already has {1} {2}. Cancel it and make one for the combined amount, as an invoice's items can be returned once."
			).format(frappe.bold(source.name), label, ", ".join(frappe.bold(n) for n in existing)),
			title=_("Already returned"),
		)

	total = flt(source.grand_total)
	amount = flt(amount) or default_amount(source)
	if amount <= 0 or amount > total + TOLERANCE:
		frappe.throw(
			_("The {0} can be up to {1}, the invoice's total.").format(
				label, frappe.bold(frappe.utils.fmt_money(total, currency=source.currency))
			),
			title=_("Amount too high"),
		)
	return source, reason, amount


def default_amount(source):
	"""What a note left without an amount is for: the whole invoice, or, once
	part of it is paid, only what is still owed. A fully paid invoice is
	returned whole; the note's amount is then refunded or allocated."""
	total = flt(source.grand_total)
	outstanding = flt(source.outstanding_amount)
	return outstanding if TOLERANCE < outstanding < total - TOLERANCE else total


def _scaled(note, source, amount):
	"""The return with every row's rate brought down to the amount asked for."""
	total = flt(source.grand_total)
	if amount < total - TOLERANCE:
		factor = amount / total
		for row in note.items:
			rate = flt(row.rate * factor, row.precision("rate"))
			row.rate = rate
			row.price_list_rate = rate
			row.discount_percentage = 0
			row.discount_amount = 0
		# Totals now, not on save: ERPNext decides whose balance the note
		# reduces from its total before it works the totals out again, so a
		# part note against a part-paid invoice was kept apart from it.
		note.calculate_taxes_and_totals()
	# An invoice still owed is reduced by the return; one already paid leaves
	# the amount on the note, to refund or allocate (ERPNext's default).
	if note.meta.has_field("update_outstanding_for_self"):
		note.update_outstanding_for_self = 0 if flt(source.outstanding_amount) >= amount - TOLERANCE else 1
	return note


def validate(doc, method=None):
	"""A credit note says why, and together with the others never credits
	more than the invoice it returns against."""
	if not doc.get("is_return") or not doc.get("return_against") or frappe.flags.in_migrate:
		return
	if doc.meta.has_field(REASON_FIELD) and not (doc.get(REASON_FIELD) or "").strip():
		frappe.throw(_("Enter the reason for the credit note."), title=_("Reason missing"))
	original = flt(frappe.db.get_value("Sales Invoice", doc.return_against, "grand_total"))
	credited = credited_total(doc.return_against, exclude=None if doc.is_new() else doc.name) + abs(flt(doc.grand_total))
	if original and credited > original + TOLERANCE:
		frappe.throw(
			_("Credit notes against {0} would credit {1}, more than its total of {2}.").format(
				frappe.bold(doc.return_against),
				frappe.utils.fmt_money(credited, currency=doc.currency),
				frappe.utils.fmt_money(original, currency=doc.currency),
			),
			title=_("Credit too high"),
		)
