# Copyright (c) 2026, DVNKS Systems and contributors
"""Quote approval and validity (M-07, M-08).

A Quote is submittable: submitting it approves it and locks its prices
(Draft -> Submitted). Only a submitted quote whose validity has not passed
makes a job (`assert_can_make_job`, called by quote_to_job). Validity can still
be extended on a submitted quote (the field is allow_on_submit), which makes it
usable again. Validity is never before the quote date nor in the past when it
is set or changed, and no charge line is at 0 (Royal Eagle H15).

A charge line with no rate takes it from the selling price list; its VAT
follows the charge's Item Tax Template and the company's default sales tax
template, as the invoice will (Royal Eagle H2).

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
	fill_rates(doc)
	set_amounts(doc)
	check_validity_and_lines(doc)


def check_validity_and_lines(doc):
	"""A quote's Validity is not before its date nor in the past, checked when
	the quote is new or its Validity or Date changes (Royal Eagle H15), and no
	charge line is at zero rate or amount. Every problem in one message.

	An older draft whose validity has since passed still saves while nobody
	touches its dates; submitting it is refused by before_submit. Quotes
	brought in by Data Import or a patch (history) are not checked."""
	if frappe.flags.in_import or frappe.flags.in_patch or frappe.flags.in_migrate:
		return
	problems = []
	dates_changed = doc.is_new() or doc.has_value_changed("validity") or doc.has_value_changed("date")
	if doc.get("validity") and dates_changed:
		problems.extend(validity_problems(doc))
	for row in doc.get("items") or []:
		if not flt(row.get("rate")) or not flt(row.get("amount")):
			problems.append(
				_("Row {0}: {1} has a rate or amount of 0. Enter a rate or remove the line.").format(
					row.idx, frappe.bold(row.get("description") or row.get("item") or _("Charge"))
				)
			)
	if problems:
		frappe.throw("<br>".join(problems), title=_("Check the quote"))


def validity_problems(doc):
	validity = getdate(doc.validity)
	quote_date = getdate(doc.get("date") or nowdate())
	if validity < quote_date:
		return [
			_("Validity {0} is before the quote date {1}.").format(formatdate(validity), formatdate(quote_date))
		]
	if is_expired(validity):
		return [_("Validity {0} is in the past. Choose today or a later date.").format(formatdate(validity))]
	return []


def before_update_after_submit(doc, method=None):
	"""Validity stays editable on a submitted quote (to extend it); it cannot be
	moved into the past or before the quote date (H15)."""
	if doc.get("validity") and doc.has_value_changed("validity"):
		problems = validity_problems(doc)
		if problems:
			frappe.throw("<br>".join(problems), title=_("Check the quote"))


# Rates and VAT on the charge lines (Royal Eagle H2) ---------------------------


def _company(doc=None):
	import erpnext

	return (doc and doc.get("company")) or erpnext.get_default_company()


def selling_price_list(doc):
	"""The quote's selling price list: its own, the customer's default, else
	Selling Settings'. Only an enabled selling price list counts."""
	customer = doc.get("customer") if doc.get("quote_to") != PROSPECT else None
	for name in (
		doc.get("selling_price_list"),
		frappe.db.get_value("Customer", customer, "default_price_list") if customer else None,
		frappe.db.get_single_value("Selling Settings", "selling_price_list"),
	):
		if name and frappe.db.get_value("Price List", name, ["enabled", "selling"]) == (1, 1):
			return name
	return None


