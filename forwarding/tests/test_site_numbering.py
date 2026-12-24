# Copyright (c) 2026, DVNKS Systems and contributors
"""Each site keeps its own invoice and journal numbering.

Royal Eagle numbers Sales Invoices per branch ({b_abb}SI-.#### → RSI-0574,
JSI-1136) and journals JV-.YY.-; ONE Freight uses JSI-.YY.-.#### and
ACC-JV-.YYYY.-. The app used to ship ONE Freight's naming_series defaults as
Property Setters, so every migrate on Royal Eagle reset its numbering.
"""

import json
import os
from types import SimpleNamespace

import frappe
from frappe.tests import IntegrationTestCase

import forwarding
from forwarding.purchase_invoice import branch_for_naming


def _custom(name):
	path = os.path.join(os.path.dirname(forwarding.__file__), "forwarding", "custom", f"{name}.json")
	with open(path) as f:
		return json.load(f)


class _Doc(SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)


class TestSiteNumbering(IntegrationTestCase):
	def test_app_ships_no_naming_series_for_invoices_or_journals(self):
		for name in ("sales_invoice", "journal_entry"):
			setters = [p for p in _custom(name).get("property_setters", []) if p.get("field_name") == "naming_series"]
			self.assertEqual(setters, [], name)

	def test_sales_invoice_fills_branch_letter_before_naming(self):
		hooks = frappe.get_hooks("doc_events").get("Sales Invoice", {}).get("before_insert", [])
		self.assertIn("forwarding.purchase_invoice.branch_for_naming", hooks)

	def test_branch_letter_comes_from_the_branch(self):
		branch = frappe.get_doc({"doctype": "Branch", "branch": "_Test Numbering Branch"})
		if branch.meta.has_field("abbreviation"):
			branch.abbreviation = "R"
		branch.insert(ignore_if_duplicate=True)
		if not frappe.get_meta("Branch").has_field("abbreviation"):
			self.skipTest("Branch has no abbreviation field on this site")
		doc = _Doc(operations=None, branch="_Test Numbering Branch", b_abb=None,
			meta=SimpleNamespace(has_field=lambda f: f in ("branch", "b_abb")))
		branch_for_naming(doc)
		self.assertEqual(doc.b_abb, "R")
