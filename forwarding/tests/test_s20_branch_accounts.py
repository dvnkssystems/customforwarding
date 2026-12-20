# Copyright (c) 2026, DVNKS Systems and contributors
"""S20: the document's branch decides its payable or cash account.

a) a Jeddah bill books to Jeddah's payable, not its supplier's Riyadh one;
b) a Jeddah Direct Payment is paid from Jeddah's cash, not the company's;
c) a Riyadh job's Expense Claim owes on Riyadh's payable, not the company
   Expense Claim default.

Branch.cash_account is new (synced on migrate), so the Direct Payment tests
stand it in with a patched branch_value. Everything is rolled back."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from forwarding import expense_claim, hooks, party_accounts
from forwarding.forwarding.doctype.direct_payment.direct_payment import paid_from_account
from forwarding.forwarding.doctype.operations.operations import make_purchase_invoice
from forwarding.party_accounts import credit_to_from_branch
from forwarding.tests.test_job_360 import ensure_submitted, make


def _setup(case):
	frappe.set_user("Administrator")
	patcher = patch("frappe.model.document.run_server_script_for_doc_event")
	patcher.start()
	case.addCleanup(patcher.stop)
	case.addCleanup(frappe.db.rollback)
	branches = frappe.get_all(
		"Branch", filters={"payable_account": ["is", "set"]}, fields=["name", "payable_account"], order_by="name desc"
	)
	for b in branches:
		b.company = frappe.db.get_value("Account", b.payable_account, "company")
	# The company whose chart the branch accounts are in.
	case.company = next((b.company for b in branches if sum(o.company == b.company for o in branches) >= 2), None)
	if not case.company or not frappe.db.get_value("Company", case.company, "default_payable_account"):
		case.skipTest("needs two branches with payable accounts in a company with a default payable")
	case.home = frappe.db.get_value("Company", case.company, "default_currency")
	mapped = [b for b in branches if b.company == case.company]
	case.one, case.two = mapped[0], mapped[1]
	case.unmapped = frappe.db.get_value("Branch", {"payable_account": ["is", "not set"]}, "name")


def _job(company, branch, **values):
	"""A job of the company on the branch, for an enabled customer this site
	has (the shared test customer may be missing)."""
	customer = frappe.db.get_value("Customer", {"disabled": 0, "is_frozen": 0}, "name")
	return make(company=company, branch=branch, customer=customer, **values)


def _payable(company, currency, exclude):
	"""A payable account no default and no branch names: one a user chose."""
	return frappe.db.get_value(
		"Account",
		{
			"account_type": "Payable",
			"company": company,
			"account_currency": currency,
			"is_group": 0,
			"disabled": 0,
			"name": ["not in", list(exclude)],
		},
		"name",
	)


class TestBillCreditToFromBranch(IntegrationTestCase):
	def setUp(self):
		_setup(self)

	def bill(self, **values):
		return frappe._dict(
			{
				"docstatus": 0,
				"company": self.company,
				"currency": self.home,
				"branch": self.two.name,
				"credit_to": self.one.payable_account,
				**values,
			}
		)

	def test_hook_runs_after_the_bill_currency_rule(self):
		chain = hooks.doc_events["Purchase Invoice"]["before_validate"]
		self.assertGreater(
			chain.index("forwarding.party_accounts.credit_to_from_branch"),
			chain.index("forwarding.party_accounts.credit_to_in_bill_currency"),
		)
		self.assertGreater(
			chain.index("forwarding.party_accounts.credit_to_from_branch"),
			chain.index("forwarding.purchase_invoice.fill_from_job"),
		)

	def test_other_branch_account_is_replaced(self):
		doc = self.bill()
		credit_to_from_branch(doc)
		self.assertEqual(doc.credit_to, self.two.payable_account)

	def test_empty_and_company_default_are_replaced(self):
		default = frappe.db.get_value("Company", self.company, "default_payable_account")
		for current in (None, default):
			doc = self.bill(credit_to=current)
			credit_to_from_branch(doc)
			self.assertEqual(doc.credit_to, self.two.payable_account)

	def test_a_chosen_account_is_kept(self):
		chosen = _payable(self.company, self.home, party_accounts.unchosen_payables(self.company))
		if not chosen:
			self.skipTest("no other company-currency payable account")
		doc = self.bill(credit_to=chosen)
		credit_to_from_branch(doc)
		self.assertEqual(doc.credit_to, chosen)

	def test_no_mapping_foreign_currency_returns_and_posted_bills_are_left_alone(self):
		cases = [
			self.bill(branch=None),
			self.bill(currency="USD" if self.home != "USD" else "EUR"),
			self.bill(is_return=1),
			self.bill(docstatus=1),
		]
		if self.unmapped:
			cases.append(self.bill(branch=self.unmapped))
		for doc in cases:
			credit_to_from_branch(doc)
			self.assertEqual(doc.credit_to, self.one.payable_account, doc)

	def test_job_bill_from_a_supplier_of_another_branch_books_to_the_job_branch(self):
		"""The reported case end to end: the supplier's account is branch one's,
		the job is branch two's; the GL credit lands on branch two's."""
		item = frappe.db.get_value("Item", {"disabled": 0, "is_purchase_item": 1, "is_stock_item": 0, "has_variants": 0}, "name")
		if not item:
			self.skipTest("needs a purchasable service item")
		# A supplier of branch one: its account is branch one's (most suppliers
		# on ONE Freight carry Riyadh's). An existing one, so nothing is queued.
		supplier = frappe.db.get_value(
			"Party Account",
			{"parenttype": "Supplier", "company": self.company, "account": self.one.payable_account},
			"parent",
		)
		if not supplier or frappe.db.get_value("Supplier", supplier, "disabled") or frappe.db.get_value("Supplier", supplier, "on_hold"):
			self.skipTest("no enabled supplier carrying branch one's payable account")
		supplier = frappe.get_doc("Supplier", supplier)

		job = _job(self.company, self.two.name)
		job.set("cost_table", [])
		job.append("cost_table", {"item": item, "cost": 500, "rate": 800})
		job.save(ignore_permissions=True)
		ensure_submitted(job)

		doc = make_purchase_invoice(job.name)
		doc.update({"supplier": supplier.name, "bill_no": frappe.generate_hash(length=8), "credit_to": self.one.payable_account})
		if not doc.get("cost_center"):
			doc.cost_center = frappe.db.get_value("Cost Center", {"company": self.company, "is_group": 0}, "name")
		doc.insert(ignore_permissions=True)
		self.assertEqual(doc.branch, self.two.name)
		self.assertEqual(doc.credit_to, self.two.payable_account)

		doc.submit()
		accounts = frappe.get_all(
			"GL Entry", filters={"voucher_no": doc.name, "party": supplier.name, "is_cancelled": 0}, pluck="account"
		)
		self.assertEqual(accounts, [self.two.payable_account])


class TestDirectPaymentCashFromBranch(IntegrationTestCase):
	def setUp(self):
		_setup(self)
		self.default_cash, self.default_bank = frappe.get_cached_value(
			"Company", self.company, ["default_cash_account", "default_bank_account"]
		)
		self.branch_cash = frappe.db.get_value(
			"Account",
			{"account_type": "Cash", "company": self.company, "is_group": 0, "disabled": 0, "name": ["!=", self.default_cash or ""]},
			"name",
		)
		if not self.default_cash or not self.branch_cash:
			self.skipTest("needs a default cash account and another cash account")
		mapping = {(self.two.name, "cash_account"): self.branch_cash}
		patcher = patch.object(party_accounts, "branch_value", side_effect=lambda branch, field: mapping.get((branch, field)))
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_branch_cash_account_is_the_default(self):
		self.assertEqual(paid_from_account(self.company, "Cash Entry", branch=self.two.name), self.branch_cash)
		self.assertEqual(paid_from_account(self.company, None, branch=self.two.name), self.branch_cash)

	def test_jobs_branch_until_the_payment_has_one(self):
		job = _job(self.company, self.two.name)
		self.assertEqual(paid_from_account(self.company, "Cash Entry", jobs=frappe.as_json([None, job.name])), self.branch_cash)

	def test_no_mapping_keeps_the_company_default(self):
		self.assertEqual(paid_from_account(self.company, "Cash Entry", branch=self.one.name), self.default_cash)
		self.assertEqual(paid_from_account(self.company, "Cash Entry"), self.default_cash)
		# Branch two has a Cash account only: a Bank Entry keeps the company's bank.
		self.assertEqual(paid_from_account(self.company, "Bank Entry", branch=self.two.name), self.default_bank)

	def test_blank_paid_from_line_takes_the_branch_cash_on_save(self):
		from forwarding.tests.test_job_360 import ITEM

		job = _job(self.company, self.two.name)
		ensure_submitted(job)
		cost_center = frappe.get_cached_value("Company", self.company, "cost_center")
		payment = frappe.get_doc(
			{
				"doctype": "Direct Payment",
				"company": self.company,
				"date": nowdate(),
				"voucher_type": "Cash Entry",
				"cost_center": cost_center,
				"shipping_payment_request_details": [
					{"item": ITEM, "project": job.name, "cost_center": cost_center, "amount": 300}
				],
				"account": [{"credit_amount": 300}],
			}
		).insert(ignore_permissions=True)
		self.assertEqual(payment.branch, self.two.name)
		self.assertEqual(payment.account[0].account, self.branch_cash)


class TestExpenseClaimPayableFromJobBranch(IntegrationTestCase):
	def setUp(self):
		_setup(self)
		if not frappe.get_meta("Company").has_field("default_expense_claim_payable_account"):
			self.skipTest("HRMS is not installed")
		# The company's Expense Claim default names the other branch's payable.
		frappe.db.set_value("Company", self.company, "default_expense_claim_payable_account", self.two.payable_account)
		frappe.clear_document_cache("Company", self.company)
		# Rolled back first, then the cached Company forgotten (cleanups run last-in first).
		self.addCleanup(frappe.clear_document_cache, "Company", self.company)
		self.addCleanup(frappe.db.rollback)

	def test_hook_is_registered(self):
		self.assertEqual(
			hooks.doc_events["Expense Claim"]["before_validate"], "forwarding.expense_claim.payable_from_job_branch"
		)

	def test_claim_from_a_job_owes_on_the_job_branch(self):
		job = _job(self.company, self.one.name)
		job.db_set("docstatus", 1)
		claim = expense_claim.make_expense_claim(job.name)
		self.assertEqual(claim.branch, self.one.name)
		self.assertEqual(claim.payable_account, self.one.payable_account)

	def test_job_branch_wins_over_the_claim_branch(self):
		job = _job(self.company, self.one.name)
		claim = frappe._dict(
			docstatus=0,
			company=self.company,
			currency=self.home,
			branch=self.two.name,
			project=None,
			expenses=[frappe._dict(project=job.name)],
			payable_account=self.two.payable_account,
		)
		expense_claim.payable_from_job_branch(claim)
		self.assertEqual(claim.payable_account, self.one.payable_account)

	def test_an_employee_account_and_unmapped_branches_are_kept(self):
		chosen = _payable(self.company, self.home, party_accounts.unchosen_payables(self.company))
		if chosen:
			claim = frappe._dict(docstatus=0, company=self.company, branch=self.one.name, payable_account=chosen)
			expense_claim.payable_from_job_branch(claim)
			self.assertEqual(claim.payable_account, chosen)
		claim = frappe._dict(docstatus=0, company=self.company, branch=self.unmapped, payable_account=self.two.payable_account)
		expense_claim.payable_from_job_branch(claim)
		self.assertEqual(claim.payable_account, self.two.payable_account)
