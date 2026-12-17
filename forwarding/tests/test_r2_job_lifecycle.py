# Copyright (c) 2026, DVNKS Systems and contributors
"""Round 2, stream 1: cancel, delete and amend a job (R2-09, R2-11, R2-34),
a cancelled job's page and worklist (R2-10, R2-12), cut-offs listed once
(R2-27), the cost row's account (R2-28), commodity matching (R2-31) and the
More menu's new actions. Uses the site's own masters; everything is rolled
back."""

import json
from unittest.mock import patch

import frappe
import frappe.client
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from forwarding import banners
from forwarding.api import job_360, job_lifecycle, service_status
from forwarding.forwarding.doctype.operations.operations import default_expense_account
from forwarding.patches.v1_0 import job_actions_amend_delete
from forwarding.quote_to_job import _match
from forwarding.tests.test_job_360 import ITEM, ensure_submitted, make, make_sales_invoice, submit_job
from forwarding.tests.test_job_360_p2 import make_clearance, make_transportation


def submitted(**values):
	job = make(**values)
	submit_job(job)
	return job


def make_purchase_invoice(job, amount=500, submit=True):
	ensure_submitted(job)
	pi = frappe.get_doc(
		{
			"doctype": "Purchase Invoice",
			"company": job.company,
			"supplier": frappe.db.get_value("Supplier", {"disabled": 0}, "name"),
			"operations": job.name,
			"bill_no": f"B-{frappe.generate_hash(length=6)}",
			"posting_date": nowdate(),
			"due_date": nowdate(),
			"set_posting_time": 1,
			# Both mandatory on this site; the job's own Project.
			"cost_center": frappe.db.get_value("Cost Center", {"company": job.company, "is_group": 0}, "name"),
			"project": job.project or job.name,
			"items": [{"item_code": ITEM, "qty": 1, "rate": amount}],
		}
	)
	pi.insert(ignore_permissions=True)
	if submit:
		pi.submit()
	return pi


