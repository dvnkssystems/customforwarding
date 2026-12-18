# Copyright (c) 2026, DVNKS Systems and contributors
"""R4 job fixes (Simran, 18 Dec): a duplicate is a new shipment (H6), a
waybill takes its type and shipper from the job (H10), and a new job needs a
Scope of Work whatever saves it."""

import frappe
from frappe.utils import add_days, getdate, nowdate

from forwarding.api import job_lifecycle
from forwarding.forwarding.doctype.freight_waybill.freight_waybill import get_job_values, waybill_type
from forwarding.patches.v1_0 import r4_job_duplicate_no_copy
from forwarding.tests.test_h11_waybill_from_job import ensure
from forwarding.tests.test_job_360 import make
from forwarding.tests.test_r3_corrections import R3Case, port_in

JOB = "Operations"


class R4Case(R3Case):
	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache(doctype=JOB)


class TestDuplicateIsANewShipment(R4Case):
	def setUp(self):
		super().setUp()
		self.quote = "QT-R4-TEST"
		self.job = make(
			job_type="Import",
			mode_of_shipment="Air",
			date=add_days(nowdate(), -30),
			atd_date=add_days(nowdate(), -20),
			ata_date=add_days(nowdate(), -10),
			awb_number="R4BL0001",
			bayan_no="R4BAYAN",
			cargo_description="R4 cargo",
		)
		# Set after the save: the quote link is a Data field, and a job made
		# from a quote also fills parties from it.
		self.job.db_set("from_quotation", self.quote)
		self.job.reload()
		r4_job_duplicate_no_copy.execute()

	def test_the_fields_are_no_copy(self):
		meta = frappe.get_meta(JOB)
		for fieldname in job_lifecycle.NOT_COPIED:
			if meta.has_field(fieldname):
				self.assertTrue(meta.get_field(fieldname).no_copy, fieldname)
		for kept in ("customer", "job_type", "mode_of_shipment", "cargo_description", "port_of_loading"):
			self.assertFalse(meta.get_field(kept).no_copy, kept)

	def test_the_patch_runs_twice(self):
		r4_job_duplicate_no_copy.execute()
		setters = frappe.get_all(
			"Property Setter", filters={"doc_type": JOB, "property": "no_copy", "field_name": "atd_date"}
		)
		self.assertEqual(len(setters), 1)

	def test_a_duplicate_starts_today_without_the_shipment_facts(self):
		# What the desk's Duplicate does: no_copy fields left out, defaults in.
		copy = frappe.copy_doc(frappe.get_doc(JOB, self.job.name), ignore_no_copy=False)
		for fieldname in ("atd_date", "ata_date", "from_quotation", "awb_number", "bayan_no", "date"):
			self.assertFalse(copy.get(fieldname), fieldname)
		self.assertEqual(copy.customer, self.job.customer)
		self.assertEqual(copy.cargo_description, "R4 cargo")
		copy.insert(ignore_permissions=True)
		self.assertEqual(getdate(copy.date), getdate(nowdate()))
		self.assertEqual(copy.operations_status, "Open")
		self.assertFalse(copy.from_quotation)
		# The source keeps its own.
		self.assertEqual(frappe.db.get_value(JOB, self.job.name, "from_quotation"), self.quote)

	def test_amend_keeps_the_shipment_facts(self):
		self.job.db_set("docstatus", 2)
		amended = job_lifecycle.amend_job(self.job.name)
		self.assertEqual(amended["amended_from"], self.job.name)
		self.assertEqual(getdate(amended["date"]), getdate(self.job.date))
		self.assertEqual(getdate(amended["atd_date"]), getdate(self.job.atd_date))
		self.assertEqual(amended["from_quotation"], self.quote)
		self.assertEqual(amended["awb_number"], "R4BL0001")
		self.assertEqual(amended["bayan_no"], "R4BAYAN")


class TestWaybillFromExportJob(R4Case):
	def job(self, job_type, **values):
		return make(
			job_type=job_type,
			mode_of_shipment="Air",
			port_of_loading=port_in(job_type == "Export"),
			port_of_destination=port_in(job_type != "Export"),
			awb_number=f"R4WB{job_type[:2].upper()}",
			**values,
		)

	def waybill(self, job, **values):
		doc = frappe.new_doc("Freight Waybill")
		doc.update({"freight_job": job.name, **values})
		return doc.insert(ignore_permissions=True)

	def test_types(self):
		self.assertEqual(waybill_type("Export"), "Export")
		self.assertEqual(waybill_type("Import"), "Import")
		self.assertEqual(waybill_type("Local"), "Local Freight")
		self.assertEqual(waybill_type("Others"), "")
		self.assertEqual(waybill_type(None), "")

	def test_an_export_job_gives_an_export_waybill(self):
		job = self.job("Export", shipper=ensure("Shipper", "R4 Shipper"))
		# A new waybill opens as Import, the first of its types.
		wb = self.waybill(job, waybill_type="Import")
		self.assertEqual(wb.waybill_type, "Export")
		self.assertEqual(wb.shipper, "R4 Shipper")
		self.assertEqual(wb.bl_no, job.awb_number)
		self.assertEqual(get_job_values(job.name)["waybill_type"], "Export")

	def test_the_customer_ships_an_export_with_no_shipper(self):
		job = self.job("Export")
		self.assertFalse(job.shipper)
		wb = self.waybill(job, waybill_type="Import")
		self.assertEqual(wb.shipper, job.customer)
		self.assertEqual(get_job_values(job.name)["shipper"], job.customer)

	def test_an_import_job_with_no_shipper_leaves_it_blank(self):
		job = self.job("Import")
		wb = self.waybill(job)
		self.assertEqual(wb.waybill_type, "Import")
		self.assertFalse(wb.shipper)

	def test_a_type_chosen_after_the_job_is_kept(self):
		job = self.job("Export")
		wb = self.waybill(job)
		wb.waybill_type = "Local Freight"
		wb.save()
		wb.reload()
		self.assertEqual(wb.waybill_type, "Local Freight")

	def test_moving_to_an_import_job(self):
		export, imported = self.job("Export"), self.job("Import")
		wb = self.waybill(export)
		self.assertEqual(wb.waybill_type, "Export")
		wb.freight_job = imported.name
		wb.save()
		self.assertEqual(wb.waybill_type, "Import")


class TestScopeOfWorkOnTheServer(R4Case):
	def payload(self):
		job = make(job_type="Import", mode_of_shipment="Air")
		values = {
			k: v
			for k, v in job.as_dict().items()
			if not isinstance(v, list) and k not in ("name", "creation", "modified", "operation_id", "scope_of_work", "project")
		}
		frappe.db.rollback()
		return values

	def test_the_api_refuses_a_job_without_one(self):
		values = self.payload()
		with self.assertRaises(frappe.ValidationError) as caught:
			frappe.client.insert(frappe.as_json({**values, "scopes_of_work": []}))
		self.assertIn("Choose a Scope of Work for the job.", str(caught.exception))

	def test_an_import_is_refused_too(self):
		values = self.payload()
		frappe.flags.in_import = True
		try:
			with self.assertRaises(frappe.ValidationError):
				frappe.get_doc({**values, "doctype": JOB}).insert()
		finally:
			frappe.flags.in_import = False

	def test_a_duplicate_keeps_its_scope(self):
		job = make(job_type="Import", mode_of_shipment="Air")
		copy = frappe.copy_doc(frappe.get_doc(JOB, job.name), ignore_no_copy=False)
		copy.insert(ignore_permissions=True)
		self.assertEqual(copy.scope_of_work, job.scope_of_work)
