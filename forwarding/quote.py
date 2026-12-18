# Copyright (c) 2026, DVNKS Systems and contributors
"""Quote approval and validity (M-07, M-08).

A Quote is submittable: submitting it approves it and locks its prices
(Draft -> Submitted). Only a submitted quote whose validity has not passed
makes a job (`assert_can_make_job`, called by quote_to_job). Validity can still
be extended on a submitted quote (the field is allow_on_submit), which makes it
usable again.

`Quote` is a custom DocType with no controller class, so these run as
doc_events (hooks.py).
"""

import frappe
from frappe import _
from frappe.utils import flt, formatdate, getdate, nowdate

STATUS_BY_DOCSTATUS = {0: "Draft", 1: "Submitted", 2: "Cancelled"}


def is_expired(validity, today=None):
	"""True once the validity date is before today (the site's day, Asia/Riyadh).
	A quote with no validity never expires."""
	return bool(validity) and getdate(validity) < getdate(today or nowdate())


PROSPECT = "Prospect"


VAT_RATE = 0.15


def validate(doc, method=None):
	set_status(doc)
	set_party(doc)
	set_mode(doc)
	set_amounts(doc)
	check_draft(doc)


def set_mode(doc):
	"""mode_of_shipment (the job's Mode Of Shipment list) and the older
	upper-case `mode` say the same thing (R3-45). mode_of_shipment wins when
	both are set; "SEA-FCL" style variants count as their base mode."""
	from forwarding.quote_to_job import MODES

	by_master = {v.lower(): k for k, v in MODES.items()}
	chosen = (doc.get("mode_of_shipment") or "").strip()
	if chosen:
		base = chosen.split("-")[0].strip().lower()
		doc.mode = by_master.get(base, doc.get("mode"))
	elif doc.get("mode"):
		master = MODES.get(doc.mode.strip().upper())
		if master and frappe.db.exists("Mode Of Shipment", master):
			doc.mode_of_shipment = master
	# A sea quote names a Shipping Line, an air quote an Airline; never both (R3-46).
	if doc.get("mode") == "SEA":
		doc.air_line = None
	elif doc.get("mode") == "AIR":
		doc.shipping_line = None


def set_amounts(doc):
	"""Row and quote totals, on the server so every form gets the same
	figures (R3-44; the desk script and the app did this on their own).

	Rate and Est. Cost are per unit in the row's currency; Amount, VAT and
	Est. Cost Amount are in company currency (x Ex Rate, 1 for company
	currency). A row's Qty defaults to 1. Description defaults to the Item's
	name. Est. Cost is internal: print_hide on the row, never on the print."""
	import erpnext

	company_currency = erpnext.get_default_currency()
	names = {}
	items = {r.item for r in doc.get("items") or [] if r.get("item")}
	if items:
		names = dict(frappe.get_all("Item", filters={"name": ["in", list(items)]}, fields=["name", "item_name"], as_list=True))
	sub_total = total_vat = 0.0
	for row in doc.get("items") or []:
		if row.get("item") and not (row.get("description") or "").strip():
			row.description = names.get(row.item) or row.item
		if not flt(row.get("units")):
			row.units = 1
		if not row.get("currency") or row.currency == company_currency or not flt(row.get("ex_rate")):
			row.ex_rate = 1
		ex = flt(row.ex_rate)
		row.amount = flt(flt(row.units) * flt(row.rate) * ex, 2)
		row.vat = flt(row.amount * VAT_RATE, 2) if row.get("has_vat") else 0
		row.cost_amount = flt(flt(row.units) * flt(row.get("est_cost")) * ex, 2)
		sub_total += row.amount
		total_vat += row.vat
	doc.sub_total = flt(sub_total, 2)
	doc.total_vat = flt(total_vat, 2)
	doc.total = flt(sub_total + total_vat, 2)


def check_draft(doc):
	"""A draft is saved only with a validity that has not passed and with
	charge lines that each have an Item and an amount (Simran, H15: QT260051
	was valid until a date already gone with a SAR 0 line; QT260050 had a line
	with no Item). Every problem is listed in one message.

	Only drafts being saved: a submitted quote's validity is extended through
	update-after-submit, which does not come here, and old quotes are still
	read and printed as they are. Submitting has its own, stricter checks
	(before_submit). A duplicate keeps its lines (doc.flags.keep_charge_lines)
	so they are fixed on its first edit rather than refused when made.
	"""
	if doc.docstatus != 0 or frappe.flags.in_import or frappe.flags.in_patch or frappe.flags.in_migrate:
		return
	problems = []
	if doc.get("validity"):
		quote_day = getdate(doc.get("date") or nowdate())
		if getdate(doc.validity) < quote_day:
			problems.append(
				_("Valid until ({0}) is before the quote date ({1}). Choose a later date.").format(
					formatdate(doc.validity), formatdate(quote_day)
				)
			)
		elif is_expired(doc.validity):
			problems.append(
				_("Valid until ({0}) has already passed. Choose today or a later date.").format(
					formatdate(doc.validity)
				)
			)
	if not doc.flags.keep_charge_lines:
		for i, row in enumerate(doc.get("items") or [], 1):
			line = row.get("idx") or i
			if not row.get("item"):
				problems.append(_("Charge line {0}: choose an Item, or remove the line.").format(line))
			elif not flt(row.get("amount")):
				problems.append(
					_("Charge line {0} ({1}): the amount is 0. Enter a rate, or remove the line.").format(
						line, row.get("description") or row.item
					)
				)
	if problems:
		frappe.throw("<br>".join(problems), title=_("Quote cannot be saved"))