class LifecycleCase(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		patcher = patch("frappe.model.document.run_server_script_for_doc_event")
		patcher.start()
		self.addCleanup(patcher.stop)
		frappe.cache.delete_keys("job_360")

	def assertThrowsNaming(self, fn, *names):
		with self.assertRaises(frappe.ValidationError) as caught:
			fn()
		for name in names:
			self.assertIn(name, str(caught.exception))


class TestCancel(LifecycleCase):
	def test_nothing_linked_cancels(self):
		job = submitted()
		job_lifecycle.cancel_job(job.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 2)

	def test_draft_job_cannot_be_cancelled(self):
		job = make()
		self.assertThrowsNaming(lambda: job_lifecycle.cancel_job(job.name), "Only a submitted job")

	def test_blocked_by_submitted_sales_invoice(self):
		job = submitted()
		si = make_sales_invoice(job)
		self.assertThrowsNaming(lambda: job_lifecycle.cancel_job(job.name), si.name, "Cancel")
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 1)

	def test_blocked_by_submitted_purchase_invoice(self):
		job = submitted()
		pi = make_purchase_invoice(job)
		self.assertThrowsNaming(lambda: job_lifecycle.cancel_job(job.name), pi.name)

	def test_blocked_by_transportation(self):
		job = submitted()
		tt = make_transportation(job)
		self.assertThrowsNaming(lambda: job_lifecycle.cancel_job(job.name), tt.name)
		check = job_lifecycle.check(job.name)
		self.assertEqual([r["name"] for r in check["cancel"]["blockers"]], [tt.name])

	def test_cancelled_transportation_preserves_history_and_unblocks_job(self):
		job = submitted()
		tt = make_transportation(job)
		service_status.set_status("Transportation", tt.name, "Cancelled")
		self.assertEqual(frappe.db.get_value("Transportation", tt.name, "transport_status"), "Cancelled")
		tt.reload()
		tt.transport_status = "Planned"
		with self.assertRaises(frappe.ValidationError):
			tt.save()
		self.assertFalse(job_lifecycle.check(job.name)["cancel"]["blockers"])
		job_lifecycle.cancel_job(job.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 2)
		self.assertTrue(frappe.db.exists("Transportation", tt.name))

	def test_cancelled_clearance_preserves_history_and_unblocks_job(self):
		job = submitted()
		cc = make_clearance(job)
		self.assertEqual([r["name"] for r in job_lifecycle.check(job.name)["cancel"]["blockers"]], [cc.name])
		service_status.set_status("Custom Clearance", cc.name, "Cancelled")
		self.assertEqual(frappe.db.get_value("Custom Clearance", cc.name, "clearance_status"), "Cancelled")
		cc.reload()
		cc.clearance_status = "Draft"
		with self.assertRaises(frappe.ValidationError):
			cc.save()
		self.assertFalse(job_lifecycle.check(job.name)["cancel"]["blockers"])
		job_lifecycle.cancel_job(job.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 2)
		self.assertTrue(frappe.db.exists("Custom Clearance", cc.name))

	def test_cancelled_invoice_does_not_block(self):
		job = submitted()
		si = make_sales_invoice(job)
		si.cancel()
		job_lifecycle.cancel_job(job.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 2)

	def test_drafts_block_and_are_never_deleted(self):
		# H10: they used to be deleted with the cancel.
		job = submitted()
		si = make_sales_invoice(job, submit=False)
		pi = make_purchase_invoice(job, submit=False)

		check = job_lifecycle.check(job.name)["cancel"]
		self.assertEqual({(r["name"], r["action"]) for r in check["blockers"]}, {(si.name, "draft"), (pi.name, "draft")})
		self.assertEqual({r["name"] for r in check["drafts"]}, {si.name, pi.name})

		self.assertThrowsNaming(lambda: job_lifecycle.cancel_job(job.name), si.name, pi.name, "cannot be cancelled. Delete")
		# As a page from before H10 sends it, through Frappe's own call.
		with self.assertRaises(frappe.ValidationError):
			frappe.call(job_lifecycle.cancel_job, job=job.name, delete_drafts=1)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 0)
		self.assertEqual(frappe.db.get_value("Purchase Invoice", pi.name, "docstatus"), 0)

		# The user deletes them; then the job goes.
		frappe.delete_doc("Sales Invoice", si.name)
		frappe.delete_doc("Purchase Invoice", pi.name)
		job_lifecycle.cancel_job(job.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 2)

	def test_payments_block_and_are_never_cancelled(self):
		from forwarding.tests.test_job_360 import make_payment

		job = submitted()
		si = make_sales_invoice(job)
		pe = make_payment(si, 100)
		blockers = job_lifecycle.check(job.name)["cancel"]["blockers"]
		self.assertEqual([(r["name"], r["action"]) for r in blockers], [(pe.name, "cancel"), (si.name, "cancel")])
		self.assertThrowsNaming(lambda: job_lifecycle.cancel_job(job.name), pe.name, si.name)
		self.assertEqual(frappe.db.get_value("Payment Entry", pe.name, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "docstatus"), 1)

	def test_draft_voucher_blocks(self):
		job = submitted()
		voucher = frappe.get_doc({"doctype": "Freight Voucher", "freight_job": job.name, "voucher_type": "BCV"})
		voucher.insert(ignore_permissions=True, ignore_mandatory=True)
		blockers = job_lifecycle.check(job.name)["cancel"]["blockers"]
		self.assertEqual([(r["name"], r["action"]) for r in blockers], [(voucher.name, "draft")])

	def test_every_group_is_listed_at_once(self):
		job = submitted()
		si, draft, tt = make_sales_invoice(job), make_sales_invoice(job, submit=False), make_transportation(job)
		self.assertThrowsNaming(
			lambda: job_lifecycle.cancel_job(job.name), "Cancel these first", si.name, "drafts", draft.name, "Cancel Service", tt.name
		)

	def test_the_desks_own_cancel_is_held_to_the_same_rule(self):
		job = submitted()
		tt = make_transportation(job)
		si = make_sales_invoice(job, submit=False)
		self.assertThrowsNaming(lambda: frappe.get_doc("Operations", job.name).cancel(), tt.name, si.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 1)

	def test_needs_the_cancel_right(self):
		job = submitted()
		with patch("frappe.model.document.Document.has_permission", lambda _doc, ptype="read", **_k: ptype != "cancel"):
			self.assertRaises(frappe.PermissionError, job_lifecycle.cancel_job, job.name)
		self.assertEqual(frappe.db.get_value("Operations", job.name, "docstatus"), 1)


