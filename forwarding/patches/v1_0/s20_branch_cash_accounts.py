# Copyright (c) 2026, DVNKS Systems and contributors
"""Each branch's cash account (S20): a Jeddah Direct Payment defaulted to the
company's Cash account, Riyadh's.

JEDDAH gets 10000104 (Cash in Hand - Jed, Saleem) and DAMMAM 10000102 (Cash
in hand - Askar, Dammam). RIYADH is left empty, so it keeps the company
default (10000101, Riyadh): the chart has two Riyadh cash accounts and the
default is already one of them. Bank accounts are not per branch and are
left empty.

Only an empty field is filled, only with a Cash account of the company found
by its number, so a site whose chart lacks it is skipped. Supplier masters
and posted documents are not touched. Runs before migrate syncs custom
fields, so the Branch fields are synced here first.
"""

import frappe

from forwarding.patches.v1_0.b1_party_accounts import sync_branch_fields

BRANCH_CASH = {"JEDDAH": "10000104", "DAMMAM": "10000102"}


def execute():
	sync_branch_fields()
	frappe.clear_cache(doctype="Branch")
	for company in frappe.get_all("Company", pluck="name"):
		for branch, number in BRANCH_CASH.items():
			if not frappe.db.exists("Branch", branch) or frappe.db.get_value("Branch", branch, "cash_account"):
				continue
			account = frappe.db.get_value(
				"Account",
				{"account_number": number, "company": company, "is_group": 0, "account_type": "Cash", "disabled": 0},
				"name",
			)
			if account:
				frappe.db.set_value("Branch", branch, "cash_account", account, update_modified=False)
	frappe.clear_cache(doctype="Branch")
