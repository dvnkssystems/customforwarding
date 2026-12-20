# -*- coding: utf-8 -*-
# Copyright (c) 2021, FirstERP and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
# Used by make_sales_invoice / make_purchase_invoice below; was referenced
# without being imported, so those raised NameError at runtime.
from frappe.model.utils import get_fetch_values
from frappe.utils import cstr, flt, getdate, cint, nowdate, add_days, get_link_to_form, strip_html, get_datetime, now_datetime
from frappe.contacts.doctype.address.address import get_company_address
from erpnext.stock.doctype.item.item import get_item_defaults
from erpnext.setup.doctype.item_group.item_group import get_item_group_defaults

from forwarding.child_tables import (
	add_clearance_containers,
	job_containers,
	undate_unreceived_documents,
	validate_document_rows,
)
# A job's Services, its tick-boxes and which codes it may hold (M-05, M-06).
from forwarding.services import apply_services
from forwarding import job_currency, job_rules
from forwarding.job_rules import rule_error

# kg per cubic metre for air freight volumetric weight (IATA 1:6000)
AIR_VOLUMETRIC_FACTOR = 167


def get_cutoff_status(deadline, done=False):
	"""Upcoming, Due today, Missed or Done for a cut-off (R3-54). Done when
	the row is ticked Done (the SI or VGM filed days before sailing), or once
	the shipment has left (the job's ATD is recorded): every cut-off before
	it was met. Missed when its deadline has passed without that."""
	if done:
		return "Done"
	if not deadline:
		return None
	deadline = get_datetime(deadline)
	now = now_datetime()
	if deadline < now:
		return "Missed"
	if deadline.date() == now.date():
		return "Due today"
	return "Upcoming"


# Cut-off milestones, in the order the Job Cutoff options list them.
AES_DEADLINE = "AES Deadline"
# A Saudi sea export starts with these (R3-54); Rail and Inland Cut-off are
# added by hand when they apply.
SEA_CUTOFFS = ("SI Deadline", "VGM Cut-off", "Cargo Cut-off", "Container Pickup", AES_DEADLINE)
AIR_CUTOFFS = ("SI Deadline", "Cargo Cut-off")
CONTAINER_PICKUP = "Container Pickup"

# The Saudi side of a job (R3-05): an Import arrives here, an Export leaves
# from here. Territory name; there is also a stray "SAUDI  ARABIA".
HOME_COUNTRY = "Saudi Arabia"
HOME_SIDE = {
	"Import": ("destination_country", "port_of_destination"),
	"Export": ("loading_country", "port_of_loading"),
}

# Each port of a job and the country it fills.
PORT_COUNTRY = (
	("port_of_loading", "loading_country"),
	("port_of_destination", "destination_country"),
)

# A job's Cargo Details field and the Container Details field it adds up.
CONTAINER_CARGO = (
	("packages", "packages"),
	("net_weight", "net_weight"),
	("gross_weight", "weight"),
	("cbm", "volume"),
)


def leading_number(text):
	"""The number a Packages value starts with: 17 for "17 PALLETS"."""
	match = re.match(r"\s*(\d+(?:\.\d+)?)", cstr(text))
	return flt(match.group(1)) if match else 0.0


def seed_container_cargo(job):
	"""A job whose container rows carry no cargo figures yet, but whose Cargo
	Details does (jobs from before the figures moved to the rows, or one
	keyed in through the New Job wizard), gets them on its first row, so the
	totals stay the same. Returns that row, or None."""
	rows = job.get("container_details") or []
	if not rows or any(flt(row.get(f)) for row in rows for _job_field, f in CONTAINER_CARGO):
		return None
	figures = {
		"packages": cint(leading_number(job.packages)),
		"net_weight": flt(job.net_weight),
		"weight": flt(job.gross_weight),
		"volume": flt(job.cbm) or flt(job.volume),
	}
	if not any(figures.values()):
		return None
	rows[0].update(figures)
	return rows[0]


def set_cargo_totals(job):
	"""Cargo Details = the sum of the container rows. A Packages value that
	already says the total ("17 PALLETS" for 17) keeps its wording."""
	rows = job.get("container_details") or []
	pieces = sum(cint(row.packages) for row in rows)
	if leading_number(job.packages) != pieces:
		job.packages = f"{pieces:g}" if pieces else ""
	job.no_of_pieces = pieces
	job.net_weight = sum(flt(row.net_weight) for row in rows)
	job.gross_weight = sum(flt(row.weight) for row in rows)
	job.cbm = job.volume = flt(sum(flt(row.volume) for row in rows), 3)


# The units a job's weights may be in (R3-31), Kg first as the default.
WEIGHT_UOMS = ("Kg", "Tonne", "Pound")

# The Operations Status a closed job carries (R3-07).
CLOSED_STATUS = "Closed"


def short_date(value):
	"""24 Oct; with the year when it is not this year (24 Oct 2027)."""
	value = getdate(value)
	if value.year == getdate(nowdate()).year:
		return value.strftime("%d %b").lstrip("0")
	return value.strftime("%d %b %Y").lstrip("0")


# destination_country links to Territory; these are the names the US goes by.
US_NAMES = {"united states", "united states of america", "usa", "us"}


def is_us(country):
	return cstr(country).strip().lower() in US_NAMES


def shipment_mode(mode_of_shipment):
	"""Sea, Air or None. The old SEA-FCL / SEA-LCL modes count as Sea."""
	mode = cstr(mode_of_shipment).strip().lower()
	if mode.startswith("sea"):
		return "Sea"
	if mode == "air":
		return "Air"
	return None


def default_cutoff_milestones(mode_of_shipment, destination_country=None):
	"""Cut-offs an export job starts with: every Sea milestone (AES only for
	the United States), or SI Deadline and Cargo Cut-off for Air."""
	mode = shipment_mode(mode_of_shipment)
	if mode == "Sea":
		return [m for m in SEA_CUTOFFS if m != AES_DEADLINE or is_us(destination_country)]
	if mode == "Air":
		return list(AIR_CUTOFFS)
	return []


SERVICE_FIELDS = (
	"svc_freight_forwarding",
	"svc_customs_clearance",
	"svc_transportation",
	"svc_packing_relocation",
	"svc_trading",
	"svc_warehousing",
)


