# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""The company letterhead for reports the Vue app prints itself (H4).

The app writes a report's table as its own print page, so Frappe's Letter Head
never reached it: a Statement of Account went out with no logo or VAT number.
"""

import frappe

from forwarding.print_letterhead import company_letterhead


@frappe.whitelist()
def letterhead(company: str | None = None):
	"""{"header", "footer"} HTML of the company's Letter Head, else the site
	default's. company: the one the report ran for."""
	if company and not (
		frappe.db.exists("Company", company) and frappe.has_permission("Company", "read", company)
	):
		company = None
	return company_letterhead(company)
