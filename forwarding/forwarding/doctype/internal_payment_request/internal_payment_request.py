# Copyright (c) 2026, DVNKS Systems and contributors
"""Internal Payment Request: an employee asks for money to be paid out.

Draft -> Submit (Pending) -> the approver Approves or Rejects -> "Make
Payment" posts a Journal Entry (debit the Charge To account, credit the
branch's cash or bank account) and the request is Paid. A rejected request
can't be paid. Cancelling the Journal Entry puts the request back to
Approved; cancelling a paid request cancels its Journal Entry.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, today

APPROVER_ROLES = ("System Manager", "Accounts Manager")


class InternalPaymentRequest(Document):
	def before_insert(self):
		"""Branch and Cost Center, left empty, are the job's."""
		if self.operations:
			from forwarding.purchase_invoice import job_dimensions

			dims = job_dimensions(self.operations, self.company)
			for field in ("branch", "cost_center"):
				if dims.get(field) and not self.get(field):
					self.set(field, dims[field])

	def validate(self):
		self.set_requester()
		if flt(self.amount) <= 0:
			frappe.throw(_("Amount must be more than 0."), title=_("No amount"))
		company_currency = frappe.get_cached_value("Company", self.company, "default_currency")
		self.currency = self.currency or company_currency
		if self.currency == company_currency:
			self.exchange_rate = 1
		elif flt(self.exchange_rate) <= 0:
			frappe.throw(
				_("Enter the exchange rate from {0} to {1}.").format(self.currency, company_currency),
				title=_("No exchange rate"),
			)
		self.base_amount = flt(flt(self.amount) * flt(self.exchange_rate), 2)
		if not self.pay_from_account:
			self.pay_from_account = default_pay_from(self.company, self.branch, self.pay_by)
		if not self.expense_account:
			self.expense_account = default_expense(self.company)
		for field in ("pay_from_account", "expense_account", "cost_center"):
			value = self.get(field)
			doctype = "Cost Center" if field == "cost_center" else "Account"
			if value and frappe.db.get_value(doctype, value, "company") != self.company:
				frappe.throw(
					_("{0} {1} belongs to another company.").format(_(self.meta.get_label(field)), frappe.bold(value))
				)
		if self.docstatus == 0:
			self.status = "Draft"

	def set_requester(self):
		"""Requested By is a user (ONE Freight has no Employees); the Employee
		is optional. The name shown is the employee's, else the user's."""
		self.requested_by_user = self.requested_by_user or frappe.session.user
		if self.requested_by and not self.requested_by_user:
			self.requested_by_user = frappe.db.get_value("Employee", self.requested_by, "user_id")
		name = frappe.db.get_value("Employee", self.requested_by, "employee_name") if self.requested_by else None
		self.requested_by_name = name or frappe.utils.get_fullname(self.requested_by_user)

	def on_submit(self):
		self.db_set("status", "Pending")

	def on_cancel(self):
		if self.journal_entry and frappe.db.get_value("Journal Entry", self.journal_entry, "docstatus") == 1:
			frappe.get_doc("Journal Entry", self.journal_entry).cancel()
		self.db_set("status", "Cancelled")
		clear_job_page(self.operations)

	# ── approval ────────────────────────────────────────────────────────────

	def can_approve(self, user=None):
		user = user or frappe.session.user
		if user == "Administrator" or set(APPROVER_ROLES) & set(frappe.get_roles(user)):
			return True
		return user == self.approver

	def check_approver(self):
		if not self.can_approve():
			frappe.throw(
				_("Only the approver ({0}) can approve or reject this request.").format(self.approver),
				frappe.PermissionError,
			)
		if self.docstatus != 1 or self.status != "Pending":
			frappe.throw(_("Only a submitted request waiting for approval can be approved or rejected."))

	def approve(self):
		self.check_approver()
		self.db_set({"status": "Approved", "approved_by": frappe.session.user, "approval_date": today()})
		self.add_comment("Info", _("Approved"))
		return self.status

	def reject(self, reason=None):
		self.check_approver()
		if not (reason or "").strip():
			frappe.throw(_("Give a reason for rejecting."), title=_("Reason needed"))
		self.db_set(
			{
				"status": "Rejected",
				"approved_by": frappe.session.user,
				"approval_date": today(),
				"rejection_reason": reason.strip(),
			}
		)
		self.add_comment("Info", _("Rejected: {0}").format(reason.strip()))
		return self.status

	# ── payment ─────────────────────────────────────────────────────────────

	def make_payment(self):
		"""Post and submit the Journal Entry that pays the request."""
		frappe.has_permission("Journal Entry", "create", throw=True)
		if self.docstatus != 1:
			frappe.throw(_("Submit the request first."))
		if self.status == "Rejected":
			frappe.throw(_("A rejected request can't be paid."), title=_("Rejected"))
		if self.status == "Paid":
			frappe.throw(_("Already paid with {0}.").format(self.journal_entry), title=_("Already paid"))
		if self.status != "Approved":
			frappe.throw(_("The request must be approved before it is paid."), title=_("Not approved"))
		if not self.pay_from_account:
			frappe.throw(_("Pick the Pay From Account (cash or bank) first."), title=_("No account to pay from"))
		if not self.expense_account:
			frappe.throw(_("Pick the Charge To Account first."), title=_("No account to charge"))
		if self.pay_by == "Bank" and not (self.reference_no and self.reference_date):
			frappe.throw(_("A bank payment needs the Cheque / Reference No and Date."), title=_("Reference needed"))

		je = frappe.new_doc("Journal Entry")
		je.voucher_type = "Bank Entry" if self.pay_by == "Bank" else "Cash Entry"
		je.company = self.company
		je.posting_date = today()
		je.cheque_no = self.reference_no if self.pay_by == "Bank" else None
		je.cheque_date = self.reference_date if self.pay_by == "Bank" else None
		je.user_remark = _("{0}: {1} to {2}. {3}").format(self.name, self.requested_by_name or self.requested_by_user, self.paid_to, self.purpose or "")
		if je.meta.has_field("branch") and self.branch:
			je.branch = self.branch
		project = job_project(self.operations) if self.operations else None
		multi = False
		for account, side in ((self.expense_account, "debit"), (self.pay_from_account, "credit")):
			amount, rate, foreign = self.account_amount(account)
			multi = multi or foreign
			je.append(
				"accounts",
				{
					"account": account,
					"cost_center": self.cost_center,
					"project": project,
					"exchange_rate": rate,
					f"{side}_in_account_currency": amount,
					"user_remark": self.purpose,
				},
			)
		je.multi_currency = 1 if multi else 0
		je.insert()
		je.submit()
		self.db_set({"status": "Paid", "journal_entry": je.name, "paid_on": je.posting_date})
		self.add_comment("Info", _("Paid with {0}").format(je.name))
		clear_job_page(self.operations)
		return je.name

	def account_amount(self, account):
		"""(amount in the account's currency, its exchange rate, foreign?)"""
		company_currency = frappe.get_cached_value("Company", self.company, "default_currency")
		currency = frappe.get_cached_value("Account", account, "account_currency") or company_currency
		if currency == company_currency:
			return self.base_amount, 1, False
		if currency == self.currency:
			return flt(self.amount, 2), flt(self.exchange_rate), True
		frappe.throw(
			_("{0} is a {1} account, but the request is in {2}. Pick a {2} or {3} account.").format(
				frappe.bold(account), currency, self.currency, company_currency
			),
			title=_("Account currency"),
		)


