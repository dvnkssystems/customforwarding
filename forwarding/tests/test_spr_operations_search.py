# Copyright (c) 2026, DVNKS Systems and contributors
"""Shipment Payment Request: the Operations search finds the job (C5).
Everything is rolled back."""

from unittest.mock import patch

import frappe
from frappe.desk.search import search_link
from frappe.tests import IntegrationTestCase

from forwarding.patches.v1_0 import spr_operations_search
from forwarding.patches.v1_0.spr_operations_search import MARKER, fixed_script
from forwarding.tests.test_job_360 import make

# The query as the client's "Shipment Payment Request-Form" Client Script has it.
CLIENT_SCRIPT = """frappe.ui.form.on('Shipment Payment Request', {
	refresh(frm) {
    cur_frm.fields_dict['shipping_payment_request_details'].grid.get_field('project').get_query = function(doc, cdt, cdn) {
        var child = locals[cdt][cdn];

	return {
	 "filters": [
                ["Project", "cost_center", "=", child.cost_center ],
                ["Project", "status", "!=", "Completed"]
            ]
	    }
    }
        cur_frm.fields_dict['shipping_payment_request_details'].grid.get_field('cost_center').get_query = function(doc, cdt, cdn) {
	return {
		filters:{
		    "company": cur_frm.doc.company
		        }
	        }
 }

    }
})

//filter for item based on project in cost table
cur_frm.fields_dict['shipping_payment_request_details'].grid.get_field('item').get_query = function(doc, cdt, cdn) {
const child = locals[cdt][cdn]
	return {
	   	query: "forwarding.custom_methods.item_query",
		filters:{
		    "project": child.project,
		}
	}
}
"""


class TestScriptFix(IntegrationTestCase):
	def test_cost_center_filter_only_when_the_row_has_one(self):
		fixed = fixed_script(CLIENT_SCRIPT)
		self.assertNotIn('["Project", "cost_center", "=", child.cost_center ]', fixed)
		self.assertIn('if (child.cost_center) filters.push(["Project", "cost_center", "=", child.cost_center]);', fixed)
		self.assertIn('["Project", "status", "!=", "Completed"]', fixed)
		self.assertIn('["Project", "company", "=", cur_frm.doc.company]', fixed)

	def test_rest_of_the_script_is_kept(self):
		fixed = fixed_script(CLIENT_SCRIPT)
		self.assertIn("grid.get_field('cost_center').get_query", fixed)
		self.assertIn('query: "forwarding.custom_methods.item_query"', fixed)
		self.assertEqual(fixed.count("get_field('project').get_query"), 1)

	def test_picking_a_job_fills_the_cost_center(self):
		fixed = fixed_script(CLIENT_SCRIPT)
		self.assertIn('frappe.db.get_value("Project", child.project, "cost_center")', fixed)

	def test_twice_changes_nothing(self):
		once = fixed_script(CLIENT_SCRIPT)
		self.assertEqual(fixed_script(once), once)
		self.assertEqual(once.count(MARKER), 2)

	def test_other_scripts_are_left_alone(self):
		other = "frappe.ui.form.on('Shipment Payment Request', { refresh(frm) {} });"
		self.assertEqual(fixed_script(other), other)
		self.assertEqual(fixed_script(""), "")


class TestSearch(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		patcher = patch("frappe.model.document.run_server_script_for_doc_event")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.job = make()
		self.assertTrue(frappe.db.exists("Project", self.job.name))
		# As on the live site, where every job's Project carries its branch's.
		self.cost_center = frappe.db.get_value("Cost Center", {"company": self.job.company, "is_group": 0}, "name")
		frappe.db.set_value("Project", self.job.name, "cost_center", self.cost_center)
		self.number = self.job.name.rsplit("-", 1)[-1]

	def found(self, filters):
		rows = search_link(
			"Project", self.number, filters=filters, page_length=50,
			reference_doctype="Shipment Payment Request Details",
		)
		return {row["value"] for row in rows}

	def test_old_query_on_a_new_row_found_nothing(self):
		old = [["Project", "cost_center", "=", None], ["Project", "status", "!=", "Completed"]]
		self.assertNotIn(self.job.name, self.found(old))

	def test_new_query_on_a_new_row_finds_the_job(self):
		new = [["Project", "status", "!=", "Completed"], ["Project", "company", "=", self.job.company]]
		self.assertIn(self.job.name, self.found(new))

	def test_new_query_with_the_rows_cost_center(self):
		base = [["Project", "status", "!=", "Completed"], ["Project", "company", "=", self.job.company]]
		self.assertIn(self.job.name, self.found(base + [["Project", "cost_center", "=", self.cost_center]]))
		self.assertNotIn(self.job.name, self.found(base + [["Project", "cost_center", "=", "No Such CC"]]))

	def test_completed_jobs_stay_out(self):
		frappe.db.set_value("Project", self.job.name, "status", "Completed")
		new = [["Project", "status", "!=", "Completed"], ["Project", "company", "=", self.job.company]]
		self.assertNotIn(self.job.name, self.found(new))


class TestPatch(IntegrationTestCase):
	def test_rewrites_the_sites_client_script(self):
		frappe.set_user("Administrator")
		name = frappe.db.get_value("Client Script", {"dt": "Shipment Payment Request"}, "name")
		if name:
			frappe.db.set_value("Client Script", name, "script", CLIENT_SCRIPT)
		else:
			name = frappe.get_doc(
				{"doctype": "Client Script", "dt": "Shipment Payment Request", "view": "Form", "enabled": 1, "script": CLIENT_SCRIPT}
			).insert(ignore_permissions=True).name
		spr_operations_search.execute()
		script = frappe.db.get_value("Client Script", name, "script")
		self.assertIn(MARKER, script)
		spr_operations_search.execute()
		self.assertEqual(frappe.db.get_value("Client Script", name, "script"), script)