class TestCancelledService(LifecycleCase):
	def cancelled(self, make_service, job, **values):
		doc = make_service(job, **values)
		service_status.set_status(doc.doctype, doc.name, "Cancelled")
		return doc.reload()

	def test_has_no_way_back(self):
		job = submitted()
		for make_service in (make_transportation, make_clearance):
			doc = self.cancelled(make_service, job)
			field = service_status.FLOWS[doc.doctype]["field"]
			state = service_status.get_status(doc.doctype, doc.name)
			self.assertEqual((state["next_status"], state["extra"]), (None, []))
			for status in service_status.FLOWS[doc.doctype]["steps"]:
				with self.assertRaises(frappe.ValidationError):
					service_status.set_status(doc.doctype, doc.name, status)
				with self.assertRaisesRegex(frappe.ValidationError, "cannot be reopened"):
					frappe.client.set_value(doc.doctype, doc.name, field, status)
			self.assertEqual(frappe.db.get_value(doc.doctype, doc.name, field), "Cancelled")

	def test_a_duplicate_starts_again(self):
		tt = self.cancelled(make_transportation, submitted())
		self.assertNotEqual(frappe.copy_doc(tt, ignore_no_copy=False).transport_status, "Cancelled")

	def test_a_draft_clearance_needs_no_bayan_to_be_cancelled(self):
		cc = self.cancelled(make_clearance, submitted(), bayyan_number=None, bayyan_date=None)
		self.assertEqual(cc.clearance_status, "Cancelled")

	def test_needs_write_on_the_service(self):
		tt = make_transportation(submitted())
		with patch("frappe.model.document.Document.has_permission", lambda _doc, ptype="read", **_k: ptype != "write"):
			self.assertRaises(frappe.PermissionError, service_status.set_status, "Transportation", tt.name, "Cancelled")
		self.assertEqual(frappe.db.get_value("Transportation", tt.name, "transport_status"), "Planned")

	def test_costs_stay_on_the_job_and_later_edits_do_not_reach_it(self):
		job = submitted()
		tt = make_transportation(job, cost_table=[{"item": ITEM, "cost": 100}])
		costs = lambda: frappe.get_all("Cost Table", {"parent": job.name, "parentfield": "cost_table"}, ["item", "cost"], order_by="idx")
		before = costs()
		tt = self.cancelled(lambda _job: tt, job)
		tt.cost_table[0].cost = 999
		tt.save()
		self.assertEqual(costs(), before)

	def test_job_containers_no_longer_reach_a_cancelled_clearance(self):
		job = submitted()
		cc = self.cancelled(make_clearance, job)
		job.reload()
		job.append("container_details", {"container_no": "TCNU7654321"})
		job.sync_clearance_containers()
		self.assertFalse(frappe.db.exists("Operations Clearance Container", {"parent": cc.name}))

	def test_is_left_out_of_the_jobs_live_services(self):
		job = submitted()
		cc = self.cancelled(make_clearance, job)
		self.assertEqual(service_status.live_services("Custom Clearance", job.name), [])
		live = make_clearance(job)
		self.assertNotEqual(live.name, cc.name)
		self.assertEqual(service_status.live_services("Custom Clearance", job.name), [live.name])

	def test_proof_of_delivery_skips_a_cancelled_transport(self):
		from forwarding.pod_print import _transport

		job = submitted()
		tt = make_transportation(job, destination_location_address="Warehouse 4")
		self.assertEqual(_transport(job).address, "Warehouse 4")
		self.cancelled(lambda _job: tt, job)
		self.assertFalse(_transport(job))

	def test_its_missing_papers_are_not_waited_for(self):
		job = submitted()
		tt = make_transportation(job)
		listed = [r.document for r in tt.document_table] or [""]
		document = frappe.db.get_value("Document List", {"name": ["not in", listed]}, "name")
		if not document:
			self.skipTest("needs a Document List record")
		tt.reload()
		tt.append("document_table", {"document": document, "received": "No"})
		tt.save()
		pending = lambda: len(job_360.build(job.name)["kpis"]["pending_documents"])
		before = pending()
		self.cancelled(lambda _job: tt, job)
		self.assertEqual(pending(), before - 1)

	def test_none_is_added_to_a_cancelled_job(self):
		job = submitted()
		kept = self.cancelled(make_transportation, job)
		job_lifecycle.cancel_job(job.name)
		for make_service in (make_transportation, make_clearance):
			self.assertThrowsNaming(lambda: make_service(job), job.name, "is cancelled")
		# The one it already had can still be opened and saved.
		kept.reload().save()