def clear_job_page(job):
	"""What a request paid is in its job's actual cost: drop the job's cached
	Job 360 page."""
	if not job:
		return
	from forwarding.job_events import clear_job_cache

	clear_job_cache(*{p for p in (job, job_project(job)) if p})


def job_project(job):
	project = frappe.db.get_value("Operations", job, "project") or job
	return project if frappe.db.exists("Project", project) else None


def default_pay_from(company, branch, pay_by):
	"""The branch's cash (or bank) account, else the company's default."""
	from forwarding.party_accounts import mapped_account

	if not company:
		return None
	bank = pay_by == "Bank"
	account = mapped_account(branch, "bank_account" if bank else "cash_account", "Bank" if bank else "Cash", company) if branch else None
	return account or frappe.get_cached_value("Company", company, "default_bank_account" if bank else "default_cash_account")


def default_expense(company):
	"""The company's default expense account, only when it is in the company
	currency (ONE Freight's default 561001002 is a USD account)."""
	account = frappe.get_cached_value("Company", company, "default_expense_account") if company else None
	if not account:
		return None
	currency = frappe.get_cached_value("Account", account, "account_currency")
	return account if currency in (None, "", frappe.get_cached_value("Company", company, "default_currency")) else None


@frappe.whitelist()
def defaults(company=None, branch=None, pay_by=None):
	"""Accounts the form fills in before saving."""
	frappe.has_permission("Internal Payment Request", "create", throw=True)
	return {
		"pay_from_account": default_pay_from(company, branch, pay_by),
		"expense_account": default_expense(company),
		"requested_by": frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name"),
	}


def _request(name):
	doc = frappe.get_doc("Internal Payment Request", name)
	doc.check_permission("read")
	return doc


@frappe.whitelist(methods=["POST"])
def approve_request(name):
	return _request(name).approve()


@frappe.whitelist(methods=["POST"])
def reject_request(name, reason=None):
	return _request(name).reject(reason)


@frappe.whitelist(methods=["POST"])
def pay_request(name):
	return _request(name).make_payment()


def on_journal_entry_cancel(doc, method=None):
	"""Cancelling the payment puts its request back to Approved, so it can
	be paid again."""
	for row in frappe.get_all(
		"Internal Payment Request",
		filters={"journal_entry": doc.name, "docstatus": 1},
		fields=["name", "operations"],
	):
		frappe.db.set_value(
			"Internal Payment Request", row.name, {"status": "Approved", "journal_entry": None, "paid_on": None}
		)
		clear_job_page(row.operations)
