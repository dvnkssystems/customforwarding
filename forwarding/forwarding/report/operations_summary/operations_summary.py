# Copyright (c) 2013, FirstERP and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import flt

from forwarding.estimation import get_actuals
from forwarding.job_actuals import billed_by_row

AMOUNT_FIELDS = ("cost", "rate", "actual_cost", "actual_income", "paid_amount", "received_amount")


def execute(filters=None):
	jobs = get_data(filters or {})
	# The ledger, as in Estimation vs Actual, so both reports agree on a job.
	names = [job.operations for job in jobs]
	actuals = get_actuals(names, {}) if names else {}
	cost_rows = get_cost_rows(names)
	booked = {name: cost_rows[name] for name in names if name in actuals}
	cost = billed_by_row("Purchase Invoice", booked) if booked else {}
	income = billed_by_row("Sales Invoice", booked) if booked else {}

	data = []
	total = dict.fromkeys(AMOUNT_FIELDS, 0)
	for job in jobs:
		rows = cost_rows[job.operations]
		actual = actuals.get(job.operations)
		if rows or actual:
			rows = get_rows(rows, actual or {}, cost, income)
			job.update(get_totals(rows), item="", account="Total")
			for field in AMOUNT_FIELDS:
				total[field] += job[field]
		data.append(with_profit(dict(job, indent=0)))
		data.extend(with_profit(dict(row, indent=1)) for row in rows)

	if data:
		# The report's own last row: Frappe's adds each job to its rows again.
		data.append(with_profit(dict(total, account="Grand Total", indent=0)))
	return get_columns(), data, None, None, None, 1


def get_rows(rows, actual, cost, income):
	"""The job's cost rows with what was really billed for each (H13). What the
	ledger holds beyond them (a charge outside the estimate, a journal entry)
	goes on a line of its own, so the lines add up to it."""
	for row in rows:
		row.actual_cost = flt(cost.get(row.name), 2)
		row.actual_income = flt(income.get(row.name), 2)
	other = {
		"actual_cost": flt(flt(actual.get("expense")) - sum(r.actual_cost for r in rows), 2),
		"actual_income": flt(flt(actual.get("income")) - sum(r.actual_income for r in rows), 2),
	}
	if any(other.values()):
		rows = [*rows, frappe._dict(dict.fromkeys(AMOUNT_FIELDS, 0), account=_("Other, not in the estimate"), **other)]
	return rows


def get_totals(rows):
	return {field: flt(sum(flt(row.get(field)) for row in rows), 2) for field in AMOUNT_FIELDS}


def with_profit(row):
	if "cost" in row:
		row["estimated_pnl"] = flt(row["rate"]) - flt(row["cost"])
		row["pnl"] = flt(row["actual_income"]) - flt(row["actual_cost"])
	return row


def get_conditions(filters):
	conditions = ""
	if filters.get('operations'):
		conditions += "and name = %(operations)s"# %filters.get('operations')

	if filters.get('job_type'):
		conditions += "and job_type = %(job_type)s"# %filters.get('operations')

	if filters.get('branch'):
		conditions += "and branch = %(branch)s"# %filters.get('operations')

	if filters.get('from_date'):
		conditions += "AND date >= %(from_date)s"# %filters.get('from_date')
	if filters.get('to_date'):
		conditions += "AND date <= %(to_date)s"# %filters.get('to_date')

	return conditions

def get_data(filters):
	conditions = get_conditions(filters)
	# from_date = filters.get("from_date")
	# to_date = filters.get("to_date")
	items =  frappe.db.sql(''' 
			select
				date,
				name as operations  ,
				mode_of_shipment ,
				branch ,
				cost_center ,
				scope_of_work ,
				job_type ,
				customer ,
				consignee
			from
				`tabOperations` 
			where
				docstatus != 2
					%s
			
		''' %conditions,filters,as_dict=1)
	
	return items

def get_cost_rows(names):
	out = {name: [] for name in names}
	if names:
		for row in frappe.get_all(
			"Cost Table",
			filters={"parent": ("in", names), "parenttype": "Operations", "parentfield": "cost_table"},
			fields=["name", "parent", "item", "account", "cost", "rate", "paid_amount", "received_amount"],
			order_by="idx asc",
		):
			out[row.pop("parent")].append(row)
	return out

def get_columns():
	columns = [
		{
			'label': _("Date"),
			'fieldname': 'date',
			'fieldtype': 'Date',
			'width': 120
		},
		{
			'label': _("Operations"),
			'fieldname': 'operations',
			'fieldtype': 'Link',
			'options': 'Operations',
			'width': 220
		},
		{
			'label': _("Mode of Shipment"),
			'fieldname': 'mode_of_shipment',
			'fieldtype': 'Data',
			'width': 80
		},
		{
			'label': _("Scope of Work"),
			'fieldname': 'scope_of_work',
			'fieldtype': 'Data',
			'width': 80
		},
		{
			'label': _("Branch"),
			'fieldname': 'branch',
			'fieldtype': 'Link',
			'options': 'Branch',
			'width': 80
		},
		{
			'label': _("Job Type"),
			'fieldname': 'job_type',
			'fieldtype': 'Data',
			'width': 80
		},
		{
			'label': _("Customer"),
			'fieldname': 'customer',
			'fieldtype': 'Link',
			"options":"Customer",
			'width': 80
		},
		{
			'label': _("Consignee"),
			'fieldname': 'consignee',
			'fieldtype': 'Link',
			"options":"Consignee",
			'width': 80
		},
		{
			'label': _("Item"),
			'fieldname': 'item',
			'fieldtype': 'Link',
			"options":"Item",
			'width': 80
		},
		{
			'label': _("Account"),
			'fieldname': 'account',
			'fieldtype': 'Link',
			"options":"Account",
			'width': 80
		},
		{
			'label': _("Estimated Income"),
			'fieldname': 'rate',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		},
		{
			'label': _("Estimated Cost"),
			'fieldname': 'cost',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		},
		{
			'label': _("Estimated Profit/Loss"),
			'fieldname': 'estimated_pnl',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		},
		{
			'label': _("Actual Income" ),
			'fieldname': 'actual_income',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		},				
		{
			'label': _("Actual Cost"),
			'fieldname': 'actual_cost',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		},
		{
			'label': _("Paid Amount"),
			'fieldname': 'paid_amount',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		},
		{
			'label': _("Received Amount"),
			'fieldname': 'received_amount',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		},
		{
			'label': _("Actual Profit/Loss"),
			'fieldname': 'pnl',
			'fieldtype': 'Currency',
			"options":"Currency",
			'width': 80
		}
		]
	return columns