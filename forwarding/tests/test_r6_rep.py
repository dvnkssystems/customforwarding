# Copyright (c) 2026, DVNKS Systems and contributors
"""R6 report and speed fixes (Simran, 18 Dec): Estimation vs Actual Summary V3
reads the job's estimate (H12), the Finance cards total what the AR / AP
reports total (H13), an Expense Claim is payable to the job's branch (H17),
the Freight Job Statement needs a period and sums the sheet in one query, and
clearing a party page's cache no longer scans Redis (H19)."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, nowdate

from forwarding import job_events
from forwarding.api import finance
from forwarding.expense_claim import make_expense_claim, payable_account
from forwarding.forwarding.report.estimation_vs_actual_summary_v3 import estimation_vs_actual_summary_v3 as v3
from forwarding.forwarding.report.freight_job_statement import freight_job_statement as statement
from forwarding.tests.test_job_360 import charge_item, make, submit_job
from forwarding.tests.test_r3_corrections import R3Case


class R6Case(R3Case):
	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()


def job_with_estimate(**values):
	job = make(**values)
	job.append("cost_table", {"item": charge_item(), "rate": 1300, "cost": 1000})
	job.append("cost_table", {"item": charge_item(), "rate": 200, "cost": 50})
	job.save(ignore_permissions=True)
	return job


class TestEstimationV3ReadsTheEstimate(R6Case):
	def test_estimate_from_the_cost_sheet(self):
		job = job_with_estimate()
		# What a job opened in the app has: the old columns empty.
		frappe.db.sql("UPDATE `tabOperations` SET total_rate = NULL, total_cost = NULL WHERE name = %s", job.name)
		_columns, rows = v3.execute({"operations": job.name, "from_date": add_days(nowdate(), -1), "to_date": nowdate()})
		self.assertEqual(len(rows), 1)
		self.assertEqual(flt(rows[0].est_income), 1500)
		self.assertEqual(flt(rows[0].est_expense), 1050)
		self.assertEqual(flt(rows[0].est_pnl), 450)

	def test_a_job_with_no_estimate_reads_zero(self):
		job = make()
		_columns, rows = v3.execute({"operations": job.name, "from_date": nowdate(), "to_date": nowdate()})
		self.assertEqual(flt(rows[0].est_income), 0)


class TestFinanceCardsMatchTheReports(R6Case):
	def report_total(self, module, company):
		execute = frappe.get_attr(f"erpnext.accounts.report.{module}.{module}.execute")
		rows = execute({"company": company, "report_date": nowdate(), "range": "30, 60, 90, 120"})[1]
		return flt(sum(flt(r.get("outstanding")) for r in rows if isinstance(r, dict) and r.get("voucher_no")), 2)

	def test_cards_equal_accounts_receivable_and_payable(self):
		company = frappe.db.get_value("Company", {}, "name")
		out = finance.outstanding(company)
		self.assertEqual(out["company"], company)
		self.assertEqual(out["currency"], frappe.get_cached_value("Company", company, "default_currency"))
		self.assertEqual(out["receivable"], self.report_total("accounts_receivable", company))
		self.assertEqual(out["payable"], self.report_total("accounts_payable", company))

	def test_unknown_company_falls_back_to_a_real_one(self):
		out = finance.outstanding("__no_such_company__")
		self.assertTrue(frappe.db.exists("Company", out["company"]))

	def test_a_side_the_user_may_not_read_is_none(self):
		company = frappe.db.get_value("Company", {}, "name")
		with patch.object(finance.frappe, "has_permission", side_effect=lambda doctype, *a, **k: doctype != "Purchase Invoice"):
			out = finance.outstanding(company)
		self.assertIsNone(out["payable"])
		self.assertIsNotNone(out["receivable"])


class TestExpenseClaimPayableFromBranch(R6Case):
	def branch_with_account(self):
		for branch in frappe.get_all("Branch", fields=["name", "payable_account"], filters={"payable_account": ["is", "set"]}):
			return branch
		self.skipTest("no Branch with a payable account")

	def test_claim_takes_the_jobs_branch_account(self):
		branch = self.branch_with_account()
		job = make(branch=branch.name)
		submit_job(job)
		claim = make_expense_claim(job.name)
		self.assertEqual(claim.branch, branch.name)
		self.assertEqual(claim.payable_account, branch.payable_account)

	def test_branch_without_account_takes_the_company_default(self):
		company = frappe.db.get_value("Company", {}, "name")
		frappe.db.set_value("Company", company, "default_expense_claim_payable_account", None)
		frappe.clear_cache(doctype="Company")
		bare = frappe.get_all("Branch", filters={"payable_account": ["is", "not set"]}, pluck="name", limit=1)
		self.assertIsNone(payable_account(bare[0] if bare else None, company))
		self.assertIsNone(payable_account(None, company))


class TestJobStatementNeedsAPeriod(R6Case):
	def test_no_filters_is_refused_plainly(self):
		with self.assertRaises(frappe.ValidationError):
			statement.execute({})

	def test_sheet_summed_in_one_query(self):
		job = job_with_estimate()
		# A received amount on a line wins over its rate, as before.
		frappe.db.set_value("Cost Table", job.cost_table[0].name, {"received_amount": 1250, "paid_amount": 900})
		with patch.object(statement.frappe, "get_all", side_effect=AssertionError("no per-job query")):
			_columns, rows = statement.execute({"customer": job.customer, "from_date": nowdate(), "to_date": nowdate()})
		row = next(r for r in rows if r["job"] == job.name)
		self.assertEqual((row["income"], row["cost"], row["balance"]), (1450, 950, 500))

	def test_one_date_alone_still_works(self):
		job = job_with_estimate()
		_columns, rows = statement.execute({"from_date": nowdate()})
		self.assertIn(job.name, [r["job"] for r in rows])
		with self.assertRaises(frappe.ValidationError):
			statement.execute({"from_date": nowdate(), "to_date": add_days(nowdate(), -1)})

	def test_filters_open_on_this_month(self):
		script = open(frappe.get_app_path("forwarding", "forwarding", "report", "freight_job_statement", "freight_job_statement.js")).read()
		self.assertIn("frappe.datetime.month_start()", script)
		self.assertIn("frappe.datetime.get_today()", script)


class TestPartyCacheWithoutKeysScan(R6Case):
	def test_ranged_copies_cleared_by_name(self):
		key = job_events.customer_cache_key("_T-R6-CUST")
		ranged = f"{key}|2026-01-01|2026-01-31"
		frappe.cache.set_value(key, {"x": 1})
		frappe.cache.set_value(ranged, {"x": 1})
		job_events.remember_ranged_copy(key, ranged)
		with patch.object(frappe.cache, "delete_keys", side_effect=AssertionError("KEYS scan")):
			job_events.clear_customer_cache("_T-R6-CUST")
			self.assertIsNone(frappe.cache.get_value(key))
			self.assertIsNone(frappe.cache.get_value(ranged))
			frappe.db.after_commit.run()

	def test_customer_360_remembers_its_ranged_copy(self):
		from forwarding.api import customer_360

		customer = frappe.db.get_value("Customer", {"disabled": 0}, "name")
		key = job_events.customer_cache_key(customer)
		job_events.clear_customer_cache(customer)
		customer_360.get(customer, from_date=add_days(nowdate(), -7), to_date=nowdate())
		ranged = [k for k in job_events._ranged_copies(key)]
		self.assertEqual(len(ranged), 1)
		self.assertIsNotNone(frappe.cache.get_value(ranged[0]))
		job_events.clear_customer_cache(customer)
		self.assertIsNone(frappe.cache.get_value(ranged[0]))
		self.assertEqual(job_events._ranged_copies(key), [])
