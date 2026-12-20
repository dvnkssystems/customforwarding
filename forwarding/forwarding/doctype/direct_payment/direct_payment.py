# -*- coding: utf-8 -*-
# Copyright (c) 2021, FirstERP and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import flt
from frappe.model.document import Document


class DirectPayment(Document):
	def before_insert(self):
		"""The Branch and Cost Center, left empty, are the job's."""
		from forwarding.purchase_invoice import job_dimensions

		job = next((row.project for row in self.shipping_payment_request_details if row.project), None)
		for field, value in (job_dimensions(job, self.company) if job else {}).items():
			if value and self.meta.has_field(field) and not self.get(field):
				self.set(field, value)

	def before_naming(self):
		"""JCDP-26-0001 / JBDP-26-0001: branch, then Cash or Bank, as Payment
		Entry is numbered. The Naming Series field is hidden and nothing set it,
		so no Direct Payment could be saved (C5)."""
		if self.naming_series:
			return
		branch = frappe.db.get_value("Branch", self.branch, "abbreviation") if self.branch else None
		code = "BDP" if self.voucher_type == "Bank Entry" else "CDP"
		self.naming_series = f"{branch or ''}{code}-.YY.-.####"

	def validate(self):
		self.fill_accounts()
		self.set_totals()
		if abs(self.total_debit_amount - self.total_credit_amount) > 0.005:
			frappe.throw(
				_("Paid out {0} but the requests come to {1}. Correct the cash or bank line in Account.").format(
					frappe.bold(frappe.utils.fmt_money(self.total_credit_amount)),
					frappe.bold(frappe.utils.fmt_money(self.total_debit_amount)),
				),
				title=_("Amounts do not match"),
			)

	def fill_accounts(self):
		"""Each charge's expense account, where the item has none of its own,
		and the cash or bank account of a paid-from line left without one."""
		for row in self.shipping_payment_request_details:
			# A line naming its job but not the job's Project would post
			# untagged, and never count in the job's actual cost (S20).
			if not row.project and row.get("operations"):
				row.project = job_project(row.operations)
			if not row.account:
				row.account = expense_account(row.item, row.project, self.company)
		paid_from = None
		for row in self.account:
			if not row.account and flt(row.credit_amount) and not flt(row.debit_amount):
				paid_from = paid_from or paid_from_account(
					self.company,
					self.voucher_type,
					[r.shipment_payment_request for r in self.shipping_payment],
					self.branch,
					[r.operations or r.project for r in self.shipping_payment_request_details],
				)
				row.account = paid_from

	def set_totals(self):
		self.amt = flt(sum(flt(row.amount) for row in self.shipping_payment_request_details), 2)
		self.total_debit_amount = flt(self.amt + sum(flt(row.debit_amount) for row in self.account), 2)
		self.total_credit_amount = flt(sum(flt(row.credit_amount) for row in self.account), 2)

	def on_submit(self):
		jv_doc = frappe.new_doc("Journal Entry")
		jv_doc.company = self.company
		jv_doc.posting_date = self.date
		jv_doc.voucher_type = self.voucher_type
		jv_doc.user_remark = self.name
		jv_doc.cheque_date = self.cheque_date
		jv_doc.direct_payment_id = self.name
		jv_doc.cheque_no = self.cheque_no
		if jv_doc.meta.has_field("branch"):
			jv_doc.branch = self.branch
		for row in self.shipping_payment_request_details:
			jv_doc.append("accounts", {
				"account": row.account,
				"project": row.project,
				"debit_in_account_currency": row.amount,
				"cost_center": row.cost_center,
			})
		for row in self.account:
			jv_doc.append("accounts", {
				"account": row.account,
				"party_type": row.party_type,
				"cost_center": row.cost_center or self.cost_center,
				"party": row.party,
				"project": row.project,
				"credit_in_account_currency": row.credit_amount,
				"debit_in_account_currency": row.debit_amount,
			})
		jv_doc.save()
		jv_doc.submit()
		# db_set: on_submit runs after the row is written, so assigning was lost.
		self.db_set({"reference_doctype": "Journal Entry", "reference_id": jv_doc.name})
		self.clear_job_pages()

	def on_cancel(self):
		"""Its Journal Entry goes with it. One made before the link was kept is
		found by the payment it names."""
		names = {self.reference_id} if self.reference_id else set()
		if frappe.get_meta("Journal Entry").has_field("direct_payment_id"):
			names.update(frappe.get_all("Journal Entry", filters={"direct_payment_id": self.name}, pluck="name"))
		for name in names:
			if frappe.db.get_value("Journal Entry", name, "docstatus") == 1:
				frappe.get_doc("Journal Entry", name).cancel()
		self.clear_job_pages()

	def clear_job_pages(self):
		"""What it paid is in its jobs' actual cost: their cached Job 360
		pages are dropped."""
		from forwarding.job_events import clear_job_cache

		clear_job_cache(*{row.project for row in self.shipping_payment_request_details if row.project})


def job_project(job):
	"""The job's Project, or None when it has none."""
	project = frappe.db.get_value("Operations", job, "project") or job
	return project if frappe.db.exists("Project", project) else None


def expense_account(item, job, company):
	"""Where a job's charge is booked: the account on the job's own cost row
	for the item, else the item's, its group's, else the company's default."""
	from erpnext.setup.doctype.item_group.item_group import get_item_group_defaults
	from erpnext.stock.doctype.item.item import get_item_defaults

	candidates = []
	if item and job:
		candidates += frappe.get_all(
			"Cost Table",
			filters={"parent": job, "parenttype": "Operations", "item": item, "account": ["is", "set"]},
			pluck="account",
			order_by="idx asc",
		)
	if item:
		candidates.append(get_item_defaults(item, company).get("expense_account"))
		candidates.append(get_item_group_defaults(item, company).get("expense_account"))
	candidates.append(frappe.get_cached_value("Company", company, "default_expense_account"))
	for account in candidates:
		if account and frappe.get_cached_value("Account", account, "company") == company:
			return account
	return None


@frappe.whitelist()
def paid_from_account(company, voucher_type=None, requests=None, branch=None, jobs=None):
	"""The account a Direct Payment is paid from: the Default Credit Account
	of the first request picked that has one; else the Cash account of the
	payment's branch (its jobs' branch when it has none yet), its Bank
	account for a Bank Entry (S20: Jeddah payments took Riyadh's cash);
	else the company's default Cash or Bank account. A blank Voucher Type is
	a cash payment, as the naming series (CDP) already takes it."""
	from forwarding.party_accounts import mapped_account

	if isinstance(requests, str):
		requests = frappe.parse_json(requests)
	if isinstance(jobs, str):
		jobs = frappe.parse_json(jobs)
	frappe.has_permission("Direct Payment", "read", throw=True)
	for request in [r for r in requests or [] if r]:
		account = frappe.db.get_value("Shipment Payment Request", request, "credit_account")
		if account and frappe.get_cached_value("Account", account, "company") == company:
			return account
	if not company:
		return None
	bank = voucher_type == "Bank Entry"
	account = mapped_account(
		branch or jobs_branch(jobs), "bank_account" if bank else "cash_account", "Bank" if bank else "Cash", company
	)
	return account or frappe.get_cached_value("Company", company, "default_bank_account" if bank else "default_cash_account")


def jobs_branch(jobs):
	"""The Branch of the first job (or job Project) named that has one."""
	for job in [j for j in jobs or [] if j]:
		branch = frappe.db.get_value("Operations", job, "branch") or frappe.db.get_value(
			"Operations", {"project": job}, "branch"
		)
		if branch:
			return branch
	return None
