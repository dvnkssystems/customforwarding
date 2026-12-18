# Copyright (c) 2026, DVNKS Systems and contributors
"""Simran's 17 Dec retest, second group: drivers for Delivery Trip, and an
invoice with no items refused in plain words."""

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.party_360 import default_company
from forwarding.tests.test_supplier_360 import make_supplier


def make_driver(**values):
	return frappe.get_doc(
		{"doctype": "Freight Driver", "driver_name": f"RT Driver {frappe.generate_hash(length=6)}", **values}
	).insert(ignore_permissions=True)


class TestDriverForDeliveryTrip(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_new_driver_gets_an_erpnext_driver(self):
		fd = make_driver(mobile_no="0500000000", license_no="L-1")
		fd.reload()
		self.assertTrue(fd.driver)
		d = frappe.get_doc("Driver", fd.driver)
		self.assertEqual((d.full_name, d.cell_number, d.license_number, d.status), (fd.driver_name, "0500000000", "L-1", "Active"))

	def test_changes_follow_and_no_second_driver(self):
		fd = make_driver()
		fd.reload()
		before = frappe.db.count("Driver")
		fd.mobile_no = "0511111111"
		fd.save(ignore_permissions=True)
		self.assertEqual(frappe.db.count("Driver"), before)
		self.assertEqual(frappe.db.get_value("Driver", fd.driver, "cell_number"), "0511111111")

	def test_deleted_driver_is_no_longer_offered(self):
		fd = make_driver()
		fd.reload()
		name = fd.driver
		fd.delete(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Driver", name, "status"), "Left")

	def test_patch_covers_existing_drivers(self):
		from forwarding.patches.v1_0.freight_driver_to_driver import execute

		fd = make_driver()
		fd.db_set("driver", None)
		execute()
		self.assertTrue(frappe.db.get_value("Freight Driver", fd.name, "driver"))


class TestInvoiceWithoutItems(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def check(self, doc):
		with self.assertRaisesRegex(frappe.ValidationError, "Add at least one item"):
			doc.insert(ignore_permissions=True)

	def test_sales_invoice(self):
		customer = frappe.get_all("Customer", pluck="name", limit=1)[0]
		self.check(frappe.get_doc({"doctype": "Sales Invoice", "company": default_company(), "customer": customer, "items": []}))

	def test_purchase_invoice(self):
		self.check(
			frappe.get_doc(
				{"doctype": "Purchase Invoice", "company": default_company(), "supplier": make_supplier().name, "items": [{"qty": 1, "rate": 0}]}
			)
		)
