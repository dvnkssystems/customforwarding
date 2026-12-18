# Copyright (c) 2026, DVNKS Systems and contributors
"""Expense Claim from a job: it opens on the job's project, branch and cost
center, so the expense counts against the job (C10, retest 17 Dec), and is
payable to the job's branch account: Branch.payable_account, as bills use
(forwarding.party_accounts), else the company's Expense Claim default. It was
always the company default, the Jeddah account, on a Riyadh job (H17)."""

import erpnext
import frappe
from frappe import _

from forwarding.party_accounts import BRANCH_FIELD, _usable


@frappe.whitelist()
def make_expense_claim(source_name, target_doc=None):
	job = frappe.get_doc("Operations", source_name)
	job.check_permission("read")
	frappe.has_permission("Expense Claim", "create", throw=True)
	if job.docstatus == 0:
		frappe.throw(_("Submit job {0} before claiming expenses on it.").format(frappe.bold(job.name)))
	if job.docstatus == 2:
		frappe.throw(_("Job {0} is cancelled.").format(frappe.bold(job.name)))

	claim = frappe.new_doc("Expense Claim")
	job_values = {
		"project": job.project or frappe.db.exists("Project", job.name),
		"branch": job.branch,
		"cost_center": job.cost_center,
	}
	_fill(claim, job_values)
	_fill(
		claim,
		{
			"company": job.company,
			"currency": erpnext.get_company_currency(job.company),
			"exchange_rate": 1,
			"payable_account": payable_account(job.branch, job.company),
			"employee": frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name"),
		},
	)
	_fill(claim.append("expenses", {}), job_values)
	return claim


def payable_account(branch, company):
	"""The branch's payable account in the company currency, else the
	company's default Expense Claim payable account."""
	field = BRANCH_FIELD["Payable"]
	if branch and frappe.get_meta("Branch").has_field(field):
		account = frappe.get_cached_value("Branch", branch, field)
		if _usable(account, "Payable", company, erpnext.get_company_currency(company)):
			return account
	return frappe.get_cached_value("Company", company, "default_expense_claim_payable_account")


def _fill(doc, values):
	for field, value in values.items():
		if value and doc.meta.has_field(field):
			doc.set(field, value)