# Masters a job's document checklist is built from on insert, as
# (job field, master DocType). A master counts once it has a Table field of
# Document Table (Shipment Type has one; Freight Activity Code does not yet,
# so adding one as a Custom Field is enough to make it count). Activity
# Template is matched by the job's job_type and mode_of_shipment instead of a
# link; it has no document table today either.
DOCUMENT_SOURCES = (
	("shipment_type", "Shipment Type"),
	("activity_code", "Freight Activity Code"),
)
DOCUMENT_TEMPLATE_DOCTYPE = "Activity Template"


ACTUAL_DATE_FIELDS = ("atd_date", "ata_date")


def validate_actual_dates(doc, fields=ACTUAL_DATE_FIELDS):
	"""Refuse an actual date after today in the site's time zone."""
	today = getdate(nowdate())
	for fieldname in fields:
		value = doc.get(fieldname)
		if not value or getdate(value) <= today:
			continue
		if not (doc.is_new() or doc.has_value_changed(fieldname)):
			continue
		rule_error(
			doc,
			_("{0} cannot be after today ({1}): it records what has already happened.").format(
				_(doc.meta.get_label(fieldname)), frappe.format(today, "Date")
			),
			title=_("Date in the future"),
		)


# Arrival never before departure (A-25): planned against planned, actual
# against actual.
DATE_ORDER = (("etd_date", "eta_date"), ("atd_date", "ata_date"))


def validate_date_order(doc, pairs=DATE_ORDER):
	"""Refuse an arrival before its departure (ETA before ETD, ATA before
	ATD). Checked when either date is set or changed in this save, so a job
	saved before the rule is not blocked over dates nobody touched."""
	for departure, arrival in pairs:
		left, arrived = doc.get(departure), doc.get(arrival)
		if not (left and arrived) or getdate(arrived) >= getdate(left):
			continue
		if not (doc.is_new() or doc.has_value_changed(departure) or doc.has_value_changed(arrival)):
			continue
		rule_error(
			doc,
			_("{0} ({1}) cannot be before {2} ({3}): it arrives after it leaves.").format(
				_(doc.meta.get_label(arrival)),
				frappe.format(getdate(arrived), "Date"),
				_(doc.meta.get_label(departure)),
				frappe.format(getdate(left), "Date"),
			),
			title=_("Dates out of order"),
		)


def document_table_field(doctype):
	"""Fieldname of the doctype's Document Table, or None."""
	if not frappe.db.exists("DocType", doctype):
		return None
	for df in frappe.get_meta(doctype).get_table_fields():
		if df.options == "Document Table":
			return df.fieldname
	return None


def expected_documents(job):
	"""(document, stage) pairs the job's masters expect, in order, once each."""
	sources = []
	for fieldname, doctype in DOCUMENT_SOURCES:
		if job.get(fieldname) and document_table_field(doctype):
			sources.append((doctype, job.get(fieldname)))

	if document_table_field(DOCUMENT_TEMPLATE_DOCTYPE):
		# A template applies when each of its job_type / mode_of_shipment is
		# blank or matches the job's.
		for t in frappe.get_all(
			DOCUMENT_TEMPLATE_DOCTYPE, fields=["name", "job_type", "mode_of_shipment"], order_by="name"
		):
			if all(not t.get(f) or t.get(f) == job.get(f) for f in ("job_type", "mode_of_shipment")):
				sources.append((DOCUMENT_TEMPLATE_DOCTYPE, t.name))

	seen, out = set(), []
	for doctype, name in sources:
		master = frappe.get_cached_doc(doctype, name)
		for row in master.get(document_table_field(doctype)) or []:
			key = (row.document, cstr(row.stage).strip())
			if row.document and key not in seen:
				seen.add(key)
				out.append(key)
	return out


@frappe.whitelist()
def default_expense_account(item, company=None):
	"""The expense account a cost row for `item` books to: the item's default
	for the company, else its item group's, else the company's default
	expense account. None when there is none."""
	if not item:
		return None
	company = company or frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)
	if not company:
		return None
	return (
		get_item_defaults(item, company).get("expense_account")
		or get_item_group_defaults(item, company).get("expense_account")
		or frappe.get_cached_value("Company", company, "default_expense_account")
	)


