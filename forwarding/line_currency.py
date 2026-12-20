# Copyright (c) 2026, DVNKS Systems and contributors
"""A currency on every estimate line (Cost Table).

Both clients asked for it (S20): each estimate row, on a job, a Transportation
or a Custom Clearance, can be priced in any currency, SAR or another, whatever
the rest of the estimate is in.

Each row carries:

* `currency` and `exchange_rate`: the line's currency and how much company
  currency one unit of it is worth (1 for company currency);
* `rate_in_currency` / `cost_in_currency`: Est. Selling / Est. Cost in the
  line's currency, as agreed with the customer or supplier;
* `rate` / `cost`: the same two in company currency (SAR). These are what every
  total, margin, report, credit check and bill reads, as before. They are
  always worked out from the line figures here, on the server.

Before this, a row's line figures were in the job's currency (job_currency,
PR #79). That is the case where the row's currency is the job's: a row with no
currency of its own takes the job's, at the job's rate, so nothing about an
existing job changes.

The functions at the top are pure (plain values in, plain values out) so the
arithmetic is tested without a database (tests/test_line_currency.py).
"""

import frappe
from frappe import _
from frappe.utils import cstr, flt, nowdate

# Company-currency field on the row -> its line-currency twin.
PAIRS = (("rate", "rate_in_currency"), ("cost", "cost_in_currency"))

# The precision of each money field when the row's meta gives none.
DEFAULT_PRECISION = 2


# --------------------------------------------------------------------------
# Pure functions
# --------------------------------------------------------------------------


def line_defaults(currency, exchange_rate, home, default_currency=None, default_rate=1):
	"""The (currency, exchange rate) a line is worked out at.

	* No currency: the parent's (the job's), else the company's.
	* Company currency: rate 1, whatever was typed.
	* The parent's currency with no rate of its own: the parent's rate.
	* Any other currency with no rate: 0, which tells the caller to look one
	  up (Currency Exchange) or refuse the save.
	"""
	currency = cstr(currency).strip() or cstr(default_currency).strip() or home
	if currency == home:
		return currency, 1.0
	rate = flt(exchange_rate)
	if rate > 0:
		return currency, rate
	if default_currency and currency == default_currency and flt(default_rate) > 0:
		return currency, flt(default_rate)
	return currency, 0.0


def follows_parent(row_currency, row_rate, old_parent_currency, old_parent_rate):
	"""Whether a row was simply taking its parent's rate: same currency, same
	rate. Such a row moves with the parent when the parent's rate changes."""
	return bool(
		row_currency
		and row_currency == old_parent_currency
		and flt(old_parent_rate) > 0
		and flt(row_rate) == flt(old_parent_rate)
	)


def convert_pair(base, twin, rate, old=None, rate_changed=False, base_precision=2, twin_precision=2):
	"""One figure of one line: returns (base, twin), base in company currency,
	twin in the line's currency, base = twin x rate.

	Only the side that changed is the source: working the company figure out
	again on every save would round it away from what was typed (SAR 100 at
	3.75 is USD 26.67, which is SAR 100.01).

	`old` is (base, twin) as last saved, or None for a new line.
	"""
	base, twin, rate = flt(base), flt(twin), flt(rate)
	if rate <= 0:
		return base, twin
	if not twin and base:
		# Old data, an Item's default price, or the company figure typed alone.
		return base, flt(base / rate, twin_precision)
	if old is not None and not rate_changed and flt(old[1]) == twin:
		if flt(old[0]) != base:
			# Only the company figure was edited.
			return base, flt(base / rate, twin_precision)
		return base, twin
	return flt(twin * rate, base_precision), twin


def convert_line(values, old=None, base_precision=2, twin_precision=2):
	"""Both figures of a line, as a dict of the fields that change.

	`values` holds the row's currency, exchange_rate, rate, cost and their
	twins, already given their currency and rate (line_defaults). `old` is
	the same as last saved, or None for a new line."""
	rate = flt(values.get("exchange_rate"))
	rate_changed = old is None or (
		cstr(old.get("currency")) != cstr(values.get("currency")) or flt(old.get("exchange_rate")) != rate
	)
	out = {}
	for base_field, twin_field in PAIRS:
		before = (flt(old.get(base_field)), flt(old.get(twin_field))) if old is not None else None
		base, twin = convert_pair(
			values.get(base_field),
			values.get(twin_field),
			rate,
			before,
			rate_changed and old is not None,
			base_precision,
			twin_precision,
		)
		out[base_field], out[twin_field] = base, twin
	return out


