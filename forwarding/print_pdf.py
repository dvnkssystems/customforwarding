# Copyright (c) 2026, DVNKS Systems and contributors
"""Get PDF from the print view.

/printview builds its "Get PDF" link with `pdf_generator={{ pdf_generator }}`,
taken from the Print Format. A format that never set PDF Generator (most of
them, and every format made before the field existed) renders that as the
text "None", which download_pdf's type check refuses with a 417. Treat an
empty or unknown generator as "use the default" and hand over to Frappe.

Our tax invoices also get their number and "Page 1 of 2" at the top of every
page. wkhtmltopdf writes those itself (its `header-right`): Frappe turns
JavaScript off for PDFs, so page counters in an HTML footer stay blank.
"""

import frappe
from frappe.translate import print_language
from frappe.utils.print_format import download_pdf as frappe_download_pdf
from frappe.www.printview import validate_print_permission

GENERATORS = ("wkhtmltopdf", "chrome")
PAGE_NUMBERED = ("Bilingual Tax Invoice", "Freight Tax Invoice")


def page_header(name):
	return {"header-right": f"{name}  |  Page [page] of [topage]", "header-font-size": "8", "header-spacing": "3"}


@frappe.whitelist(allow_guest=True)
def download_pdf(
	doctype: str,
	name: str,
	format=None,
	doc=None,
	no_letterhead=0,
	language=None,
	letterhead=None,
	pdf_generator: str | None = None,
):
	if pdf_generator not in GENERATORS:
		pdf_generator = None
	if letterhead in ("None", ""):
		letterhead = None
	if pdf_generator != "chrome" and (format or frappe.get_meta(doctype).default_print_format) in PAGE_NUMBERED:
		return _download_with_page_numbers(doctype, name, format, doc, no_letterhead, language, letterhead)
	return frappe_download_pdf(
		doctype,
		name,
		format=format,
		doc=doc,
		no_letterhead=no_letterhead,
		language=language,
		letterhead=letterhead,
		pdf_generator=pdf_generator,
	)


def _download_with_page_numbers(doctype, name, format, doc, no_letterhead, language, letterhead):
	"""Frappe's download_pdf, which has no way to pass PDF options on."""
	doc = doc or frappe.get_doc(doctype, name)
	validate_print_permission(doc)
	with print_language(language):
		content = frappe.get_print(
			doctype,
			name,
			format or frappe.get_meta(doctype).default_print_format,
			doc=doc,
			as_pdf=True,
			letterhead=letterhead,
			no_letterhead=no_letterhead,
			pdf_generator="wkhtmltopdf",
			pdf_options=page_header(name),
		)
	frappe.local.response.filename = "{0}.pdf".format(name.replace(" ", "-").replace("/", "-"))
	frappe.local.response.filecontent = content
	frappe.local.response.type = "pdf"