class Operations(Document):
	def autoname(self):
		"""Year from the job's Date, counted per year (forwarding.naming).

		Only the likely name is set here: Frappe names a document before it
		validates it, and a number drawn now would be spent by a save that then
		fails. The number itself is drawn in db_insert, once the job is valid."""
		from forwarding.naming import job_name_format, peek_job_name

		pattern = job_name_format(self.doctype)
		if not pattern:
			return  # not the job-number format: Frappe names it as before
		self.name = peek_job_name(self, pattern)
		self.flags.job_number_pending = True

	def db_insert(self, *args, **kwargs):
		if self.flags.job_number_pending:
			from forwarding.naming import take_job_name

			self.flags.job_number_pending = False
			self.name = take_job_name(self)
			self.set_parent_in_children()
			self.set_operation_id()
		return super().db_insert(*args, **kwargs)

	def before_insert(self):
		self.set_default_cutoffs()
		self.set_document_checklist()

	def set_default_cutoffs(self):
		"""An export job starts with its mode's cut-off milestones, undated
		(Sea: Rail, Inland, Container Pickup, SI, Cargo, plus AES when bound
		for the United States; Air: SI and Cargo). Rows already given -- the
		desk form adds the same ones -- are left as they are."""
		if self.job_type != "Export" or self.get("cutoffs"):
			return
		country = self.destination_country or (
			frappe.db.get_value("Port", self.port_of_destination, "country") if self.port_of_destination else None
		)
		for milestone in default_cutoff_milestones(self.mode_of_shipment, country):
			self.append("cutoffs", {"milestone": milestone})

	def set_document_checklist(self):
		"""Add the documents the job's masters expect (expected_documents) as
		not-yet-received rows, skipping any the job already lists."""
		listed = {(r.document, cstr(r.stage).strip()) for r in self.get("document_table") or []}
		listed_names = {r.document for r in self.get("document_table") or []}
		for document, stage in expected_documents(self):
			if (document, stage) in listed or (not stage and document in listed_names):
				continue
			self.append("document_table", {"document": document, "stage": stage or None, "received": "No"})

	def before_validate(self):
		from forwarding.quote_to_job import commodity_from_quote, parties_from_quote

		commodity_from_quote(self)
		parties_from_quote(self)

	def validate(self):
		self.set_company()
		self.set_operation_id()
		# Every rule below that a save breaks goes into one message (A-37):
		# shipment type, the R3-24 field rules, home-side port, same ports,
		# weights, actual dates, date order and cut-offs.
		job_rules.start_collecting(self)
		try:
			self.validate_rules()
		except Exception:
			# Something else stopped the save; it speaks for itself.
			self._rule_errors = None
			raise
		job_rules.throw_collected(self)
		self.set_cutoff_status()
		self.sync_container_rows()
		self.set_billing_status()
		# Before anything adds up the estimate: a foreign-currency job's
		# company figures are worked out here (forwarding.job_currency).
		job_currency.apply(self)
		self.set_cost_accounts()
		self.set_total_cost()
		self.validate_close()

	def validate_rules(self):
		"""The rule checks of validate, with what they set along the way."""
		self.validate_shipment_type()
		# Each field narrows the next (R3-24): mode from job type, scopes,
		# ports, carrier, estimate items.
		job_rules.validate(self)
		apply_services(self)
		self.set_port_countries()
		self.set_home_side()
		self.validate_ports()
		self.calculate_package_totals()
		self.set_cargo_from_containers()
		self.validate_weights()
		self.validate_weight_uom()
		self.validate_actual_dates()
		validate_date_order(self)
		self.set_default_salesman()
		self.set_free_time_expiry()
		self.set_chargeable_weight()
		self.validate_cutoffs()

	def before_submit(self):
		self.validate_submit()

	def validate_weight_uom(self):
		"""Weights are in Kg unless chosen otherwise, and only in a weight unit."""
		if not self.weight_uom:
			self.weight_uom = WEIGHT_UOMS[0]
			return
		if self.weight_uom not in WEIGHT_UOMS:
			rule_error(
				self,
				_("Weight UOM {0} is not a weight unit. Choose {1}.").format(
					frappe.bold(self.weight_uom), ", ".join(WEIGHT_UOMS)
				),
				title=_("Weight UOM"),
			)

	def set_total_cost(self):
		"""Total Cost is the estimate's: the Estimate rows' Cost added up
		(R3-33). Read-only on the form."""
		if self.meta.has_field("custom_total_cost"):
			self.custom_total_cost = sum(flt(r.cost) for r in self.get("cost_table") or [])

	def submit_problems(self):
		"""Everything that stops this job being submitted, as one list (R3-08).

		Frappe would otherwise stop at the first: the estimate here, then its
		own mandatory check after before_submit, each only once the one
		before it was fixed."""
		from forwarding.banners import has_estimate

		problems = []
		missing = list(self._get_missing_mandatory_fields())
		for row in self.get_all_children():
			missing.extend(row._get_missing_mandatory_fields())
		problems.extend(strip_html(msg) for _fieldname, msg in missing)
		problems.extend(self.missing_ports())
		problems.extend(self.estimate_rows_without_item())
		if not has_estimate(self):
			problems.append(_("Add an estimate: a cost sheet row with an Est. Selling above 0."))
		return problems

	def estimate_rows_without_item(self):
		"""Every Estimate row names its charge item before the job is submitted
		(H17): the invoice made from a row without one could not be saved, and
		by then the job's estimate was locked. A draft may still be saved, so a
		job made from an older quote can be priced later. The app links this
		wording to the row."""
		return [
			_("{0} is required in row {1} of {2}").format(
				_(row.meta.get_label("item")), row.idx, _(self.meta.get_label("cost_table"))
			)
			for row in self.get("cost_table") or []
			if not row.item
		]

	def missing_ports(self):
		"""A Sea or Air job is submitted with both ports (ONE Freight, 2 Nov:
		J-IM-S-26-00001 went through with neither, so its header read
		"— → Saudi Arabia" and the POD printed Port of Discharge "-"). Frappe's
		"Port of Loading is required" (3 Nov: not Frappe's "Value missing for
		Operations: …"); the app links it to the field by its label. Land and
		customs-only jobs may have no port."""
		if job_rules.mode_of(self) not in ("Sea", "Air"):
			return []
		return [
			_("{0} is required").format(_(self.meta.get_label(fieldname)).strip())
			for fieldname in ("port_of_loading", "port_of_destination")
			if self.meta.has_field(fieldname) and not self.get(fieldname)
		]

	def validate_submit(self):
		problems = self.submit_problems()
		if not problems:
			return
		if len(problems) == 1:
			message = _("Can't submit yet: {0}").format(problems[0])
		else:
			# A line each (<br>, not a list), so the app reads and links each one.
			message = "<br>".join([_("Can't submit yet. Still missing:"), *problems])
		frappe.throw(message, title=_("Not ready to submit"))

	def validate_estimate(self):
		"""Kept for callers of the old name; see validate_submit."""
		self.validate_submit()

	def outstanding_documents(self):
		"""(missing, awaited): documents the Shipment Type expects that the job
		does not list, and documents the job lists but has not marked received."""
		listed = {}
		for row in self.get("document_table") or []:
			if row.document:
				listed[row.document] = cstr(row.received).strip()

		expected = []
		if self.shipment_type:
			# Read the type's own rows rather than querying the child table
			# directly: that needs the parent doctype declared, and the keyword
			# for it has moved between Frappe versions.
			shipment_type = frappe.get_cached_doc("Shipment Type", self.shipment_type)
			expected = [row.document for row in shipment_type.get("document_table") or [] if row.document]

		missing = [name for name in expected if name and name not in listed]
		awaited = [name for name, received in listed.items() if received != "Yes"]
		return missing, awaited

	def validate_close(self):
		"""A job is closed only with its paperwork in (R3-07): every document it
		lists marked received, and none its Shipment Type expects left off.
		This used to sit on Submit, where it stopped work that had only begun."""
		if self.docstatus == 2 or self.operations_status != CLOSED_STATUS:
			return
		if not (self.is_new() or self.has_value_changed("operations_status")):
			return
		missing, awaited = self.outstanding_documents()
		lines = []
		if missing:
			lines.append(_("Not on the job yet: {0}").format(", ".join(frappe.bold(n) for n in missing)))
		if awaited:
			lines.append(_("Not marked received: {0}").format(", ".join(frappe.bold(n) for n in awaited)))
		if lines:
			frappe.throw(
				_("Can't close the job until every document is in.") + "<br>" + "<br>".join(lines),
				title=_("Documents outstanding"),
			)

	def before_update_after_submit(self):
		"""Ops keep a submitted job current (schedule, cut-offs, containers,
		documents): those fields are Allow on Submit. Re-derive what follows
		from them, as validate does for a draft. Its rule errors, too, come
		in one message (A-37)."""
		job_rules.start_collecting(self)
		try:
			self.validate_actual_dates()
			self.set_free_time_expiry()
			self.validate_cutoffs()
			self.set_cargo_from_containers()
			self.validate_weights()
		except Exception:
			self._rule_errors = None
			raise
		job_rules.throw_collected(self)
		self.set_cutoff_status()
		self.sync_container_rows()
		validate_document_rows(self)
		self.validate_close()

	def on_update_after_submit(self):
		self.sync_clearance_containers()

	def onload(self):
		# Stored statuses age with the clock; show them as of now.
		self.set_cutoff_status()

	def warn_missing_documents(self):
		"""Say which documents the job is still waiting on, without blocking it.

		Two things count as outstanding: one the Shipment Type expects that the
		job does not list at all, and one the job lists but has not marked
		received.

		Deliberately a warning. A job is opened long before its paperwork
		arrives, so refusing to save would stop the work rather than help it --
		and a job that cannot be saved cannot record the document either.

		A Shipment Type with no documents set expects nothing, so a job only
		hears about rows it already carries. That keeps the jobs filed before
		this existed quiet until someone configures the type.
		"""
		if self.docstatus == 2:
			return

		missing, awaited = self.outstanding_documents()

		lines = []
		if missing:
			lines.append(_("Not on the job yet: {0}").format(", ".join(frappe.bold(n) for n in missing)))
		if awaited:
			lines.append(_("Not marked received: {0}").format(", ".join(frappe.bold(n) for n in awaited)))

		if lines:
			frappe.msgprint("<br>".join(lines), title=_("Documents outstanding"), indicator="orange")

	def set_company(self):
		"""Fill an empty company from the user's default, then the site's.

		The DocType used to default to one client's company by name, which
		blocked every new job on any site that does not have that company.
		"""
		if not self.company:
			self.company = frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
				"Global Defaults", "default_company"
			)

	def set_operation_id(self):
		"""Operation ID is the job number, not something typed in."""
		self.operation_id = self.name

	def set_port_countries(self):
		"""A port changed on a saved job brings its own country (H7). The
		fields' fetch only fills an empty country, so Jeddah to Jebel Ali left
		Loading Country on Saudi Arabia. A country changed in the same save is
		kept: cargo can go on from its port to another country."""
		if self.is_new():
			return
		for port_field, country_field in PORT_COUNTRY:
			port = self.get(port_field)
			if port and self.has_value_changed(port_field) and not self.has_value_changed(country_field):
				self.set(country_field, frappe.db.get_value("Port", port, "country"))

	def set_home_side(self):
		"""Import: Destination Country is Saudi Arabia and the Port of Discharge
		a Saudi port. Export: the same for Loading Country and Port of
		Loading (R3-05). Other job types are left as entered."""
		side = HOME_SIDE.get(self.job_type)
		if not side:
			return
		country_field, port_field = side
		self.set(country_field, HOME_COUNTRY)
		port = self.get(port_field)
		if not port:
			return
		port_country = frappe.db.get_value("Port", port, "country")
		if port_country == HOME_COUNTRY:
			return
		rule_error(
			self,
			_("{0} {1} is {2}. An {3} job's {0} must be a port in {4}.").format(
				_(self.meta.get_label(port_field)).strip(),
				frappe.bold(port),
				_("in {0}").format(port_country) if port_country else _("not linked to a country"),
				_(self.job_type),
				HOME_COUNTRY,
			),
			title=_("Port outside {0}").format(HOME_COUNTRY),
		)

	def validate_ports(self):
		"""A shipment cannot leave from the port it is bound for.

		Checked on every save, so a job saved before this rule has to be
		corrected before anything else on it is. Only a freight forwarding job
		moves cargo between two ports: a customs-only or local transport job
		can name one location for both.
		"""
		# `freight_forwarding` is the old service flag, still "1" on older jobs.
		if not (cint(self.svc_freight_forwarding) or cstr(self.freight_forwarding) == "1"):
			return
		if not self.port_of_loading or self.port_of_loading != self.port_of_destination:
			return
		rule_error(
			self,
			_("Port of Loading and Port of Discharge are both {0}. Choose a different port for one of them.").format(
				frappe.bold(self.port_of_loading)
			),
			title=_("Same origin and destination"),
		)

	def validate_actual_dates(self):
		"""ATD and ATA record what has happened, so neither can be after today
		(the site's day, System Settings time zone).

		Only a date set or changed in this save is checked: a job saved before
		this rule is not blocked over a date nobody touched."""
		validate_actual_dates(self)

	def validate_weights(self):
		"""Gross weight includes the packing, so it cannot be below the net
		weight. Checked only when both are filled, and only when one of them
		changed in this save."""
		gross, net = flt(self.gross_weight), flt(self.net_weight)
		if not (gross > 0 and net > 0) or gross >= net:
			return
		if not (self.is_new() or self.has_value_changed("gross_weight") or self.has_value_changed("net_weight")):
			return
		rule_error(
			self,
			_("Gross weight ({0}) cannot be less than net weight ({1}). Gross weight includes the packing.").format(
				frappe.format(gross, "Float"), frappe.format(net, "Float")
			),
			title=_("Check the cargo weights"),
		)

	def set_default_salesman(self):
		"""A new job, or one whose customer changed, with no Salesman takes the
		customer's Default Salesperson. One chosen on the job is kept."""
		if self.salesman or not self.customer:
			return
		if not (self.is_new() or self.has_value_changed("customer")):
			return
		from forwarding.api.customer_360 import customer_default_salesperson

		self.salesman = customer_default_salesperson(self.customer)

	def validate_shipment_type(self):
		"""Shipment Type must be one offered for the job's Mode of Shipment.

		Only checked when either field changes, so jobs saved before the list was
		tied to modes can still be edited without being forced to fix it.
		"""
		if not self.shipment_type or not self.mode_of_shipment:
			return
		if not (self.has_value_changed("shipment_type") or self.has_value_changed("mode_of_shipment")):
			return

		mode, disabled = frappe.db.get_value(
			"Shipment Type", self.shipment_type, ["mode_of_shipment", "disabled"]) or (None, 0)
		if disabled:
			rule_error(self, _("Shipment Type {0} is no longer in use.").format(frappe.bold(self.shipment_type)))
		elif mode and mode != self.mode_of_shipment:
			rule_error(self, _("Shipment Type {0} is for {1} shipments, not {2}.").format(
				frappe.bold(self.shipment_type), frappe.bold(mode), frappe.bold(self.mode_of_shipment)))

	def calculate_package_totals(self):
		"""Roll the package grid up into the Package tab totals.

		Per row, the same way the Bridge LCS package grid does:
		volume = qty x (L x W x H) / 1e6, the row's total m3 (dimensions in cm);
		total weight = qty x weight; chargeable weight = the greater of the
		total weight and volume x 167 (IATA 1:6000). The total chargeable
		weight is the sum of the rows, not the rule applied to the totals.
		"""
		qty = volume = weight = chargeable = 0.0

		for row in self.get("package_details") or []:
			row.volume = flt(row.quantity) * (
				flt(row.length) * flt(row.width) * flt(row.height)) / 1000000.0
			row.total_weight = flt(row.quantity) * flt(row.weight)
			row.chargeable_weight = max(flt(row.total_weight), flt(row.volume) * AIR_VOLUMETRIC_FACTOR)

			qty += flt(row.quantity)
			volume += flt(row.volume)
			weight += flt(row.total_weight)
			chargeable += flt(row.chargeable_weight)

		self.total_package_qty = qty
		self.total_package_volume = volume
		self.total_package_weight = weight
		self.total_chargeable_weight = chargeable
		self.set_cargo_from_packages()

	def set_cargo_from_packages(self):
		"""With package rows, the header cargo figures are the rows' totals.

		The form makes them read-only while rows exist (read_only_depends_on),
		so the header and the grid cannot disagree. A job without package rows
		-- a container job, or one keyed in by weight -- keeps what was typed.
		"""
		if not self.get("package_details"):
			return
		pieces = flt(self.total_package_qty)
		self.packages = f"{pieces:g}"
		self.no_of_pieces = cint(round(pieces))
		self.gross_weight = flt(self.total_package_weight)
		self.cbm = flt(self.total_package_volume, 3)
		self.volume = flt(self.total_package_volume, 3)
		self.chargable_weight = flt(self.total_chargeable_weight)

	def set_cargo_from_containers(self):
		"""With container rows (and no package rows), the header cargo figures
		are the rows' totals: each container carries its own packages and
		weights, and Cargo Details is read-only while rows exist."""
		if self.get("package_details") or not self.get("container_details"):
			return
		seed_container_cargo(self)
		set_cargo_totals(self)

	def free_time_start(self):
		"""When the job's free time starts counting (R3-52), or None while
		that has not happened yet.

		Import (and any job that is not an export): our free time is at
		destination, from the ATA -- not the ETA, so nothing expires before
		the cargo has arrived. Export: the container's free time at origin,
		from the Container Pickup cut-off's deadline (the consignee's free
		time after arrival is not ours)."""
		if self.job_type == "Export":
			for row in self.get("cutoffs") or []:
				if row.milestone == CONTAINER_PICKUP and row.get("deadline"):
					return getdate(row.deadline)
			return None
		return getdate(self.ata_date) if self.ata_date else None

	def set_free_time_expiry(self):
		days = cint(self.free_time_days)
		start = self.free_time_start()
		self.free_time_expiry = add_days(start, days) if start and days > 0 else None

	def set_chargeable_weight(self):
		"""Air freight bills the greater of actual and volumetric weight.

		Volumetric weight is CBM x 167 kg (IATA 1:6000). Other modes keep
		whatever was typed in, since there is no single rule for them.
		"""
		if self.mode_of_shipment != "Air" or self.get("package_details"):
			# With package rows it is their total (set_cargo_from_packages).
			return
		if not (flt(self.gross_weight) or flt(self.cbm)):
			return
		self.chargable_weight = max(flt(self.gross_weight), flt(self.cbm) * AIR_VOLUMETRIC_FACTOR)

	def validate_cutoffs(self):
		self.validate_cutoffs_before_etd()
		self.validate_aes_cutoff()

	def validate_cutoffs_before_etd(self):
		"""A cut-off falls before the vessel or flight leaves (R3-12): no row's
		deadline may be after the ETD.

		The message starts "<table label> Row #<idx> (<milestone>):", the shape
		the app reads to mark that row and scroll to it (Batch 2, item 10)."""
		if not self.etd_date:
			return
		etd = getdate(self.etd_date)
		for row in self.get("cutoffs") or []:
			for fieldname in ("deadline",):
				value = row.get(fieldname)
				if value and getdate(value) > etd:
					rule_error(
						self,
						_("{0} Row #{1} ({2}): Cut-off can't be after ETD ({3}).").format(
							_(self.meta.get_label("cutoffs")),
							row.idx,
							_(row.milestone or ""),
							short_date(etd),
						),
						title=_("Cut-offs"),
					)

	def validate_aes_cutoff(self):
		"""AES filing only applies to shipments bound for the United States."""
		if is_us(self.destination_country):
			return
		for row in self.get("cutoffs") or []:
			if row.milestone == AES_DEADLINE:
				rule_error(
					self,
					_("Row {0}: {1} only applies when the destination country is the United States.").format(
						row.idx, frappe.bold(_(AES_DEADLINE))
					),
					title=_("Cut-offs"),
				)

	def set_cutoff_status(self):
		for row in self.get("cutoffs") or []:
			# Recording ATD marks every cut-off Done.
			if self.atd_date:
				row.is_done = 1
			row.cutoff_status = get_cutoff_status(row.deadline, done=bool(row.get("is_done") or self.atd_date))

	def sync_container_rows(self):
		"""Carry the job's containers into its Transportation tab.

		A container is added once it has a number, and rows are never removed
		here: a container can run several transport legs with different
		transporters. To drop a container, remove it from the Container tab.
		Cancelled jobs are left alone.

		Container clearance rows belong to the job's Custom Clearance (D5):
		on_update hands new containers to it (sync_clearance_containers).
		"""
		if self.docstatus == 2:
			return

		containers = job_containers(self)
		if not containers:
			return

		if cint(self.svc_transportation) or cstr(self.transport) == "1":
			have = {cstr(r.reference_no).strip().upper() for r in self.get("transport_container_legs") or []}
			for number, size_type in containers:
				if number.upper() not in have:
					self.append("transport_container_legs", {"reference_no": number, "status": "Pending"})
					have.add(number.upper())

	def sync_clearance_containers(self):
		"""Add the job's new containers to its Custom Clearance's Containers
		table, without saving the clearance (rows are inserted directly). A
		cancelled clearance is left as it was (H10)."""
		if self.docstatus == 2:
			return
		containers = job_containers(self)
		if not containers:
			return
		from forwarding.api.service_status import live_services

		for name in live_services("Custom Clearance", self.name):
			clearance = frappe.get_doc("Custom Clearance", name)
			for row in add_clearance_containers(clearance, containers):
				row.db_insert()

	def set_cost_accounts(self):
		"""A cost row with an item and no account books to the item's default
		expense account for the job's company (R2-28)."""
		for row in self.get("cost_table") or []:
			if row.item and not row.account:
				row.account = default_expense_account(row.item, self.company)

	def set_billing_status(self):
		"""How far the job's submitted Sales Invoices have been paid.

		Kept current by the Sales Invoice and Payment Entry hooks in
		forwarding.job_events; worked out here as well so a save never leaves
		it stale.
		"""
		from forwarding.job_events import get_billing_status

		self.billing_status = "No Invoice" if self.is_new() else get_billing_status(self.name)

	def ensure_project(self):
		"""Give the job its Project, named after the job.

		Per-job accounting runs through Project: the site's Sales and Purchase
		Invoice client scripts set `project` to the job's name, and Payment Entry
		and Estimation vs Actual read it the same way. Only a desk client script
		used to create it, after save — so a job saved any other way (the app, an
		import, a script) had none, and every invoice raised from it failed with
		"Could not find Project".
		"""
		if self.project and frappe.db.exists("Project", self.project):
			return
		if not frappe.db.exists("Project", self.name):
			project = frappe.get_doc(
				{
					"doctype": "Project",
					"project_name": self.name,
					"company": self.company,
					"customer": self.customer,
					"cost_center": self.cost_center,
				}
			)
			project.flags.ignore_permissions = True
			project.insert(set_name=self.name)
		self.db_set("project", self.name, update_modified=False)

	def before_cancel(self):
		"""Refused while records linked to the job are still to be handled
		(H10), however it is cancelled: the app, the desk, the list's bulk
		action. The save has locked the job's row by now."""
		from forwarding.api.job_lifecycle import refuse_if_linked

		if not self.flags.ignore_links:
			refuse_if_linked(self.name)

	def on_update(self):
		self.ensure_project()
		self.sync_clearance_containers()
		# Only once the save has gone through, and not on Submit (R3-07): from
		# validate, the warning came back as the first message of a save or
		# submit refused for something else, and read as its reason.
		if self._action != "submit":
			self.warn_missing_documents()
		fields_to_transfer = ['awb_number']
		fields_to_transfer_project = ['cost_center']
		if self.freight:
			for field in fields_to_transfer:
				local_field_value = self.get(field)
				frappe.db.set_value("Freight",self.freight,field,local_field_value)
				# frappe.db.sql("""UPDATE `tabFreight` SET %s=%s where name=%s""",(field,local_field_value,self.freight))
				# frappe.msgprint(_("Updated {0} in Frieght {1}".format(field,self.freight)))
		if self.custom_clearance_id:
			for field in fields_to_transfer:
				local_field_value = self.get(field)
				frappe.db.set_value("Custom Clearance",self.custom_clearance,field,local_field_value)
				# frappe.msgprint(_("Updated {0} in Frieght {1}".format(field,self.custom_clearance)))
		if self.project:
			for field in fields_to_transfer_project:
				local_field_value = self.get(field)
				frappe.db.set_value("Project",self.project,field,local_field_value)
				# frappe.msgprint(_("Updated {0} in Project {1}".format(field,self.project)))
		# else:
		# 	if(frappe.db.exists("Project",self.name)):
		# 		self.set('project',self.name)
		# 	else:
		# 		project = frappe.get_doc({
		# 					"doctype":"Project",
		# 					"name":self.name,
		# 					"operations":self.name,
		# 					"cost_center":self.cost_center,
		# 					"customer":self.customer
		# 				})
		# 		try:
		# 			project.insert()
		# 			self.set('project',project.name)
		# 		except Exception as e:
		# 			frappe.log_error(message=e,title="Error creating project in operations")
				


