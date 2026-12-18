import frappe


def execute():
	"""Give every Freight Driver its ERPNext Driver, so Delivery Trip lists it."""
	from forwarding.forwarding.doctype.freight_driver.freight_driver import sync_driver

	frappe.reload_doc("forwarding", "doctype", "freight_driver")
	for name in frappe.get_all("Freight Driver", pluck="name"):
		sync_driver(frappe.get_doc("Freight Driver", name))
