# Copyright (c) 2026, DVNKS Systems and contributors
"""H9: the job page lists files attached to the job, and its submitted bills;
its Connections name the invoices. Everything is rolled back."""

import frappe
from frappe.utils import nowdate

from forwarding.api import job_360
from forwarding.tests.test_job_360 import make
from forwarding.tests.test_r3_corrections import R3Case


class TestJobPage(R3Case):
	def setUp(self):
		super().setUp()
		self.job = make()

	def attach(self, doctype="Operations", name=None):
		return frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"_T-H9-{frappe.generate_hash(length=6)}.txt",
				"content": frappe.generate_hash(length=20),
				"attached_to_doctype": doctype,
				"attached_to_name": name or self.job.name,
				"is_private": 1,
			}
		).insert(ignore_permissions=True)

	def attached(self):
		return [d for d in job_360.get(self.job.name)["documents"] if d.get("attached")]

	def test_an_attached_file_is_listed_at_once_and_goes_when_deleted(self):
		before = job_360.get(self.job.name)  # cached
		file = self.attach()
		(row,) = self.attached()
		self.assertEqual(
			(row["document"], row["attach"], row["received"], row["source_name"], row["unit"]),
			(file.file_name, file.file_url, 1, self.job.name, None),
		)
		# The counts are the checklist's: a loose file is not a document received.
		after = job_360.get(self.job.name)
		for key in ("docs_received", "docs_total", "pending_documents"):
			self.assertEqual(after["kpis"][key], before["kpis"][key])
		self.assertEqual(after["banners"], before["banners"])
		frappe.delete_doc("File", file.name, ignore_permissions=True)
		self.assertEqual(self.attached(), [])

	def test_a_checklist_file_is_not_listed_twice(self):
		document = frappe.db.get_value("Document List", {}, "name") or frappe.get_doc(
			{"doctype": "Document List", "document_name": "_T-H9"}
		).insert(ignore_permissions=True, ignore_mandatory=True).name
		file = self.attach()
		job_360.add_document(self.job.name, document, file.file_url)
		self.assertEqual(self.attached(), [])
		self.assertEqual([d["attach"] for d in job_360.get(self.job.name)["documents"]].count(file.file_url), 1)

	def test_another_jobs_file_stays_there(self):
		self.attach(name=make().name)
		self.assertEqual(self.attached(), [])

	def test_a_submitted_bill_is_on_the_page_and_in_connections(self):
		# Written straight to the table: only the listing is tested here.
		bill = frappe.new_doc("Purchase Invoice")
		bill.update(
			{
				"name": f"_T-H9-{frappe.generate_hash(length=8)}",
				"company": self.job.company,
				"operations": self.job.name,
				"posting_date": nowdate(),
				"docstatus": 1,
				"status": "Unpaid",
			}
		)
		bill.db_insert()
		rows = {r["name"]: r["docstatus"] for r in job_360.build(self.job.name)["invoices"]["purchase"]}
		self.assertEqual(rows, {bill.name: 1})

		path = frappe.get_app_path("forwarding", "forwarding", "doctype", "operations", "operations.json")
		links = {l["link_doctype"]: l["link_fieldname"] for l in frappe.get_file_json(path)["links"]}
		for doctype in ("Sales Invoice", "Purchase Invoice"):
			self.assertTrue(frappe.get_meta(doctype).has_field(links[doctype]))
		self.assertEqual(frappe.db.count("Purchase Invoice", {links["Purchase Invoice"]: self.job.name}), 1)
