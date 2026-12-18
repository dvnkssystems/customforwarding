# Copyright (c) 2026, DVNKS Systems and contributors
"""H11: a waybill takes its parties, vessel, BL and ports from its job."""

import frappe

from forwarding.forwarding.doctype.freight_waybill.freight_waybill import JOB_FIELDS, get_job_values
from forwarding.patches.v1_0 import waybill_ports
from forwarding.pod_print import port_label
from forwarding.tests.test_r3_corrections import R3Case, make, port_in


def ensure(doctype, value):
	if not frappe.db.exists(doctype, value):
		frappe.get_doc({"doctype": doctype, doctype.lower(): value}).insert(ignore_permissions=True)
	return value


class WaybillCase(R3Case):
	def setUp(self):
		super().setUp()
		self.job = self.make_job("A")

	def make_job(self, tag, **values):
		return make(
			**{
				"job_type": "Import",
				"shipper": ensure("Shipper", f"H11 Shipper {tag}"),
				"consignee": ensure("Consignee", f"H11 Consignee {tag}"),
				"vessel_name": f"H11 VESSEL {tag}",
				"awb_number": f"H11BL{tag}",
				"port_of_loading": port_in(False),
				"port_of_destination": port_in(True),
				**values,
			}
		)

	def waybill(self, **values):
		return frappe.get_doc(
			{"doctype": "Freight Waybill", "waybill_type": "Import", "freight_job": self.job.name, **values}
		)

	def assert_matches(self, waybill, job):
		for field, source in JOB_FIELDS.items():
			self.assertTrue(job.get(source), source)
			self.assertEqual(waybill.get(field), job.get(source), field)


class TestWaybillFromJob(WaybillCase):
	def test_a_new_waybill_is_filled(self):
		self.assert_matches(self.waybill().insert(), self.job)

	def test_the_form_gets_the_same_values(self):
		# Plus the waybill type the job's type gives (H10).
		expected = {f: self.job.get(s) for f, s in JOB_FIELDS.items()}
		self.assertEqual(get_job_values(self.job.name), {**expected, "waybill_type": "Import"})

	def test_the_form_values_need_read_access_to_the_job(self):
		frappe.set_user("Guest")
		try:
			self.assertRaises(frappe.PermissionError, get_job_values, self.job.name)
		finally:
			frappe.set_user("Administrator")

	def test_typed_values_are_kept(self):
		wb = self.waybill(shipper="Typed Shipper").insert()
		self.assertEqual(wb.shipper, "Typed Shipper")
		self.assertEqual(wb.consignee, self.job.consignee)
		wb.update({"consignee": "Typed Consignee", "pol": self.job.port_of_destination})
		wb.save()
		wb.submit()
		wb.reload()
		self.assertEqual(wb.consignee, "Typed Consignee")
		self.assertEqual(wb.pol, self.job.port_of_destination)

	def test_a_field_cleared_on_purpose_stays_blank(self):
		wb = self.waybill().insert()
		wb.vessel_name = ""
		wb.save()
		wb.reload()
		wb.save()
		wb.submit()
		self.assertFalse(wb.vessel_name)

	def test_a_field_cleared_before_the_first_save_stays_blank(self):
		# As the form sends it: filled from the job, then the vessel cleared.
		wb = self.waybill(**get_job_values(self.job.name), filled_from_job=self.job.name)
		wb.vessel_name = ""
		wb.insert()
		self.assertFalse(wb.vessel_name)
		self.assertEqual(wb.shipper, self.job.shipper)
		wb.save()
		wb.submit()
		self.assertFalse(wb.vessel_name)

	def test_a_copy_is_not_filled_again(self):
		wb = self.waybill().insert()
		wb.vessel_name = ""
		wb.save()
		copy = frappe.copy_doc(wb).insert()
		self.assertFalse(copy.vessel_name)
		self.assertEqual(copy.shipper, self.job.shipper)

	def test_a_later_change_on_the_job_leaves_the_waybill(self):
		wb = self.waybill().insert()
		self.job.db_set("vessel_name", "H11 OTHER VESSEL")
		wb.save()
		self.assertEqual(wb.vessel_name, "H11 VESSEL A")

	def test_the_reported_draft_fills_on_its_next_save(self):
		wb = self.waybill().insert()
		wb.db_set(dict.fromkeys([*JOB_FIELDS, "filled_from_job"]))
		wb.reload()
		wb.save()
		self.assert_matches(wb, self.job)

	def test_another_job_replaces_the_last_one(self):
		wb = self.waybill(consignee="Typed Consignee").insert()
		other = self.make_job("B", vessel_name=None)
		wb.freight_job = other.name
		wb.save()
		self.assertEqual(wb.shipper, other.shipper)
		self.assertEqual(wb.bl_no, other.awb_number)
		self.assertFalse(wb.vessel_name)
		self.assertEqual(wb.consignee, "Typed Consignee")

	def test_no_job_then_another_leaves_nothing_of_the_first(self):
		wb = self.waybill(consignee="Typed Consignee").insert()
		wb.freight_job = None
		wb.save()
		for field in JOB_FIELDS:
			self.assertEqual(wb.get(field) or "", "Typed Consignee" if field == "consignee" else "", field)
		other = self.make_job("B")
		wb.freight_job = other.name
		wb.save()
		self.assertEqual(wb.vessel_name, "H11 VESSEL B")
		self.assertEqual(wb.consignee, "Typed Consignee")

	def test_it_submits_and_a_waybill_with_no_job_still_saves(self):
		wb = self.waybill().insert()
		wb.submit()
		self.assertEqual(wb.docstatus, 1)
		wb = self.waybill(freight_job=None, shipper="Typed Shipper").insert()
		wb.save()
		self.assertEqual(wb.shipper, "Typed Shipper")


