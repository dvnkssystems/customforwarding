# Copyright (c) 2026, DVNKS Systems and contributors
"""Per-site job form rules in the New Job Wizard Layout's description (Royal Eagle)."""

from frappe.tests import IntegrationTestCase

from forwarding.api import ui_config


class TestWizardRules(IntegrationTestCase):
	def test_absent_rules_are_all_off(self):
		self.assertEqual(
			ui_config.wizard_rules(None),
			{
				"choice_buttons": [],
				"cargo_step_modes": [],
				"hidden_columns": {},
				"compact_edit": False,
				"document_checklist": False,
				"air_labels": False,
			},
		)

	def test_rules_are_read_and_cleaned(self):
		rules = ui_config.wizard_rules(
			{
				"choice_buttons": ["branch", " job_type ", 3, ""],
				"cargo_step_modes": ["Air", "Sea LCL"],
				"hidden_columns": {"cost_table": ["supplier"], "bad": "x"},
				"compact_edit": True,
				"document_checklist": "yes",
				"unknown": 1,
			}
		)
		self.assertEqual(rules["choice_buttons"], ["branch", "job_type"])
		self.assertEqual(rules["cargo_step_modes"], ["Air", "Sea LCL"])
		self.assertEqual(rules["hidden_columns"], {"cost_table": ["supplier"]})
		self.assertTrue(rules["compact_edit"])
		self.assertFalse(rules["document_checklist"])
		self.assertNotIn("unknown", rules)

	def test_layout_passes_its_rules(self):
		spec = ui_config.WIZARDS["New Job"]
		out = ui_config._wizard_from_layout("New Job", spec, {}, '{"rules": {"compact_edit": true}}')
		self.assertTrue(out["rules"]["compact_edit"])
		self.assertTrue(ui_config.default_wizard("New Job")["rules"] == ui_config.wizard_rules(None))
