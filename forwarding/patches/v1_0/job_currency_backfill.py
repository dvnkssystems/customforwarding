# Copyright (c) 2026, DVNKS Systems and contributors
"""Jobs made before they had a currency are in their company's currency
(forwarding.job_currency): Currency = the company's, Exchange Rate 1, and each
estimate row's job-currency figures equal to its company figures.

In bulk SQL, not a save per job: a save re-runs every rule of the job and
stops on the first old job that no longer meets one. Only empty values are
filled, so running it again changes nothing.
"""

import frappe


def execute():
	frappe.db.sql(
		"""
		update `tabOperations` op
		join `tabCompany` co on co.name = op.company
		set op.currency = co.default_currency, op.conversion_rate = 1
		where ifnull(op.currency, '') = ''
			and ifnull(co.default_currency, '') != ''
		"""
	)

	# A job with no company: the site's default currency.
	default_currency = frappe.db.get_single_value("Global Defaults", "default_currency")
	if default_currency:
		frappe.db.sql(
			"""
			update `tabOperations`
			set currency = %(currency)s, conversion_rate = 1
			where ifnull(currency, '') = ''
			""",
			{"currency": default_currency},
		)

	frappe.db.sql(
		"""
		update `tabOperations`
		set conversion_rate = 1
		where ifnull(conversion_rate, 0) = 0
		"""
	)

	frappe.db.sql(
		"""
		update `tabCost Table` ct
		join `tabOperations` op on op.name = ct.parent
		set ct.rate_in_currency = ifnull(ct.rate, 0), ct.cost_in_currency = ifnull(ct.cost, 0)
		where ct.parenttype = 'Operations'
			and ct.parentfield = 'cost_table'
			and op.conversion_rate = 1
			and ifnull(ct.rate_in_currency, 0) = 0
			and ifnull(ct.cost_in_currency, 0) = 0
		"""
	)