# def _create_project(pr):
#     c = frappe.new_doc("Project")
#     c.project_name = pr.name
#     c.insert()
#     frappe.db.commit()
#     d = frappe.utils.get_link_to_form('Project', c.name)
#     frappe.msgprint(_("Projject {0} Created").format(d))
#     return c.name


# def create_project(doc,method):
#     pr = frappe.get_doc("Operations",doc.name)
#     if frappe.db.exists("Project", pr.name):
#         d = frappe.get_doc("Project",pr.name)
#         frappe.set_value("Project",pr.name,"name",d.name)
#         i.reload()
#         frappe.throw(_("Project {0} already exists").format(d))
#     else:
#         cd = _create_project_(pr)
#         frappe.db.set_value("Project", pr.name, "name", cd)
#         i.reload()
#         frappe.db.commit()
#         pr.reload()
@frappe.whitelist()
def make_freight(source_name, target_doc=None, ignore_permissions=False):
	def postprocess(source, target):
		set_missing_values(source, target)
	
	def set_missing_values(source, target):
		pass

	doclist = get_mapped_doc("Operations", source_name, {
		"Operations": {
			"doctype": "Freight",
			"field_map": {

			}
		}
	}, target_doc, postprocess, ignore_permissions= ignore_permissions)

	return doclist

