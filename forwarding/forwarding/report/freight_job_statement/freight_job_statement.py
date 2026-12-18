# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt, getdate


def execute(filters=None):
	filters = filters or {}
	return get_columns(), get_data(filters)


def get_columns():
	return [
		{"label": _("Job"), "fieldname": "job", "fieldtype": "Link", "options": "Operations", "width": 200},
		{"label": _("Customer"), "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 180},
		{"label": _("Date"), "fieldname": "date", "fieldtype": "Date", "width": 100},
		{"label": _("Mode"), "fieldname": "mode_of_shipment", "fieldtype": "Data", "width": 90},
		{"label": _("AWB/BL"), "fieldname": "awb_number", "fieldtype": "Data", "width": 130},
		{"label": _("Income"), "fieldname": "income", "fieldtype": "Currency", "width": 120},
		{"label": _("Cost"), "fieldname": "cost", "fieldtype": "Currency", "width": 120},
		{"label": _("Balance"), "fieldname": "balance", "fieldtype": "Currency", "width": 120},
		{"label": _("Billing Status"), "fieldname": "billing_status", "fieldtype": "Data", "width": 130},
	]


def get_data(filters):
	"""One row per job: its estimate sheet's income and cost (what was
	received / paid on a line, else its rate / cost).

	Opened with no filters it read every job and then each job's cost sheet in
	a query of its own, and was still running after 45 s on Royal Eagle. The
	sheet is now summed in the same query, and a statement needs a period or a
	customer: the report's filters open on this month."""
	from_date, to_date = filters.get("from_date"), filters.get("to_date")
	if not (from_date or to_date or filters.get("customer")):
		frappe.throw(_("Pick a From Date or To Date, or a Customer, to run the Freight Job Statement."))
	if from_date and to_date and getdate(from_date) > getdate(to_date):
		frappe.throw(_("From Date must be before To Date."))

	conditions, values = [], {}
	if filters.get("customer"):
		conditions.append("o.customer = %(customer)s")
		values["customer"] = filters["customer"]
	if filters.get("branch"):
		conditions.append("o.branch = %(branch)s")
		values["branch"] = filters["branch"]
	# Each date works on its own: From Date alone is "from then on", To Date
	# alone "up to then". The print's Period line reads the same way.
	if from_date:
		conditions.append("o.date >= %(from_date)s")
		values["from_date"] = getdate(from_date)
	if to_date:
		conditions.append("o.date <= %(to_date)s")
		values["to_date"] = getdate(to_date)

	jobs = frappe.db.sql(
		"""
		SELECT o.name, o.customer, o.date, o.mode_of_shipment, o.awb_number, o.billing_status,
			COALESCE(sheet.income, 0) AS income, COALESCE(sheet.cost, 0) AS cost
		FROM `tabOperations` o
		LEFT JOIN (
			SELECT ct.parent,
				SUM(CASE WHEN IFNULL(ct.received_amount, 0) != 0 THEN ct.received_amount ELSE IFNULL(ct.rate, 0) END) AS income,
				SUM(CASE WHEN IFNULL(ct.paid_amount, 0) != 0 THEN ct.paid_amount ELSE IFNULL(ct.cost, 0) END) AS cost
			FROM `tabCost Table` ct
			INNER JOIN `tabOperations` o ON o.name = ct.parent
			WHERE ct.parenttype = 'Operations'{sheet_conditions}
			GROUP BY ct.parent
		) sheet ON sheet.parent = o.name
		{where}
		ORDER BY o.date DESC
		""".format(
			sheet_conditions="".join(" AND " + c for c in conditions),
			where=("WHERE " + " AND ".join(conditions)) if conditions else "",
		),
		values,
		as_dict=True,
	)
	return [
		{
			"job": j.name,
			"customer": j.customer,
			"date": j.date,
			"mode_of_shipment": j.mode_of_shipment,
			"awb_number": j.awb_number,
			"income": flt(j.income),
			"cost": flt(j.cost),
			"balance": flt(j.income) - flt(j.cost),
			"billing_status": j.billing_status,
		}
		for j in jobs
	]
