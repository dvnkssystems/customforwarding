# Copyright (c) 2021, FirstERP and contributors
# For license information, please see license.txt
"""A container booking is made for a job and its customer (client's answer).

Both are required on a new booking, and once set they cannot be cleared.
Bookings saved before the two fields existed still open and save without
them: the JSON marks them mandatory only while the booking is new
(mandatory_depends_on), and validate holds the same line on the server.
The customer is the job's unless one was chosen.
"""

import frappe
from frappe import _
from frappe.model.document import Document

REQUIRED = ("operations", "customer")


class ContainerBookingRequest(Document):
	def validate(self):
		self.set_customer_from_job()
		self.require_job_and_customer()

	def set_customer_from_job(self):
		if self.get("operations") and not self.get("customer"):
			self.set("customer", frappe.db.get_value("Operations", self.operations, "customer"))

	def require_job_and_customer(self):
		before = None if self.is_new() else self.get_doc_before_save()
		missing = [
			_(self.meta.get_label(fieldname))
			for fieldname in REQUIRED
			if not self.get(fieldname) and (self.is_new() or (before and before.get(fieldname)))
		]
		if missing:
			frappe.throw(
				_("A container booking needs its {0}.").format(_(" and ").join(missing)),
				frappe.MandatoryError,
				title=_("Missing values required"),
			)
