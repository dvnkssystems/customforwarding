# Copyright (c) 2026, DVNKS Systems and contributors
"""A customer marked "Is Consignee" keeps a Consignee of the same name (ONE Freight, 22 Dec)."""

import frappe
from frappe.tests import IntegrationTestCase

from forwarding import customer_consignee

NAME = "Consignee Flag Test Co"


def customer(**values):
	doc = frappe.new_doc("Customer")
	doc.update({"customer_name": NAME, "is_consignee": 1, **values})
	doc.name = NAME
	return doc


class TestCustomerConsignee(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_field_on_customer(self):
		field = frappe.get_meta("Customer").get_field("is_consignee")
		self.assertEqual((field.fieldtype, field.label), ("Check", "Is Consignee"))

	def test_consignee_not_created_by_hand(self):
		# "User Cannot Create": no New / "Create a new Consignee" in the UI;
		# the Is Consignee flag (server side) still creates them.
		self.assertEqual(frappe.get_meta("Consignee").in_create, 1)

	def test_marked_customer_gets_a_consignee(self):
		frappe.db.delete("Consignee", {"name": NAME})
		customer_consignee.sync_consignee(customer())
		self.assertTrue(frappe.db.exists("Consignee", NAME))
		customer_consignee.sync_consignee(customer())  # again: no duplicate, no error
		self.assertEqual(frappe.db.count("Consignee", {"name": NAME}), 1)

	def test_unmarked_customer_is_left_alone(self):
		frappe.db.delete("Consignee", {"name": NAME})
		customer_consignee.sync_consignee(customer(is_consignee=0))
		self.assertFalse(frappe.db.exists("Consignee", NAME))

	def test_only_empty_consignee_details_are_filled(self):
		details = {"name_ar": "شركة", "vat_number": "300000000000003", "cr_number": "7000000000", "phone": "", "address": "Jeddah"}
		current = {"vat_number": "311111111100003", "address": "  "}
		fields = {"name_ar", "vat_number", "address", "phone"}  # this site has no cr_number field
		self.assertEqual(
			customer_consignee.missing_values(details, current, fields),
			{"name_ar": "شركة", "address": "Jeddah"},
		)

	def test_vat_from_either_customer_field(self):
		self.assertEqual(customer_consignee.customer_details(customer(tax_id="3001"))["vat_number"], "3001")
		self.assertEqual(
			customer_consignee.customer_details(customer(tax_id="3001", custom_vat_registration_number="3002"))["vat_number"],
			"3002",
		)

	def test_customer_360_says_whether_a_consignee(self):
		from forwarding import party_360

		for flag in (1, 0):
			details = party_360.party_details(customer(is_consignee=flag), None)
			self.assertEqual(details["is_consignee"], flag)
