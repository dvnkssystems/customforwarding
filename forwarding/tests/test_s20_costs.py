# Copyright (c) 2026, DVNKS Systems and contributors
"""S20 for Royal Eagle and ONE Freight: a Direct Payment counts in its job's
actual cost, once; the Purchase Invoice print has no Rejected Qty; a job on
hold opens no Sales Invoice (H5); a closed job can be reopened (H11).
Everything is rolled back."""

import re

import frappe
from frappe.utils import flt, nowdate

from forwarding import estimation, invoice_guard, job_actuals
from forwarding.api import job_360, job_lifecycle
from forwarding.forwarding.doctype.operations.operations import make_sales_invoice as map_sales_invoice
from forwarding.forwarding.report.estimation_vs_actual_summary_v3 import estimation_vs_actual_summary_v3 as v3
from forwarding.tests.test_freight_voucher import cash_account
from forwarding.tests.test_job_360 import CUSTOMER, make_sales_invoice
from forwarding.tests.test_r2_job_lifecycle import LifecycleCase, make_purchase_invoice, submitted

PAV = "Purchase Auditing Voucher"


def expense_account(company, cogs):
	"""A leaf Expense account of the company, of type Cost of Goods Sold or not."""
	filters = {"company": company, "root_type": "Expense", "is_group": 0, "disabled": 0}
	filters["account_type"] = "Cost of Goods Sold" if cogs else ["not in", ["Cost of Goods Sold", "Income Account"]]
	return frappe.db.get_value("Account", filters, "name", order_by="name")


def customer():
	"""The demo customer the job tests use, else the site's first usable one."""
	if frappe.db.exists("Customer", CUSTOMER):
		return CUSTOMER
	filters = {"disabled": 0}
	if frappe.get_meta("Customer").has_field("is_blocked"):
		filters["is_blocked"] = 0
	return frappe.db.get_value("Customer", filters, "name", order_by="creation desc")


def job():
	return submitted(customer=customer())


class CostCase(LifecycleCase):
	def setUp(self):
		super().setUp()
		self.job = job()
		self.item = self.job.cost_table[0].item

	def tearDown(self):
		frappe.db.rollback()
		frappe.cache.delete_value(job_360.cache_key(self.job.name))

	def direct_payment(self, amount=300, cogs=False, submit=True, **line):
		company = self.job.company
		account = expense_account(company, cogs)
		if not account:
			self.skipTest(f"no {'COGS' if cogs else 'non-COGS'} expense account on this site")
		cost_center = frappe.get_cached_value("Company", company, "cost_center")
		payment = frappe.get_doc(
			{
				"doctype": "Direct Payment",
				"company": company,
				"date": nowdate(),
				"voucher_type": "Cash Entry",
				"cost_center": cost_center,
				"shipping_payment_request_details": [
					{
						"item": self.item,
						"project": self.job.name,
						"cost_center": cost_center,
						"amount": amount,
						"account": account,
						**line,
					}
				],
				"account": [{"account": cash_account(company), "credit_amount": amount}],
			}
		).insert(ignore_permissions=True)
		if submit:
			payment.submit()
		return payment

	def expense(self):
		return flt(estimation.job_figures(self.job.name)["actual_expense"])

	def page_cost(self):
		return flt(job_360.get(self.job.name)["kpis"]["actual_cost"])