def item_price(item, price_list, customer=None, date=None, currency=None):
	"""The selling Item Price for `item` on `price_list` valid on `date`, as
	{"rate", "currency"}, or None. A customer's own price beats the general
	one, a price in `currency` beats another, the latest valid_from wins."""
	if not (item and price_list):
		return None
	date = getdate(date or nowdate())
	prices = frappe.get_all(
		"Item Price",
		filters={"item_code": item, "price_list": price_list, "selling": 1},
		fields=["price_list_rate", "currency", "customer", "valid_from", "valid_upto"],
	)
	prices = [
		p
		for p in prices
		if (not p.customer or p.customer == customer)
		and (not p.valid_from or getdate(p.valid_from) <= date)
		and (not p.valid_upto or getdate(p.valid_upto) >= date)
		and flt(p.price_list_rate) > 0
	]
	if not prices:
		return None
	prices.sort(
		key=lambda p: (
			bool(customer and p.customer == customer),
			bool(currency and p.currency == currency),
			getdate(p.valid_from) if p.valid_from else getdate("1900-01-01"),
		),
		reverse=True,
	)
	return frappe._dict(rate=flt(prices[0].price_list_rate), currency=prices[0].currency)


def fill_rates(doc):
	"""A line with a charge Item and no rate takes the Item Price from the
	quote's selling price list (H2). A rate already on the line is never
	replaced: rates are typed by hand where there is no price (ONE Freight)."""
	rows = [r for r in doc.get("items") or [] if r.get("item") and not flt(r.get("rate"))]
	if not rows:
		return
	price_list = selling_price_list(doc)
	if not price_list:
		return
	if doc.meta.has_field("selling_price_list") and not doc.get("selling_price_list"):
		doc.selling_price_list = price_list
	import erpnext

	company_currency = erpnext.get_default_currency()
	customer = doc.get("customer") if doc.get("quote_to") != PROSPECT else None
	for row in rows:
		price = item_price(row.item, price_list, customer, doc.get("date"), row.get("currency"))
		if not price:
			continue
		row.rate = price.rate
		if price.currency and price.currency != row.get("currency"):
			row.currency = price.currency
			row.ex_rate = 1 if price.currency == company_currency else _exchange_rate(
				price.currency, company_currency, doc.get("date")
			)


def _exchange_rate(from_currency, to_currency, date=None):
	from erpnext.setup.utils import get_exchange_rate

	return flt(get_exchange_rate(from_currency, to_currency, date or nowdate())) or 1


def _sales_tax_rates(company, tax_category=None):
	"""{account: rate} of the company's default Sales Taxes and Charges
	Template (its tax category's first), On Net Total rows only. None when the
	company has no default template."""
	filters = {"company": company, "disabled": 0}
	name = None
	if tax_category:
		name = frappe.db.get_value("Sales Taxes and Charges Template", {**filters, "tax_category": tax_category}, "name")
	name = name or frappe.db.get_value("Sales Taxes and Charges Template", {**filters, "is_default": 1}, "name")
	if not name:
		return None
	rows = frappe.get_all(
		"Sales Taxes and Charges",
		filters={"parent": name, "parenttype": "Sales Taxes and Charges Template", "charge_type": "On Net Total"},
		fields=["account_head", "rate"],
	)
	return {r.account_head: flt(r.rate) for r in rows}


def _item_tax_rates(item, company, tax_category=None, date=None):
	"""{account: rate} of the Item Tax Template the charge carries for this
	company (the Item's own, else its Item Group's): the tax category's row
	first, then one with no category, latest valid_from. None when it has none."""
	date = getdate(date or nowdate())
	item_group = frappe.db.get_value("Item", item, "item_group")
	for parenttype, parent in (("Item", item), ("Item Group", item_group)):
		if not parent:
			continue
		rows = frappe.get_all(
			"Item Tax",
			filters={"parent": parent, "parenttype": parenttype},
			fields=["item_tax_template", "tax_category", "valid_from", "idx"],
			order_by="idx asc",
		)
		rows = [
			r
			for r in rows
			if r.item_tax_template
			and (not r.valid_from or getdate(r.valid_from) <= date)
			and (r.tax_category or None) in (tax_category or None, None)
			and frappe.db.get_value("Item Tax Template", r.item_tax_template, "company") == company
		]
		if not rows:
			continue
		rows.sort(
			key=lambda r: (
				bool(tax_category and r.tax_category == tax_category),
				getdate(r.valid_from) if r.valid_from else getdate("1900-01-01"),
				-r.idx,
			),
			reverse=True,
		)
		details = frappe.get_all(
			"Item Tax Template Detail", filters={"parent": rows[0].item_tax_template}, fields=["tax_type", "tax_rate"]
		)
		return {d.tax_type: flt(d.tax_rate) for d in details}
	return None


