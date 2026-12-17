# Copyright (c) 2013, FirstERP and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _

from forwarding.job_actuals import REPORT_AMOUNTS, report_rows, report_totals, with_profit


def execute(filters=None):
	jobs = get_data(filters or {})
	cost_rows = report_rows([job.operations for job in jobs])

	data = []
	total = dict.fromkeys(REPORT_AMOUNTS, 0)
	for job in jobs:
		rows = cost_rows[job.operations]
		if rows:
			job.update(report_totals(rows), item="", account="Total")
			for field in REPORT_AMOUNTS:
				total[field] += job[field]
		data.append(with_profit(dict(job, indent=0)))
		data.extend(with_profit(dict(row, indent=1)) for row in rows)

	if data:
		# The report's own last row: Frappe's adds each job to its rows again.
		label = _(frappe.bold("Total"))
		data.append(with_profit(dict(total, date=label, customer=label, account="Grand Total", indent=0)))
	return get_columns(), data, None, None, None, 1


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