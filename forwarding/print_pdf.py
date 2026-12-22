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
PAGE_NUMBERED = ("Bilingual Tax Invoice", "Freight Tax Invoice", "Forwarder Tax Invoice")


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
	content = page_numbered_pdf(
		doctype, name, format or frappe.get_meta(doctype).default_print_format, doc, letterhead, no_letterhead, language
	)
	frappe.local.response.filename = "{0}.pdf".format(name.replace(" ", "-").replace("/", "-"))
	frappe.local.response.filecontent = content
	frappe.local.response.type = "pdf"


def page_numbered_pdf(doctype, name, print_format, doc=None, letterhead=None, no_letterhead=0, language=None):
	"""The PDF as the download gives it: number and "Page 1 of 2" on each page."""
	with print_language(language):
		return frappe.get_print(
			doctype,
			name,
			print_format,
			doc=doc,
			as_pdf=True,
			letterhead=letterhead,
			no_letterhead=no_letterhead,
			pdf_generator="wkhtmltopdf",
			pdf_options=page_header(name),
		)


@frappe.whitelist(methods=["POST"])
def email_print(
	doctype: str,
	name: str,
	recipients: str,
	subject: str,
	content: str = "",
	print_format: str | None = None,
	print_letterhead: int = 1,
	cc: str | None = None,
	bcc: str | None = None,
):
	"""Send a record with its print attached, as the app's Email does.

	Frappe's mail attaches the print itself and cannot pass PDF options, so
	emailed tax invoices had no page numbers while downloads did. For those
	formats the PDF is made here, as the download makes it, and handed over;
	every other format goes through Frappe unchanged.
	"""
	from frappe.core.doctype.communication.email import make

	print_format = print_format or frappe.get_meta(doctype).default_print_format
	args = dict(
		doctype=doctype,
		name=name,
		recipients=recipients,
		subject=subject,
		content=content,
		cc=cc,
		bcc=bcc,
		send_email=1,
		send_me_a_copy=0,
		print_html="",
		print_letterhead=print_letterhead,
	)
	if print_format not in PAGE_NUMBERED:
		return make(print_format=print_format, **args)

	doc = frappe.get_doc(doctype, name)
	validate_print_permission(doc)
	pdf = page_numbered_pdf(doctype, name, print_format, doc=doc, no_letterhead=0 if int(print_letterhead or 0) else 1)
	fname = "{0}.pdf".format(name.replace(" ", "-").replace("/", "-"))
	return make(print_format=None, attachments=[{"fname": fname, "fcontent": pdf}], **args)
