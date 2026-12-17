# Copyright (c) 2026, DVNKS Systems and contributors
"""ONE Freight retest, 17 Dec 2026: what was still open after C1-C9, H1-H3.
Everything is rolled back."""

import json
from unittest.mock import patch

import frappe
from frappe.desk.search import search_link
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from forwarding import expense_claim, job_request, payment_request
from forwarding.patches.v1_0 import direct_payment_requests, quote_prints, quote_prints_customer
from forwarding.tests.test_job_360 import add_estimate, make

DIRECT_PAYMENT_SCRIPT = """frappe.ui.form.on('Direct Payment', {
	refresh (frm) {
	cur_frm.set_query("shipment_payment_request", "shipping_payment", function(doc, cdt, cdn) {
			 {
				return {
					filters: {
						'docstatus': 1,
						'status': "Pending"
						
					}
				};
			}
        })
        
    cur_frm.fields_dict['account'].grid.get_field('account').get_query = function(doc, cdt, cdn) {
	return { filters:{ "company": cur_frm.doc.company } }
 }
	}
})
frappe.ui.form.on('Shipping Payment Request Table', {
	shipment_payment_request:function(frm,cdt,cdn) {
        frappe.model.with_doc("Shipment Payment Request", row.shipment_payment_request , function() {
            cur_frm.refresh_field('shipping_payment_request_details')
        });
	}
})
"""


def spr(**values):
	company = frappe.db.get_value("Company", {}, "name")
	doc = frappe.get_doc({"doctype": "Shipment Payment Request", "company": company, "date": nowdate(), **values})
	doc.flags.ignore_mandatory = doc.flags.ignore_links = True
	doc.insert(ignore_permissions=True)
	doc.db_set("docstatus", 1)
	return doc


def direct_payment(request, docstatus):
	doc = frappe.get_doc(
		{
			"doctype": "Direct Payment",
			"naming_series": "TEST-DP-.####",
			"company": request.company,
			"date": nowdate(),
			"shipping_payment": [{"shipment_payment_request": request.name}],
		}
	)
	doc.flags.ignore_mandatory = doc.flags.ignore_links = True
	doc.insert(ignore_permissions=True)
	doc.db_set("docstatus", docstatus)
	return doc


class TestDirectPaymentPicker(IntegrationTestCase):
	def found(self, request, **filters):
		rows = search_link(
			doctype="Shipment Payment Request",
			txt=request.name,
			query="forwarding.payment_request.unpaid_requests",
			filters=json.dumps({"company": request.company, **filters}),
			reference_doctype="Shipping Payment Request Table",
		)
		return request.name in [r["value"] for r in rows]

	def test_a_submitted_request_is_found(self):
		self.assertTrue(self.found(spr()))

	def test_drafts_and_other_companies_are_not(self):
		request = spr()
		self.assertFalse(self.found(request, company="Some Other Company"))
		request.db_set("docstatus", 0)
		self.assertFalse(self.found(request))

	def test_a_paid_request_is_not_offered_again(self):
		request = spr()
		payment = direct_payment(request, 1)
		self.assertFalse(self.found(request))
		# The payment itself still shows its own request.
		self.assertTrue(self.found(request, direct_payment=payment.name))
		payment.db_set("docstatus", 2)
		self.assertTrue(self.found(request))

	def test_a_draft_payment_does_not_use_it_up(self):
		request = spr()
		direct_payment(request, 0)
		self.assertTrue(self.found(request))

	def test_needs_read_permission(self):
		request = spr()
		with self.set_user("Guest"), self.assertRaises(frappe.PermissionError):
			payment_request.unpaid_requests("Shipment Payment Request", request.name, "name", 0, 10, {})


class TestDirectPaymentScript(IntegrationTestCase):
	def test_query_is_replaced_and_the_rest_kept(self):
		fixed = direct_payment_requests.fixed_script(DIRECT_PAYMENT_SCRIPT)
		self.assertNotIn("'status'", fixed)
		self.assertIn("forwarding.payment_request.unpaid_requests", fixed)
		self.assertIn("cur_frm.fields_dict['account']", fixed)
		self.assertIn('cur_frm.set_value("amt"', fixed)
		self.assertEqual(fixed.count("{"), fixed.count("}"))
		self.assertEqual(fixed.count("("), fixed.count(")"))

	def test_twice_changes_nothing(self):
		once = direct_payment_requests.fixed_script(DIRECT_PAYMENT_SCRIPT)
		self.assertEqual(direct_payment_requests.fixed_script(once), once)

	def test_other_scripts_are_left_alone(self):
		other = "frappe.ui.form.on('Direct Payment', { refresh(frm) {} });"
		self.assertEqual(direct_payment_requests.fixed_script(other), other)


class TestQuotePrints(IntegrationTestCase):
	HTML = (
		'<table><tr>\n<td class="qlabel">Consignee :</td><td>x</td></tr></table>'
		'Prepared By : {{ doc.prepared_by_name or "" }}<br>\n   Phone : {{ doc.prepared_by_phone or "" }}'
	)

	def render(self, **doc):
		return frappe.render_template(quote_prints_customer.corrected(self.HTML), {"doc": frappe._dict(doc)})

	def test_customer_is_printed(self):
		self.assertIn("Al Jazera", self.render(party_name="Al Jazera"))

	def test_phone_only_when_there_is_one(self):
		self.assertNotIn("Phone", self.render(party_name="A"))
		self.assertIn("Phone : 0541655067", self.render(party_name="A", prepared_by_phone="0541655067"))

	def test_twice_changes_nothing(self):
		once = quote_prints_customer.corrected(self.HTML)
		self.assertEqual(quote_prints_customer.corrected(once), once)

	def test_site_formats(self):
		for name in quote_prints.FORMATS:
			if not frappe.db.exists("Print Format", name):
				continue
			quote_prints.execute()
			quote_prints_customer.execute()
			data = frappe.db.get_value("Print Format", name, "format_data")
			self.assertIn("Customer :", data)
			heading = next(b for b in json.loads(data) if b.get("fieldname") == "print_heading_template")
			self.assertNotIn("doc.name", heading["options"])