@frappe.whitelist()
def make_custom_clearance(source_name, target_doc=None, ignore_permissions=False):
	def postprocess(source, target):
		set_missing_values(source, target)
	
	def set_missing_values(source, target):
		# A copied document is dated only once received (C16).
		undate_unreceived_documents(target)
		
	doclist = get_mapped_doc("Operations", source_name, {
		"Operations": {
			"doctype": "Custom Clearance",
			# Clearance values a job still carries from before the clearance
			# owned them (D3); same-named fields map on their own.
			"field_map": {
				"bayan_no": "bayyan_number",
				"bayan_date": "bayyan_date",
				"do_no": "do_number",
			}
		},
		# Only the documents for the customs stage belong to the clearance.
		"Document Table": {
			"doctype": "Document Table",
			"condition": lambda row: cstr(row.stage).strip() == "Customs Clearance",
		},
		# Rows a job still carries from before the clearance owned them (D5).
		"Operations Clearance Container": {"doctype": "Operations Clearance Container"},
		"Operations Clearance Document": {"doctype": "Operations Clearance Document"},
	}, target_doc, postprocess, ignore_permissions= ignore_permissions)

	return doclist

# The Item Group whose charges a Transportation costs (B3-11). Its items, and
# those of any group under it, are the land-transport charges.
TRANSPORT_ITEM_GROUP = "Transport Charges"


