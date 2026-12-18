# Copyright (c) 2026, DVNKS Systems and contributors
"""Job numbers (R3, Simran): the year from the job's Date, a counter per year
shared by every prefix, no number spent by a save that fails; the quote's Lead
picker leaves out converted leads.

Runs against the site's own masters; everything is rolled back."""

import json

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import cint

from forwarding import naming, quote
from forwarding.patches.v1_0 import r3_job_number_per_year, r3_quote_lead_picker
from forwarding.tests.test_job_360 import CUSTOMER, _first, any_service_scope


def counter(year):
	row = frappe.db.sql("select current from `tabSeries` where name = %s", naming.job_counter_key(year))
	return cint(row[0][0]) if row else None


def blank_counter():
	row = frappe.db.sql("select current from `tabSeries` where name = ''")
	return cint(row[0][0]) if row else 0


def drop_counter(year):
	frappe.db.sql("delete from `tabSeries` where name = %s", naming.job_counter_key(year))


def job_doc(date, scope=True, **values):
	return frappe.get_doc(
		{
			"doctype": "Operations",
			"company": _first("Company"),
			"customer": CUSTOMER,
			"branch": _first("Branch", {"abbreviation": ["is", "set"]}),
			"job_type": "Import",
			"mode_of_shipment": "Air",
			"scope_of_work": any_service_scope() if scope else None,
			"date": date,
			**values,
		}
	)


def serial(name):
	return cint(name.split("-")[4])


class TestJobNumbers(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.db.rollback()

	def test_year_comes_from_the_job_date_and_restarts_each_january(self):
		drop_counter(2031)
		first = job_doc("2031-01-05").insert(ignore_permissions=True)
		second = job_doc("2031-02-01", job_type="Export").insert(ignore_permissions=True)
		self.assertEqual(first.name.split("-")[3], "31")
		self.assertEqual(serial(first.name), 1)
		# Shared across prefixes (IM, EX, modes, branches) within the year.
		self.assertEqual(serial(second.name), 2)
		self.assertEqual(first.operation_id, first.name)
		self.assertEqual(counter(2031), 2)

	def test_another_year_is_not_touched(self):
		drop_counter(2031)
		drop_counter(2032)
		job_doc("2031-03-01").insert(ignore_permissions=True)
		blank = blank_counter()
		job = job_doc("2032-01-02").insert(ignore_permissions=True)
		self.assertEqual(serial(job.name), 1)
		self.assertEqual(counter(2031), 1)
		# The blank row other DocTypes share is no longer drawn by jobs.
		self.assertEqual(blank_counter(), blank)

	def test_current_year_continues_from_the_old_counter(self):
		year = r3_job_number_per_year.latest_job_year()
		self.assertTrue(year, "the site has numbered jobs")
		drop_counter(year)
		expected = max(blank_counter(), naming.highest_job_number(year))
		r3_job_number_per_year.execute()
		self.assertEqual(counter(year), expected)
		# Run again: the counter it made is kept.
		r3_job_number_per_year.execute()
		self.assertEqual(counter(year), expected)
		job = job_doc(f"{year}-06-01").insert(ignore_permissions=True)
		self.assertEqual(serial(job.name), expected + 1)
		self.assertEqual(job.name.split("-")[3], str(year)[2:])

	def test_a_year_first_used_starts_above_numbers_in_use(self):
		drop_counter(2033)
		job = job_doc("2033-05-01").insert(ignore_permissions=True)
		drop_counter(2033)  # as if the counter row was lost
		self.assertEqual(naming.highest_job_number(2033), 1)
		again = job_doc("2033-05-02").insert(ignore_permissions=True)
		self.assertEqual(serial(again.name), 2)
		self.assertNotEqual(job.name, again.name)

	def test_failed_save_does_not_spend_a_number(self):
		drop_counter(2034)
		job_doc("2034-01-10").insert(ignore_permissions=True)
		before, blank = counter(2034), blank_counter()
		with self.assertRaises(frappe.ValidationError):
			# "Scope of Work missing": refused in validate.
			job_doc("2034-01-11", scope=False).insert(ignore_permissions=True)
		# Checked before any rollback: the number was never drawn.
		self.assertEqual(counter(2034), before)
		self.assertEqual(blank_counter(), blank)
		job = job_doc("2034-01-11").insert(ignore_permissions=True)
		self.assertEqual(serial(job.name), before + 1)

	def test_same_document_saved_again_after_a_failure(self):
		drop_counter(2035)
		job = job_doc("2035-01-10", scope=False)
		with self.assertRaises(frappe.ValidationError):
			job.insert(ignore_permissions=True)
		self.assertIsNone(counter(2035))
		job.scope_of_work = any_service_scope()
		job.insert(ignore_permissions=True)
		self.assertEqual(serial(job.name), 1)
		self.assertTrue(frappe.db.exists("Operations", job.name))
		for row in job.get_all_children():
			self.assertEqual(row.parent, job.name)

	def test_date_changed_after_naming_keeps_the_name(self):
		drop_counter(2036)
		job = job_doc("2036-12-30").insert(ignore_permissions=True)
		name = job.name
		job.date = "2036-12-31"
		job.save(ignore_permissions=True)
		self.assertEqual(job.name, name)

	def test_clean_start_steps_a_year_counter_back(self):
		drop_counter(2038)
		job_doc("2038-01-03").insert(ignore_permissions=True)
		frappe.db.sql("update `tabSeries` set current = 40 where name = %s", naming.job_counter_key(2038))
		naming.reset_job_counters()
		self.assertEqual(counter(2038), 1)

	def test_amended_names_count_towards_the_highest(self):
		pattern = "{branch_abb}-{job_type_abb}-{mos_abb}-{YY}-{#####}"
		with self.subTest("regex"):
			names = ["J-IM-S-37-00004", "J-EX-A-37-00009-1", "J-IM-S-38-00050", "R-IM-T-36-00070"]
			original = frappe.get_all
			try:
				frappe.get_all = lambda *a, **k: names
				self.assertEqual(naming.highest_job_number(2037, pattern=pattern), 9)
			finally:
				frappe.get_all = original

	def test_build_name_uses_job_date(self):
		job = job_doc("2027-01-05")
		job.branch_abb, job.job_type_abb, job.mos_abb = "J", "IM", "S"
		self.assertEqual(
			naming.build_job_name(job, 1, "{branch_abb}-{job_type_abb}-{mos_abb}-{YY}-{#####}"), "J-IM-S-27-00001"
		)


class TestQuoteLeadPicker(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache(doctype="Quote")

	def test_converted_leads_are_left_out(self):
		r3_quote_lead_picker.execute()
		field = frappe.get_meta("Quote").get_field("lead")
		self.assertEqual(json.loads(field.link_filters), [["Lead", "status", "!=", "Converted"]])
		# Twice is harmless.
		r3_quote_lead_picker.execute()
		self.assertEqual(
			frappe.db.count("Property Setter", {"doc_type": "Quote", "field_name": "lead", "property": "link_filters"}), 1
		)

	def test_missing_lead_says_lead(self):
		doc = frappe._dict(quote_to=quote.PROSPECT, lead=None)
		with self.assertRaises(frappe.MandatoryError) as raised:
			quote.set_party(doc)
		self.assertIn("Lead", str(raised.exception))
		self.assertNotIn("Prospect", str(raised.exception))