class TestExpenseClaim(IntegrationTestCase):
	def test_carries_the_job(self):
		job = add_estimate(make())
		job.db_set("docstatus", 1)
		claim = expense_claim.make_expense_claim(job.name)
		self.assertEqual(claim.company, job.company)
		self.assertEqual(claim.exchange_rate, 1)
		self.assertEqual(claim.branch, job.branch)
		self.assertTrue(claim.project)
		for row in (claim, claim.expenses[0]):
			self.assertEqual(row.project, job.project or job.name)
			self.assertEqual(row.cost_center, job.cost_center)

	def test_a_draft_or_cancelled_job_is_refused(self):
		job = make()
		self.assertRaises(frappe.ValidationError, expense_claim.make_expense_claim, job.name)
		job.db_set("docstatus", 2)
		self.assertRaises(frappe.ValidationError, expense_claim.make_expense_claim, job.name)


class TestVoucherJob(IntegrationTestCase):
	def test_cancelled_job_is_refused(self):
		job = make()
		job.db_set("docstatus", 2)
		voucher = frappe.get_doc({"doctype": "Freight Voucher", "voucher_type": "CPV", "freight_job": job.name})
		self.assertRaises(frappe.ValidationError, voucher.validate)
		job.db_set("docstatus", 1)
		voucher.validate()

	def test_picker_leaves_cancelled_jobs_out(self):
		df = frappe.get_meta("Freight Voucher").get_field("freight_job")
		self.assertEqual(json.loads(df.link_filters), [["Operations", "docstatus", "!=", 2]])


class TestJobRequest(IntegrationTestCase):
	def request(self, **values):
		doc = frappe.get_doc(
			{
				"doctype": "Freight Job Request",
				"partner_company": "TEST-DVNKS Nobody",
				"partner_email": "nobody@example.com",
				"job_type": "Import",
				"mode_of_shipment": "Sea",
				"cargo_description": "Tiles",
				"weight": 1200,
				"volume": 22.5,
				**values,
			}
		)
		return doc.insert(ignore_permissions=True)

	def test_public_form_fills_the_fields(self):
		from forwarding.api import submit_job_request

		payload = {
			"partner_company": "TEST-DVNKS Portal",
			"partner_email": "portal@example.com",
			"partner_phone": "+966 50 000 0000",
			"job_type": "Export",
			"mode_of_shipment": "Air",
			"volume": "3.5",
			"special_instructions": "Phone: +966 50 000 0000\nMode of shipment: Air\nEstimated volume: 3.5 CBM\n\nCall first",
		}
		with patch.object(frappe.db, "commit"):
			name = submit_job_request.__wrapped__.__wrapped__(payload)["name"]
		doc = frappe.get_doc("Freight Job Request", name)
		self.assertEqual((doc.mode_of_shipment, doc.partner_phone, doc.volume), ("Air", "+966 50 000 0000", 3.5))
		self.assertEqual(doc.special_instructions, "Call first")

	def test_an_older_form_keeps_its_lines(self):
		text = "Phone: 123\nMode of shipment: Air\n\nCall first"
		self.assertEqual(job_request.without_field_lines({"special_instructions": text}), text)

	def test_staff_are_told(self):
		with patch.object(job_request, "enqueue_create_notification") as notify, patch.object(
			job_request, "_users_with", return_value=["ops@example.com"]
		):
			doc = self.request(partner_company="<b>X</b>")
		users, note = notify.call_args.args
		self.assertEqual(users, ["ops@example.com"])
		self.assertEqual(note["document_name"], doc.name)
		self.assertNotIn("<b>X", note["subject"])

	def test_job_from_request(self):
		customer = frappe.get_all("Customer", filters={"disabled": 0}, fields=["name", "customer_name"], limit=1)[0]
		request = self.request(partner_company=customer.customer_name)
		job = job_request.make_job(request.name)
		self.assertTrue(job.is_new())
		self.assertEqual((job.mode_of_shipment, job.job_type, job.cargo_description), ("Sea", "Import", "Tiles"))
		self.assertEqual((job.gross_weight, job.cbm), (1200, 22.5))
		self.assertEqual(job.freight_job_request, request.name)

	def test_unknown_company_is_not_guessed(self):
		request = self.request()
		self.assertFalse(job_request.make_job(request.name).customer)
		quote = job_request.make_quote(request.name)
		self.assertEqual((quote.quote_to, quote.mode), ("Prospect", "SEA"))

	def test_saving_the_job_links_the_request_and_deleting_it_frees_it(self):
		request = self.request()
		job = make(freight_job_request=request.name)
		request.reload()
		self.assertEqual((request.status, request.linked_job), ("Linked", job.name))
		self.assertRaises(frappe.ValidationError, job_request.make_job, request.name)
		frappe.delete_doc("Operations", job.name, ignore_permissions=True)
		request.reload()
		self.assertEqual((request.status, request.linked_job), ("Pending", None))
