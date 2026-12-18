# Copyright (c) 2026, DVNKS Systems and contributors
"""Small items from the 17 Dec test report: an older draft's due date, the Job
search on a Sales Invoice, and one job per New Job form (H18). Rolled back,
except that the form tokens live in the cache."""

from unittest.mock import patch

import frappe
from frappe.desk.search import search_link
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from forwarding import invoice_dates, job_form
from forwarding.tests.test_job_360 import charge_item, make, submit_job


class Base(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.db.rollback)


class TestDueDate(Base):
	def older_draft(self, **values):
		"""A bill saved yesterday, due the same day."""
		yesterday = add_days(nowdate(), -1)
		job = submit_job(make(cost_table=[{"item": charge_item(), "cost": 100, "rate": 200}]))
		supplier = frappe.get_doc(
			{"doctype": "Supplier", "supplier_name": f"Small Items {frappe.generate_hash(length=6)}", "country": "China"}
		).insert(ignore_permissions=True, ignore_mandatory=True)
		bill = frappe.get_doc(
			{
				"doctype": "Purchase Invoice",
				"company": job.company,
				"supplier": supplier.name,
				"operations": job.name,
				"bill_no": frappe.generate_hash(length=8),
				"cost_center": frappe.db.get_value("Cost Center", {"company": job.company, "is_group": 0}, "name"),
				"items": [{"item_code": charge_item(), "qty": 1, "rate": 500}],
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value(bill.doctype, bill.name, {"set_posting_time": 0, "posting_date": yesterday, "due_date": yesterday, "bill_date": None, **values})
		for row in bill.payment_schedule:
			frappe.db.set_value("Payment Schedule", row.name, "due_date", values.get("due_date", yesterday))
		return frappe.get_doc(bill.doctype, bill.name)

	def test_yesterdays_draft_submits_due_today(self):
		bill = self.older_draft()
		bill.submit()
		self.assertEqual(bill.docstatus, 1)
		self.assertEqual(getdate(bill.due_date), getdate(nowdate()))
		self.assertEqual(getdate(bill.payment_schedule[0].due_date), getdate(nowdate()))

	def test_without_the_fix_it_is_refused(self):
		bill = self.older_draft()
		with patch.object(invoice_dates, "_not_before_new_posting_date"):
			self.assertRaisesRegex(frappe.ValidationError, "Due Date cannot be before", bill.submit)

	def test_a_due_date_still_to_come_is_kept(self):
		later = add_days(nowdate(), 10)
		bill = self.older_draft(due_date=later)
		bill.submit()
		self.assertEqual(getdate(bill.due_date), getdate(later))

	def test_a_due_date_before_the_supplier_invoice_date_is_still_refused(self):
		bill = self.older_draft(bill_date=nowdate())
		self.assertRaisesRegex(frappe.ValidationError, "Due Date cannot be before", bill.submit)

	def test_a_new_due_date_reaches_the_schedule(self):
		bill = self.older_draft()
		later = add_days(nowdate(), 20)
		bill.due_date = later
		bill.save()
		self.assertEqual(getdate(bill.due_date), getdate(later))
		self.assertEqual(getdate(bill.payment_schedule[0].due_date), getdate(later))

	def test_a_date_changed_in_the_schedule_still_wins(self):
		bill = self.older_draft()
		later = add_days(nowdate(), 25)
		bill.payment_schedule[0].due_date = later
		bill.save()
		self.assertEqual(getdate(bill.due_date), getdate(later))


class TestInvoiceJobSearch(Base):
	def customer(self, name):
		doc = frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": "Individual", "customer_group": "OVERSEAS"})
		doc.insert(ignore_permissions=True, ignore_mandatory=True)
		return doc.name

	def found(self, customer, txt=""):
		return [
			row["value"]
			for row in search_link(
				"Operations", txt, query="forwarding.invoice_jobs.search", filters={"customer": customer}, page_length=50
			)
		]

	def test_only_the_customers_open_submitted_jobs(self):
		mine, other = self.customer("Small Items Mine"), self.customer("Small Items Other")
		lines = [{"item": charge_item(), "cost": 100, "rate": 200}]
		job, theirs = (submit_job(make(customer=c, cost_table=list(lines))) for c in (mine, other))
		draft = make(customer=mine)
		closed = submit_job(make(customer=mine, cost_table=list(lines)))
		frappe.db.set_value("Operations", closed.name, "operations_status", "Closed")
		self.assertEqual(self.found(mine), [job.name])
		self.assertEqual(self.found(mine, job.name[-5:]), [job.name])
		self.assertNotIn(draft.name, self.found(mine))
		self.assertEqual(self.found(other), [theirs.name])

		shared = submit_job(make(customer=other, secondary_customers=[{"customer": mine}], cost_table=list(lines)))
		self.assertEqual(set(self.found(mine)), {job.name, shared.name})


class TestOneJobPerForm(Base):
	def setUp(self):
		super().setUp()
		self.token = frappe.generate_hash(length=20)
		self.addCleanup(frappe.cache.delete_value, f"freight_job_form:{self.token}")

	def test_the_same_form_sent_twice_makes_one_job(self):
		job = make(form_token=self.token)
		frappe.db.after_commit.run()
		with self.assertRaises(frappe.ValidationError) as caught:
			make(form_token=self.token)
		self.assertIn(job.name, str(caught.exception))
		# The saved job itself still saves, with the token on it.
		job.form_token = self.token
		job.save()
		# Another form, and one with no token, are not affected.
		self.assertNotEqual(make(form_token=self.token + "x").name, make().name)

	def test_a_save_that_failed_can_be_tried_again(self):
		make(form_token=self.token)
		frappe.db.after_commit.reset()
		self.assertTrue(make(form_token=self.token).name)

	def test_a_deleted_job_does_not_block_its_form(self):
		frappe.cache.set_value(f"freight_job_form:{self.token}", "J-NOT-THERE", expires_in_sec=60)
		self.assertTrue(make(form_token=self.token).name)

	def test_an_odd_token_is_ignored(self):
		for token in ("", "x" * 65, 5, ["a"]):
			self.assertIsNone(job_form._key(frappe._dict(form_token=token)))


def new_supplier(**values):
	return (
		frappe.get_doc(
			{"doctype": "Supplier", "supplier_name": f"Small Items {frappe.generate_hash(length=6)}", "country": "China", **values}
		)
		.insert(ignore_permissions=True, ignore_mandatory=True)
		.name
	)


class TestBillSupplier(Base):
	def bill(self, *suppliers, cost=3750):
		from forwarding.forwarding.doctype.operations.operations import make_purchase_invoice

		rows = [{"item": charge_item(), "supplier": s, "cost": cost, "rate": 5000} for s in suppliers]
		return make_purchase_invoice(submit_job(make(cost_table=rows)).name)

	def test_the_one_supplier_is_filled(self):
		supplier = new_supplier()
		bill = self.bill(supplier, supplier)
		self.assertEqual(bill.supplier, supplier)
		self.assertTrue(bill.credit_to)
		self.assertEqual([r.rate for r in bill.items], [3750, 3750])

	def test_several_suppliers_or_none_are_left_to_the_user(self):
		self.assertFalse(self.bill(new_supplier(), new_supplier()).supplier)
		bill = self.bill(None)
		self.assertFalse(bill.supplier)
		self.assertFalse(bill.credit_to)

	def test_a_usd_supplier_gets_the_amount_in_usd(self):
		supplier = new_supplier(default_currency="USD")
		with patch("erpnext.setup.utils.get_exchange_rate", return_value=3.75):
			bill = self.bill(supplier)
		self.assertEqual((bill.supplier, bill.currency, bill.conversion_rate), (supplier, "USD", 3.75))
		self.assertEqual(bill.items[0].rate, 1000)
		self.assertEqual(bill.base_total, 3750)
		self.assertEqual(frappe.db.get_value("Account", bill.credit_to, "account_currency"), "USD")

	def test_the_charges_tab_names_the_supplier(self):
		from forwarding.api import job_360

		supplier = new_supplier()
		job = submit_job(make(cost_table=[{"item": charge_item(), "supplier": supplier, "cost": 100, "rate": 200}]))
		self.assertEqual(job_360.get(job.name)["charges"][0]["supplier"], supplier)


class TestInvoiceContainers(Base):
	def listed(self, *rows):
		from forwarding.invoice_print import invoice_containers

		return invoice_containers(make(container_details=list(rows)).name)

	def test_same_containers_print_once(self):
		hc = {"size": "40", "container_type": None}
		out = self.listed(*[hc] * 4, {"container_no": "MSCU4821356", "size": "20"})
		self.assertEqual(out.listed, ["MSCU4821356 – 20'", "4 × 40'"])
		self.assertEqual((out.total, out.more, out.summary), (5, 0, ""))

	def test_a_long_list_still_counts_every_container(self):
		out = self.listed(*[{"container_no": f"MSCU{n:07}", "size": "40"} for n in range(14)], *[{"size": "20"}] * 3)
		self.assertEqual((len(out.listed), out.more, out.total), (12, 5, 17))
		self.assertEqual(out.summary, "14 × 40', 3 × 20'")


class TestQuoteCharges(Base):
	def quote(self, customer, **values):
		from forwarding.tests.test_customer_360 import make_quote

		return make_quote(customer, validity_in_days=5, submit=True, items=[{"item": charge_item(), "rate": 300, "units": 2}], **values)

	def test_charges_are_added_below_the_estimate(self):
		from forwarding.quote_to_job import add_quote_charges

		job = make(cost_table=[{"item": charge_item(), "cost": 10, "rate": 20}])
		quote = self.quote(job.customer)
		out = add_quote_charges(quote.name, frappe.as_json(job))
		self.assertEqual([r.rate for r in out.cost_table], [20, 600])
		self.assertEqual((out.name, out.date, out.from_quotation), (job.name, job.date, quote.name))
		out.save()
		self.assertEqual(len(frappe.get_doc("Operations", job.name).cost_table), 2)
		self.assertRaisesRegex(frappe.ValidationError, "already on this job", add_quote_charges, quote.name, frappe.as_json(out))

	def test_another_customers_quote_or_a_submitted_job_is_refused(self):
		from forwarding.quote_to_job import add_quote_charges

		other = frappe.get_doc(
			{"doctype": "Customer", "customer_name": frappe.generate_hash(length=8), "customer_type": "Individual", "customer_group": "OVERSEAS"}
		).insert(ignore_permissions=True, ignore_mandatory=True)
		job = make(cost_table=[{"item": charge_item(), "cost": 10, "rate": 20}])
		self.assertRaisesRegex(frappe.ValidationError, "another customer", add_quote_charges, self.quote(other.name).name, frappe.as_json(job))
		quote = self.quote(job.customer)
		self.assertRaisesRegex(frappe.ValidationError, "draft", add_quote_charges, quote.name, frappe.as_json(submit_job(job)))


class TestQuotationsAreQuotes(Base):
	SCRIPT = """frappe.ui.form.on('Operations', { refresh(frm) {
            frm.add_custom_button(__('Quotation'), function () {
                erpnext.utils.map_current_doc({
                    method: "forwarding.custom_methods.make_operations",
                    source_doctype: "Quotation",
                    target: frm,
                    get_query_filters: {
                        company: frm.doc.company,
                        docstatus: 1
                    }
                });
            }, __("Get items from"));
            keep_me();
} });"""

	def test_the_button_offers_quotes(self):
		from forwarding.patches.v1_0.quotes_not_quotations import fixed_script

		fixed = fixed_script(self.SCRIPT)
		self.assertIn('source_doctype: "Quote"', fixed)
		self.assertIn("add_quote_charges", fixed)
		self.assertNotIn("custom_methods.make_operations", fixed)
		self.assertIn('}, __("Get items from"));\n            keep_me();', fixed)
		self.assertEqual(fixed_script(fixed), fixed)

	def test_the_customer_page_counts_quotes(self):
		from forwarding.patches.v1_0.quotes_not_quotations import execute

		frappe.db.delete("DocType Link", {"parent": "Customer", "group": "Quotations"})
		frappe.get_doc(
			{
				"doctype": "DocType Link", "parent": "Customer", "parenttype": "DocType", "parentfield": "links", "custom": 1,
				"link_doctype": "Quotation", "link_fieldname": "party_name", "group": "Quotations",
			}
		).db_insert()
		execute()
		links = frappe.get_all("DocType Link", filters={"parent": "Customer", "group": "Quotations"}, fields=["link_doctype", "link_fieldname"])
		self.assertEqual([(d.link_doctype, d.link_fieldname) for d in links], [("Quote", "customer")])


class TestVouchers(Base):
	def test_empty_fields_print_blank(self):
		from forwarding.invoice_print import TAG

		supplier = new_supplier()
		job = submit_job(make(cost_table=[{"item": charge_item(), "supplier": supplier, "cost": 100, "rate": 200}]))
		from forwarding.forwarding.doctype.operations.operations import make_purchase_invoice

		bill = make_purchase_invoice(job.name)
		bill.bill_no = frappe.generate_hash(length=8)
		bill.cost_center = frappe.db.get_value("Cost Center", {"company": job.company, "is_group": 0}, "name")
		bill.insert(ignore_permissions=True)
		bill.submit()
		self.assertEqual(frappe.db.get_value("Print Format", "Purchase Auditing Voucher", "module"), "Forwarding")
		text = TAG.sub(" ", frappe.get_print("Purchase Invoice", bill.name, "Purchase Auditing Voucher"))
		self.assertIn(supplier, text)
		self.assertNotIn("None", text)
