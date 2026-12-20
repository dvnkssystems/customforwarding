# Copyright (c) 2026, DVNKS Systems and contributors
"""Expense Claim from a job: it opens on the job's project, branch and cost
center, so the expense counts against the job (C10, retest 17 Dec), and owes
it on the job's branch payable account (S20)."""

import erpnext
import frappe
from frappe import _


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
			"payable_account": frappe.get_cached_value("Company", job.company, "default_expense_claim_payable_account"),
			"employee": frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name"),
		},
	)
	_fill(claim.append("expenses", {}), job_values)
	payable_from_job_branch(claim)
	return claim


def payable_from_job_branch(doc, method=None):
	"""before_validate: the claim owes on its job's branch payable account,
	else its own branch's. The company's Expense Claim default named one
	branch's account for every claim, so a Riyadh job's claim took Jeddah's
	(S20). An account someone picked (an employee's own) is kept."""
	from forwarding.party_accounts import payable_from_branch

	payable_from_branch(doc, "payable_account", job_branch(doc) or doc.get("branch"))


def job_branch(doc):
	"""The Branch of the job the claim is for: its Project, else a line's,
	is the job's (named after it) or the job's own Project."""
	projects = [doc.get("project"), *(row.get("project") for row in doc.get("expenses") or [])]
	for project in filter(None, projects):
		branch = frappe.db.get_value("Operations", project, "branch") or frappe.db.get_value(
			"Operations", {"project": project}, "branch"
		)
		if branch:
			return branch
	return None


def _fill(doc, values):
	for field, value in values.items():
		if value and doc.meta.has_field(field):
			doc.set(field, value)