def set_status(doc, method=None):
	doc.status = STATUS_BY_DOCSTATUS.get(doc.docstatus, "Draft")


def converted_customer(lead):
	"""The Customer a Lead was converted to (Customer.lead_name), if any."""
	return frappe.db.get_value("Customer", {"lead_name": lead, "disabled": 0}, "name") if lead else None


def set_party(doc):
	"""Who the quote is for (R3-43): a Customer, or a prospect (a Lead) not
	yet converted. Exactly one of the two is kept; party_name is the name
	shown in lists and on the print."""
	if doc.get("quote_to") == PROSPECT:
		if not doc.get("lead"):
			frappe.throw(_("Value missing for {0}: {1}").format(_("Quote"), _("Lead")), frappe.MandatoryError)
		doc.customer = None
		lead = frappe.db.get_value("Lead", doc.lead, ["company_name", "lead_name"], as_dict=True) or {}
		doc.party_name = lead.get("company_name") or lead.get("lead_name") or doc.lead
		return
	doc.quote_to = "Customer"
	if not doc.get("customer"):
		frappe.throw(_("Value missing for {0}: {1}").format(_("Quote"), _("Customer")), frappe.MandatoryError)
	doc.lead = None
	doc.party_name = frappe.db.get_value("Customer", doc.customer, "customer_name") or doc.customer


def job_customer(quote):
	"""The Customer a job made from the quote bills: the quote's Customer, or
	the customer its prospect was converted to. Throws for a prospect not
	converted yet."""
	if quote.get("quote_to") != PROSPECT:
		return quote.get("customer")
	customer = converted_customer(quote.get("lead"))
	if not customer:
		name = quote.get("party_name") or quote.get("lead")
		frappe.throw(
			_("Convert {0} to a customer first, then create the job.").format(frappe.bold(name)),
			title=_("Lead not a customer yet"),
		)
	return customer


def before_submit(doc, method=None):
	"""Approving locks the prices, so the quote must be complete (R3-47):
	a Validity that has not passed, a total above zero, and every row with an
	Item and a Rate. Every problem is listed in one message."""
	problems = []
	if not doc.get("validity"):
		problems.append(_("Value missing for {0}: {1}").format(_("Quote"), _("Validity")))
	elif is_expired(doc.validity):
		problems.append(
			_("Quote {0} expired on {1}. Extend its validity before submitting it.").format(
				doc.name, formatdate(doc.validity)
			)
		)
	rows = doc.get("items") or []
	if not rows:
		problems.append(_("Add at least one charge row."))
	no_rate = [str(r.idx) for r in rows if flt(r.get("rate")) <= 0]
	if no_rate:
		problems.append(_("Rate is missing on row {0}.").format(", ".join(no_rate)))
	no_item = [str(r.idx) for r in rows if not r.get("item")]
	if no_item:
		problems.append(_("Item is missing on row {0}.").format(", ".join(no_item)))
	if rows and flt(doc.get("total")) <= 0:
		problems.append(_("The total is 0."))
	if problems:
		frappe.throw(
			"<br>".join(problems),
			title=_("Quote {0} cannot be submitted yet").format(doc.name),
		)
	doc.status = "Submitted"


def before_cancel(doc, method=None):
	doc.status = "Cancelled"


def assert_can_make_job(quote_name):
	"""Throw unless the quote is submitted and still valid."""
	quote = frappe.db.get_value("Quote", quote_name, ["name", "docstatus", "validity"], as_dict=True)
	if not quote:
		frappe.throw(_("Quote {0} not found").format(quote_name), frappe.DoesNotExistError)
	if quote.docstatus != 1:
		frappe.throw(
			_("Quote {0} is not submitted. Submit the quote before creating a job from it.").format(quote.name)
			if quote.docstatus == 0
			else _("Quote {0} is cancelled. Amend it to create a job.").format(quote.name),
			title=_("Quote not approved"),
		)
	if is_expired(quote.validity):
		frappe.throw(
			_("Quote {0} expired on {1}. Extend its validity before creating a job from it.").format(
				quote.name, formatdate(quote.validity)
			),
			title=_("Quote expired"),
		)


