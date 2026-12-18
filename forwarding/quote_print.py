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
