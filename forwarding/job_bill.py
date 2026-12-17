# Copyright (c) 2026, DVNKS Systems and contributors
"""The supplier on a bill made from a job.

The job's estimate names a supplier on each charge, but Create > Purchase
Invoice left the bill's Supplier empty. A bill is from one supplier, so it is
filled only when the estimate names exactly one; with several, whoever makes
the bill picks, as before.
"""

import frappe
from frappe.utils import flt


def estimate_supplier(job):
	"""The one supplier the job's charges name, or None."""
	suppliers = {row.supplier for row in job.get("cost_table") or [] if row.get("supplier")}
	if len(suppliers) != 1:
		return None
	supplier = suppliers.pop()
	return None if frappe.db.get_value("Supplier", supplier, "disabled") else supplier


def bill_in_supplier_currency(bill):
	"""Estimates are in company currency. For a supplier billed in another one,
	the bill takes that currency and the same amounts converted: SAR 3,750 is
	USD 1,000, not USD 3,750. With no exchange rate on record the supplier is
	left for the user to pick."""
	from erpnext.accounts.party import get_party_account
	from erpnext.setup.utils import get_exchange_rate

	home = frappe.get_cached_value("Company", bill.company, "default_currency")
	currency = frappe.db.get_value("Supplier", bill.supplier, "default_currency") or home
	rate = 1 if currency == home else flt(get_exchange_rate(currency, home, bill.posting_date, "for_buying"))
	if not rate:
		bill.supplier = None
		return
	bill.currency = currency
	bill.conversion_rate = rate
	bill.credit_to = get_party_account("Supplier", bill.supplier, bill.company)
	bill.party_account_currency = frappe.get_cached_value("Account", bill.credit_to, "account_currency")
	if rate == 1:
		return
	for row in bill.get("items") or []:
		row.rate = flt(flt(row.rate) / rate, row.precision("rate"))
		row.amount = row.rate