@frappe.whitelist()
def make_quote_from_lead(source_name, target_doc=None):
	"""Lead > Create > Quotation opens the app's own Quote, not ERPNext's
	Quotation (Simran, R4). A new, unsaved quote for the lead as a prospect, or
	for its customer once the lead was converted. Replaces ERPNext's
	make_quotation through override_whitelisted_methods, so the desk and the
	app both get it."""
	lead = frappe.get_doc("Lead", source_name)
	lead.check_permission("read")
	frappe.has_permission("Quote", "create", throw=True)
	# ERPNext's validate_lead_is_enabled is not in every v16 release (16.31
	# lacks it), so the same check is made here.
	if lead.get("disabled"):
		frappe.throw(_("Lead {0} is disabled. Enable it to create a new {1}.").format(lead.name, _("Quote")))
	quote = frappe.new_doc("Quote")
	quote.date = nowdate()
	customer = converted_customer(lead.name)
	if customer:
		quote.quote_to = "Customer"
		quote.customer = customer
		quote.party_name = frappe.db.get_value("Customer", customer, "customer_name") or customer
	else:
		quote.quote_to = PROSPECT
		quote.lead = lead.name
		quote.party_name = lead.company_name or lead.lead_name or lead.name
	return quote


def _quote_for_customer(quote, customer):
	quote.quote_to = "Customer"
	quote.customer = customer
	quote.lead = None
	quote.party_name = frappe.db.get_value("Customer", customer, "customer_name") or customer


def _quote_for_lead(quote, lead):
	"""The lead's customer once it was converted, else the lead as a prospect."""
	customer = converted_customer(lead)
	if customer:
		_quote_for_customer(quote, customer)
		return
	values = frappe.db.get_value("Lead", lead, ["company_name", "lead_name"], as_dict=True) or {}
	quote.quote_to = PROSPECT
	quote.lead = lead
	quote.customer = None
	quote.party_name = values.get("company_name") or values.get("lead_name") or lead


def _prospect_party(prospect):
	"""(customer, lead) for an ERPNext Prospect: the customer made from it,
	else its first lead."""
	customer = frappe.db.get_value("Customer", {"prospect_name": prospect, "disabled": 0}, "name")
	if customer:
		return customer, None
	lead = frappe.db.get_value(
		"Prospect Lead", {"parent": prospect, "parenttype": "Prospect"}, "lead", order_by="idx asc"
	)
	return None, lead


@frappe.whitelist()
def make_quote_from_opportunity(source_name, target_doc=None):
	"""Opportunity > Create > Quote (H14): the app's own Quote for the
	opportunity's party, as Lead > Create > Quotation makes one. For a
	Customer, that customer; for a Lead, its customer once converted, else the
	lead as a prospect; for an ERPNext Prospect, the customer made from it,
	else its first lead. Quote has no Company field, so the company is not
	carried (it is set where a Quote has one).

	Replaces ERPNext's Opportunity make_quotation through
	override_whitelisted_methods, so the desk's Create > Quotation makes it
	too. A call that merges into a document already open (ERPNext
	Quotation's Get Items From > Opportunity passes target_doc) still gets
	ERPNext's own Quotation."""
	if target_doc:
		from erpnext.crm.doctype.opportunity.opportunity import make_quotation

		return make_quotation(source_name, target_doc)

	opportunity = frappe.get_doc("Opportunity", source_name)
	opportunity.check_permission("read")
	frappe.has_permission("Quote", "create", throw=True)

	quote = frappe.new_doc("Quote")
	quote.date = nowdate()
	party_type, party = opportunity.get("opportunity_from"), opportunity.get("party_name")
	if party_type == "Customer" and party:
		_quote_for_customer(quote, party)
	elif party_type == "Lead" and party:
		if frappe.db.get_value("Lead", party, "disabled"):
			frappe.throw(_("Lead {0} is disabled. Enable it to create a new {1}.").format(party, _("Quote")))
		_quote_for_lead(quote, party)
	elif party_type == PROSPECT and party:
		customer, lead = _prospect_party(party)
		if customer:
			_quote_for_customer(quote, customer)
		elif lead:
			_quote_for_lead(quote, lead)
		else:
			frappe.throw(
				_("Prospect {0} has no lead or customer yet. Add a lead to it, or convert it to a customer, then create the quote.").format(
					frappe.bold(party)
				),
				title=_("No party for the quote"),
			)
	else:
		frappe.throw(
			_("Opportunity {0} has no customer or lead. Set Opportunity From and Party first.").format(
				frappe.bold(opportunity.name)
			),
			title=_("No party for the quote"),
		)
	if quote.meta.has_field("company") and opportunity.get("company"):
		quote.company = opportunity.company
	if quote.meta.has_field("opportunity"):
		quote.opportunity = opportunity.name
	return quote
