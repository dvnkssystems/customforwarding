# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""Helpers shared by the Customer 360 and Supplier 360 APIs.

Both pages read a party (Customer or Supplier) and the records around it, and
cache the payload per party for everyone. These are the parts that do not
depend on which kind of party it is: the company the money is counted in,
the party's Contacts and Addresses, the Document Table rows of a set of
records, files attached to the party, outstanding amounts in company
currency, the per-user list filter and the banner rule loop.
"""

import frappe
from frappe.contacts.doctype.address.address import render_address
from frappe.utils import cstr, flt, fmt_money, getdate

CONTACT_FIELDS = ["name", "full_name", "email_id", "mobile_no", "is_primary_contact"]
ADDRESS_FIELDS = [
	"name",
	"address_title",
	"address_type",
	"address_line1",
	"city",
	"country",
	"is_primary_address",
]


def vat_number(doc):
	"""The party's VAT number: ERPNext's tax_id, else the one ksa_compliance
	keeps. A placeholder of zeros ("0", 172 suppliers in the client's data)
	is no number, so the page shows none rather than "VAT 0"."""
	for value in (doc.get("tax_id"), doc.get("custom_vat_registration_number")):
		value = cstr(value).strip()
		if value.strip("0 .-"):
			return value
	return None


def party_details(doc, company, credit_limit=None, salesperson=None, roles=None):
	"""The read-only Details tab (A-26): who the party is on paper. Blank
	values stay None so the page shows a dash, and VAT goes through
	vat_number() so a placeholder "0" shows nothing.

	accounts is the party's own Accounts rows (company, account); the
	default company's account is always listed, marked is_default when it
	comes from the company or party group rather than a row of its own."""
	from erpnext.accounts.party import get_party_account

	is_customer = doc.doctype == "Customer"
	kind = "customer" if is_customer else "supplier"
	accounts = [
		{"company": r.company, "account": r.account, "is_default": 0}
		for r in doc.get("accounts") or []
		if r.account
	]
	if company and not any(a["company"] == company for a in accounts):
		try:
			account = get_party_account(doc.doctype, doc.name, company)
		except Exception:
			# A missing company default must not take the whole page down.
			account = None
		if account:
			accounts.insert(0, {"company": company, "account": account, "is_default": 1})
	details = {
		"name_arabic": doc.get(f"{kind}_name_in_arabic") or None,
		"party_type": doc.get(f"{kind}_type") or None,
		"cr_no": doc.get("cr_no") or None,
		"vat": vat_number(doc),
		"group": doc.get(f"{kind}_group") or None,
		"territory": (doc.get("territory") if is_customer else doc.get("country")) or None,
		"branch": doc.get("branch") or None,
		"currency": doc.get("default_currency") or None,
		# The Freight credit period, else ERPNext's Payment Terms Template.
		"credit_period": doc.get("credit_period") or doc.get("payment_terms") or None,
		"credit_limit": flt(credit_limit if credit_limit is not None else doc.get("credit_limit_flcs"), 2),
		"salesperson": salesperson or None,
		"account_type": "Receivable" if is_customer else "Payable",
		"accounts": accounts,
	}
	if roles is not None:
		details["roles"] = roles
	if is_customer and frappe.get_meta("Customer").has_field("is_consignee"):
		# Also a consignee (ONE Freight, 22 Dec); left out where the site has no such field.
		details["is_consignee"] = 1 if doc.get("is_consignee") else 0
	return details


def default_company():
	"""The site's default company. Not the user's: the payload is shared."""
	return frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value(
		"Company", {}, "name", order_by="creation asc"
	)


def date_range(from_date=None, to_date=None):
	"""(from, to) as dates for the 360 pages' date filter (M-18), either end
	open, or None when neither is given: no range is today's behaviour."""
	start = getdate(from_date) if from_date else None
	end = getdate(to_date) if to_date else None
	if not (start or end):
		return None
	if start and end and start > end:
		frappe.throw(frappe._("From date must be on or before To date."))
	return (start, end)


def ranged_cache_key(key, date_range):
	"""The party's cache key, plus the range when there is one. Ranged copies
	share the party's prefix so clearing the party clears them too."""
	if not date_range:
		return key
	start, end = date_range
	return f"{key}|{start or ''}|{end or ''}"


def range_filter(fieldname, date_range):
	"""frappe.get_all filters keeping fieldname within the range ({} for none)."""
	if not date_range:
		return {}
	start, end = date_range
	if start and end:
		return {fieldname: ["between", [start, end]]}
	return {fieldname: [">=", start] if start else ["<=", end]}


def range_condition(column, date_range):
	"""The same as a frappe.qb criterion on column, or None for no range."""
	if not date_range:
		return None
	start, end = date_range
	if start and end:
		return column[start:end]
	return column >= start if start else column <= end


def in_range(rows, fieldname, date_range):
	"""The rows whose fieldname falls within the range; all of them for none.
	A row without the date is outside any range."""
	if not date_range:
		return list(rows)
	start, end = date_range

	def inside(value):
		if not value:
			return False
		value = getdate(value)
		return (not start or value >= start) and (not end or value <= end)

	return [r for r in rows if inside(r.get(fieldname))]


def for_user(payload, header_key, guarded):
	"""Drop the lists the current user may not read. Works on a copy.

	guarded maps a payload list to the DocType a user must be able to read
	to see it; the header's primary contact and address follow Contact and
	Address read permission."""
	from forwarding.banner_dismissal import hide_dismissed

	payload = dict(payload)
	for key, doctype in guarded.items():
		if not frappe.has_permission(doctype, "read"):
			payload[key] = []
	party = (payload.get(header_key) or {}).get("name")
	if party:
		# Banners this user closed, until their situation changes (A-22).
		payload["banners"] = hide_dismissed(header_key.title(), party, payload.get("banners"))
	header = dict(payload[header_key])
	if not frappe.has_permission("Contact", "read"):
		header["primary_contact"] = None
	if not frappe.has_permission("Address", "read"):
		header["primary_address"] = None
	payload[header_key] = header
	return payload


# -- Contacts and addresses -------------------------------------------------------


def linked_party_records(doctype, party_type, party, fields, primary_field, limit):
	"""Contacts or Addresses linked to the party, primary first."""
	return frappe.get_all(
		doctype,
		filters=[
			["Dynamic Link", "link_doctype", "=", party_type],
			["Dynamic Link", "link_name", "=", party],
			["Dynamic Link", "parenttype", "=", doctype],
		],
		fields=fields,
		order_by=f"`tab{doctype}`.{primary_field} desc, `tab{doctype}`.creation desc",
		limit=limit,
	)


def _primary(doc_link, rows, primary_field):
	if doc_link:
		return doc_link
	for row in rows:
		if row.get(primary_field):
			return row.name
	return rows[0].name if rows else None


def primary_contact(doc_link, contacts):
	"""{name, full_name, email_id, mobile_no} of the party's primary contact:
	the one the party links to, else the flagged one, else the first."""
	name = _primary(doc_link, contacts, "is_primary_contact")
	if not name:
		return None
	row = next((c for c in contacts if c.name == name), None) or frappe.db.get_value(
		"Contact", name, CONTACT_FIELDS, as_dict=True
	)
	return {k: row.get(k) for k in ("name", "full_name", "email_id", "mobile_no")} if row else None


def primary_address(doc_link, addresses):
	name = _primary(doc_link, addresses, "is_primary_address")
	if not name or not frappe.db.exists("Address", name):
		return None
	return {"name": name, "address_display": render_address(name, check_permissions=False)}


# -- Money -------------------------------------------------------------------------


def base_outstanding(row, currency):
	"""An invoice's outstanding_amount (party account currency) in company
	currency. Needs party_account_currency and conversion_rate on the row."""
	if row.party_account_currency and row.party_account_currency != currency:
		return flt(row.outstanding_amount) * flt(row.conversion_rate or 1)
	return flt(row.outstanding_amount)


def is_overdue(row, today):
	"""A submitted invoice with money owed past its due date."""
	return bool(
		row.docstatus == 1 and flt(row.outstanding_amount) > 0 and row.due_date and getdate(row.due_date) < today
	)


# -- Documents ---------------------------------------------------------------------


def merge_documents(rows, job_of):
	"""One row per document per job, however many records carry a copy.

	Transportation and Custom Clearance copy the job's document rows when they
	are created, so the same SABER arrived up to three times and every count —
	the Documents tile, banner B1, the tab badge, the worklist, Customer 360 —
	grew with each linked record (1/4 became 2/8, then 3/10). Rows are keyed on
	(job, document, stage); a document counts as received when any copy is. The
	first row seen stays the primary one — callers list the job's own rows
	first, so actions such as Upload still land on the job — and `sources`
	lists every copy, for the Source column. A row with no document named is
	never merged into another.
	"""
	merged = {}
	for r in rows:
		job = job_of(r)
		key = (job, r["document"], r.get("stage")) if r.get("document") else (job, None, r["row_name"])
		source = {
			"source_doctype": r["source_doctype"],
			"source_name": r["source_name"],
			"row_name": r["row_name"],
			"received": r["received"],
		}
		primary = merged.get(key)
		if primary is None:
			merged[key] = {**r, "sources": [source]}
			continue
		primary["sources"].append(source)
		if r["received"] and not primary["received"]:
			primary["received"] = 1
			primary["date"] = r.get("date") or primary.get("date")
		if r.get("attach") and not primary.get("attach"):
			primary["attach"] = r["attach"]
	return list(merged.values())


def document_rows(parents):
	"""Document Table rows of parents, a list of (doctype, name), in the
	order of parents and then row idx."""
	if not parents:
		return []
	table = frappe.qb.DocType("Document Table")
	found = (
		frappe.qb.from_(table)
		.select(
			table.name,
			table.parent,
			table.parenttype,
			table.document,
			table.stage,
			table.received,
			table.date,
			table.attach,
			table.idx,
		)
		.where(
			table.parent.isin(list({n for _dt, n in parents}))
			& table.parenttype.isin(list({dt for dt, _n in parents}))
		)
		.run(as_dict=True)
	)
	order = {p: i for i, p in enumerate(parents)}
	# The two isin()s can match a (doctype, name) pair that is not a parent.
	found = [r for r in found if (r.parenttype, r.parent) in order]
	found.sort(key=lambda r: (order[(r.parenttype, r.parent)], r.idx))
	return [
		{
			"document": r.document,
			"stage": r.stage,
			"received": 1 if cstr(r.received).strip() == "Yes" else 0,
			"date": r.date,
			"attach": r.attach,
			"source_doctype": r.parenttype,
			"source_name": r.parent,
			"row_name": r.name,
		}
		for r in found
	]


def attached_file_rows(doctype, name, skip_urls=()):
	"""Files attached to the record, as document rows (always received).
	Files at skip_urls are left out: a Party Document row's file is attached
	to the party too, and already counts through that row."""
	skip_urls = set(skip_urls or ())
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": doctype, "attached_to_name": name, "is_folder": 0},
		fields=["name", "file_name", "file_url", "creation"],
		order_by="creation desc",
	)
	return [
		{
			"document": f.file_name,
			"stage": None,
			"received": 1,
			"date": getdate(f.creation),
			"attach": f.file_url,
			"source_doctype": doctype,
			"source_name": name,
			"row_name": f.name,
		}
		for f in files
		if f.file_url not in skip_urls
	]