def is_transport_charge(item):
	"""True when the item sits in the Transport Charges group or under it."""
	if not item or not frappe.db.exists("Item Group", TRANSPORT_ITEM_GROUP):
		return False
	from frappe.utils.nestedset import get_descendants_of

	groups = {TRANSPORT_ITEM_GROUP, *get_descendants_of("Item Group", TRANSPORT_ITEM_GROUP)}
	return frappe.get_cached_value("Item", item, "item_group") in groups


@frappe.whitelist()
def make_transportaion(source_name, target_doc=None, ignore_permissions=False):
	def postprocess(source, target):
		set_missing_values(source, target)
	
	def set_missing_values(source, target):
		# A copied document is dated only once received (C16).
		undate_unreceived_documents(target)
		# The route opens filled from the job, not only on save (R3-42).
		from forwarding.forwarding.doctype.transportation.transportation import set_route_from_job
		set_route_from_job(target, source)
		
	doclist = get_mapped_doc("Operations", source_name, {
		"Operations": {
			"doctype": "Transportation",
			"field_map": {

			}
		},
		# Only the job's transport charges become the Transportation's Costs
		# (B3-11). Copied as a same-named table, the whole estimate came across
		# (Documentation Fee and all) and the costs counted twice.
		"Cost Table": {
			"doctype": "Cost Table",
			"condition": lambda row: is_transport_charge(row.item),
		},
	}, target_doc, postprocess, ignore_permissions= ignore_permissions)

	return doclist
	
