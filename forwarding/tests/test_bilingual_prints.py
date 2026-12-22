# Copyright (c) 2026, DVNKS Systems and contributors
"""The bilingual "Bilingual Tax Invoice" and "Proof of Delivery" print formats.

Rendered from documents built in memory, so nothing is saved."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from forwarding import invoice_print, pod_print


def company():
	return frappe.defaults.get_global_default("company") or frappe.get_all("Company", pluck="name", limit=1)[0]


def make_job(**values):
	job = frappe.new_doc("Operations")
	job.update(
		{
			"company": company(),
			"name": "J-TEST-POD-0001",
			"mode_of_shipment": "Sea",
			"consignee": "POD Test Consignee",
			"awb_number": "MBL-POD-TEST-1",
			"vessel_name": "TEST VESSEL",
			"voyage_number": "V1",
			"delivery_address": "Warehouse 1, Dammam",
			"delivery_date": nowdate(),
			"gross_weight": 21500,
			"cargo_description": "Spare parts",
			**values,
		}
	)
	return job


def make_invoice():
	si = frappe.new_doc("Sales Invoice")
	si.update(
		{
			"company": company(),
			"customer": "POD Test Buyer",
			"customer_name": "POD Test Buyer",
			"tax_id": "311111111100003",
			"posting_date": nowdate(),
			"currency": "SAR",
			"conversion_rate": 1,
			"name": "SINV-TEST-BILINGUAL",
		}
	)
	si.append("items", {"item_code": "Clearance", "item_name": "Clearance", "qty": 1, "rate": 100, "amount": 100, "net_amount": 100, "name": "r1"})
	si.update({"total": 100, "net_total": 100, "total_taxes_and_charges": 15, "grand_total": 115})
	return si


class TestProofOfDelivery(IntegrationTestCase):
	def test_containers_are_listed(self):
		job = make_job()
		job.append("container_details", {"name": "c1", "container_no": "MSCU1234565", "size": "40", "container_type": "HC", "seal_no": "S1", "packages": 10, "weight": 12000})
		job.append("container_details", {"name": "c2", "container_no": "MSCU7654321", "size": "20", "packages": 5, "weight": 9500})
		c = pod_print.get_pod_context(job)
		self.assertEqual(c.unit, "containers")
		self.assertEqual([l.ref for l in c.lines], ["MSCU1234565", "MSCU7654321"])
		self.assertEqual(c.lines[0].kind, "40' HC")
		self.assertEqual(c.lines[0].weight, "12,000")
		self.assertEqual(c.bl_awb, "MBL-POD-TEST-1")
		self.assertEqual(c.carrier, "TEST VESSEL / V1")

	def test_picked_containers_only(self):
		job = make_job()
		job.append("container_details", {"name": "c1", "container_no": "A"})
		job.append("container_details", {"name": "c2", "container_no": "B"})
		frappe.form_dict.containers = "c2"
		try:
			self.assertEqual([l.ref for l in pod_print.get_pod_context(job).lines], ["B"])
		finally:
			frappe.form_dict.pop("containers", None)

	def test_packages_when_no_containers(self):
		job = make_job(mode_of_shipment="Air", air_line="Saudia Cargo", flight_number="SV985")
		job.append("package_details", {"package_type": "Pallet", "quantity": 4, "length": 120, "width": 80, "height": 100, "total_weight": 800})
		c = pod_print.get_pod_context(job)
		self.assertEqual(c.unit, "packages")
		self.assertEqual(c.lines[0].kind, "120x80x100 cm")
		self.assertEqual(c.carrier, "Saudia Cargo / SV985")

	def test_renders_bilingual(self):
		job = make_job()
		html = frappe.get_print("Operations", job.name, "Proof of Delivery", doc=job, no_letterhead=1)
		for text in ("PROOF OF DELIVERY", "إثبات التسليم", "Receiver's Signature", "Receiver's Stamp", "MBL-POD-TEST-1", "POD Test Consignee"):
			self.assertIn(text, html)


class TestBilingualTaxInvoice(IntegrationTestCase):
	def test_context_has_header_and_bank(self):
		c = invoice_print.get_tax_invoice_context(make_invoice())
		self.assertIn("logo", c.seller)
		self.assertIn("cr", c.seller)
		self.assertIsInstance(c.bank, dict)

	def test_renders_bilingual(self):
		si = make_invoice()
		si.docstatus = 1  # a draft prints as a proforma (test_h5_proforma)
		html = frappe.get_print("Sales Invoice", si.name, "Bilingual Tax Invoice", doc=si, no_letterhead=1)
		for text in ("TAX INVOICE", "فاتورة ضريبية", "Bank Details", "بيانات البنك", "311111111100003"):
			self.assertIn(text, html)

	def test_title_follows_zatca_document_type(self):
		si = make_invoice()
		self.assertEqual(invoice_print.invoice_title(si, "311111111100003")["title"], "Tax Invoice")
		self.assertEqual(invoice_print.invoice_title(si, "")["title_ar"], "فاتورة ضريبية مبسطة")
		si.is_debit_note = 1
		self.assertEqual(invoice_print.invoice_title(si, "311111111100003")["title"], "Debit Note")
		si.is_return = 1
		self.assertEqual(invoice_print.invoice_title(si, "311111111100003")["title"], "Credit Note")


class TestInvoiceShipment(IntegrationTestCase):
	"""Vessel / voyage, ports, containers and the stamp (ONE Freight, 5 and 9 Nov)."""

	def test_iban_printed_in_groups_of_four(self):
		self.assertEqual(invoice_print.iban_groups("SA5780000525608011547961"), "SA57 8000 0525 6080 1154 7961")
		self.assertEqual(invoice_print.iban_groups(" sa57 8000 0525 6080 1154 7961"), "SA57 8000 0525 6080 1154 7961")
		self.assertEqual(invoice_print.iban_groups(None), "")

	def test_container_size_type(self):
		self.assertEqual(invoice_print.container_size_type("40", "40GP"), "40' GP")
		self.assertEqual(invoice_print.container_size_type("40", "GP"), "40' GP")
		self.assertEqual(invoice_print.container_size_type("", "20RF"), "20' RF")
		self.assertEqual(invoice_print.container_size_type("", ""), "")

	def test_containers_listed_then_summarised(self):
		rows = [frappe._dict(container_no="mscu4821356", size="40", container_type="40GP", qty=1)]
		with patch("frappe.get_all", return_value=rows):
			c = invoice_print.invoice_containers("J-1")
		self.assertEqual((c.listed, c.more, c.summary), (["MSCU4821356 – 40' GP"], 0, ""))

		many = [frappe._dict(container_no=f"MSCU{i:07d}", size="40", container_type="GP", qty=1) for i in range(45)]
		many += [frappe._dict(container_no="", size="20", container_type="GP", qty=3)]
		with patch("frappe.get_all", return_value=many):
			c = invoice_print.invoice_containers("J-1")
		self.assertEqual(len(c.listed), invoice_print.MAX_LISTED_CONTAINERS)
		self.assertEqual((c.more, c.total), (48 - invoice_print.MAX_LISTED_CONTAINERS, 48))
		self.assertEqual(c.summary, "45 × 40' GP, 3 × 20' GP")

	def test_air_job_prints_the_flight(self):
		job = frappe._dict(name="J-1", mode_of_shipment="Air", flight_number="SV 123", vessel_name="X")
		with patch("frappe.get_all", return_value=[]):
			s = invoice_print.invoice_shipment(job)
		self.assertEqual((s.is_air, s.carrier), (True, "SV 123"))

	def test_renders_shipment_and_stamp(self):
		si = make_invoice()
		shipment = frappe._dict(
			is_air=False,
			carrier="MSC AURORA / 245E",
			pol="Shanghai Port (CNSHA)",
			pod="Jeddah Islamic Port (SAJED)",
			containers=frappe._dict(listed=["MSCU4821356 – 40' GP"], more=0, total=1, summary=""),
		)
		with patch.object(invoice_print, "invoice_shipment", return_value=shipment), patch.object(
			invoice_print, "company_stamp", return_value="/files/stamp.png"
		):
			html = frappe.get_print("Sales Invoice", si.name, "Bilingual Tax Invoice", doc=si, no_letterhead=1)
		for text in (
			"Shipment Details", "MSC AURORA / 245E", "Shanghai Port (CNSHA)", "Jeddah Islamic Port (SAJED)",
			"MSCU4821356 – 40' GP", "Containers (1)", "/files/stamp.png",
		):
			self.assertIn(text, html)

	def test_every_page_of_a_long_invoice_is_numbered(self):
		import io
		import re

		from pypdf import PdfReader

		from forwarding.print_pdf import download_pdf

		si = make_invoice()
		for n in range(40):
			si.append("items", {"item_code": "Clearance", "item_name": "Clearance", "qty": 1, "rate": 1, "amount": 1, "net_amount": 1, "name": f"x{n}"})
		# Stylesheets and images need a running web server; the text does not.
		bare = lambda html: re.sub(r"<(?:img|link)[^>]*>|<script[^>]*src=[^>]*></script>", "", html)
		for fmt in ("Bilingual Tax Invoice", "Freight Tax Invoice"):
			frappe.local.form_dict = frappe._dict()
			with patch("forwarding.print_pdf.validate_print_permission"), patch("frappe.utils.pdf.scrub_urls", bare):
				download_pdf("Sales Invoice", si.name, format=fmt, doc=si, no_letterhead=1)
			pages = PdfReader(io.BytesIO(frappe.local.response.filecontent)).pages
			self.assertGreater(len(pages), 1)
			for n, page in enumerate(pages, 1):
				text = " ".join(page.extract_text().split())
				self.assertIn(f"{si.name} | Page {n} of {len(pages)}", text)

	def test_no_shipment_box_without_a_job(self):
		html = frappe.get_print("Sales Invoice", "x", "Bilingual Tax Invoice", doc=make_invoice(), no_letterhead=1)
		self.assertNotIn("Shipment Details", html)


class TestLetterHead(IntegrationTestCase):
	"""Our custom formats print the Letter Head in place of their own header."""

	def setUp(self):
		self.lh = frappe.get_doc(
			{
				"doctype": "Letter Head",
				"letter_head_name": "_Test OFS Letter Head",
				"source": "HTML",
				"content": "<div>LH-TOP {{ letterhead_company(doc).name }}</div>",
				"footer_source": "HTML",
				"footer": "<div>LH-FOOT</div>",
			}
		).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.delete_doc("Letter Head", self.lh.name, force=True, ignore_permissions=True)

	def test_formats_use_the_letter_head(self):
		cases = (
			("Sales Invoice", make_invoice(), "Bilingual Tax Invoice"),
			("Operations", make_job(), "Proof of Delivery"),
			("Operations", make_job(), "Arrival Notice"),
		)
		for doctype, doc, fmt in cases:
			html = frappe.get_print(doctype, doc.name, fmt, doc=doc, letterhead=self.lh.name)
			self.assertIn("LH-TOP " + frappe.db.get_value("Company", company(), "company_name"), html, fmt)
			self.assertIn('id="footer-html"', html, fmt)
			self.assertIn("LH-FOOT", html, fmt)
			self.assertNotIn('class="hdr"', html, fmt)

	def test_built_header_without_letter_head(self):
		html = frappe.get_print("Operations", "J-TEST-POD-0001", "Proof of Delivery", doc=make_job(), no_letterhead=1)
		self.assertIn('class="hdr"', html)
		self.assertNotIn("LH-FOOT", html)

	def test_statement_letterhead(self):
		from forwarding import print_letterhead

		frappe.db.set_value("Company", company(), "default_letter_head", self.lh.name)
		lh = print_letterhead.company_letterhead(company())
		self.assertIn("LH-TOP", lh.header)
		self.assertIn("LH-FOOT", lh.footer)


class TestSaudiAddressAndPorts(IntegrationTestCase):
	"""ONE Freight, 11 Nov: building number on the buyer address, district once,
	port names in one case."""

	def render(self, **fields):
		from forwarding.patches.v1_0.saudi_address_building_number import TEMPLATE

		values = dict.fromkeys(
			["address_line1", "address_line2", "custom_area", "custom_building_number", "city", "state", "pincode", "country", "phone", "fax", "email_id"]
		)
		values.update(fields)
		return invoice_print.address_lines(frappe.render_template(TEMPLATE, values))

	def test_building_number_and_district_once(self):
		self.assertEqual(
			self.render(
				address_line1="King Fahd Road",
				address_line2="Al Olaya",
				custom_area="Al Olaya",
				custom_building_number="7421",
				city="Riyadh",
				pincode="12214",
				country="Saudi Arabia",
			),
			["Building No. 7421, King Fahd Road", "Al Olaya", "Riyadh 12214", "Saudi Arabia"],
		)

	def test_address_without_building_number_or_area(self):
		self.assertEqual(
			self.render(address_line1="Port Road", city="Jeddah", country="Saudi Arabia"),
			["Port Road", "Jeddah", "Saudi Arabia"],
		)

	def test_repeated_line_in_stored_address_dropped(self):
		self.assertEqual(
			invoice_print.address_lines("King Fahd Road<br>Al Olaya<br>Riyadh<br>al olaya<br>12214"),
			["King Fahd Road", "Al Olaya", "Riyadh", "12214"],
		)

	def test_port_names_in_capitals_print_in_normal_case(self):
		self.assertEqual(pod_print._proper_case("SHANGHAI"), "Shanghai")
		self.assertEqual(pod_print._proper_case("NEW YORK"), "New York")
		self.assertEqual(pod_print._proper_case("Jeddah Islamic Port"), "Jeddah Islamic Port")
		self.assertEqual(pod_print._proper_case("Ad Dammam"), "Ad Dammam")


class TestInvoiceForwarderDetails(IntegrationTestCase):
	"""Shipper, consignee, cargo, pieces / weight / volume, terms, Incoterms,
	customer ID, payment reference and issued / printed by (ONE Freight, 22 Dec)."""

	def test_pieces_weight_volume(self):
		pwv = invoice_print.pieces_weight_volume
		self.assertEqual(pwv(frappe._dict(packages="1 PLT", gross_weight=660, cbm=2.564)), "1 PLT / 660 KG / 2.564 CBM")
		self.assertEqual(pwv(frappe._dict(no_of_pieces=3, gross_weight=21500, weight_uom="Kg")), "3 PCS / 21,500 KG")
		self.assertEqual(pwv(frappe._dict(total_package_qty=4, total_package_weight=800, total_package_volume=1.92)), "4 PCS / 800 KG / 1.92 CBM")
		self.assertEqual(pwv(frappe._dict()), "")

	def test_payment_terms(self):
		si = make_invoice()
		si.due_date = si.posting_date
		self.assertEqual(invoice_print.payment_terms(si).ar, "الدفع عند الاستلام")
		si.due_date = frappe.utils.add_days(si.posting_date, 30)
		self.assertEqual(invoice_print.payment_terms(si).en, "30 days")
		si.payment_terms_template = "Net 45"
		self.assertEqual(invoice_print.payment_terms(si).en, "Net 45")

	def test_shipment_carries_parties_and_cargo(self):
		job = frappe._dict(name="J-1", shipper="ACME LLC", consignee="Buyer Co", po_no="PO-77", cargo_description="Paint protection film", packages="1 PLT", gross_weight=660)
		with patch("frappe.get_all", return_value=[]):
			s = invoice_print.invoice_shipment(job)
		self.assertEqual((s.shipper, s.consignee, s.ship_ref, s.cargo, s.pcs_wt_vol), ("ACME LLC", "Buyer Co", "PO-77", "Paint protection film", "1 PLT / 660 KG"))

	def test_renders_forwarder_details(self):
		si = make_invoice()
		si.docstatus = 1
		si.customer = "CUST-0042"
		si.due_date = si.posting_date
		shipment = frappe._dict(
			is_air=False, carrier="", pol="", pod="",
			shipper="ACME LLC", consignee="Buyer Co", ship_ref="PO-77",
			cargo="Paint protection film", pcs_wt_vol="1 PLT / 660 KG / 2.564 CBM",
			containers=frappe._dict(listed=[], more=0, total=0, summary=""),
		)
		with patch.object(invoice_print, "invoice_shipment", return_value=shipment), patch.object(
			invoice_print, "company_bank", return_value=frappe._dict(bank="Test Bank", iban="SA00 0000")
		):
			html = frappe.get_print("Sales Invoice", si.name, "Bilingual Tax Invoice", doc=si, no_letterhead=1)
		for text in (
			"ACME LLC", "Buyer Co", "PO-77", "Paint protection film", "1 PLT / 660 KG / 2.564 CBM",
			"Customer ID", "CUST-0042", "Due on receipt", "الدفع عند الاستلام",
			"Payment Ref.", "CUST-0042 SINV-TEST-BILINGUAL", "Printed by",
		):
			self.assertIn(text, html)
		self.assertNotIn("Vessel / Voyage", html)  # no carrier or ports: that row is left out


class TestForwarderTaxInvoice(IntegrationTestCase):
	"""The "Forwarder Tax Invoice" layout (a forwarder's own invoice, ONE Freight 22 Dec)."""

	def test_renders_forwarder_layout(self):
		si = make_invoice()
		si.docstatus = 1
		si.customer = "CUST-0042"
		si.due_date = si.posting_date
		si.terms = "Please contact us within 7 days"
		shipment = frappe._dict(
			is_air=False, carrier="ES100", pol="Jebel Ali (AEJEA)", pod="Jeddah Islamic Port (SAJED)",
			shipper="ACME LLC", consignee="Buyer Co", ship_ref="PO-77",
			cargo="Paint protection film", pcs_wt_vol="1 PLT / 660 KG / 2.564 CBM",
			containers=frappe._dict(listed=["MSCU4821356 – 40' GP"], more=0, total=1, summary=""),
		)
		with patch.object(invoice_print, "invoice_shipment", return_value=shipment), patch.object(
			invoice_print, "company_bank", return_value=frappe._dict(bank="Test Bank", iban="SA00 0000", swift="TESTSARI")
		):
			html = frappe.get_print("Sales Invoice", si.name, "Forwarder Tax Invoice", doc=si, no_letterhead=1)
		for text in (
			"TAX INVOICE", "فاتورة ضريبية", "SINV-TEST-BILINGUAL", "CUSTOMER ID", "CUST-0042", "JOB NUMBER",
			"Due on receipt", "SHIPMENT DETAILS", "ACME LLC", "أسم الشاحن", "Jebel Ali (AEJEA)",
			"1 PLT / 660 KG / 2.564 CBM", "MSCU4821356", "CHARGES IN SAR", "SubTotal", "TOTAL SAR",
			"Transfer Funds To:", "TESTSARI", "CUST-0042 SINV-TEST-BILINGUAL", "Please contact us within 7 days",
		):
			self.assertIn(text, html)

	def test_page_numbered_like_the_other_tax_invoices(self):
		from forwarding.print_pdf import PAGE_NUMBERED

		self.assertIn("Forwarder Tax Invoice", PAGE_NUMBERED)
