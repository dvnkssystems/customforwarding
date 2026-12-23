# Copyright (c) 2026, DVNKS Systems and contributors
"""H14: a job's cost rows show what has really been paid and received.

Sales Invoices are rows written with db_insert and never submitted: a test
site may hold live ZATCA settings. Bills and supplier payments do not go to
ZATCA, so the payment tests run them for real. Everything is rolled back."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate

from forwarding import job_actuals
from forwarding.tests.test_job_360 import make


class TestJobActuals(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		# Its own items: on imported bills with a conversion factor of 0,
		# ERPNext's last purchase rate divides by zero.
		like = frappe.get_doc("Item", {"is_stock_item": 0, "is_fixed_asset": 0, "disabled": 0, "has_variants": 0})
		self.items = []
		for _ in range(2):
			item = frappe.copy_doc(like)
			item.item_code = item.item_name = f"_T-H14-{frappe.generate_hash(length=6)}"
			self.items.append(item.insert(ignore_permissions=True).name)
		self.job, self.rows = self.new_job()

	def new_job(self):
		job = make()
		for item, cost, rate in ((self.items[0], 1000, 1500), (self.items[1], 100, 300)):
			job.append("cost_table", {"item": item, "cost": cost, "rate": rate})
		job.save(ignore_permissions=True)
		job.submit()
		return job, [r.name for r in job.cost_table]

	def figures(self, *fields, rows=None):
		fields = fields or ["paid_amount", "pending_amount"]
		return [tuple(frappe.db.get_value("Cost Table", r, fields)) for r in rows or self.rows]

	def invoice(self, doctype, lines, outstanding=0, docstatus=1, vat=1.15, **values):
		"""lines: [(net amount, cost row or None, item)]"""
		total = sum(line[0] for line in lines) * vat
		doc = frappe.new_doc(doctype)
		doc.update(
			{
				"name": f"_T-H14-{frappe.generate_hash(length=8)}",
				"company": self.job.company,
				"operations": self.job.name,
				"base_grand_total": total,
				"outstanding_amount": outstanding,
				"docstatus": docstatus,
				**values,
			}
		)
		doc.db_insert()
		for net, row, item in lines:
			child = frappe.new_doc(f"{doctype} Item")
			child.update({"parent": doc.name, "parenttype": doctype, "parentfield": "items", "item_code": item})
			child.update({"cost_table": row, "base_net_amount": net})
			child.db_insert()
		return doc.name

	def bill(self, *args, **kw):
		return self.invoice("Purchase Invoice", *args, **kw)

	def update(self, doctype="Purchase Invoice"):
		job_actuals.update(doctype, self.job.name)

	def test_paid_bill_net_of_vat_and_safe_to_repeat(self):
		self.bill([(900, self.rows[0], None), (100, self.rows[1], None)])
		self.update()
		self.update()
		self.assertEqual(self.figures(), [(900, 100), (100, 0)])

	def test_unpaid_part_paid_and_draft(self):
		self.bill([(1000, self.rows[0], None)], outstanding=1150)
		self.bill([(1000, self.rows[0], None)], docstatus=0)
		self.update()
		self.assertEqual(self.figures()[0], (0, 1000))
		self.bill([(200, self.rows[1], None)], outstanding=57.5)
		self.update()
		self.assertEqual(self.figures()[1], (150, -50))

	def test_a_line_finds_its_row(self):
		# Typed by hand: by item. Not in the estimate: no row.
		self.bill([(40, None, self.items[1]), (7, None, "_Not an item")])
		# Made from a Transportation: its row points at the job's copy.
		source = frappe.get_doc({"doctype": "Cost Table", "parent": "_T", "parenttype": "Transportation"})
		source.update({"name": f"_T-{frappe.generate_hash(length=8)}", "ref_id": self.rows[0]})
		source.db_insert()
		self.bill([(60, source.name, None)])
		self.update()
		self.assertEqual([f[0] for f in self.figures()], [60, 40])

	def test_debit_note_and_foreign_bill(self):
		self.bill([(1000, self.rows[0], None)], outstanding=805)
		self.bill([(-300, self.rows[0], None)], is_return=1)
		self.update()
		self.assertEqual(self.figures()[0][0], 0)
		# USD 100 of 200 still owed, at 3.75.
		self.bill([(750, self.rows[1], None)], outstanding=100, vat=1, party_account_currency="USD", conversion_rate=3.75)
		self.update()
		self.assertEqual(self.figures()[1][0], 375)

	def test_received_from_the_customer(self):
		self.invoice("Sales Invoice", [(1500, self.rows[0], None)], outstanding=862.5)
		self.update("Sales Invoice")
		self.assertEqual(self.figures("received_amount", "pending_amount_to_receive")[0], (750, 750))
		self.assertEqual(self.figures()[0][0], 0)

	def test_payment_carries_the_job(self):
		def project(*names, **values):
			pe = frappe.new_doc("Payment Entry")
			pe.update(values)
			for name in names:
				pe.append("references", {"reference_doctype": "Purchase Invoice", "reference_name": name})
			job_actuals.payment_project(pe)
			return pe.project

		mine = [self.bill([(1, None, None)], project=self.job.name) for _ in range(2)]
		other = self.bill([(1, None, None)], project="_Other job")
		self.assertEqual(project(*mine), self.job.name)
		self.assertFalse(project(mine[0], other))
		self.assertFalse(project())
		self.assertEqual(project(mine[0], project="Chosen"), "Chosen")
		# ERPNext fills in the first bill's job; another job's bill clears it,
		# and one left from an earlier bill gives way to the bill's own.
		second = self.new_job()[0].name
		theirs = self.bill([(1, None, None)], project=second)
		no_job = self.bill([(1, None, None)])
		self.assertFalse(project(mine[0], theirs, project=self.job.name))
		self.assertFalse(project(mine[0], no_job, project=self.job.name))
		self.assertEqual(project(theirs, project=self.job.name), second)
		# Nothing names a job: the one the user picked stays.
		self.assertEqual(project(no_job, project=self.job.name), self.job.name)
		self.assertEqual(project(project=self.job.name), self.job.name)

	def test_a_reference_of_unknown_job_is_not_guessed(self):
		pe = frappe.new_doc("Payment Entry")
		pe.project = self.job.name
		bill = self.bill([(1, None, None)], project=self.job.name)
		pe.append("references", {"reference_doctype": "Purchase Invoice", "reference_name": bill})
		pe.append("references", {"reference_doctype": "Journal Entry", "reference_name": "_T-JE"})
		job_actuals.payment_project(pe)
		self.assertFalse(pe.project)

	def test_duplicated_job_starts_unpaid(self):
		self.bill([(900, self.rows[0], None)])
		self.update()
		copy = frappe.copy_doc(frappe.get_doc("Operations", self.job.name))
		self.assertEqual(copy.cost_table[0].paid_amount, 900)
		job_actuals.reset_copied(copy)
		self.assertEqual((copy.cost_table[0].paid_amount, copy.cost_table[0].pending_amount), (0, 1000))

	def test_duplicated_job_gets_its_own_project(self):
		source = frappe.get_doc("Operations", self.job.name)
		self.assertEqual(source.project, source.name)
		copy = frappe.copy_doc(source)
		copy.insert(ignore_permissions=True)
		self.assertEqual(copy.project, copy.name)
		self.assertTrue(frappe.db.exists("Project", copy.name))
		self.assertEqual(frappe.db.get_value("Operations", source.name, "project"), source.name)

		# Its bill and payment go to it, not to the job it was copied from.
		copy.submit()
		pi = self.real_bill(copy)
		pe = self.pay(pi)
		self.assertEqual((pi.project, pe.project), (copy.name, copy.name))
		self.assertEqual(self.paid(), [0, 0])
		self.assertEqual([f[0] for f in self.figures(rows=[r.name for r in copy.cost_table])], [1000, 100])

	def test_amended_job_gets_its_own_project(self):
		self.job.reload()
		self.job.cancel()
		copy = frappe.copy_doc(self.job)
		copy.amended_from = self.job.name
		copy.docstatus = 0
		copy.insert(ignore_permissions=True)
		self.assertEqual(copy.project, copy.name)

	def test_a_project_that_is_not_a_jobs_is_kept(self):
		name = f"_T-H14-{frappe.generate_hash(length=6)}"
		project = frappe.get_doc({"doctype": "Project", "project_name": name, "company": self.job.company})
		project.insert(ignore_permissions=True)
		self.assertEqual(make(project=project.name).project, project.name)

	def real_bill(self, job=None, share=1, currency="SAR", rate=1):
		from forwarding.forwarding.doctype.operations.operations import make_purchase_invoice

		job = job or self.job
		pi = make_purchase_invoice(job.name)
		# Not one of this test's own rows, which name no supplier.
		real = {"docstatus": 1, "currency": currency, "company": job.company, "supplier": ("is", "set")}
		name = frappe.get_all("Purchase Invoice", real, pluck="name", limit=1)
		if not name:
			self.skipTest(f"no submitted {currency} bill to copy the supplier from")
		like = frappe.get_doc("Purchase Invoice", name[0])
		pi.update({f: like.get(f) for f in ("supplier", "credit_to", "cost_center", "currency")})
		pi.update({"conversion_rate": rate, "plc_conversion_rate": 1})
		pi.update({"bill_no": frappe.generate_hash(length=8), "bill_date": nowdate(), "due_date": nowdate()})
		for row in pi.items:
			row.cost_center = like.cost_center
			row.rate = row.rate * share / rate
		pi.insert(ignore_permissions=True)
		pi.submit()
		return pi

	def real_payment(self, pi):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		pe = get_payment_entry("Purchase Invoice", pi.name)
		like = frappe.get_doc("Payment Entry", {"docstatus": 1, "payment_type": "Pay", "paid_from_account_currency": "SAR"})
		pe.update({"paid_from": like.paid_from, "mode_of_payment": like.mode_of_payment, "type": like.get("type")})
		pe.update({"reference_no": "T", "reference_date": nowdate()})
		return pe

	def paid(self):
		return [f[0] for f in self.figures()]

	def test_bill_paid_and_cancelled_for_real(self):
		pi = self.real_bill()
		self.assertEqual(self.paid(), [0, 0])
		pe = self.real_payment(pi)
		pe.insert(ignore_permissions=True)
		self.assertEqual(pe.project, pi.project)
		pe.submit()
		self.assertEqual(self.paid(), [1000, 100])
		pe.cancel()
		self.assertEqual(self.figures(), [(0, 1000), (0, 100)])

	def test_advance_matched_later_and_unmatched(self):
		pi = self.real_bill()
		pe = self.real_payment(pi)
		pe.set("references", [])
		pe.insert(ignore_permissions=True)
		pe.submit()
		self.assertEqual(self.paid(), [0, 0])

		tool = frappe.new_doc("Payment Reconciliation")
		tool.update({"company": pi.company, "party_type": "Supplier", "party": pi.supplier})
		tool.update({"receivable_payable_account": pi.credit_to, "invoice_name": pi.name, "payment_name": pe.name})
		tool.get_unreconciled_entries()
		invoices = [r.as_dict() for r in tool.invoices if r.invoice_number == pi.name]
		payments = [r.as_dict() for r in tool.payments if r.reference_name == pe.name]
		tool.allocate_entries(frappe._dict({"invoices": invoices, "payments": payments}))
		tool.reconcile()
		# What a commit runs first; the test itself commits nothing.
		frappe.db.before_commit.run()
		self.assertEqual(self.paid(), [1000, 100])

		undo = frappe.new_doc("Unreconcile Payment")
		undo.update({"company": pi.company, "voucher_type": "Payment Entry", "voucher_no": pe.name})
		undo.add_references()
		undo.insert(ignore_permissions=True)
		undo.submit()
		self.assertEqual(self.paid(), [0, 0])

	def pay(self, *bills, amounts=None):
		"""One real payment for the bills, from the first as the app does it."""
		pe = self.real_payment(bills[0])
		pe.set("references", [])
		amounts = amounts or [pi.outstanding_amount for pi in bills]
		for pi, amount in zip(bills, amounts, strict=True):
			row = {"reference_doctype": "Purchase Invoice", "reference_name": pi.name}
			pe.append("references", {**row, "allocated_amount": amount})
		pe.paid_amount = pe.received_amount = sum(amounts)
		pe.insert(ignore_permissions=True)
		pe.submit()
		return pe

	def test_part_payments_then_one_cancelled(self):
		pi = self.real_bill()
		self.assertGreater(pi.grand_total, 1100, "the bill carries VAT")
		half = pi.grand_total / 2
		first = self.pay(pi, amounts=[half])
		self.assertEqual(self.figures(), [(500, 500), (50, 50)])
		self.pay(pi, amounts=[half])
		self.assertEqual(self.figures(), [(1000, 0), (100, 0)])
		first.reload()
		first.cancel()
		self.assertEqual(self.figures(), [(500, 500), (50, 50)])

	def test_two_bills_of_one_job(self):
		one, two = self.real_bill(share=0.6), self.real_bill(share=0.4)
		self.pay(one)
		self.assertEqual(self.figures(), [(600, 400), (60, 40)])
		pe = self.pay(two)
		self.assertEqual(self.figures(), [(1000, 0), (100, 0)])
		self.assertEqual(pe.project, self.job.name)
		# A bill cancelled with its payment still there leaves the other's figure.
		pe.reload()
		pe.cancel()
		two.reload()
		two.cancel()
		self.assertEqual(self.figures(), [(600, 400), (60, 40)])

	def test_one_payment_for_two_jobs(self):
		from forwarding.api import job_360

		other, other_rows = self.new_job()
		mine, theirs = self.real_bill(), self.real_bill(other)
		pe = self.pay(mine, theirs, amounts=[mine.grand_total, theirs.grand_total / 4])
		self.assertFalse(pe.project)
		self.assertFalse(frappe.get_all("GL Entry", {"voucher_no": pe.name, "project": ("is", "set")}))
		self.assertEqual(self.figures(), [(1000, 0), (100, 0)])
		self.assertEqual(self.figures(rows=other_rows), [(250, 750), (25, 75)])
		# Both jobs list it, each with its own share.
		for job, pi, amount in ((self.job, mine, mine.grand_total), (other, theirs, theirs.grand_total / 4)):
			rows = job_360.get(job.name)["invoices"]["payments"]
			self.assertEqual([(r["name"], r["against_invoice"]) for r in rows], [(pe.name, pi.name)])
			self.assertAlmostEqual(rows[0]["allocated_amount"], amount, 2)
		pe.reload()
		pe.cancel()
		self.assertEqual(self.figures() + self.figures(rows=other_rows), [(0, 1000), (0, 100)] * 2)
		self.assertEqual(job_360.get(self.job.name)["invoices"]["payments"], [])

	def test_bill_settled_by_journal_entry(self):
		pi = self.real_bill()
		bank = self.real_payment(pi).paid_from
		je = frappe.new_doc("Journal Entry")
		je.update({"company": pi.company, "posting_date": nowdate(), "cheque_no": "T", "cheque_date": nowdate()})
		party = {"party_type": "Supplier", "party": pi.supplier, "account": pi.credit_to}
		against = {"reference_type": "Purchase Invoice", "reference_name": pi.name}
		amount = pi.grand_total / 2
		center = {"cost_center": pi.cost_center, "branch": pi.get("branch")}
		je.append("accounts", {**party, **against, **center, "debit_in_account_currency": amount})
		je.append("accounts", {"account": bank, **center, "credit_in_account_currency": amount})
		je.insert(ignore_permissions=True)
		je.submit()
		self.assertEqual(self.paid(), [500, 50])
		je.cancel()
		self.assertEqual(self.paid(), [0, 0])

	def test_usd_bill_paid_in_part(self):
		"""Shown in company currency at the bill's own rate, whatever the
		payment's rate: the difference is an exchange gain or loss, not cost."""
		pi = self.real_bill(currency="USD", rate=3.75)
		pe = self.real_payment(pi)
		pe.paid_to_account_currency = frappe.get_cached_value("Account", pi.credit_to, "account_currency")
		self.assertEqual(pe.paid_to_account_currency, "USD")
		half = flt(pi.grand_total / 2, 2)
		pe.references[0].allocated_amount = half
		pe.update({"received_amount": half, "target_exchange_rate": 3.8, "source_exchange_rate": 1})
		pe.paid_amount = flt(half * 3.8, 2)
		pe.insert(ignore_permissions=True)
		pe.submit()
		for (paid, _open), want in zip(self.figures(), (500, 50), strict=True):
			self.assertAlmostEqual(paid, want, 1)

	def open_form(self):
		"""The job as a browser holds it."""
		doc = frappe.get_doc("Operations", self.job.name)
		return frappe.get_doc(frappe.parse_json(frappe.as_json(doc.as_dict())))

	def test_submitted_job_open_before_the_payment_still_saves(self):
		pi = self.real_bill()
		form = self.open_form()
		self.pay(pi)
		form.save(ignore_permissions=True)
		self.assertEqual(self.figures(), [(1000, 0), (100, 0)])

	def test_draft_job_open_before_the_payment_keeps_paid(self):
		# Imported jobs are drafts with submitted bills.
		pi = self.real_bill()
		frappe.db.set_value("Operations", self.job.name, "docstatus", 0)
		frappe.db.set_value("Cost Table", {"parent": self.job.name}, "docstatus", 0)
		form = self.open_form()
		self.pay(pi)
		form.cost_table[0].cost = 1200
		form.save(ignore_permissions=True)
		self.assertEqual(self.figures(), [(1000, 200), (100, 0)])

	def test_draft_job_open_before_the_bill_is_cancelled(self):
		pi = self.real_bill()
		pe = self.pay(pi)
		frappe.db.set_value("Operations", self.job.name, "docstatus", 0)
		frappe.db.set_value("Cost Table", {"parent": self.job.name}, "docstatus", 0)
		form = self.open_form()
		self.assertEqual(form.cost_table[0].paid_amount, 1000)
		for doc in (pe, pi):
			doc.reload()
			doc.cancel()
		form.save(ignore_permissions=True)
		self.assertEqual(self.figures(), [(0, 1000), (0, 100)])

	def test_open_follows_a_changed_estimate(self):
		# 23 Dec retest: SAR 700 changed to USD 50 left Pending at 700.
		self.assertEqual(self.figures(), [(0, 1000), (0, 100)])
		frappe.db.set_value("Operations", self.job.name, "docstatus", 0)
		frappe.db.set_value("Cost Table", {"parent": self.job.name}, "docstatus", 0)
		form = self.open_form()
		form.cost_table[0].cost = 188.5
		form.cost_table[1].rate = 120
		form.save(ignore_permissions=True)
		self.assertEqual(self.figures(), [(0, 188.5), (0, 100)])
		self.assertEqual(
			self.figures("received_amount", "pending_amount_to_receive"), [(0, 1500), (0, 120)]
		)

	def test_part_paid_row_stays_net_of_what_is_paid(self):
		pi = self.real_bill()
		self.pay(pi)
		frappe.db.set_value("Operations", self.job.name, "docstatus", 0)
		frappe.db.set_value("Cost Table", {"parent": self.job.name}, "docstatus", 0)
		form = self.open_form()
		form.cost_table[0].cost = 1300
		form.save(ignore_permissions=True)
		self.assertEqual(self.figures()[0], (1000, 300))
