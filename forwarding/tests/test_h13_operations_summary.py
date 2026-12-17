# Copyright (c) 2026, DVNKS Systems and contributors
"""H13: Operations Summary's actual figures are what was really billed, not the
estimate. Invoices and ledger entries are rows written with db_insert: nothing
is submitted, and everything is rolled back."""

import frappe
from frappe.utils import nowdate

from forwarding.estimation import job_figures
from forwarding.forwarding.report.operations_summary.operations_summary import execute
from forwarding.tests.test_h14_job_actuals import TestJobActuals as JobCase


class TestOperationsSummary(JobCase):
	def post(self, account_type, debit=0, credit=0):
		account = frappe.db.get_value("Account", {"account_type": account_type, "is_group": 0, "company": self.job.company})
		gle = frappe.new_doc("GL Entry")
		gle.update({"name": f"_T-{frappe.generate_hash(length=8)}", "account": account, "project": self.job.name})
		gle.update({"company": self.job.company, "posting_date": nowdate(), "debit": debit, "credit": credit})
		gle.db_insert()

	def report(self, **filters):
		_columns, data, *_rest, skip_total_row = execute({"operations": self.job.name, **filters})
		self.assertTrue(skip_total_row)
		return data

	def actual(self, rows):
		return [(r["actual_cost"], r["actual_income"], r["pnl"]) for r in rows]

	def test_nothing_billed_is_zero_not_the_estimate(self):
		# An unpaid bill still in draft is not a cost either.
		self.bill([(1000, self.rows[0], None)], docstatus=0, outstanding=1150)
		job, *rows, total = self.report()
		self.assertEqual(self.actual([job, *rows, total]), [(0, 0, 0)] * 4)
		self.assertEqual((job["cost"], job["rate"], job["estimated_pnl"]), (1100, 1800, 700))

	def test_billed_paid_or_not_and_agrees_with_estimation_vs_actual(self):
		self.bill([(900, self.rows[0], None), (50, None, "_Not an item")], outstanding=1092.5)
		self.post("Cost of Goods Sold", debit=950)
		self.invoice("Sales Invoice", [(1500, self.rows[0], None)], outstanding=1725)
		self.post("Income Account", credit=1500)
		job, first, second, other, total = self.report()
		self.assertEqual(self.actual([first, second, other]), [(900, 1500, 600), (0, 0, 0), (50, 0, -50)])
		self.assertEqual(self.actual([job, total]), [(950, 1500, 550)] * 2)
		figures = job_figures(self.job.name)
		self.assertEqual((figures["actual_expense"], figures["actual_income"]), (job["actual_cost"], job["actual_income"]))

	def test_total_counts_each_job_once(self):
		*data, total = execute({})[1]
		jobs = [r for r in data if not r["indent"]]
		for field in ("cost", "rate", "actual_cost", "actual_income"):
			self.assertAlmostEqual(total[field], sum(r.get(field) or 0 for r in jobs), 2)

	def test_no_jobs(self):
		self.assertEqual(execute({"operations": "_None"})[1], [])


# Only this module's own tests, not the ones of the case it builds on.
for _name in [n for n in dir(JobCase) if n.startswith("test_")]:
	setattr(TestOperationsSummary, _name, None)
del JobCase