def _invoice_from_today(target):
	"""Undo what the job's same-named fields did to a mapped invoice.

	get_mapped_doc copies every field the two doctypes share. The job's
	`posting_date` landed on the invoice and the due date was worked out from
	it; saving then moved the posting date to today (posting time is not set)
	and left the due date behind it — "Due Date cannot be before Posting Date"
	on any job older than its credit days. The job's `naming_series` landed too,
	so invoices were numbered like jobs ("branch_abb-job_type_abb-…"). Both go
	back to the invoice's own defaults.
	"""
	target.posting_date = nowdate()
	target.due_date = None
	if target.meta.has_field("bill_date"):
		target.bill_date = None
	target.naming_series = None


@frappe.whitelist()
def make_sales_invoice(source_name, target_doc=None, ignore_permissions=False):
	# Only a submitted job is invoiced (R3-03), and not while it is on hold
	# (H5); the invoice's validate says so too.
	from forwarding.invoice_guard import assert_job_not_on_hold, assert_job_submitted

	assert_job_submitted(source_name, "Sales Invoice")
	assert_job_not_on_hold(source_name, "Sales Invoice")

	def postprocess(source, target):
		set_missing_values(source, target)
		#Get the advance paid Journal Entries in Sales Invoice Advance
		if target.get("allocate_advances_automatically"):
			target.set_advances()

	def set_missing_values(source, target):
		target.ignore_pricing_rule = 1
		target.flags.ignore_permissions = True
		_invoice_from_today(target)
		job_currency.invoice_in_job_currency(source, target)
		target.run_method("set_missing_values")
		target.run_method("set_po_nos")
		target.run_method("calculate_taxes_and_totals")

		if source.company_address:
			target.update({'company_address': source.company_address})
		else:
			# set company address
			target.update(get_company_address(target.company))

		if target.company_address:
			target.update(get_fetch_values("Sales Invoice", 'company_address', target.company_address))

		# set the redeem loyalty points if provided via shopping cart
		# if source.loyalty_points and source.order_type == "Shopping Cart":
		# 	target.redeem_loyalty_points = 1

	def update_item(source, target, source_parent):
		target.rate = job_currency.invoice_rate(source_parent, source)
		target.amount = target.rate
		target.qty = 1

		if source_parent.project:
			target.cost_center = frappe.db.get_value("Project", source_parent.project, "cost_center")
		if target.item_code:
			item = get_item_defaults(target.item_code, source_parent.company)
			item_group = get_item_group_defaults(target.item_code, source_parent.company)
			cost_center = item.get("selling_cost_center") \
				or item_group.get("selling_cost_center")

			if cost_center:
				target.cost_center = cost_center

	doclist = get_mapped_doc("Operations", source_name, {
		"Operations": {
			"doctype": "Sales Invoice",
			"field_map": {
				"name":"operations",
				"party_account_currency": "party_account_currency",
				"payment_terms_template": "payment_terms_template"
			},
			# Set by invoice_in_job_currency, only for a foreign-currency job.
			"field_no_map": ["currency", "conversion_rate"],
			# "validation": {
			# 	"docstatus": ["=", 1]
			# }
		},
		"Cost Table": {
			"doctype": "Sales Invoice Item",
			"field_map": {
				"item": "item_code",
				"name":"cost_table"
			},
			"postprocess": update_item,
		},
		"Sales Taxes and Charges": {
			"doctype": "Sales Taxes and Charges",
			"add_if_empty": True
		},
		"Sales Team": {
			"doctype": "Sales Team",
			"add_if_empty": True
		}
	}, target_doc, postprocess, ignore_permissions=ignore_permissions)

	return doclist

