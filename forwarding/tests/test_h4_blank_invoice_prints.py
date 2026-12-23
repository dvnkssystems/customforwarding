# Copyright (c) 2026, DVNKS Systems and contributors
"""Invoice prints show blank, never "None" (Royal Eagle H4, 23 Dec retest)."""

import frappe
from frappe.tests import IntegrationTestCase

from forwarding.invoice_print import invoice_buyer_vat, invoice_contact_phone
from forwarding.patches.v1_0.blank_safe_invoice_prints import blank_safe

OLD_LINE = (
	"VAT No/رقم التعريف الضريبي للعميل {{doc.tax_id}} <br> ATTN#  {{doc.contact_display}} <br> "
	"Phone No.: {{ frappe.db.get_value('Contact', doc.contact_person, 'mobile_no')}}</p>"
)


class TestBlankInvoicePrints(IntegrationTestCase):
	def test_letterhead_line_renders_blank(self):
		html = blank_safe(OLD_LINE)
		self.assertNotIn("doc.tax_id}}", html)
		self.assertEqual(blank_safe(html), html)  # idempotent
		doc = frappe._dict(customer=None, tax_id=None, contact_display=None, contact_person=None)
		out = frappe.render_template(html, {"doc": doc})
		self.assertNotIn("None", out)

	def test_zatca_buyer_vat_blank(self):
		html = blank_safe("<td>{{ details.siaf.buyer_vat_registration_number }}</td>")
		out = frappe.render_template(html, {"details": {"siaf": {"buyer_vat_registration_number": None}}})
		self.assertEqual(out, "<td></td>")

	def test_buyer_vat_from_the_customer_vat_field(self):
		if not frappe.get_meta("Customer").has_field("custom_vat_registration_number"):
			self.skipTest("no VAT Registration Number field")
		customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": f"_T-H4 {frappe.generate_hash(length=6)}",
				"customer_type": "Company",
			}
		)
		customer.flags.ignore_mandatory = customer.flags.ignore_validate = True
		customer.insert(ignore_permissions=True)
		frappe.db.set_value("Customer", customer.name, {"tax_id": "", "custom_vat_registration_number": "312160565700003"})
		self.assertEqual(invoice_buyer_vat(frappe._dict(customer=customer.name, tax_id=None)), "312160565700003")
		self.assertEqual(invoice_buyer_vat(frappe._dict(customer=customer.name, tax_id="None")), "312160565700003")
		frappe.db.set_value("Customer", customer.name, "custom_vat_registration_number", "")
		self.assertEqual(invoice_buyer_vat(frappe._dict(customer=customer.name, tax_id=None)), "")

	def test_contact_phone_blank(self):
		self.assertEqual(invoice_contact_phone(frappe._dict(contact_person=None, contact_mobile=None)), "")
		self.assertEqual(invoice_contact_phone(frappe._dict(contact_person=None, contact_mobile=" 0500 ")), "0500")