class TestWaybillPrint(WaybillCase):
	def html(self, wb, **kwargs):
		return frappe.get_print("Freight Waybill", wb.name, **kwargs)

	def test_the_default_print_shows_the_route_with_a_real_arrow(self):
		self.assertEqual(frappe.get_meta("Freight Waybill").default_print_format, "Freight Waybill Standard")
		wb = self.waybill().insert()
		html = self.html(wb)
		self.assertIn("flcs-waybill", html)
		self.assertIn(f"<b>POL</b> {port_label(wb.pol)} → <b>POD</b> {port_label(wb.pod)}", html)
		self.assertNotIn("rarr", html)

	def test_it_shows_customer_supplier_and_loading_date(self):
		# The generic layout it replaces as the default showed them.
		supplier = frappe.get_all("Supplier", fields=["name", "supplier_name"], limit=1)[0]
		wb = self.waybill(supplier=supplier.name, loading_date="2026-12-20").insert()
		html = self.html(wb)
		self.assertIn(frappe.db.get_value("Customer", wb.customer, "customer_name"), html)
		self.assertIn(supplier.supplier_name, html)
		self.assertIn(wb.get_formatted("loading_date"), html)
		bare = self.html(self.waybill(freight_job=None).insert())
		for text in ("Supplier /", "Customer /", "Loading Date", "None"):
			self.assertNotIn(text, bare)

	def test_it_says_draft_and_cancelled(self):
		wb = self.waybill().insert()
		self.assertIn(f"{wb.name} · Draft", self.html(wb))
		wb.submit()
		self.assertNotIn("· Draft", self.html(wb))
		wb.db_set("docstatus", 2)
		with self.change_settings("Print Settings", allow_print_for_cancelled=1):
			self.assertIn(f"{wb.name} · Cancelled", self.html(wb))

	def test_it_carries_the_letterhead(self):
		letterhead = frappe.get_doc(
			{"doctype": "Letter Head", "letter_head_name": "H11 Letter Head", "source": "HTML",
			 "content": "H11 HEADER", "footer_source": "HTML", "footer": "H11 FOOTER"}
		).insert()
		wb = self.waybill().insert()
		html = self.html(wb, letterhead=letterhead.name)
		self.assertIn("H11 HEADER", html)
		self.assertIn("H11 FOOTER", html)
		self.assertNotIn("H11 HEADER", self.html(wb, letterhead=letterhead.name, no_letterhead=1))


