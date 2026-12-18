# Copyright (c) 2026, DVNKS Systems and contributors
"""The job and ledger detail reports in another currency (ONE Freight, 17 Dec).
Choosing one crashed: ERPNext's converter now takes the filters, not the company."""

from importlib import import_module
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

ENTRY = {
	"account": "x", "account_currency": "SAR", "debit": 375.0, "credit": 0.0,
	"debit_in_account_currency": 375.0, "credit_in_account_currency": 0.0,
}


class TestReportCurrency(IntegrationTestCase):
	def entries(self, report, currency):
		module = import_module(f"forwarding.forwarding.report.{report}.{report}")
		company = frappe.get_all("Company", filters={"default_currency": "SAR"}, pluck="name", limit=1)[0]
		filters = frappe._dict(company=company, from_date=nowdate(), to_date=nowdate(), presentation_currency=currency)
		with patch.object(module.frappe.db, "sql", return_value=[frappe._dict(ENTRY)]), patch.object(
			module, "get_conditions", return_value=""
		), patch("erpnext.accounts.report.utils.get_rate_as_at", return_value=3.75):
			return module.get_gl_entries(filters, [])

	def test_amounts_are_converted(self):
		for report in ("detailed_job_report", "detailed_report"):
			self.assertEqual(self.entries(report, "USD")[0].debit, 100, report)
