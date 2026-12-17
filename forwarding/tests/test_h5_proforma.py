# Copyright (c) 2026, DVNKS Systems and contributors
"""H5: a draft Sales Invoice prints as a Proforma Invoice. Nothing is saved or submitted."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from forwarding import invoice_print
from forwarding.tests.test_bilingual_prints import make_invoice

FORMATS = ("Bilingual Tax Invoice", "Freight Tax Invoice")


class TestProforma(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		# The formats as shipped, whatever this site has synced.
		for name in FORMATS:
			path = frappe.get_app_path("forwarding", "forwarding", "print_format", frappe.scrub(name), frappe.scrub(name) + ".json")
			frappe.db.set_value("Print Format", name, "html", frappe.get_file_json(path)["html"])
			frappe.clear_document_cache("Print Format", name)
		self.addCleanup(lambda: [frappe.clear_document_cache("Print Format", n) for n in FORMATS])

	def render(self, print_format, **values):
		si = make_invoice()
		si.update(values)
		html = frappe.get_print("Sales Invoice", si.name, print_format, doc=si, no_letterhead=1)
		return html.split("</style>")[-1]

	def test_a_draft_is_a_proforma(self):
		# Even an old QR left on the draft is not printed.
		with patch.object(invoice_print, "_existing_file", side_effect=lambda url: "/files/qr-h5.png" if url else ""):
			for name in FORMATS:
				html = self.render(name, ksa_einv_qr="/files/qr-h5.png")
				self.assertIn("PROFORMA INVOICE", html.upper())
				self.assertIn("فاتورة مبدئية", html)
				self.assertIn("This is a proforma invoice, not a tax invoice.", html)
				self.assertNotIn("computer-generated tax invoice", html)
				self.assertNotIn("qr-h5.png", html)

	def test_the_number_is_a_proforma_number(self):
		html = self.render("Bilingual Tax Invoice")
		self.assertIn("Proforma No.", html)
		self.assertNotIn("Invoice No.", html)

	def test_submitted_stays_a_tax_invoice(self):
		for name in FORMATS:
			html = self.render(name, docstatus=1)
			self.assertIn("TAX INVOICE", html.upper())
			self.assertNotIn("PROFORMA", html.upper())
		self.assertIn("computer-generated tax invoice", self.render(FORMATS[0], docstatus=1))

	def test_draft_credit_and_debit_notes(self):
		for field, title in (("is_return", "Draft Credit Note"), ("is_debit_note", "Draft Debit Note")):
			c = invoice_print.get_tax_invoice_context(make_invoice().update({field: 1}))
			self.assertEqual(c.title, title)
			self.assertEqual(c.qr, "")
			self.assertNotIn("proforma", c.note.lower())
