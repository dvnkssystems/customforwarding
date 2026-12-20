# Copyright (c) 2026, DVNKS Systems and contributors
"""Estimate lines made before they had a currency of their own
(forwarding.line_currency, S20) get the one they were already in:

* a job's lines: the job's Currency and Exchange Rate (job_currency_backfill
  runs first and fills those), their line figures already in it;
* a Transportation / Custom Clearance / Freight line: the company currency
  of its job (else the site default), rate 1, line figures = company figures.

In bulk SQL, not a save per record. Only empty values are filled, so running
it again changes nothing.
"""

import frappe

# Fixed names, so the table can sit in the SQL text.
PARENT_TABLES = {
	"Transportation": "`tabTransportation`",
	"Custom Clearance": "`tabCustom Clearance`",
	"Freight": "`tabFreight`",
}


def execute():
	if not frappe.db.has_column("Cost Table", "currency"):
		return

	# A job's lines: in the job's currency, at its rate.
	frappe.db.sql(
		"""
		update `tabCost Table` ct
		join `tabOperations` op on op.name = ct.parent
		set ct.currency = op.currency,
			ct.exchange_rate = if(ifnull(op.conversion_rate, 0) > 0, op.conversion_rate, 1)
		where ct.parenttype = 'Operations'
			and ifnull(ct.currency, '') = ''
			and ifnull(op.currency, '') != ''
		"""
	)

	# Other records' lines: their job's company currency.
	for parenttype, table in PARENT_TABLES.items():
		if not frappe.db.has_column(parenttype, "operations"):
			continue
		frappe.db.sql(
			"""
			update `tabCost Table` ct
			join """
			+ table
			+ """ p on p.name = ct.parent
			join `tabOperations` op on op.name = p.operations
			join `tabCompany` co on co.name = op.company
			set ct.currency = co.default_currency, ct.exchange_rate = 1
			where ct.parenttype = %(parenttype)s
				and ifnull(ct.currency, '') = ''
				and ifnull(co.default_currency, '') != ''
			""",
			{"parenttype": parenttype},
		)

	# Anything left (no job, no company): the site's default currency.
	default_currency = frappe.db.get_single_value("Global Defaults", "default_currency")
	if default_currency:
		frappe.db.sql(
			"""
			update `tabCost Table`
			set currency = %(currency)s, exchange_rate = 1
			where ifnull(currency, '') = ''
			""",
			{"currency": default_currency},
		)

	frappe.db.sql(
		"""
		update `tabCost Table`
		set exchange_rate = 1
		where ifnull(exchange_rate, 0) = 0
		"""
	)

	# Lines at rate 1 with no line figures yet: equal to the company figures.
	frappe.db.sql(
		"""
		update `tabCost Table`
		set rate_in_currency = ifnull(rate, 0), cost_in_currency = ifnull(cost, 0)
		where exchange_rate = 1
			and ifnull(rate_in_currency, 0) = 0
			and ifnull(cost_in_currency, 0) = 0
		"""
	)
