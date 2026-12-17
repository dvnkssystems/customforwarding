# Copyright (c) 2026, DVNKS Systems and contributors
"""H4: reports the app prints itself carry the company letterhead."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.api.report_print import letterhead


class TestReportLetterhead(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		self.company = frappe.db.get_value("Company", {}, "name")
		self.head = frappe.get_doc(
			{
				"doctype": "Letter Head",
				"letter_head_name": f"_T-H4-{frappe.generate_hash(length=6)}",
				"source": "HTML",
				"content": '<img src="/files/h4.png"><b>{{ doc.company }}</b>',
				"footer_source": "HTML",
				"footer": "<i>H4-FOOTER</i>",
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Company", self.company, "default_letter_head", self.head.name)

	def test_the_companys_letterhead(self):
		out = letterhead(self.company)
		self.assertIn(self.company, out.header)
		self.assertIn("H4-FOOTER", out.footer)
		# The PDF is not rendered from the site, so the logo's address is complete.
		self.assertRegex(out.header, r'src="https?://[^"]+/files/h4\.png"')

	def test_an_unknown_or_unreadable_company_gets_the_default(self):
		with patch("forwarding.api.report_print.company_letterhead") as asked:
			letterhead("_No such company")
			letterhead()
			with patch("frappe.has_permission", return_value=False):
				letterhead(self.company)
			letterhead(self.company)
		self.assertEqual([c.args[0] for c in asked.call_args_list], [None, None, None, self.company])
