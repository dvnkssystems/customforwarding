# Copyright (c) 2026, DVNKS Systems and contributors
"""H7: changing a job's port changes its country with it."""

import unittest

import frappe

from forwarding.tests.test_r3_corrections import R3Case, make, port_in


def port_outside(*countries):
	name = frappe.db.get_value(
		"Port", {"country": ["not in", [*countries, "Saudi Arabia", "All Territories"]], "mode_of_shipment": "Air"}, "name"
	)
	if not name:
		raise unittest.SkipTest("needs ports in three countries")
	return name


def country(port):
	return frappe.db.get_value("Port", port, "country")


class TestPortCountries(R3Case):
	def setUp(self):
		super().setUp()
		self.first = port_outside()
		self.second = port_outside(country(self.first))
		self.job = make(job_type="Import", port_of_loading=self.first, port_of_destination=port_in(True))
		self.job.reload()

	def test_a_changed_port_brings_its_country(self):
		self.assertEqual(self.job.loading_country, country(self.first))
		self.job.port_of_loading = self.second
		self.job.save()
		self.assertEqual(self.job.loading_country, country(self.second))
		self.assertEqual(self.job.destination_country, "Saudi Arabia")

	def test_the_reported_job(self):
		# Loading Country stuck on Saudi Arabia from the port before.
		self.job.db_set("loading_country", "Saudi Arabia")
		self.job.reload()
		self.job.port_of_loading = self.second
		self.job.save()
		self.assertEqual(self.job.loading_country, country(self.second))

	def test_import_turned_into_export(self):
		saudi = self.job.port_of_destination
		self.job.update({"job_type": "Export", "port_of_loading": saudi, "port_of_destination": self.second})
		self.job.save()
		self.assertEqual(self.job.loading_country, "Saudi Arabia")
		self.assertEqual(self.job.destination_country, country(self.second))

	def test_a_country_typed_by_hand_is_kept(self):
		onward = country(port_outside(country(self.first), country(self.second)))
		self.job.update({"port_of_loading": self.second, "loading_country": onward})
		self.job.save()
		self.assertEqual(self.job.loading_country, onward)
		self.job.reload()
		self.job.save()  # nor does a later save undo it
		self.assertEqual(self.job.loading_country, onward)
