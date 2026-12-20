# Copyright (c) 2026, DVNKS Systems and contributors
"""Receivable and payable totals for the Finance dashboard cards (Royal Eagle H13).

The cards used to add up `outstanding_amount x conversion_rate` over every
submitted Sales / Purchase Invoice. That is not what the Accounts Receivable
and Accounts Payable reports show:

- the reports are for one company; the cards added every company together;
- the reports read the Payment Ledger, so advances and payments not yet
  allocated to an invoice, journal entries against the party account and
  opening balances count; the invoice sum left them all out;
- the reports state each amount in company currency as booked; outstanding x
  the invoice's rate drifts once a payment books an exchange gain or loss.

`outstanding()` sums the same ledger the reports do: Payment Ledger Entry rows
on Receivable (party Customer) and Payable (party Supplier) accounts, not
delinked, posted up to the report date, for the company. Its totals equal the
Total Outstanding of Accounts Receivable / Payable (Summary) run for the same
company and date.
"""

import frappe
from frappe.utils import flt, getdate, nowdate

SIDES = {"receivable": ("Receivable", "Customer"), "payable": ("Payable", "Supplier")}


def _company(company=None):
	return (
		company
		or frappe.defaults.get_user_default("Company")
		or frappe.db.get_single_value("Global Defaults", "default_company")
	)


@frappe.whitelist()
def outstanding(company=None, report_date=None):
	"""{"company", "currency", "receivable", "payable"} in company currency."""
	company = _company(company)
	frappe.has_permission("Sales Invoice", "read", throw=True)
	if company:
		frappe.has_permission("Company", "read", doc=company, throw=True)
	report_date = getdate(report_date or nowdate())
	out = {
		"company": company,
		"currency": frappe.get_cached_value("Company", company, "default_currency") if company else None,
	}
	for key, (account_type, party_type) in SIDES.items():
		out[key] = flt(ledger_outstanding(company, account_type, party_type, report_date), 2) if company else 0
	return out


def ledger_outstanding(company, account_type, party_type, report_date):
	ple = frappe.qb.DocType("Payment Ledger Entry")
	from frappe.query_builder.functions import Sum

	row = (
		frappe.qb.from_(ple)
		.select(Sum(ple.amount))
		.where(
			(ple.company == company)
			& (ple.account_type == account_type)
			& (ple.party_type == party_type)
			& (ple.delinked == 0)
			& (ple.posting_date <= report_date)
		)
	).run()
	return flt(row[0][0]) if row else 0.0
