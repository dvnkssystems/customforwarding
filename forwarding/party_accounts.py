# Copyright (c) 2026, DVNKS Systems and contributors
"""Which payable / receivable account a party and an invoice use
(A-06 / A-09 and R3 item 14; Simran, 28 Oct and 2 Nov).

The chart has one local account per branch (Payable 20210001 Riyadh,
20210002 Jeddah, 20210003 Dammam; Receivable 15000001-3) and one per
foreign currency (Payable 20237002 USD, ...). So:

- a party billed in the company currency uses its branch's local account
  (Branch.payable_account / receivable_account); a party with no branch, or
  a branch with none set (ALL, FREELANCER), uses the company default;
- a party billed in another currency uses that currency's account;
- the account follows the party when its currency or branch changes.

Credit To is hidden on bills: it is the supplier's account. A Sales
Invoice for a job takes the job's branch account (item 14: "Debit To from
the job's branch").

The document's branch decides where it books (S20): a company-currency bill
and an Expense Claim take their branch's payable account, a Direct Payment
its branch's cash or bank account. A supplier has one account per company,
so its master cannot follow a supplier that works for two branches; the
document can. Only an account nobody chose is replaced (the company default,
or some branch's account); a branch with none set changes nothing.
"""

import frappe
from frappe.utils import cstr

KIND = {"Supplier": "Payable", "Customer": "Receivable"}
BRANCH_FIELD = {"Payable": "payable_account", "Receivable": "receivable_account"}
COMPANY_FIELD = {"Payable": "default_payable_account", "Receivable": "default_receivable_account"}


def _usable(account, kind, company, currency=None):
	if not account:
		return False
	row = frappe.get_cached_value(
		"Account", account, ["account_type", "company", "account_currency", "is_group", "disabled"], as_dict=True
	)
	return bool(
		row
		and row.account_type == kind
		and row.company == company
		and not row.is_group
		and not row.disabled
		and (not currency or row.account_currency == currency)
	)


def branch_value(branch, field):
	"""Branch.<field>, or None when the branch or the field is missing."""
	if not branch or not frappe.get_meta("Branch").has_field(field):
		return None
	return frappe.get_cached_value("Branch", branch, field)


def mapped_account(branch, field, kind, company, currency=None):
	"""The account Branch.<field> names when it fits (its type is kind, it is
	the company's, in currency when given); else None. No fallback: a branch
	without one leaves the document's account alone."""
	account = branch_value(branch, field)
	return account if _usable(account, kind, company, currency) else None


def unchosen_payables(company):
	"""Payable accounts a document holds only because nobody picked one: the
	company's defaults and every branch's payable account. A supplier's own
	other account (Foreign Suppliers - SAR, an employee's) is not one."""
	accounts = set()
	if frappe.get_meta("Branch").has_field("payable_account"):
		accounts.update(frappe.get_all("Branch", filters={"payable_account": ["is", "set"]}, pluck="payable_account"))
	for field in ("default_payable_account", "default_expense_claim_payable_account"):
		if frappe.get_meta("Company").has_field(field):
			accounts.add(frappe.get_cached_value("Company", company, field))
	accounts.discard(None)
	accounts.discard("")
	return accounts


def payable_from_branch(doc, field, branch):
	"""Set doc.<field> to the branch's payable account, for a draft in the
	company currency whose present account is empty or one nobody chose."""
	if doc.docstatus != 0 or not doc.get("company"):
		return
	home = frappe.get_cached_value("Company", doc.company, "default_currency")
	if doc.get("currency") and doc.currency != home:
		return
	account = mapped_account(branch, "payable_account", "Payable", doc.company, home)
	current = doc.get(field)
	if account and current != account and (not current or current in unchosen_payables(doc.company)):
		setattr(doc, field, account)


def credit_to_from_branch(doc, method=None):
	"""before_validate on Purchase Invoice, after fill_from_job: a bill books
	to its branch's payable account (the job's branch for a job's bill), not
	the supplier's. 51 of 54 suppliers carried Riyadh's 20210001, so Jeddah
	bills booked to Riyadh (S20). Returns keep their bill's account."""
	if doc.get("is_return"):
		return
	payable_from_branch(doc, "credit_to", doc.get("branch"))