class TestDirectPaymentInActualCost(CostCase):
	def test_counted_once_and_gone_when_cancelled(self):
		before, page_before = self.expense(), self.page_cost()  # the page is cached here
		payment = self.direct_payment(300)
		self.assertEqual(self.expense(), before + 300)
		self.assertEqual(self.page_cost(), page_before + 300, "the cached page was dropped")
		self.assertIn(self.job.name, estimation.get_costed([self.job.name]))
		payment.reload()
		payment.cancel()
		self.assertEqual(self.expense(), before)
		self.assertEqual(self.page_cost(), page_before)
		self.assertNotIn(self.job.name, job_actuals.direct_payment_cost([self.job.name]))

	def test_cogs_account_not_counted_twice(self):
		before = self.expense()
		self.direct_payment(250, cogs=True)
		self.assertEqual(self.expense(), before + 250)

	def test_draft_does_not_count(self):
		before = self.expense()
		self.direct_payment(300, submit=False)
		self.assertEqual(self.expense(), before)
		self.assertEqual(job_actuals.direct_payment_cost([self.job.name]), {})

	def test_beside_a_purchase_invoice(self):
		bill = make_purchase_invoice(self.job, 500)
		self.direct_payment(300)
		self.assertEqual(self.page_cost(), flt(bill.base_net_total, 2) + 300)

	def test_other_jobs_payment_not_counted(self):
		other = job()
		self.job, mine = other, self.job
		self.direct_payment(300)
		self.job = mine
		self.assertEqual(job_actuals.direct_payment_cost([mine.name]), {})

	def test_line_naming_only_the_job_gets_its_project(self):
		payment = self.direct_payment(120, project=None, operations=self.job.name, submit=False)
		self.assertEqual(payment.shipping_payment_request_details[0].project, self.job.name)

	def test_report_row_and_v3(self):
		self.direct_payment(300)
		rows = job_actuals.report_rows([self.job.name])[self.job.name]
		row = next(r for r in rows if r.get("item") == self.item)
		self.assertEqual(row.actual_cost, 300)
		data = v3.execute({"operations": self.job.name, "basis": "Job Date", "from_date": nowdate(), "to_date": nowdate()})[1]
		self.assertEqual(flt(data[0].act_expense), self.expense())
		self.assertGreaterEqual(flt(data[0].act_expense), 300)


class TestPurchasePrintNoRejectedQty(CostCase):
	def test_no_rejected_qty_column(self):
		if frappe.db.get_value("Print Format", PAV, "module") != "Forwarding":
			self.skipTest("Purchase Auditing Voucher is not the app's copy on this site")
		bill = make_purchase_invoice(self.job, 500)
		text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", frappe.get_print("Purchase Invoice", bill.name, PAV, doc=bill)))
		self.assertNotIn("Rejected", text)
		self.assertIn("Qty", text)


class TestNoInvoiceOnHold(CostCase):
	def hold(self, reason="Waiting for documents"):
		doc = frappe.get_doc("Operations", self.job.name)
		doc.operations_status, doc.hold_reason = "On Hold", reason
		doc.save(ignore_version=False)

	def test_new_invoice_refused(self):
		self.hold()
		with self.assertRaisesRegex(frappe.ValidationError, "is on hold") as caught:
			make_sales_invoice(self.job, submit=False)
		self.assertIn("Waiting for documents", str(caught.exception))

	def test_mapper_refused(self):
		self.hold()
		with self.assertRaisesRegex(frappe.ValidationError, "is on hold"):
			map_sales_invoice(self.job.name)

	def test_draft_made_before_the_hold_not_submitted(self):
		draft = make_sales_invoice(self.job, submit=False)
		self.hold()
		draft.reload()
		draft.remarks = "still a draft"
		draft.save()  # editing it is fine
		with self.assertRaisesRegex(frappe.ValidationError, "is on hold"):
			draft.submit()
		job_lifecycle.resume_job(self.job.name)
		draft.reload()
		draft.submit()
		self.assertEqual(draft.docstatus, 1)

	def test_purchase_invoice_still_allowed(self):
		self.hold()
		self.assertEqual(make_purchase_invoice(self.job, 100).docstatus, 1)

	def test_open_job_invoiced(self):
		invoice_guard.assert_job_not_on_hold(self.job.name)
		self.assertEqual(make_sales_invoice(self.job, submit=False).operations, self.job.name)


class TestReopenJob(CostCase):
	def set_status(self, status):
		doc = frappe.get_doc("Operations", self.job.name)
		for row in doc.get("document_table") or []:
			row.received = "Yes"
		doc.operations_status = status
		doc.hold_reason = None
		doc.save(ignore_version=False)

	def status(self):
		return frappe.db.get_value("Operations", self.job.name, "operations_status")

	def test_back_to_open(self):
		self.set_status("Closed")
		self.assertEqual(job_lifecycle.reopen_job(self.job.name), {"name": self.job.name, "operations_status": "Open"})
		self.assertEqual(self.status(), "Open")

	def test_back_to_the_status_before_closing(self):
		self.set_status("Delivered")
		self.set_status("Closed")
		job_lifecycle.reopen_job(self.job.name)
		self.assertEqual(self.status(), "Delivered")

	def test_only_a_closed_job(self):
		self.assertThrowsNaming(lambda: job_lifecycle.reopen_job(self.job.name), self.job.name, "not closed")

	def test_needs_write_permission(self):
		self.set_status("Closed")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, job_lifecycle.reopen_job, self.job.name)
