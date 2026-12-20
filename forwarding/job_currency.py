# Copyright (c) 2026, DVNKS Systems and contributors
"""The job's currency, as a Sales Invoice has one.

A job quoted in USD was priced in SAR only: the estimate's Est. Selling and
Est. Cost (`rate`, `cost`) are company currency, and some 25 places -- the
bill, the estimate report, Job 360, the customer's credit -- read them so.
They stay that way. The job gains a Currency and an Exchange Rate, and each
estimate row the same two figures in the job's currency (`rate_in_currency`,
`cost_in_currency`):

* In the company's currency the rate is 1 and the two pairs are equal.
* In another, the job-currency figures are what was agreed with the customer,
  so they win: rate = rate_in_currency x Exchange Rate. A row that has only the
  company figures (older jobs, a desk edit of Est. Selling) gets its
  job-currency figures worked back from them, and keeps its own.
* Once a submitted Sales Invoice is linked, the currency and rate are fixed:
  that invoice was raised at them.

Since S20 each estimate line has a currency and rate of its own
(forwarding.line_currency): the line figures are in the line's currency. A
line with none takes the job's, so the job's currency is now the default for
its lines and the currency its Sales Invoice is raised in.
"""

import frappe
from frappe import _
from frappe.utils import flt

# Company-currency field on the row -> its job-currency twin.
PAIRS = (("rate", "rate_in_currency"), ("cost", "cost_in_currency"))


def company_currency(company):
	return frappe.get_cached_value("Company", company, "default_currency") if company else None


def is_foreign(job):
	"""True when the job is priced in a currency other than its company's."""
	home = company_currency(job.get("company"))
	return bool(job.get("currency") and home and job.currency != home)


def apply(job):
	"""Called from Operations.validate, once the company is known.

	The job's own Currency and Exchange Rate here; each estimate line's
	currency, rate and company figures in forwarding.line_currency, where a
	line with no currency of its own takes the job's."""
	from forwarding import line_currency

	home = company_currency(job.company)
	if not home:
		return
	if not job.get("currency"):
		job.currency = home
	refuse_change_after_invoice(job)

	before = job.get_doc_before_save()
	rate, missing = job_rate(
		job.currency,
		home,
		job.get("conversion_rate"),
		before_currency=before.get("currency") if before else None,
		before_rate=before.get("conversion_rate") if before else None,
		is_new=not before,
		lookup=lambda: line_currency.lookup_rate(job.currency, home, job.get("posting_date")),
	)
	if missing:
		frappe.throw(
			_("No exchange rate from {1} to {2} was found. Enter the {0}: it must be more than 0, and not 1 for another currency.").format(
				_(job.meta.get_label("conversion_rate")), frappe.bold(job.currency), frappe.bold(home)
			),
			title=_("Exchange rate needed"),
		)
	job.conversion_rate = rate

	old_parent = None
	if before:
		old_parent = (before.get("currency") or home, flt(before.get("conversion_rate")) or 1)

	if not frappe.get_meta("Cost Table").has_field("currency"):
		# Before the migrate that adds a currency per line: every line is in
		# the job's currency (PR #79).
		_apply_job_currency_only(job, home, before)
		return
	line_currency.apply(
		job,
		home=home,
		default_currency=job.currency,
		default_rate=flt(job.conversion_rate) or 1,
		old_parent=old_parent,
	)


def job_rate(currency, home, rate, before_currency=None, before_rate=None, is_new=False, lookup=None):
	"""The job's Exchange Rate to keep, and whether one is still needed.

	Returns (rate, missing). The company's currency is always 1. For another
	currency the day's rate (`lookup()`, Currency Exchange) is taken when the
	rate given can't be the real one:

	* 0 or less;
	* 1, on a new job or one whose currency just changed (the field's default,
	  left as it was: a USD job silently at SAR 1 per USD);
	* the old currency's rate, kept when the currency changed.

	A rate typed for the new currency is kept. With no rate found, a rate of 0
	or 1 is refused (missing=True); any other is kept.
	"""
	rate = flt(rate)
	if not currency or currency == home:
		return 1.0, False
	changed = is_new or (before_currency or home) != currency
	stale = rate <= 0 or (changed and (rate == 1 or (before_rate is not None and rate == flt(before_rate))))
	if not stale:
		return rate, False
	found = flt(lookup()) if lookup else 0.0
	if found > 0:
		return found, False
	if rate <= 0 or rate == 1:
		return rate, True
	return rate, False


