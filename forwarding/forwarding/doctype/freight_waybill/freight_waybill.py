# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


# The waybill's field: the job's field it is filled from (H11). Its type and,
# when the job has none, its shipper are worked out (_job_values, H10).
JOB_FIELDS = {
	"customer": "customer",
	"shipper": "shipper",
	"consignee": "consignee",
	"vessel_name": "vessel_name",
	"bl_no": "awb_number",
	"pol": "port_of_loading",
	"pod": "port_of_destination",
}

# Where a port's name from the old Freight Seaport list is kept.
OLD_PORTS = {"pol": "old_pol", "pod": "old_pod"}


# A waybill opens as the first of its types (Import), so on a new waybill
# that value is taken as not chosen yet, as a blank field is (H10).
NEW_WAYBILL_TYPE = "Import"


def waybill_type(job_type):
	"""The waybill type for a job type: Import, Export, Local Freight for a
	local job; "" for one with no match (Others, Land Transport)."""
	job_type = (job_type or "").strip().lower()
	options = (frappe.get_meta("Freight Waybill").get_field("waybill_type").options or "").split("\n")
	for option in filter(None, options):
		if option.lower() == job_type or (job_type.startswith("local") and option.lower().startswith("local")):
			return option
	return ""


def _job_values(job):
	"""The job's value for each waybill field; all blank with no job.

	On an export job the customer is the shipper, so it stands in when the
	job names no shipper (H10)."""
	extra = ["job_type", "customer_supplier"]
	row = job and frappe.db.get_value("Operations", job, [*JOB_FIELDS.values(), *extra], as_dict=True)
	values = {field: (row and row[source]) or "" for field, source in JOB_FIELDS.items()}
	if row:
		values["waybill_type"] = waybill_type(row.job_type)
		values["shipper"] = values["shipper"] or row.customer_supplier or (
			row.customer if values["waybill_type"] == "Export" else ""
		) or ""
	else:
		values["waybill_type"] = ""
	return values


@frappe.whitelist()
def get_job_values(job: str | None = None):
	"""A job's values, for the form to fill in when the job is chosen."""
	if job:
		frappe.has_permission("Operations", "read", doc=job, throw=True)
	return _job_values(job)


class FreightWaybill(Document):
	def before_validate(self):
		self.fill_from_job()

	def fill_from_job(self):
		"""The job fills the waybill once; what was typed or cleared after that
		is kept. Moving to another job (or to none) replaces only what is blank
		or still the last job's value.

		`filled_from_job` is the job last filled from, set by the form too. It
		is blank on a waybill made outside the form or saved before H11.
		"""
		if (self.freight_job or "") == (self.filled_from_job or ""):
			return
		before = self.get_doc_before_save()
		same_job = before and before.freight_job == self.freight_job
		last = _job_values(self.filled_from_job)
		if self.is_new() and not self.filled_from_job:
			last["waybill_type"] = NEW_WAYBILL_TYPE
		for field, value in _job_values(self.freight_job).items():
			# A port from the old list is settled by a person, not by the job.
			if same_job and self.get(OLD_PORTS.get(field, "")):
				continue
			# A job of no matching type leaves the waybill's type as it is.
			if field == "waybill_type" and not value:
				continue
			if (self.get(field) or "") in ("", last[field]):
				self.set(field, value)
		self.filled_from_job = self.freight_job

	def before_save(self):
		if self.terms_and_conditions and not self.terms_text:
			self.terms_text = frappe.db.get_value("Waybill Terms", self.terms_and_conditions, "terms_content")

	@frappe.whitelist()
	def approve(self):
		self.is_approved = 1
		self.approved_by = frappe.session.user
		self.save()
		return True

	@frappe.whitelist()
	def generate_public_link(self):
		import uuid
		if not self.public_token:
			self.public_token = uuid.uuid4().hex
		self.is_public = 1
		self.save()
		return self.public_token