def line_vat_rate(item, company, tax_category=None, date=None):
	"""The VAT % a charge line carries, worked out as ERPNext does on the
	invoice: the company's default sales tax rates, each account overridden
	by the charge's Item Tax Template. None when neither exists, so the line's
	own VAT tick decides."""
	if not (item and company):
		return None
	default = _sales_tax_rates(company, tax_category)
	by_item = _item_tax_rates(item, company, tax_category, date)
	if default is None and by_item is None:
		return None
	if default is None:
		return flt(sum(by_item.values()))
	by_item = by_item or {}
	return flt(sum(by_item.get(account, rate) for account, rate in default.items()))


@frappe.whitelist()
def line_defaults(item, customer=None, price_list=None, currency=None, date=None):
	"""For the quote form when a charge is picked: the price list rate (None
	without an Item Price) and the VAT % the line will carry."""
	frappe.has_permission("Quote", "read", throw=True)
	doc = frappe._dict(customer=customer, quote_to="Customer", selling_price_list=price_list, date=date or nowdate())
	price_list = selling_price_list(doc)
	price = item_price(item, price_list, customer, doc.date, currency)
	tax_category = frappe.db.get_value("Customer", customer, "tax_category") if customer else None
	return {
		"price_list": price_list,
		"rate": price.rate if price else None,
		"currency": price.currency if price else None,
		"vat_rate": line_vat_rate(item, _company(), tax_category, doc.date),
	}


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

	from forwarding.line_currency import lookup_rate

	company_currency = erpnext.get_default_currency()
	missing = []
	company = _company(doc)
	customer = doc.get("customer") if doc.get("quote_to") != PROSPECT else None
	tax_category = frappe.db.get_value("Customer", customer, "tax_category") if customer else None
	vat_rates = {}
	has_vat_rate = frappe.get_meta("Quote Item").has_field("vat_rate")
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
		if not row.get("currency") or row.currency == company_currency:
			row.ex_rate = 1
		elif not flt(row.get("ex_rate")):
			# A foreign line with no rate was counted at 1 (a USD 100 line
			# added SAR 100). Take the day's rate from Currency Exchange (S20).
			row.ex_rate = lookup_rate(row.currency, company_currency, doc.get("date")) or 0
			if not row.ex_rate:
				missing.append((row.idx, row.currency))
				continue
		ex = flt(row.ex_rate)
		row.amount = flt(flt(row.units) * flt(row.rate) * ex, 2)
		# VAT follows the charge's tax template and the company default (H2);
		# the line's own tick only where neither says anything.
		# A free-text line with no charge Item keeps its tick.
		if row.get("item") and row.item not in vat_rates:
			vat_rates[row.item] = line_vat_rate(row.item, company, tax_category, doc.get("date"))
		rate = vat_rates.get(row.item) if row.get("item") else None
		if rate is None:
			rate = VAT_RATE * 100 if row.get("has_vat") else 0
		else:
			row.has_vat = 1 if rate else 0
		if has_vat_rate:
			row.vat_rate = rate
		row.vat = flt(row.amount * rate / 100, 2)
		row.cost_amount = flt(flt(row.units) * flt(row.get("est_cost")) * ex, 2)
		sub_total += row.amount
		total_vat += row.vat
	if missing:
		frappe.throw(
			"<br>".join(
				_("Row {0}: no exchange rate from {1} to {2}. Enter its Ex Rate, or add a Currency Exchange record.").format(
					idx, frappe.bold(currency), frappe.bold(company_currency)
				)
				for idx, currency in missing
			),
			title=_("Exchange rate needed"),
		)
	doc.sub_total = flt(sub_total, 2)
	doc.total_vat = flt(total_vat, 2)
	doc.total = flt(sub_total + total_vat, 2)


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