def _apply_job_currency_only(job, home, before):
	if job.currency == home:
		for row in job.get("cost_table") or []:
			for base, twin in PAIRS:
				row.set(twin, flt(row.get(base)))
		return
	rate = flt(job.conversion_rate)
	rate_changed = not before or flt(before.get("conversion_rate")) != rate or before.get("currency") != job.currency
	old_rows = {r.name: r for r in (before.get("cost_table") or [])} if before else {}
	for row in job.get("cost_table") or []:
		old = old_rows.get(row.name) if row.name else None
		for base, twin in PAIRS:
			_convert(row, base, twin, rate, old, rate_changed)


def _convert(row, base, twin, rate, old, rate_changed):
	"""One figure of one row. Only the side that changed is the source: working
	the company figure out again on every save would round it away from what
	was typed (SAR 100 at 3.75 is USD 26.67, which is SAR 100.01)."""
	value, twin_value = flt(row.get(base)), flt(row.get(twin))
	if not twin_value and value:
		# Old data, or Est. Selling typed on the desk with no job-currency figure.
		row.set(twin, flt(value / rate, row.precision(twin)))
		return
	if old and not rate_changed and flt(old.get(twin)) == twin_value:
		if flt(old.get(base)) != value:
			# Only the company figure was edited.
			row.set(twin, flt(value / rate, row.precision(twin)))
		return
	row.set(base, flt(twin_value * rate, row.precision(base)))


def refuse_change_after_invoice(job):
	"""The currency and rate cannot move under a submitted Sales Invoice."""
	if job.is_new():
		return
	before = job.get_doc_before_save()
	if not before:
		return
	home = company_currency(job.company)
	# A job saved before this field existed reads as the company currency.
	old_currency = before.get("currency") or home
	old_rate = flt(before.get("conversion_rate")) or 1
	new_rate = 1 if job.currency == home else flt(job.get("conversion_rate"))
	if old_currency == job.currency and old_rate == new_rate:
		return
	invoice = frappe.db.get_value("Sales Invoice", {"operations": job.name, "docstatus": 1}, "name")
	if invoice:
		frappe.throw(
			_("Sales Invoice {0} was raised for this job at its {1} and {2}. Cancel it to change them.").format(
				frappe.bold(invoice),
				_(job.meta.get_label("currency")),
				_(job.meta.get_label("conversion_rate")),
			),
			title=_("Job currency is fixed"),
		)


def invoice_in_job_currency(job, invoice):
	"""A Sales Invoice made from a foreign-currency job is in that currency, at
	the job's rate. Set before ERPNext fills the rest, which keeps a currency
	already given. A job in company currency leaves the invoice as before:
	the customer's billing currency, as ERPNext picks it."""
	if is_foreign(job):
		invoice.currency = job.currency
		invoice.conversion_rate = flt(job.conversion_rate)


def invoice_rate(job, row):
	"""The invoice line's rate for an estimate row. An invoice is in one
	currency: the job's when that is foreign (invoice_in_job_currency), else
	the company's. A row in that currency gives its own figure; a row in any
	other gives its company figure at the job's rate (forwarding.line_currency)."""
	from forwarding.line_currency import amount_in

	if not is_foreign(job):
		return flt(row.rate)
	# A row from before lines had a currency is in the job's.
	line_currency = row.get("currency") or job.currency
	return amount_in(
		job.currency,
		line_currency,
		row.get("rate_in_currency"),
		row.rate,
		job.conversion_rate,
		row.precision("rate_in_currency") or 2,
	)


def from_quote_lines(lines, home):
	"""The job currency and rate a quote's lines imply: the one currency every
	line with an amount is in, when that is not the company's. Otherwise
	(mixed, or all company currency) (home, 1)."""
	priced = [line for line in lines if flt(line.get("amount")) or flt(line.get("rate"))]
	currencies = {line.get("currency") or home for line in priced}
	if len(currencies) != 1:
		return home, 1
	currency = currencies.pop()
	if currency == home:
		return home, 1
	rate = next((flt(line.get("ex_rate")) for line in priced if flt(line.get("ex_rate"))), 0)
	if not rate:
		return home, 1
	return currency, rate