# -- Banners -------------------------------------------------------------------------


def money(amount, ctx):
	"""amount in ctx["currency"], for banner messages."""
	return fmt_money(flt(amount), precision=2, currency=ctx.get("currency"))


def evaluate_rules(applies_to, conditions, ctx):
	"""[{code, priority, colour, message, action}] for every enabled Job
	Banner Rule of applies_to (Customer or Supplier) whose condition holds,
	lowest priority first.

	conditions maps a rule's condition_key to a function of ctx. The rule's
	message_template is Jinja and gets ctx, format_date(), money(amount) (in
	ctx["currency"]), flt() and _()."""
	from forwarding.banners import format_date, get_rules

	context = {
		"ctx": ctx,
		"format_date": format_date,
		"money": lambda amount: money(amount, ctx),
		"flt": flt,
	}
	out = []
	for rule in get_rules(applies_to):
		condition = conditions.get(rule.condition_key)
		if not condition:
			continue
		try:
			if not condition(ctx):
				continue
			message = frappe.render_template(rule.message_template or "", context)
		except Exception:
			# One broken banner must not take the page down.
			frappe.log_error(
				title=f"{applies_to} banner {rule.rule_code} failed",
				reference_doctype="Job Banner Rule",
				reference_name=rule.rule_code,
			)
			continue
		from forwarding.banner_dismissal import fingerprint_of

		actions = PARTY_ACTIONS.get((applies_to, rule.condition_key)) or []
		if rule.action and rule.action not in actions:
			actions = [*actions, rule.action]
		banner = {
			"code": rule.rule_code,
			"priority": rule.priority or 0,
			"colour": rule.colour or "info",
			"message": message.strip(),
			"action": actions[0] if actions else None,
			"actions": actions,
			# A dismissed banner comes back when its message changes (A-22).
			"fingerprint": fingerprint_of(message.strip()),
		}
		if rule.condition_key in OVERDUE_KEYS:
			invoices = overdue_names(ctx.get("overdue"))
			# The documents its buttons act on, oldest due first; dismissed, it
			# comes back when another falls overdue or one is paid.
			banner["invoices"] = invoices
			banner["invoice"] = invoices[0] if invoices else None
			banner["fingerprint"] = fingerprint_of(",".join(sorted(invoices)))
		out.append(banner)
	return out


# Overdue banners that act in place (A-22), like the job's invoice_overdue:
# their buttons, first is the main one. The rule's own action (View invoices)
# follows them.
PARTY_ACTIONS = {
	("Customer", "overdue_invoices"): ["record_payment", "send_reminder"],
	("Supplier", "overdue_payables"): ["record_payment"],
}
OVERDUE_KEYS = {"overdue_invoices", "overdue_payables"}


def overdue_names(rows):
	"""Names of the overdue rows ({name, due_date}), oldest due first."""
	rows = sorted(rows or [], key=lambda r: (getdate(r.get("due_date")), r.get("name") or ""))
	return [r.get("name") for r in rows if r.get("name")]
