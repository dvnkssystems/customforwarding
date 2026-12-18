# Copyright (c) 2026, DVNKS Systems and contributors
"""Money and VAT wording on the Quote prints (H1, H2).

Amounts print with the currency code only ("SAR 1,000.00"): the code plus
Frappe's own symbol read "SAR ر.س 1,000.00".
"""

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from forwarding.print_letterhead import _default_company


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


def quote_company_header(doc, letter_head=None, no_letterhead=None):
	"""The company block at the top of a Quote print (H1): logo, name,
	address, VAT and CR number, as HTML.

	A Letter Head printed above it already shows some of these, so only what
	the Letter Head does not show is added; nothing at all when it shows
	everything. The "Quote" format passes its `letter_head` and
	`no_letterhead`; the builder formats ("Quote Print", "Modern Quote") can't
	see them, so they are read from the print request (or Print Settings).
	"""
	from frappe.utils import cint, escape_html

	from forwarding.invoice_print import _existing_file, company_header

	company = doc.get("company") or _default_company()
	if not company:
		return ""
	if no_letterhead is None:
		requested = frappe.form_dict.get("no_letterhead")
		no_letterhead = (
			cint(requested)
			if requested not in (None, "")
			else not cint(frappe.db.get_single_value("Print Settings", "with_letterhead"))
		)
	if cint(no_letterhead):
		letter_head = ""
	elif letter_head is None:
		letter_head = _printed_letter_head(doc, company)
	letter_head = letter_head or ""
	shown = _squash(frappe.utils.strip_html_tags(letter_head))

	def missing(value):
		return value if value and _squash(value) not in shown else ""

	co = company_header(company)
	logo = co.logo
	if not logo and not letter_head:
		# No Company logo: the Letter Head's image, when the Letter Head itself is not printed.
		logo = _existing_file(frappe.db.get_value("Letter Head", _letter_head_for(doc, company), "image") or "")
	if "<img" in letter_head.lower():
		logo = ""
	name = missing(co.name)
	address = ", ".join(co.address) if co.address and missing(co.address[0]) else ""
	tax_id = missing(co.tax_id)
	cr = missing(co.cr)
	if not (logo or name or address or tax_id or cr):
		return ""

	ids = " &nbsp;|&nbsp; ".join(
		p
		for p in (
			f"{_('VAT No.')} {escape_html(tax_id)}" if tax_id else "",
			f"{_('CR No.')} {escape_html(cr)}" if cr else "",
		)
		if p
	)
	lines = [f'<div style="font-size:14px;font-weight:bold;">{escape_html(name)}</div>' if name else ""]
	lines.append(f"<div>{escape_html(address)}</div>" if address else "")
	lines.append(f"<div>{ids}</div>" if ids else "")
	cell = "border:none;padding:0;vertical-align:middle;"
	logo_cell = (
		f'<td style="{cell}width:90px;"><img src="{escape_html(logo)}" style="max-height:55px;max-width:85px;"></td>'
		if logo
		else ""
	)
	return (
		'<table class="quote-company-header" style="width:100%;border-collapse:collapse;margin-bottom:6px;'
		'font-size:11px;table-layout:auto;"><tr>'
		f'{logo_cell}<td style="{cell}">{"".join(lines)}</td></tr></table>'
	)


def _squash(text):
	"""Lower case without spaces, to see whether a value is already printed."""
	import html

	return "".join(html.unescape(text or "").lower().split())


def _letter_head_for(doc, company):
	from forwarding.print_letterhead import _letter_head_name

	return frappe.form_dict.get("letterhead") or doc.get("letter_head") or _letter_head_name(company)


def _printed_letter_head(doc, company):
	"""The Letter Head HTML Frappe prints above a builder format, rendered."""
	from frappe.utils.jinja import render_template

	name = _letter_head_for(doc, company)
	if not name:
		return ""
	lh = frappe.db.get_value("Letter Head", name, ["source", "content", "image"], as_dict=True) or frappe._dict()
	if lh.source == "Image" and lh.image:
		return f'<img src="{lh.image}">'
	try:
		return render_template(lh.content or "", {"doc": doc.as_dict() if hasattr(doc, "as_dict") else doc})
	except Exception:
		return lh.content or ""
