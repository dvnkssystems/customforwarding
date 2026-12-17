# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


# The waybill's field: the job's field it is filled from (H11).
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


def _job_values(job):
	"""The job's value for each waybill field; all blank with no job."""
	row = job and frappe.db.get_value("Operations", job, list(JOB_FIELDS.values()), as_dict=True)
	return {field: (row and row[source]) or "" for field, source in JOB_FIELDS.items()}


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
		for field, value in _job_values(self.freight_job).items():
			# A port from the old list is settled by a person, not by the job.
			if same_job and self.get(OLD_PORTS.get(field, "")):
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