def amount_in(currency, line_currency, line_amount, base_amount, rate, precision=2):
	"""A line's figure in `currency` at `rate` (company currency per unit of
	`currency`): the line's own figure when it is already in that currency,
	else its company figure converted."""
	if currency and currency == line_currency:
		return flt(line_amount)
	return flt(flt(base_amount) / (flt(rate) or 1), precision)


# --------------------------------------------------------------------------
# On a document
# --------------------------------------------------------------------------


def home_currency(doc):
	"""The company currency of a record with an estimate: its own company's,
	else its job's company's, else the site default."""
	company = doc.get("company")
	if not company and doc.get("operations"):
		company = frappe.db.get_value("Operations", doc.operations, "company")
	if company:
		currency = frappe.get_cached_value("Company", company, "default_currency")
		if currency:
			return currency
	import erpnext

	return erpnext.get_default_currency()


def lookup_rate(from_currency, to_currency, date=None):
	"""Company currency per unit of `from_currency` on `date`, from Currency
	Exchange (ERPNext's own lookup). 0 when none is found."""
	if not from_currency or not to_currency:
		return 0.0
	if from_currency == to_currency:
		return 1.0
	from erpnext.setup.utils import get_exchange_rate

	try:
		return flt(get_exchange_rate(from_currency, to_currency, date or nowdate()))
	except Exception:
		return 0.0


@frappe.whitelist()
def get_line_rate(currency, company=None, operations=None, date=None):
	"""For the forms (public/js/line_currency.js, quote.js): the company
	currency and the rate of `currency` in it on `date`, 0 when none is found.
	The company is `company`, else the job's, else the site default."""
	home = home_currency(frappe._dict(company=company, operations=operations))
	return {"company_currency": home, "exchange_rate": lookup_rate(currency, home, date)}


def apply(doc, fieldname="cost_table", home=None, default_currency=None, default_rate=1, old_parent=None):
	"""Give every estimate line of `doc` its currency and rate, and work out
	its company figures. Call once per save, before anything adds the lines up.

	default_currency / default_rate: the parent's (a job's) currency and rate,
	which a line without its own takes. old_parent: (currency, rate) of the
	parent as last saved, so lines that followed it move with it.
	"""
	if not doc.meta.has_field(fieldname):
		return
	child_meta = frappe.get_meta(doc.meta.get_field(fieldname).options)
	if not child_meta.has_field("currency"):
		# Not migrated yet: the job-currency rules (job_currency) are all there is.
		return
	home = home or home_currency(doc)
	if not home:
		return
	date = doc.get("posting_date") or doc.get("date") or nowdate()
	before = doc.get_doc_before_save() if not doc.is_new() else None
	old_rows = {r.name: r for r in (before.get(fieldname) or [])} if before else {}
	missing = []

	for row in doc.get(fieldname) or []:
		old = old_rows.get(row.name) if row.name else None
		currency = cstr(row.get("currency")).strip() or default_currency or home
		rate = row.get("exchange_rate")
		if old_parent and default_currency and old is not None:
			if follows_parent(currency, rate, old_parent[0], old_parent[1]):
				rate = default_rate
		currency, rate = line_defaults(currency, rate, home, default_currency, default_rate)
		if rate <= 0:
			rate = lookup_rate(currency, home, date)
		if rate <= 0:
			missing.append((row.idx, currency))
			continue
		row.currency, row.exchange_rate = currency, rate

		old_values = None
		if old is not None:
			old_values = {f: old.get(f) for f in ("currency", "exchange_rate", "rate", "cost", "rate_in_currency", "cost_in_currency")}
			# A row saved before it had a currency was at the parent's (or 1).
			if not old_values["currency"]:
				if old_parent and default_currency and currency == default_currency:
					old_values["currency"], old_values["exchange_rate"] = old_parent[0], old_parent[1]
				else:
					old_values["currency"], old_values["exchange_rate"] = currency, rate
		values = {f: row.get(f) for f in ("rate", "cost", "rate_in_currency", "cost_in_currency")}
		values.update(currency=currency, exchange_rate=rate)
		row.update(
			convert_line(
				values,
				old_values,
				base_precision=row.precision("rate") or DEFAULT_PRECISION,
				twin_precision=row.precision("rate_in_currency") or DEFAULT_PRECISION,
			)
		)

	if missing:
		label = _(doc.meta.get_label(fieldname))
		lines = "<br>".join(
			_("Row {0}: no exchange rate from {1} to {2}.").format(idx, frappe.bold(cur), frappe.bold(home))
			for idx, cur in missing
		)
		frappe.throw(
			lines + "<br>" + _("Enter the Exchange Rate on the row, or add a Currency Exchange record."),
			title=_("{0}: exchange rate needed").format(label),
		)
