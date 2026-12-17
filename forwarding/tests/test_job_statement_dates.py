# Copyright (c) 2026, DVNKS Systems and contributors
"""Freight Job Statement: From Date and To Date each narrow the jobs on their
own. From Date alone used to be ignored, so the report listed every job."""

from unittest import TestCase
from unittest.mock import patch

from forwarding.forwarding.report.freight_job_statement import freight_job_statement as report


class TestJobStatementDates(TestCase):
	def date_condition(self, **filters):
		with patch.object(report.frappe, "get_all", return_value=[]) as get_all:
			report.get_data(filters)
		return get_all.call_args.kwargs["filters"].get("date")

	def test_from_date_alone(self):
		self.assertEqual(self.date_condition(from_date="2026-12-01"), [">=", "2026-12-01"])

	def test_to_date_alone(self):
		self.assertEqual(self.date_condition(to_date="2026-12-31"), ["<=", "2026-12-31"])

	def test_both_dates(self):
		self.assertEqual(
			self.date_condition(from_date="2026-12-01", to_date="2026-12-31"),
			["between", ["2026-12-01", "2026-12-31"]],
		)

	def test_no_dates(self):
		self.assertIsNone(self.date_condition(customer="Test Customer"))
