import frappe


def execute():
	"""Give every Freight Driver its ERPNext Driver, so Delivery Trip lists it.

	A driver that cannot be copied (bad employee link, a required field the
	site added...) is logged and skipped, so one record does not stop the
	migrate; saving that Freight Driver later copies it again."""
	from forwarding.forwarding.doctype.freight_driver.freight_driver import sync_driver

	frappe.reload_doc("forwarding", "doctype", "freight_driver")
	for name in frappe.get_all("Freight Driver", pluck="name"):
		frappe.db.savepoint("freight_driver_to_driver")
		try:
			sync_driver(frappe.get_doc("Freight Driver", name))
		except Exception:
			frappe.db.rollback(save_point="freight_driver_to_driver")
			frappe.log_error(title=f"Freight Driver {name}: no Driver made")
			print(f"freight_driver_to_driver: skipped {name}")