class TestCancelLocks(LifecycleCase):
	"""What each side reads with a row lock; the waiting itself needs two
	connections (see invoice_guard)."""

	def locked_jobs(self, fn):
		seen, sql = [], frappe.db.sql

		def spy(query, values=(), *args, **kwargs):
			if "FOR UPDATE" in str(query).upper() and "tabOperations`" in str(query):
				seen.append(str(query))
			return sql(query, values, *args, **kwargs)

		with patch.object(frappe.db, "sql", spy):
			fn()
		return len(seen)

	def test_a_new_link_locks_the_job_an_old_one_does_not(self):
		job = submitted()
		made = []
		self.assertTrue(self.locked_jobs(lambda: made.append(make_transportation(job))))
		self.assertFalse(self.locked_jobs(made[0].reload().save))
		self.assertTrue(self.locked_jobs(lambda: made.append(make_sales_invoice(job, submit=False))))

	def test_the_cancel_locks_the_job(self):
		job = submitted()
		self.assertTrue(self.locked_jobs(lambda: job_lifecycle.cancel_job(job.name)))


class TestDelete(LifecycleCase):
	def test_draft_job_is_deleted(self):
		job = make()
		job_lifecycle.delete_job(job.name)
		self.assertFalse(frappe.db.exists("Operations", job.name))

	def test_cancelled_job_is_deleted(self):
		job = submitted()
		job_lifecycle.cancel_job(job.name)
		job_lifecycle.delete_job(job.name)
		self.assertFalse(frappe.db.exists("Operations", job.name))

	def test_submitted_job_is_refused(self):
		job = submitted()
		self.assertThrowsNaming(lambda: job_lifecycle.delete_job(job.name), "Cancel it first")
		self.assertTrue(frappe.db.exists("Operations", job.name))

	def test_linked_invoice_blocks_and_is_named(self):
		# A draft job can't be invoiced any more (R3-03); one invoiced before
		# that rule still can't be deleted from under its invoice.
		job = make()
		si = make_sales_invoice(job, submit=False)
		frappe.db.set_value("Operations", job.name, "docstatus", 0)
		self.assertThrowsNaming(lambda: job_lifecycle.delete_job(job.name), si.name, "Sales Invoice")
		self.assertTrue(frappe.db.exists("Operations", job.name))

	def test_payment_blocks_and_is_named(self):
		from forwarding.tests.test_job_360 import make_payment

		job = make()
		si = make_sales_invoice(job)
		pe = make_payment(si, 100)
		frappe.db.set_value("Operations", job.name, "docstatus", 0)  # as above
		links = {r["name"] for r in job_lifecycle.linked_records(job.name)}
		self.assertTrue({si.name, pe.name} <= links)
		self.assertThrowsNaming(lambda: job_lifecycle.delete_job(job.name), pe.name, si.name)


class TestAmend(LifecycleCase):
	def test_only_a_cancelled_job(self):
		job = submitted()
		self.assertThrowsNaming(lambda: job_lifecycle.amend_job(job.name), "Only a cancelled job")

	def test_copy_is_a_draft_linked_to_the_cancelled_job(self):
		job = submitted(remarks="Amend me")
		job_lifecycle.cancel_job(job.name)
		copy = job_lifecycle.amend_job(job.name)
		self.assertEqual(copy["amended_from"], job.name)
		self.assertEqual(copy["docstatus"], 0)
		self.assertFalse(copy.get("name"))

		amended = frappe.get_doc(copy)
		amended.insert(ignore_permissions=True)
		self.assertEqual(amended.name, f"{job.name}-1")
		self.assertEqual(amended.customer, job.customer)

		# One live amendment per cancelled job; deleting the original waits for it.
		self.assertThrowsNaming(lambda: job_lifecycle.amend_job(job.name), amended.name)
		self.assertThrowsNaming(lambda: job_lifecycle.delete_job(job.name), amended.name)


