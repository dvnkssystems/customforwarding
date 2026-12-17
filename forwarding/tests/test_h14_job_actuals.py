# Copyright (c) 2026, DVNKS Systems and contributors
"""H14: a job's cost rows show what has really been paid and received.

Sales Invoices are rows written with db_insert and never submitted: a test
site may hold live ZATCA settings. Bills and supplier payments do not go to
ZATCA, so one test runs them for real. Everything is rolled back."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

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
		self.job = make()
		for item, cost, rate in ((self.items[0], 1000, 1500), (self.items[1], 100, 300)):
			self.job.append("cost_table", {"item_name": item, "cost": cost, "rate": rate})
		self.job.save(ignore_permissions=True)
		self.job.submit()
		self.rows = [r.name for r in self.job.cost_table]
		# Which items suit a job is another rule's test.
		for row, item in zip(self.rows, self.items, strict=True):
			frappe.db.set_value("Cost Table", row, "item", item)

	def figures(self, *fields):
		return [tuple(frappe.db.get_value("Cost Table", r, fields or ["paid_amount", "pending_amount"])) for r in self.rows]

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

	def test_duplicated_job_starts_unpaid(self):
		self.bill([(900, self.rows[0], None)])
		self.update()
		copy = frappe.copy_doc(frappe.get_doc("Operations", self.job.name))
		self.assertEqual(copy.cost_table[0].paid_amount, 900)
		job_actuals.reset_copied(copy)
		self.assertEqual((copy.cost_table[0].paid_amount, copy.cost_table[0].pending_amount), (0, 1000))

	def real_bill(self):
		from forwarding.forwarding.doctype.operations.operations import make_purchase_invoice

		pi = make_purchase_invoice(self.job.name)
		# Not one of this test's own rows, which name no supplier.
		real = {"docstatus": 1, "currency": "SAR", "company": self.job.company, "supplier": ("is", "set")}
		name = frappe.get_all("Purchase Invoice", real, pluck="name", limit=1)
		like = frappe.get_doc("Purchase Invoice", name[0])
		pi.update({f: like.get(f) for f in ("supplier", "credit_to", "cost_center", "currency", "conversion_rate")})
		pi.update({"bill_no": frappe.generate_hash(length=8), "bill_date": nowdate(), "due_date": nowdate()})
		for row in pi.items:
			row.cost_center = like.cost_center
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
