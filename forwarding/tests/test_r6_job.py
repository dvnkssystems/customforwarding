# Copyright (c) 2026, DVNKS Systems and contributors
"""Round 6 job fixes (Simran): no new Sales Invoice on a job on hold (H5),
Reopen a closed job (H11), Opportunity > Create > Quote (H14), the stock
"Delivery Notes (POD)" menu entry (H22) and Container Booking Request's job
and customer. Uses the site's own masters; everything is rolled back."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe

from forwarding import invoice_guard, quote
from forwarding.api import job_lifecycle
from forwarding.forwarding.doctype.container_booking_request.container_booking_request import (
	ContainerBookingRequest,
)
from forwarding.forwarding.doctype.operations.operations import make_sales_invoice as map_sales_invoice
from forwarding.patches.v1_0 import r6_hide_stock_pod_menu
from forwarding.tests.test_job_360 import make_sales_invoice
from forwarding.tests.test_r2_job_lifecycle import LifecycleCase, submitted


class R6Case(LifecycleCase):
	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")


def set_status(job, status, reason=None):
	doc = frappe.get_doc("Operations", job.name)
	doc.operations_status = status
	if reason is not None:
		doc.hold_reason = reason
	# Frappe records no history in tests unless told to.
	doc.save(ignore_version=False)


def status_of(job):
	return frappe.db.get_value("Operations", job.name, "operations_status")


class TestNoInvoiceOnHold(R6Case):
	def test_mapper_refuses_a_job_on_hold_naming_job_and_reason(self):
		job = submitted()
		set_status(job, "On Hold", "Customer dispute")
		self.assertThrowsNaming(lambda: map_sales_invoice(job.name), job.name, "on hold", "Customer dispute", "Resume")

	def test_new_invoice_refused_on_save(self):
		job = submitted()
		set_status(job, "On Hold", "Unpaid")
		self.assertThrowsNaming(lambda: make_sales_invoice(job, submit=False), job.name, "Unpaid")

	def test_no_reason_still_names_the_job(self):
		job = submitted()
		set_status(job, "On Hold", "")
		self.assertThrowsNaming(lambda: make_sales_invoice(job, submit=False), job.name, "on hold")

	def test_invoice_made_before_the_hold_still_saves(self):
		job = submitted()
		si = make_sales_invoice(job, submit=False)
		set_status(job, "On Hold", "Unpaid")
		si.reload()
		si.remarks = "edited while held"
		si.save()
		si.submit()
		self.assertEqual(si.docstatus, 1)

	def test_supplier_invoice_not_held(self):
		job = submitted()
		set_status(job, "On Hold", "Unpaid")
		pi = frappe.new_doc("Purchase Invoice")
		pi.operations = job.name
		invoice_guard.validate(pi)

	def test_resumed_job_invoices_again(self):
		job = submitted()
		set_status(job, "On Hold", "Unpaid")
		job_lifecycle.resume_job(job.name)
		self.assertEqual(map_sales_invoice(job.name).operations, job.name)


class TestReopen(R6Case):
	def test_back_to_open(self):
		job = submitted()
		set_status(job, "Closed")
		self.assertEqual(job_lifecycle.reopen_job(job.name)["operations_status"], "Open")
		self.assertEqual(status_of(job), "Open")

	def test_back_to_the_status_before_closing(self):
		job = submitted()
		set_status(job, "Delivered")
		set_status(job, "Closed")
		job_lifecycle.reopen_job(job.name)
		self.assertEqual(status_of(job), "Delivered")

	def test_closed_while_on_hold_goes_back_on_hold(self):
		job = submitted()
		set_status(job, "On Hold", "Dispute")
		set_status(job, "Closed")
		job_lifecycle.reopen_job(job.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, ["operations_status", "hold_reason"]), ("On Hold", "Dispute"))

	def test_only_a_closed_job(self):
		job = submitted()
		self.assertThrowsNaming(lambda: job_lifecycle.reopen_job(job.name), job.name, "not closed")

	def test_needs_write_permission(self):
		job = submitted()
		set_status(job, "Closed")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, job_lifecycle.reopen_job, job.name)
		frappe.set_user("Administrator")
		self.assertEqual(status_of(job), "Closed")


class TestQuoteFromOpportunity(R6Case):
	def opportunity(self, party_type, party):
		opp = frappe.get_doc(
			{
				"doctype": "Opportunity",
				"opportunity_from": party_type,
				"party_name": party,
				"company": frappe.db.get_value("Company", {}, "name"),
			}
		)
		opp.insert(ignore_permissions=True, ignore_mandatory=True)
		return opp

	def lead(self):
		lead = frappe.get_doc({"doctype": "Lead", "lead_name": "R6 Opp Lead", "company_name": "R6 Opp Co"})
		lead.insert(ignore_permissions=True, ignore_mandatory=True)
		return lead

	def test_customer(self):
		customer = frappe.db.get_value("Customer", {"disabled": 0}, ["name", "customer_name"], as_dict=True)
		q = quote.make_quote_from_opportunity(self.opportunity("Customer", customer.name).name)
		self.assertEqual((q.doctype, q.quote_to, q.customer, q.lead, q.party_name), ("Quote", "Customer", customer.name, None, customer.customer_name))
		self.assertTrue(q.is_new())

	def test_lead_as_prospect(self):
		lead = self.lead()
		q = quote.make_quote_from_opportunity(self.opportunity("Lead", lead.name).name)
		self.assertEqual((q.quote_to, q.lead, q.customer, q.party_name), ("Prospect", lead.name, None, "R6 Opp Co"))

	def test_converted_lead_quotes_its_customer(self):
		lead = self.lead()
		customer = frappe.db.get_value("Customer", {"disabled": 0}, "name")
		with patch.object(quote, "converted_customer", return_value=customer):
			q = quote.make_quote_from_opportunity(self.opportunity("Lead", lead.name).name)
		self.assertEqual((q.quote_to, q.customer, q.lead), ("Customer", customer, None))

	def test_desk_create_quotation_is_routed_here(self):
		self.assertEqual(
			frappe.get_hooks("override_whitelisted_methods")["erpnext.crm.doctype.opportunity.opportunity.make_quotation"],
			["forwarding.quote.make_quote_from_opportunity"],
		)

	def test_get_items_into_an_open_quotation_stays_erpnext(self):
		with patch("erpnext.crm.doctype.opportunity.opportunity.make_quotation", return_value="erpnext") as erp:
			self.assertEqual(quote.make_quote_from_opportunity("OPP-X", target_doc="{}"), "erpnext")
		erp.assert_called_once_with("OPP-X", "{}")


class TestStockPodMenu(R6Case):
	def setUp(self):
		super().setUp()
		if not frappe.db.exists("DocType", "Custom UI Sidebar Item"):
			self.skipTest("custom_ui not installed")

	def entry(self, label, target="Delivery Note"):
		doc = frappe.get_doc(
			{"doctype": "Custom UI Sidebar Item", "item_label": label, "item_type": "Link", "target_doctype": target, "is_active": 1}
		)
		doc.insert(ignore_permissions=True, ignore_mandatory=True, set_name=f"R6 test / {label}")
		return doc.name

	def test_pod_entry_switched_off_others_kept(self):
		pod = self.entry("R6 Delivery Notes (POD)")
		other = self.entry("R6 Delivery Notes")
		trips = self.entry("R6 Delivery Trips", "Delivery Trip")
		with patch.object(frappe.db, "count", return_value=0):
			r6_hide_stock_pod_menu.execute()
		active = lambda n: frappe.db.get_value("Custom UI Sidebar Item", n, "is_active")
		self.assertEqual([active(pod), active(other), active(trips)], [0, 1, 1])

	def test_kept_where_delivery_notes_are_used(self):
		pod = self.entry("R6 Delivery Notes (POD)")
		with patch.object(frappe.db, "count", return_value=3):
			r6_hide_stock_pod_menu.execute()
		self.assertEqual(frappe.db.get_value("Custom UI Sidebar Item", pod, "is_active"), 1)


class TestContainerBookingRequest(R6Case):
	"""The controller's rule, on a booking built in memory: the site's table
	gets the two columns at the next migrate."""

	def booking(self, new=True, before=None, **values):
		doc = frappe.new_doc("Container Booking Request")
		doc.update(values)
		if not new:
			doc.name = "CBR-R6"
			doc.get_doc_before_save = lambda: SimpleNamespace(get=(before or {}).get)
		doc.is_new = lambda: new
		return doc

	def test_new_needs_job_and_customer(self):
		with self.assertRaises(frappe.MandatoryError):
			ContainerBookingRequest.validate(self.booking())

	def test_customer_comes_from_the_job(self):
		job = submitted()
		doc = self.booking(operations=job.name)
		ContainerBookingRequest.validate(doc)
		self.assertEqual(doc.customer, job.customer)

	def test_chosen_customer_kept(self):
		job = submitted()
		other = frappe.db.get_value("Customer", {"disabled": 0, "name": ["!=", job.customer]}, "name")
		doc = self.booking(operations=job.name, customer=other)
		ContainerBookingRequest.validate(doc)
		self.assertEqual(doc.customer, other)

	def test_old_booking_without_them_still_saves(self):
		ContainerBookingRequest.validate(self.booking(new=False, before={}))

	def test_once_set_cannot_be_cleared(self):
		with self.assertRaises(frappe.MandatoryError):
			ContainerBookingRequest.validate(self.booking(new=False, before={"operations": "J-1", "customer": "C"}))

	def test_json_requires_them_on_new_only(self):
		import json

		path = frappe.get_app_path("forwarding", "forwarding", "doctype", "container_booking_request", "container_booking_request.json")
		fields = {f["fieldname"]: f for f in json.load(open(path))["fields"]}
		self.assertEqual(
			[(fields[f]["options"], fields[f].get("reqd"), fields[f]["mandatory_depends_on"]) for f in ("operations", "customer")],
			[("Operations", None, "eval:doc.__islocal"), ("Customer", None, "eval:doc.__islocal")],
		)
		self.assertEqual(fields["customer"]["fetch_from"], "operations.customer")
