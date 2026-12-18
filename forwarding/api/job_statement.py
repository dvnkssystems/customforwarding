# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""The Freight Job Statement report as a printed document (ONE Freight, Dec 2026).

The Vue app prints a report as a plain table it writes itself. This report goes
to customers as their statement, so it prints from the server instead, through
templates/freight_job_statement.html: the company Letter Head at the top and
bottom, the customer's name, VAT number and address, the branch and period,
the job rows and their totals.

The rows are the report's own (execute() with the same filters), so the print
always matches the screen.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, fmt_money, formatdate, now_datetime, format_datetime

from forwarding.party_360 import (
	ADDRESS_FIELDS,
	default_company,
	linked_party_records,
	primary_address,
	vat_number,
)
from forwarding.print_letterhead import company_letterhead

REPORT = "Freight Job Statement"
TEMPLATE = "forwarding/templates/freight_job_statement.html"
ORIENTATIONS = ("Portrait", "Landscape")
MONEY = ("income", "cost", "balance")
# The report's columns, in its order: fieldname -> heading.
COLUMNS = {
	"job": "Job",
	"customer": "Customer",
	"date": "Date",
	"mode_of_shipment": "Mode",
	"awb_number": "AWB/BL",
	"income": "Income",
	"cost": "Cost",
	"balance": "Balance",
	"billing_status": "Billing Status",
}


def _filters(filters):
	filters = frappe.parse_json(filters) if isinstance(filters, str) else (filters or {})
	return frappe._dict({k: v for k, v in filters.items() if v not in (None, "", [])})


def _check():
	"""Whoever may run the report may print it."""
	if not frappe.get_doc("Report", REPORT).is_permitted():
		frappe.throw(_("You are not allowed to print this report"), frappe.PermissionError)
	frappe.has_permission("Operations", "read", throw=True)


@frappe.whitelist()
def get_html(filters=None, orientation=None, columns=None):
	"""{"html": the printable statement}, for the browser's print dialog.
	columns: the fieldnames picked to print; all of them when not given."""
	_check()
	return {"html": render(build(_filters(filters), columns), orientation)}


@frappe.whitelist(methods=["GET", "POST"])
def download_pdf(filters=None, orientation=None, inline=0, columns=None):
	"""The statement as a PDF. inline=1 opens it in the browser instead."""
	_check()
	statement = build(_filters(filters), columns)
	frappe.local.response.filename = file_name(statement)
	frappe.local.response.filecontent = pdf(statement, orientation)
	frappe.local.response.type = "pdf" if cint(inline) else "download"


# -- Building ----------------------------------------------------------------------


def _printed_columns(picked, filters):
	"""[{fieldname, label, money}] to print: those picked, else all of them,
	without Customer when the statement is for one (it is named at the top)."""
	picked = frappe.parse_json(picked) if isinstance(picked, str) else picked
	if picked:
		names = [f for f in COLUMNS if f in picked]
		if not names:
			frappe.throw(_("Pick at least one column to print."))
	else:
		names = [f for f in COLUMNS if f != "customer" or not filters.get("customer")]
	return [frappe._dict(fieldname=f, label=_(COLUMNS[f]), money=f in MONEY) for f in names]


def build(filters, columns=None):
	from forwarding.forwarding.report.freight_job_statement.freight_job_statement import execute

	_columns, rows = execute(filters)
	company = default_company()
	currency = frappe.get_cached_value("Company", company, "default_currency") if company else None

	totals = {k: flt(sum(flt(r.get(k)) for r in rows), 2) for k in MONEY}
	return frappe._dict(
		company=company,
		currency=currency,
		filters=filters,
		customer=_customer(filters.get("customer")),
		branch=filters.get("branch"),
		from_date=filters.get("from_date"),
		to_date=filters.get("to_date"),
		rows=rows,
		columns=_printed_columns(columns, filters),
		totals=totals,
		printed_on=now_datetime(),
		printed_by=frappe.utils.get_fullname(frappe.session.user),
	)


def _customer(name):
	"""{name, customer_name, tax_id, address} of the customer filtered on, or None."""
	if not name or not frappe.db.exists("Customer", name):
		return None
	doc = frappe.db.get_value(
		"Customer",
		name,
		["name", "customer_name", "tax_id", "customer_primary_address"]
		+ (["custom_vat_registration_number"] if frappe.get_meta("Customer").has_field("custom_vat_registration_number") else []),
		as_dict=True,
	)
	addresses = linked_party_records("Address", "Customer", name, ADDRESS_FIELDS, "is_primary_address", 5)
	address = primary_address(doc.customer_primary_address, addresses)
	return frappe._dict(
		name=doc.name,
		customer_name=doc.customer_name or doc.name,
		tax_id=vat_number(doc),
		address=(address or {}).get("address_display") or "",
	)


# -- Rendering ---------------------------------------------------------------------


def _orientation(value):
	return value if value in ORIENTATIONS else "Landscape"


def render(statement, orientation=None):
	return frappe.render_template(
		TEMPLATE,
		{
			"s": statement,
			"lh": company_letterhead(statement.company),
			"orientation": _orientation(orientation),
			"money": lambda amount: fmt_money(flt(amount), precision=2, currency=statement.currency),
			"formatdate": formatdate,
			"format_datetime": format_datetime,
			"_": _,
		},
	)


def pdf(statement, orientation=None):
	from frappe.utils.pdf import get_pdf

	return get_pdf(render(statement, orientation), {"orientation": _orientation(orientation)})


def file_name(statement):
	who = statement.customer.name if statement.customer else _("All Customers")
	parts = [_("Job Statement"), who]
	if statement.from_date and statement.to_date:
		parts.append(f"{statement.from_date} to {statement.to_date}")
	return (" ".join(str(p) for p in parts) + ".pdf").replace("/", "-")
