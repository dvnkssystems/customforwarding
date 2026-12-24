# Copyright (c) 2026, DVNKS Systems and contributors
"""Job numbers counted per prefix (Royal Eagle, Dec 2026): with
"job_number_scope": "prefix" in site_config, R-IM-S-26-00136 follows
R-IM-S-26-00135 whatever other branches, job types and modes did.
Everything is rolled back."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding import naming
from forwarding.tests.test_r3_num import counter, drop_counter, job_doc, serial

PER_PREFIX = {"job_number_scope": "prefix"}


def series(key):
	row = frappe.db.sql("select current from `tabSeries` where name = %s", key)
	return int(row[0][0]) if row else None


def drop_prefix_counters(year):
	frappe.db.sql("delete from `tabSeries` where name like %s", (f"Operations {year} %",))


class TestJobNumberPerPrefix(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.db.rollback()

	def test_switch_is_off_unless_set(self):
		with patch.dict(frappe.conf, {"job_number_scope": None}):
			self.assertFalse(naming.numbers_per_prefix())
		with patch.dict(frappe.conf, PER_PREFIX):
			self.assertTrue(naming.numbers_per_prefix())

	def test_each_prefix_counts_on_its_own(self):
		drop_counter(2041)
		drop_prefix_counters(2041)
		with patch.dict(frappe.conf, PER_PREFIX):
			air = job_doc("2041-01-05").insert(ignore_permissions=True)
			air2 = job_doc("2041-01-06").insert(ignore_permissions=True)
			export = job_doc("2041-01-07", job_type="Export").insert(ignore_permissions=True)
		self.assertEqual([serial(air.name), serial(air2.name), serial(export.name)], [1, 2, 1])
		self.assertNotEqual(air.name.rsplit("-", 1)[0], export.name.rsplit("-", 1)[0])
		# The year's shared counter is not used.
		self.assertIsNone(counter(2041))
		prefix = naming.job_prefix(air)
		self.assertTrue(air.name.startswith(prefix))
		self.assertEqual(series(naming.job_counter_key(2041, prefix)), 2)

	def test_a_new_prefix_counter_starts_above_numbers_in_use(self):
		drop_prefix_counters(2042)
		with patch.dict(frappe.conf, PER_PREFIX):
			first = job_doc("2042-03-01").insert(ignore_permissions=True)
			drop_prefix_counters(2042)  # as if it never existed: an existing site switching over
			second = job_doc("2042-03-02").insert(ignore_permissions=True)
			nxt = job_doc("2042-03-03")
			nxt.branch_abb, nxt.job_type_abb, nxt.mos_abb = first.branch_abb, first.job_type_abb, first.mos_abb
			self.assertEqual(naming.peek_job_name(nxt)[-5:], "00003")
		self.assertEqual([serial(first.name), serial(second.name)], [1, 2])

	def test_clean_start_steps_a_prefix_counter_back(self):
		drop_prefix_counters(2043)
		with patch.dict(frappe.conf, PER_PREFIX):
			job = job_doc("2043-02-01").insert(ignore_permissions=True)
		key = naming.job_counter_key(2043, naming.job_prefix(job))
		frappe.db.sql("update `tabSeries` set current = 40 where name = %s", key)
		naming.reset_job_counters()
		self.assertEqual(series(key), 1)

	def test_shared_counting_unchanged_without_the_switch(self):
		drop_counter(2044)
		with patch.dict(frappe.conf, {"job_number_scope": None}):
			a = job_doc("2044-01-05").insert(ignore_permissions=True)
			b = job_doc("2044-01-06", job_type="Export").insert(ignore_permissions=True)
		self.assertEqual([serial(a.name), serial(b.name)], [1, 2])
		self.assertEqual(counter(2044), 2)
