# Copyright (c) 2026, DVNKS Systems and contributors
"""H16: a customer or BL already in the system is warned about, not refused.
Everything is rolled back."""

import random

import frappe
from frappe.tests import IntegrationTestCase

from forwarding import duplicates
from forwarding.api.job_lifecycle import amend_job
from forwarding.tests.test_customer_360 import make_customer
from forwarding.tests.test_job_360 import make


class TestDuplicates(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		self.number = str(random.randint(10**9, 10**10 - 1))
		self.customer = make_customer(cr_no=self.number)
		self.bl = f"TSTBL{self.number}"
		frappe.clear_messages()

	def warnings(self):
		found = [m.get("message") for m in frappe.get_message_log() if m.get("title") == "Possible duplicate"]
		frappe.clear_messages()
		return found

	def job(self, **values):
		return make(customer=self.customer.name, **values)

	def test_customer_with_the_same_cr_no_saves_with_a_warning(self):
		second = make_customer(cr_no=self.number)
		self.assertTrue(frappe.db.exists("Customer", second.name))
		(message,) = self.warnings()
		self.assertIn(f"{self.number} is already on customer {self.customer.name}", message)

	def test_customer_with_the_same_name(self):
		found = duplicates.find("Customer", {"customer_name": self.customer.customer_name})
		self.assertEqual([r["names"] for r in found], [[self.customer.name]])

	def test_same_vat_number(self):
		if not frappe.get_meta("Customer").has_field("custom_vat_registration_number"):
			self.skipTest("ksa_compliance is not installed")
		self.customer.db_set("custom_vat_registration_number", f"3{self.number}0003")
		found = duplicates.find("Customer", {"custom_vat_registration_number": f"3{self.number}0003"})
		self.assertEqual(found[0]["names"], [self.customer.name])

	def test_a_customer_is_not_its_own_duplicate_and_old_ones_stay_quiet(self):
		make_customer(cr_no=self.number)
		frappe.clear_messages()
		self.customer.reload()
		self.customer.website = "example.com"
		self.customer.save()
		self.assertFalse(self.warnings())

	def test_two_jobs_with_one_bl(self):
		first = self.job(awb_number=self.bl)
		self.assertFalse(self.warnings())
		second = self.job(awb_number=f" {self.bl[:5].lower()}-{self.bl[5:]}")
		(message,) = self.warnings()
		self.assertIn(f"is already on job {first.name}", message)
		second.cargo_description = "Nothing about the BL"
		second.save()
		self.assertFalse(self.warnings())

	def test_a_consolidation_is_not_a_duplicate(self):
		first = self.job(awb_number=self.bl, house_number=f"H1{self.number}")
		self.warnings()
		self.job(awb_number=self.bl, house_number=f"H2{self.number}")
		self.assertFalse(self.warnings())
		self.job(awb_number=self.bl, house_number=f"H1{self.number}")
		(message,) = self.warnings()
		self.assertEqual(message.count(first.name), 2, "the master and the house BL both say it")

	def test_cancelled_jobs_and_their_amendment_do_not_count(self):
		job = self.job(awb_number=self.bl)
		job.db_set("docstatus", 2)
		amended = frappe.get_doc(amend_job(job.name))
		self.assertEqual(amended.awb_number, self.bl, "Amend keeps the BL")
		self.assertFalse(duplicates.find("Operations", amended))

	def test_placeholders_are_not_numbers(self):
		for value in ("TBA", "N/A", "00000", "-", "", None):
			self.assertFalse(duplicates.is_number(value), value)
		self.assertTrue(duplicates.is_number("065-46256534"))

	def test_notice_for_the_form(self):
		job = self.job(awb_number=self.bl)
		ask = lambda name=None: duplicates.duplicate_notice("Operations", frappe.as_json({"awb_number": self.bl}), name)
		self.assertIn(job.name, ask()[0])
		self.assertEqual(ask(job.name), [])
		self.assertRaises(frappe.ValidationError, duplicates.duplicate_notice, "User", {"name": "x"})
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, ask)