class TestWaybillPortsPatch(WaybillCase):
	def seaport(self, name, code):
		if frappe.db.exists("Freight Seaport", name):
			return name
		return frappe.get_doc({"doctype": "Freight Seaport", "port_name": name, "un_locode": code}).insert().name

	def port(self, code, name):
		return frappe.get_doc({"doctype": "Port", "port_code": code, "port_name": name}).insert(ignore_mandatory=True).name

	def old_waybill(self, pol, pod, submit=False):
		"""As saved before H11: ports from the old list, the rest blank."""
		wb = self.waybill().insert()
		if submit:
			wb.submit()
		wb.db_set({**dict.fromkeys(JOB_FIELDS), "filled_from_job": None, "pol": pol, "pod": pod})
		return wb

	def ports(self, wb):
		wb.reload()
		return [wb.pol, wb.old_pol, wb.pod, wb.old_pod]

	def test_one_port_with_the_code(self):
		port, own = self.port("ZZHA1", "H11 One"), self.job.port_of_destination
		wb = self.old_waybill(self.seaport("H11 Old Name", "ZZHA1"), own, submit=True)
		modified = frappe.db.get_value("Freight Waybill", wb.name, "modified")
		for _run in range(2):
			waybill_ports.execute()
			self.assertEqual(self.ports(wb), [port, "H11 Old Name", own, None])
		self.assertEqual(wb.modified, modified)

	def test_several_ports_with_the_code(self):
		self.port("ZZHA2", "H11 Terminal")
		named = self.port("ZZHA2", "H11 TWO")
		wb = self.old_waybill(self.seaport("H11 Two", "ZZHA2"), self.seaport("H11 Elsewhere", "ZZHA2"))
		waybill_ports.execute()
		# Nothing says which the second one is: not guessed.
		self.assertEqual(self.ports(wb), [named, "H11 Two", None, "H11 Elsewhere"])

	def test_what_has_no_match_is_kept_and_prints(self):
		# No Port with the code, no code, and a seaport since deleted.
		old = [self.seaport("H11 Unknown", "ZZHA3"), self.seaport("H11 No Code", None), "H11 Deleted"]
		for pol, pod, submit in ((old[0], old[1], False), (old[2], old[0], True)):
			wb = self.old_waybill(pol, pod, submit)
			for _run in range(2):
				waybill_ports.execute()
				self.assertEqual(self.ports(wb), [None, pol, None, pod])
			route = frappe.get_print("Freight Waybill", wb.name).split("<b>POL</b>")[1]
			self.assertIn(port_label(pol), route)
			self.assertIn(port_label(pod), route)

	def test_a_draft_with_an_unmatched_port_is_edited_and_submitted(self):
		wb = self.old_waybill(self.seaport("H11 Unknown", "ZZHA3"), self.job.port_of_destination)
		waybill_ports.execute()
		wb.reload()
		wb.notify_party = "Edited"
		wb.save()
		self.assertEqual(wb.shipper, self.job.shipper)
		# The job has a port of loading, but the old one is not overruled by it.
		self.assertEqual(self.ports(wb), [None, "H11 Unknown", self.job.port_of_destination, None])
		wb.save()
		wb.submit()
		self.assertEqual(self.ports(wb)[:2], [None, "H11 Unknown"])
		wb.cancel()
		amended = frappe.copy_doc(wb)
		amended.update({"amended_from": wb.name, "docstatus": 0})
		amended.insert()
		self.assertEqual(self.ports(amended)[:2], [None, "H11 Unknown"])

	def test_a_chosen_port_takes_over_from_the_old_one(self):
		wb = self.old_waybill(self.seaport("H11 Unknown", "ZZHA3"), self.seaport("H11 Other", "ZZHA4"))
		waybill_ports.execute()
		wb.reload()
		wb.pol = self.job.port_of_loading
		wb.save()
		other = self.make_job("B")
		wb.freight_job = other.name
		wb.save()
		self.assertEqual(
			self.ports(wb), [other.port_of_loading, "H11 Unknown", other.port_of_destination, "H11 Other"]
		)
		route = frappe.get_print("Freight Waybill", wb.name).split("<b>POL</b>")[1]
		self.assertNotIn("H11 Unknown", route)