class TestCancelledJobPage(LifecycleCase):
	def test_no_banners_no_free_time_no_worklist(self):
		job = submitted(eta_date=add_days(nowdate(), -20), free_time_days=3, operations_status="Ops Completed")
		self.assertTrue(job_360.build(job.name)["banners"])
		job_lifecycle.cancel_job(job.name)

		payload = job_360.build(job.name)
		self.assertEqual(payload["banners"], [])
		self.assertIsNone(payload["kpis"]["free_days_left"])
		self.assertNotIn("free_time", {m["key"] for m in payload["milestones"]})

		job.reload()
		self.assertEqual(banners.evaluate(job, {}), [])
		worklist = job_360.build_worklist("Administrator", "all")
		self.assertNotIn(job.name, {i["job"] for i in worklist["items"]})


class TestCutoffsOnce(LifecycleCase):
	def test_cutoffs_are_not_milestones(self):
		job = make(job_type="Export", mode_of_shipment="Air")
		payload = job_360.build(job.name)
		self.assertEqual([c["milestone"] for c in payload["cutoffs"]], ["SI Deadline", "Cargo Cut-off"])
		self.assertFalse([m for m in payload["milestones"] if m["key"].startswith("cutoff_")])


class TestCostAccount(LifecycleCase):
	def test_item_without_defaults_takes_the_company_expense_account(self):
		job = make(cost_table=[{"item": ITEM, "cost": 100, "rate": 150}])
		expected = default_expense_account(ITEM, job.company)
		self.assertTrue(expected)
		self.assertEqual(job.cost_table[0].account, expected)
		# Selling Amount (rate) is kept as typed (R2-29).
		self.assertEqual(job.cost_table[0].rate, 150)

	def test_a_chosen_account_is_kept(self):
		other = frappe.db.get_value(
			"Account", {"company": frappe.db.get_value("Company", {}, "name"), "is_group": 0, "root_type": "Expense"}, "name"
		)
		job = make(cost_table=[{"item": ITEM, "account": other, "cost": 100}])
		self.assertEqual(job.cost_table[0].account, other)


class TestCommodityMatch(LifecycleCase):
	def test_case_and_spacing_ignored_wildcards_not(self):
		name = frappe.get_doc({"doctype": "Commodity", "commodity": "R2 TEST SOCKS"}).insert().name
		self.assertEqual(_match("Commodity", "r2 test socks"), name)
		self.assertEqual(_match("Commodity", "  R2   Test Socks "), name)
		self.assertIsNone(_match("Commodity", "R2 TEST SOCK_"))
		self.assertIsNone(_match("Commodity", "R2 TEST%"))


class TestMoreMenu(LifecycleCase):
	def test_patch_adds_amend_and_delete_once(self):
		props = {
			"actions": [
				{"key": "cancel", "label": "Cancel job", "group": "more", "icon": "ban"},
				{"key": "duplicate", "label": "Duplicate", "group": "more", "icon": "copy"},
				{"key": "audit_log", "label": "History", "group": "extra", "icon": "history"},
				{"key": "edit", "label": "Edit", "group": None, "icon": "pencil"},
			]
		}
		new = job_actions_amend_delete.add_actions(props)
		self.assertEqual([a["key"] for a in new["actions"]], ["cancel", "amend", "duplicate", "audit_log", "delete", "edit"])
		self.assertEqual(new["actions"][4]["group"], "extra")
		self.assertIsNone(job_actions_amend_delete.add_actions(new))

	def test_hidden_entry_is_left_alone(self):
		props = {"actions": [{"key": "delete", "hidden": 1}, {"key": "amend", "hidden": 1}]}
		self.assertIsNone(job_actions_amend_delete.add_actions(props))
		self.assertEqual(json.loads(json.dumps(props)), props)