@frappe.whitelist()
def make_purchase_invoice(source_name, target_doc=None, ignore_permissions=False):
	from forwarding.job_bill import bill_in_supplier_currency, estimate_supplier

	# Only a submitted job is invoiced (R3-03); the invoice's validate says so too.
	from forwarding.invoice_guard import assert_job_submitted

	assert_job_submitted(source_name, "Purchase Invoice")

	def postprocess(source, target):
		set_missing_values(source, target)
		#Get the advance paid Journal Entries in Purchase Invoice Advance
		if target.get("allocate_advances_automatically"):
			target.set_advances()
		# With no supplier known, ERPNext filled in the company's default
		# payable. Left there it outlived the choice of a USD supplier, and the
		# bill was refused (C7). The supplier brings its own account.
		if not target.supplier:
			target.credit_to = None
			target.party_account_currency = None

	def set_missing_values(source, target):
		target.ignore_pricing_rule = 1
		target.flags.ignore_permissions = True
		_invoice_from_today(target)
		# The estimate's supplier, when its rows name just one.
		if not target.supplier:
			target.supplier = estimate_supplier(source)
			if target.supplier:
				bill_in_supplier_currency(target)
		target.run_method("set_missing_values")
		target.run_method("calculate_taxes_and_totals")

		if source.company_address:
			target.update({'company_address': source.company_address})
		else:
			# set company address
			target.update(get_company_address(target.company))

		if target.company_address:
			target.update(get_fetch_values("Purchase Invoice", 'company_address', target.company_address))

		# set the redeem loyalty points if provided via shopping cart
		# if source.loyalty_points and source.order_type == "Shopping Cart":
		# 	target.redeem_loyalty_points = 1

	def update_item(source, target, source_parent):
		target.amount = flt(source.rate)
		# target.base_amount = target.amount * flt(source_parent.conversion_rate)
		target.qty = 1

		if source_parent.project:
			target.cost_center = frappe.db.get_value("Project", source_parent.project, "cost_center")
		if target.item_code:
			item = get_item_defaults(target.item_code, source_parent.company)
			item_group = get_item_group_defaults(target.item_code, source_parent.company)
			cost_center = item.get("selling_cost_center") \
				or item_group.get("selling_cost_center")

			if cost_center:
				target.cost_center = cost_center

	doclist = get_mapped_doc("Operations", source_name, {
		"Operations": {
			"doctype": "Purchase Invoice",
			"field_map": {
				"name":"operations",
				"party_account_currency": "party_account_currency",
				"payment_terms_template": "payment_terms_template"
			},
			# A bill is in its supplier's currency (bill_in_supplier_currency),
			# whatever the job is priced in.
			"field_no_map": ["currency", "conversion_rate"],
			# "validation": {
			# 	"docstatus": ["=", 1]
			# }
		},
		"Cost Table": {
			"doctype": "Purchase Invoice Item",
			"field_map": {
				"item": "item_code",
				"name":"cost_table",
				"cost":"rate"
			},
			"postprocess": update_item,
		},
		"Purchase Taxes and Charges": {
			"doctype": "Purchase Taxes and Charges",
			"add_if_empty": True
		}
	}, target_doc, postprocess, ignore_permissions=ignore_permissions)

	return doclist


@frappe.whitelist()
def make_booking(source_name, target_doc=None, ignore_permissions=False):
	def postprocess(source, target):
		set_missing_values(source, target)
		# #Get the advance paid Journal Entries in Purchase Invoice Advance
		# if target.get("allocate_advances_automatically"):
		# 	target.set_advances()

	def set_missing_values(source, target):
		target.ignore_pricing_rule = 1
		target.flags.ignore_permissions = True
		target.run_method("set_missing_values")
		target.run_method("calculate_taxes_and_totals")

		# if source.company_address:
		# 	target.update({'company_address': source.company_address})
		# else:
		# 	# set company address
		# 	target.update(get_company_address(target.company))

		# if target.company_address:
		# 	target.update(get_fetch_values("Purchase Invoice", 'company_address', target.company_address))

		# set the redeem loyalty points if provided via shopping cart
		# if source.loyalty_points and source.order_type == "Shopping Cart":
		# 	target.redeem_loyalty_points = 1

	def update_item(source, target, source_parent):
		# target.amount = flt(source.rate)
		# # target.base_amount = target.amount * flt(source_parent.conversion_rate)
		# target.qty = 1

		if source_parent.project:
			target.cost_center = frappe.db.get_value("Project", source_parent.project, "cost_center")
		if target.item_code:
			item = get_item_defaults(target.item_code, source_parent.company)
			item_group = get_item_group_defaults(target.item_code, source_parent.company)
			cost_center = item.get("selling_cost_center") or item_group.get("selling_cost_center")

			if cost_center:
				target.cost_center = cost_center

	doclist = get_mapped_doc("Operations", source_name, {
		"Operations": {
			"doctype": "Container Booking Request",
			"field_map": {
				# "name":"operations",
				# "party_account_currency": "party_account_currency",
				# "payment_terms_template": "payment_terms_template"
			}
			# "validation": {
			# 	"docstatus": ["=", 1]
			# }
		}
	}, target_doc, postprocess, ignore_permissions=ignore_permissions)

	return doclist

	@frappe.whitelist()
	def make_delivery_note(source_name, target_doc=None, skip_item_mapping=False):
		def set_missing_values(source, target):
			target.ignore_pricing_rule = 1
			target.run_method("set_missing_values")
			target.run_method("set_po_nos")
			# target.run_method("calculate_taxes_and_totals")

			# if source.company_address:
			# 	target.update({'company_address': source.company_address})
			# else:
			# 	# set company address
			# 	target.update(get_company_address(target.company))

			# if target.company_address:
			# 	target.update(get_fetch_values("Delivery Note", 'company_address', target.company_address))

		def update_item(source, target, source_parent):
			# target.base_amount = (flt(source.qty)) * flt(source.base_rate)
			# target.amount = (flt(source.qty)) * flt(source.rate)
			target.qty = flt(source.qty) 
			target.pr_discount = flt(source.pr_discount) 
			target.po_rate = flt(source.rate) 

			item = get_item_defaults(target.item_code, source_parent.company)
			# item_group = get_item_group_defaults(target.item_code, source_parent.company)

			# if item:
			# 	target.cost_center = frappe.db.get_value("Project", source_parent.project, "cost_center") \
			# 		or item.get("buying_cost_center") \
			# 		or item_group.get("buying_cost_center")

		mapper = {
			"Purchase Receipt": {
				"doctype": "Delivery Note",
				"validation": {
					"docstatus": ["=", 1]
				}
			}
		}

		if not skip_item_mapping:
			mapper["Purchase Receipt Item"] = {
				"doctype": "Delivery Note Item",
				"field_map": {
					"qty":"qty",
					"parent": "purchase_receipt_item",
				},
				"postprocess": update_item,
				# "condition": lambda doc: abs(doc.qty) < abs(doc.qty) and doc.delivered_by_supplier!=1
			}

		target_doc = get_mapped_doc("Purchase Receipt", source_name, mapper, target_doc, set_missing_values)

		return target_doc