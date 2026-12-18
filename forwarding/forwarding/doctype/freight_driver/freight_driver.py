# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document

# Freight Driver field -> ERPNext Driver field
SYNCED = {
	"driver_name": "full_name",
	"mobile_no": "cell_number",
	"license_no": "license_number",
	"license_expiry": "expiry_date",
	"linked_employee": "employee",
}


class FreightDriver(Document):
	def on_update(self):
		sync_driver(self)

	def on_trash(self):
		# Trips already made keep their Driver; it is no longer offered.
		if self.driver and frappe.db.exists("Driver", self.driver):
			frappe.db.set_value("Driver", self.driver, "status", "Left")


def sync_driver(doc):
	"""Keep an ERPNext Driver for this Freight Driver: Delivery Trip's Driver
	box lists only those, so drivers added from the Drivers menu could not be
	picked (Simran, 17 Dec)."""
	values = {target: doc.get(source) for source, target in SYNCED.items()}
	values["full_name"] = values["full_name"] or doc.name
	existing = doc.driver if doc.driver and frappe.db.exists("Driver", doc.driver) else None
	if existing:
		driver = frappe.get_doc("Driver", existing)
		if all(driver.get(k) == v for k, v in values.items()) and driver.status == "Active":
			return
		driver.update(values)
		driver.status = "Active"
		driver.save(ignore_permissions=True)
		return
	driver = frappe.get_doc({"doctype": "Driver", "status": "Active", **values})
	driver.insert(ignore_permissions=True)
	doc.db_set("driver", driver.name, update_modified=False)
