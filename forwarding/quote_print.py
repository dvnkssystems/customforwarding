# Copyright (c) 2026, DVNKS Systems and contributors
"""Money, VAT wording and the company header on the Quote prints (H1, H2;
Royal Eagle H1).

Amounts print with the currency code only ("SAR 1,000.00"): the code plus
Frappe's own symbol read "SAR ر.س 1,000.00".
"""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from forwarding.print_letterhead import _default_company, company_letterhead, letterhead_company


def quote_money(value, currency=None):
	"""An amount with its currency code; the company's currency when none is given."""
	if not currency:
		company = _default_company()
		currency = (
			frappe.get_cached_value("Company", company, "default_currency") if company else None
		) or frappe.db.get_default("currency")
	return f"{currency or ''} {fmt_money(flt(value))}".strip()


def print_qty(value):
	"""A quantity without needless decimals: 1 prints "1", 2.5 prints "2.5"."""
	text = f"{flt(value, 6):.6f}".rstrip("0").rstrip(".")
	return "0" if text in ("", "-0") else text


def quote_vat_label(doc):
	"""The VAT line as charged: "VAT @ 15%", "VAT @ 0%", or, when only some
	lines carry VAT, "VAT @ 15% on taxable items"."""
	vat = flt(doc.get("total_vat"))
	if not vat:
		return _("VAT @ {0}%").format(0)
	rows = [r for r in doc.get("items") or [] if flt(r.get("amount"))]
	taxed = [r for r in rows if flt(r.get("vat"))]
	base = sum(flt(r.get("amount")) for r in taxed) or flt(doc.get("sub_total"))
	if not base:
		return _("VAT")
	rate = f"{flt(vat / base * 100, 1):g}"
	if taxed and len(taxed) < len(rows):
		return _("VAT @ {0}% on taxable items").format(rate)
	return _("VAT @ {0}%").format(rate)


def quote_header(doc, letter_head=None, no_letterhead=False):
	"""What the top of a Quote print shows, so a quote always carries the
	company's logo, address and VAT number (Royal Eagle H1).

	letter_head: the Letter Head Frappe chose (the quote has no field, so the
	site default), else the company's own default Letter Head. Under it, the
	address and VAT number when the Letter Head does not already print them as
	text. A Letter Head with a picture is taken to carry logo and address in
	it; only a missing VAT number is added. Without any Letter Head (or with
	"no letterhead" ticked): logo, name, address and VAT number."""
	from frappe.utils import strip_html

	from forwarding.invoice_print import _existing_file

	co = letterhead_company(doc)
	html = ""
	if not no_letterhead:
		html = letter_head or company_letterhead(doc.get("company") or _default_company()).header or ""
	text = strip_html(html)
	has_picture = "<img" in html.lower()
	missing = lambda value: bool(value) and value not in text  # noqa: E731
	if html:
		return frappe._dict(
			letter_head=html,
			logo="",
			name="",
			address=co.address if missing(co.address) and not has_picture else "",
			tax_id=co.tax_id if missing(co.tax_id) else "",
		)
	return frappe._dict(
		letter_head="",
		logo=_existing_file(co.get("logo")),
		name=co.name or "",
		address=co.address or "",
		tax_id=co.tax_id or "",
	)