def branch_account(branch, kind, company, current=None):
	"""The branch's local account. A branch with none (ALL, FREELANCER), or
	no branch, keeps the party's present local account, else takes the
	company default."""
	if branch and frappe.get_meta("Branch").has_field(BRANCH_FIELD[kind]):
		account = frappe.get_cached_value("Branch", branch, BRANCH_FIELD[kind])
		if _usable(account, kind, company):
			return account
	home = frappe.get_cached_value("Company", company, "default_currency")
	if _usable(current, kind, company, home):
		return current
	account = frappe.get_cached_value("Company", company, COMPANY_FIELD[kind])
	return account if _usable(account, kind, company) else None


def currency_account(currency, kind, company, current=None):
	"""The account in a foreign currency. The party's present one is kept
	when it already fits (Receivable has two USD accounts); otherwise the
	first by account number."""
	if _usable(current, kind, company, currency):
		return current
	accounts = frappe.get_all(
		"Account",
		filters={"account_type": kind, "company": company, "account_currency": currency, "is_group": 0, "disabled": 0},
		pluck="name",
		order_by="name",
		limit=1,
	)
	return accounts[0] if accounts else None


def account_for(kind, company, currency, branch, current=None):
	home = frappe.get_cached_value("Company", company, "default_currency")
	if not currency or currency == home:
		return branch_account(branch, kind, company, current)
	return currency_account(currency, kind, company, current)


def _companies():
	return frappe.get_all("Company", pluck="name")


def set_party_accounts(doc, method=None):
	"""before_validate on Supplier and Customer, ahead of ERPNext's check
	that the account matches the Billing Currency: fill the accounts row for
	each company when the party is new, has no row, or its currency or
	branch changed. A row nobody's change touches is left as it is."""
	kind = KIND.get(doc.doctype)
	if not kind:
		return
	before = None if doc.is_new() else doc.get_doc_before_save()
	moved = before is None or any(
		cstr(before.get(field)) != cstr(doc.get(field)) for field in ("default_currency", "branch")
	)
	for company in _companies():
		row = next((r for r in doc.get("accounts") or [] if r.company == company), None)
		if row and row.account and not moved:
			continue
		account = account_for(kind, company, doc.get("default_currency"), doc.get("branch"), row and row.account)
		if not account:
			continue
		if row:
			row.account = account
		else:
			doc.append("accounts", {"company": company, "account": account})


def credit_to_in_bill_currency(doc, method=None):
	"""before_validate on Purchase Invoice, after its currency is known: a
	draft whose Credit To is in another currency takes its supplier's own
	account when that one fits (C7). Credit To is hidden, so nobody could
	correct one left by the company default or an earlier supplier. Returns
	keep their bill's account."""
	if doc.docstatus != 0 or doc.get("is_return") or not (doc.get("credit_to") and doc.get("supplier") and doc.get("company")):
		return
	if frappe.get_cached_value("Account", doc.credit_to, "account_currency") == doc.currency:
		return

	from erpnext.accounts.party import get_party_account

	account = get_party_account("Supplier", doc.supplier, doc.company)
	if _usable(account, "Payable", doc.company, doc.currency):
		doc.credit_to = account


def debit_to_from_job(doc, method=None):
	"""before_validate on Sales Invoice: an invoice for a job, in the
	company currency, books to the job's branch receivable. Credit notes keep
	their invoice's account; foreign-currency invoices keep the customer's."""
	if doc.get("is_return") or not doc.get("operations") or not doc.get("company"):
		return
	home = frappe.get_cached_value("Company", doc.company, "default_currency")
	if doc.get("currency") and doc.currency != home:
		return
	branch = frappe.db.get_value("Operations", doc.operations, "branch")
	account = branch_account(branch, "Receivable", doc.company, doc.get("debit_to"))
	if account:
		doc.debit_to = account
