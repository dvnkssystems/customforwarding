# Copyright (c) 2026, DVNKS Systems and contributors
"""Royal Eagle #13: a new Scope of Work list from 1 Jan 2027, and Services
that come from the scope.

- A scope is offered to jobs dated within its Offered From / Until; the
  picker lists only those, and a scope added to a job must be offered on its
  date. A job keeps a scope it already holds.
- On a site that hides the job's Services field, the job's services follow
  its scopes, mode and job type.
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding import services
from forwarding.tests.test_job_360 import make
from forwarding.tests.test_r2_services_scope import FREEHAND, SEA_IMPORT_CLEARANCE, rows

NEW_SCOPE = "_Test Freight and Clearance 2027"
OLD_SCOPE = "_Test Port to Port 2026"
FREIGHT_ONLY = "_Test Freight 2027"


def make_scope(name, types, available_from=None, available_until=None):
	if frappe.db.exists("Scope Of Work", name):
		frappe.delete_doc("Scope Of Work", name, force=True)
	return frappe.get_doc(
		{
			"doctype": "Scope Of Work",
			"scope_of_work": name,
			"abbreviation": name[-6:],
			"available_from": available_from,
			"available_until": available_until,
			"allowed_service_types": [{"service_type": t} for t in types],
		}
	).insert(ignore_permissions=True)


def job_on(day, scope_names, **values):
	return make(
		date=day,
		mode_of_shipment="Sea",
		job_type="Import",
		scope_of_work=scope_names[0],
		scopes_of_work=[{"scope_of_work": n} for n in scope_names],
		**values,
	)


class ScopeCase(IntegrationTestCase):
	def setUp(self):
		make_scope(NEW_SCOPE, ["Freight Forwarding", "Customs Clearance"], available_from="2027-01-01")
		make_scope(FREIGHT_ONLY, ["Freight Forwarding"], available_from="2027-01-01")
		make_scope(OLD_SCOPE, ["Freight Forwarding"], available_until="2026-12-31")


class TestScopeOffered(ScopeCase):
	def picked(self, day):
		found = services.scope_query("Scope Of Work", "_Test", "name", 0, 50, {"date": day})
		return {r[0] for r in found}

	def test_picker_lists_scopes_offered_on_the_job_date(self):
		self.assertEqual(self.picked("2026-12-30") & {NEW_SCOPE, OLD_SCOPE}, {OLD_SCOPE})
		self.assertEqual(self.picked("2027-01-02") & {NEW_SCOPE, OLD_SCOPE}, {NEW_SCOPE})

	def test_picker_leaves_out_excluded_scopes(self):
		found = services.scope_query(
			"Scope Of Work", "_Test", "name", 0, 50, {"date": "2027-01-02", "exclude": [NEW_SCOPE]}
		)
		self.assertNotIn(NEW_SCOPE, {r[0] for r in found})

	def test_new_job_refuses_a_scope_not_offered_on_its_date(self):
		with self.assertRaises(frappe.ValidationError) as caught:
			job_on("2027-01-05", [OLD_SCOPE])
		self.assertIn("not offered", str(caught.exception))

	def test_existing_job_keeps_its_old_scope(self):
		job = job_on("2026-12-20", [OLD_SCOPE])
		job.db_set("date", "2027-01-05")
		job.reload()
		job.remarks = "edited after the cut-off"
		job.save(ignore_permissions=True)
		self.assertEqual(services.job_scopes(job), [OLD_SCOPE])

	def test_new_job_takes_a_new_scope(self):
		job = job_on("2027-01-05", [NEW_SCOPE])
		self.assertEqual(services.job_scopes(job), [NEW_SCOPE])


class TestServicesFollowScope(ScopeCase):
	def test_visible_services_field_keeps_the_chosen_services(self):
		with patch.object(services, "services_follow_scope", return_value=False):
			job = job_on("2027-01-05", [NEW_SCOPE], services=rows(FREEHAND))
		self.assertEqual(services.job_codes(job), [FREEHAND])

	def test_hidden_services_come_from_the_scope(self):
		with patch.object(services, "services_follow_scope", return_value=True):
			job = job_on("2027-01-05", [NEW_SCOPE])
			expected = services.default_codes("Import", "Sea", [NEW_SCOPE])
			self.assertEqual(services.job_codes(job), expected)
			types = {services.code_service_type(c) for c in services.job_codes(job)}
			self.assertTrue({"Freight Forwarding", "Customs Clearance"} <= types, types)
			self.assertEqual((job.svc_freight_forwarding, job.svc_customs_clearance), (1, 1))

	def test_hidden_services_follow_a_scope_change(self):
		with patch.object(services, "services_follow_scope", return_value=True):
			job = job_on("2027-01-05", [NEW_SCOPE])
			job.set("scopes_of_work", [{"scope_of_work": FREIGHT_ONLY}])
			job.scope_of_work = FREIGHT_ONLY
			job.save(ignore_permissions=True)
			types = {services.code_service_type(c) for c in services.job_codes(job)}
			self.assertEqual(types, {"Freight Forwarding"})
			self.assertEqual(job.svc_customs_clearance, 0)

	def test_follows_only_when_the_site_hides_services(self):
		job = frappe.new_doc("Operations")
		hidden = bool(job.meta.get_field("services").hidden)
		self.assertEqual(services.services_follow_scope(job), hidden)
		self.assertIn(SEA_IMPORT_CLEARANCE, frappe.get_all("Freight Activity Code", pluck="name"))
