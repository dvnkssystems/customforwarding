# Copyright (c) 2026, DVNKS Systems and contributors
"""Freight Job Statement: From Date and To Date each narrow the jobs on their
own. From Date alone used to be ignored, so the report listed every job."""

from datetime import date
from unittest import TestCase
from unittest.mock import patch

from forwarding.forwarding.report.freight_job_statement import freight_job_statement as report


class TestJobStatementDates(TestCase):
	def query(self, **filters):
		"""(the SQL's job conditions, its values) for the filters."""
		with patch.object(report.frappe.db, "sql", return_value=[]) as sql:
			report.get_data(filters)
		query, values = sql.call_args.args[:2]
		where = query.split("WHERE", 2)[-1].split("ORDER BY")[0] if query.count("WHERE") > 1 else ""
		return where, values

	def test_from_date_alone(self):
		where, values = self.query(from_date="2026-12-01")
		self.assertIn("o.date >= %(from_date)s", where)
		self.assertNotIn("to_date", where)
		self.assertEqual(values["from_date"], date(2026, 12, 1))

	def test_to_date_alone(self):
		where, values = self.query(to_date="2026-12-31")
		self.assertIn("o.date <= %(to_date)s", where)
		self.assertNotIn("from_date", where)
		self.assertEqual(values["to_date"], date(2026, 12, 31))

	def test_both_dates(self):
		where, values = self.query(from_date="2026-12-01", to_date="2026-12-31")
		self.assertIn("o.date >= %(from_date)s", where)
		self.assertIn("o.date <= %(to_date)s", where)

	def test_no_dates(self):
		where, values = self.query(customer="Test Customer")
		self.assertNotIn("o.date", where)
		self.assertEqual(values, {"customer": "Test Customer"})
