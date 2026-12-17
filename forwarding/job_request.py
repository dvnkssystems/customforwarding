# Copyright (c) 2026, DVNKS Systems and contributors
"""Customer portal requests (Freight Job Request): staff are told about each
one, and make a quote or a job from it (Simran, 17 Dec)."""

import frappe
from frappe import _
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification
from frappe.utils import cstr, flt, nowdate

MODES = ("Sea", "Air", "Land")
# The request's link to what was made from it, by that record's DocType.
LINK_FIELDS = {"Operations": "linked_job", "Quote": "linked_quote"}


# -- The public form ---------------------------------------------------------------


def without_field_lines(doc):
	"""The special instructions without the "Phone: …" lines the form puts on
	top of them, each dropped only when its own field holds the value. The form
	still sends them for a site whose backend has no such fields yet."""
	text = cstr(doc.get("special_instructions"))
	lines = text.split("\n")
	fields = {
		"Phone: ": doc.get("partner_phone"),
		"Mode of shipment: ": doc.get("mode_of_shipment"),
		"Estimated volume: ": doc.get("volume"),
	}
	while lines and any(value and lines[0].startswith(label) for label, value in fields.items()):
		lines.pop(0)
	return "\n".join(lines).strip()


def notify_staff(doc, method=None):
	"""A bell notification to the sales team; administrators when there is none."""
	users = _users_with("Sales User") or _users_with("System Manager")
	if not users:
		return
	enqueue_create_notification(
		users,
		{
			"type": "Alert",
			"document_type": doc.doctype,
			"document_name": doc.name,
			"subject": _("New shipment request {0} from {1}").format(
				doc.name, frappe.utils.escape_html(cstr(doc.partner_company)) or _("a customer")
			),
			"from_user": "Administrator",
		},
	)


def _users_with(role):
	"""Emails of the staff who hold the role and can still log in."""
	holders = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent", distinct=True)
	if not holders:
		return []
	emails = frappe.get_all(
		"User",
		filters={
			"name": ["in", [h for h in holders if h not in ("Administrator", "Guest")]],
			"enabled": 1,
			"user_type": "System User",
		},
		pluck="email",
	)
	return sorted({e for e in emails if e})


# -- Quote / job from a request ------------------------------------------------------


@frappe.whitelist()
def make_job(source_name, target_doc=None):
	"""A new, unsaved job filled from the request."""
	request = _open_request(source_name, "Operations")
	job = frappe.new_doc("Operations")
	_fill(
		job,
		{
			"freight_job_request": request.name,
			"customer": _customer(request),
			"job_type": _existing("Job Type", request.job_type),
			"mode_of_shipment": _existing("Mode Of Shipment", request.mode_of_shipment),
			"loading_country": _existing(_link_target(job, "loading_country"), request.origin),
			"destination_country": _existing(_link_target(job, "destination_country"), request.destination),
			"awb_number": request.awb_bl_no,
			"cargo_description": request.cargo_description,
			"gross_weight": flt(request.weight),
			"cbm": flt(request.volume),
			"no_of_pieces": request.pieces,
		},
	)
	return job


@frappe.whitelist()
def make_quote(source_name, target_doc=None):
	"""A new, unsaved quote filled from the request: to the customer of that
	name, or to the lead with that email. Neither: the user picks one."""
	request = _open_request(source_name, "Quote")
	quote = frappe.new_doc("Quote")
	customer = _customer(request)
	lead = None
	if not customer and request.partner_email:
		lead = frappe.db.get_value("Lead", {"email_id": request.partner_email}, "name")
	_fill(
		quote,
		{
			"freight_job_request": request.name,
			"date": nowdate(),
			"quote_to": "Customer" if customer else "Prospect",
			"customer": customer,
			"lead": lead,
			"job_type": _existing("Job Type", request.job_type),
			"mode_of_shipment": _existing("Mode Of Shipment", request.mode_of_shipment),
			"mode": cstr(request.mode_of_shipment).upper(),
			"cargo_details": cstr(request.cargo_description).replace("\n", " ")[:140],
			"routing": " - ".join(filter(None, [request.origin, request.destination]))[:140],
		},
	)
	return quote


def _open_request(name, doctype):
	request = frappe.get_doc("Freight Job Request", name)
	request.check_permission("write")
	frappe.has_permission(doctype, "create", throw=True)
	if request.status == "Rejected":
		frappe.throw(_("Request {0} was rejected.").format(request.name))
	made = request.get(LINK_FIELDS[doctype])
	if made:
		frappe.throw(_("{0} was already made from this request.").format(frappe.bold(made)))
	return request


def _customer(request):
	"""The customer of exactly that name. A guess would bill the wrong party."""
	company = cstr(request.partner_company).strip()
	names = frappe.get_all("Customer", filters={"customer_name": company, "disabled": 0}, pluck="name", limit=2) if company else []
	return names[0] if len(names) == 1 else None


def _link_target(doc, field):
	"""What the field links to: a job's countries are Territories."""
	df = doc.meta.get_field(field)
	return df.options if df else None


def _existing(doctype, name):
	return name if doctype and name and frappe.db.exists(doctype, name) else None


def _fill(doc, values):
	for field, value in values.items():
		if value and doc.meta.has_field(field):
			doc.set(field, value)


# -- Keeping the request in step -----------------------------------------------------


def on_created(doc, method=None):
	"""The saved job or quote goes on its request, which is then Linked."""
	request = doc.get("freight_job_request")
	if not request or not frappe.db.exists("Freight Job Request", request):
		return
	field = LINK_FIELDS[doc.doctype]
	if frappe.db.get_value("Freight Job Request", request, field):
		return
	frappe.get_doc("Freight Job Request", request).db_set({field: doc.name, "status": "Linked"})


def on_deleted(doc, method=None):
	"""A deleted draft leaves its request, which waits again when nothing is left."""
	field = LINK_FIELDS[doc.doctype]
	if not frappe.get_meta("Freight Job Request").has_field(field):
		return
	for name in frappe.get_all("Freight Job Request", filters={field: doc.name}, pluck="name"):
		request = frappe.get_doc("Freight Job Request", name)
		request.set(field, None)
		left = any(request.get(f) for f in LINK_FIELDS.values())
		request.db_set({field: None, "status": "Linked" if left else "Pending"})
