# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""The Finance overview's Accounts Receivable and Accounts Payable cards (H13).

The cards used to add up `outstanding_amount × conversion_rate` of every
submitted Sales / Purchase Invoice, of every company. That is not what
ERPNext's Accounts Receivable / Accounts Payable reports show, and the two
disagreed by SAR 0.7M on receivables:

- the reports read the Payment Ledger, so a payment or journal entry not yet
  allocated to an invoice (an advance, an on-account receipt) lowers the
  balance; the invoice's `outstanding_amount` ignores it;
- they cover one company, and only its receivable / payable accounts;
- Accounts Payable also counts employees (expense claims, salary advances)
  and journal entries booked to a party.

So the cards now run those very reports, for one company as of today, and
add up their Outstanding column.
"""

import frappe
from frappe.utils import flt, nowdate

from erpnext.accounts.report.accounts_receivable.accounts_receivable import ReceivablePayableReport

from forwarding.party_360 import default_company

SIDES = (
	# card key, account type, the report's naming setting, doctype to be allowed to read
	("receivable", "Receivable", ["Selling Settings", "cust_master_name"], "Sales Invoice"),
	("payable", "Payable", ["Buying Settings", "supp_master_name"], "Purchase Invoice"),
)


@frappe.whitelist()
def outstanding(company: str | None = None):
	"""{"company", "currency", "receivable", "payable"}: what the Accounts
	Receivable and Accounts Payable reports total for `company` (else the
	user's default company, else the site's) as of today, in company currency.
	A side the user may not read is None."""
	company = company_for(company)
	out = {
		"company": company,
		"currency": frappe.get_cached_value("Company", company, "default_currency") if company else None,
		"receivable": None,
		"payable": None,
	}
	if not company:
		return out
	for key, account_type, naming_by, doctype in SIDES:
		if frappe.has_permission(doctype, "read"):
			out[key] = report_total(company, account_type, naming_by)
	return out


def company_for(company=None):
	if company and frappe.db.exists("Company", company) and frappe.has_permission("Company", "read", company):
		return company
	user_default = frappe.defaults.get_user_default("Company")
	if user_default and frappe.db.exists("Company", user_default):
		return user_default
	return default_company()


def report_total(company, account_type, naming_by):
	"""The Outstanding column of Accounts Receivable / Payable, added up."""
	filters = {
		"company": company,
		"report_date": nowdate(),
		"ageing_based_on": "Due Date",
		"calculate_ageing_with": "Report Date",
		"range": "30, 60, 90, 120",
		# Older releases name the ageing buckets one by one.
		"range1": 30,
		"range2": 60,
		"range3": 90,
		"range4": 120,
	}
	result = ReceivablePayableReport(filters).run({"account_type": account_type, "naming_by": naming_by})
	rows = result[1] or []
	return flt(sum(flt(row.get("outstanding")) for row in rows if isinstance(row, dict) and row.get("voucher_no")), 2)
