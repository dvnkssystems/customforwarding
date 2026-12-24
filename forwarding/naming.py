# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt
"""Auto-generate CU-/SU- party codes (separate from the primary name series),
and the short Transportation / Custom Clearance numbers."""

import re

import frappe
from frappe import _
from frappe.model.naming import make_autoname
from frappe.utils import cint, cstr, getdate, nowdate


def set_customer_code(doc, method=None):
	if not doc.get("customer_code"):
		doc.customer_code = make_autoname("CU-.YY.MM.-.####")


def set_supplier_code(doc, method=None):
	if not doc.get("supplier_code"):
		doc.supplier_code = make_autoname("SU-.YY.MM.-.####")


# ── Transportation / Custom Clearance numbers (M-13) ─────────────────────────


def job_code(job):
	"""The job number without its hyphens, read as branch + I/E + mode + year +
	serial: R-IM-A-26-07014 -> RIA2607014.

	A job is named {branch abbr}-{job type abbr}-{mode abbr}-{YY}-{#####}
	(Operations autoname). The branch abbreviation is kept as it is, however
	long (ALL-IM-A-26-07050 -> ALLIA2607050); the job type contributes its
	first letter (IM -> I, EX -> E); an amended job's "-1" suffix is dropped,
	so its records follow on with the next letter. A name in any other shape
	is used with its hyphens removed."""
	parts = (job or "").split("-")
	if len(parts) in (5, 6) and all(parts) and parts[3].isdigit() and parts[4].isdigit():
		branch, job_type, mode, year, serial = parts[:5]
		return f"{branch}{job_type[0]}{mode}{year}{serial}".upper()
	return (job or "").replace("-", "").upper()


def _suffixes():
	"""'', then B to Z, then BA, BB, ... -- a first record has no letter."""
	yield ""
	letters = [chr(c) for c in range(ord("B"), ord("Z") + 1)]
	yield from letters
	for first in letters:
		for second in ["A", *letters]:
			yield first + second


def dashed_job_code(job):
	"""job_code() with dashes between branch, type + mode, year and serial:
	R-IM-S-26-00001 -> R-IS-26-00001. A name in any other shape is kept as it is."""
	parts = (job or "").split("-")
	if len(parts) in (5, 6) and all(parts) and parts[3].isdigit() and parts[4].isdigit():
		branch, job_type, mode, year, serial = parts[:5]
		return f"{branch}-{job_type[0]}{mode}-{year}-{serial}".upper()
	return (job or "").upper()


def dashed_service_numbers():
	"""Whether this site numbers orders with dashes (TR-IS-26-00001).

	Royal Eagle's spec (M-13) is TRIA2607014, so that stays the default; a
	site turns the dashed style on with `"service_number_style": "dashed"` in
	its site_config.json (ONE Freight)."""
	return (frappe.conf.get("service_number_style") or "").strip().lower() == "dashed"


def service_name(doctype, prefix, job):
	"""The next free name for a job's Transportation (T) or Custom Clearance
	(C): TRIA2607014, then TRIA2607014B, TRIA2607014C, ... or, on a site with
	dashed numbers, TR-IA-26-07014, TR-IA-26-07014B, ..."""
	base = prefix + (dashed_job_code(job) if dashed_service_numbers() else job_code(job))
	for suffix in _suffixes():
		if not frappe.db.exists(doctype, base + suffix):
			return base + suffix
	frappe.throw(_("No free {0} number left for job {1}").format(doctype, job))


# ── Job numbers: the year from the job's date, the count restarting each year ──
#
# Operations is named format:{branch_abb}-{job_type_abb}-{mos_abb}-{YY}-{#####}.
# Frappe fills {YY} from the day the job is saved and counts {#####} in the
# series row named "" (blank), which every DocType named format:...{#...}
# shares, so the count never restarted. A job dated 5 Jan 2027 but saved in
# 2026 was numbered 26, and the number was drawn before validation, so a save
# that failed could still leave the count one higher.
#
# Here the year is the job's own Date, each year has its own counter (still
# shared by every branch, job type and mode), and the number is drawn only
# once the job has passed validation, right before its row is written.

BRACED = re.compile(r"\{([^{}]+)\}")
DATE_PARTS = {"YY": "%y", "YYYY": "%Y", "MM": "%m", "DD": "%d"}


def job_name_format(doctype="Operations"):
	"""The DocType's format autoname, without "format:"; None for any other
	kind of naming (a site that changed it is left to Frappe)."""
	autoname = frappe.get_meta(doctype).autoname or ""
	if not autoname.lower().startswith("format:") or not re.search(r"\{#+\}", autoname):
		return None
	return autoname.split(":", 1)[1]


def job_date(doc):
	return getdate(doc.get("date") or doc.get("posting_date") or nowdate())


def job_counter_key(year, prefix=None):
	"""The series row counting one year's jobs, e.g. "Operations 2027", or,
	on a site counting each prefix apart, "Operations 2027 R-IM-S-27-"."""
	return f"Operations {cint(year)} {prefix}" if prefix else f"Operations {cint(year)}"


def numbers_per_prefix():
	"""Whether this site counts each job prefix on its own (R-IM-S-26-00136
	follows R-IM-S-26-00135 whatever other branches and modes did).

	Royal Eagle numbered jobs this way and its people read the numbers so
	(Dec 2026); a site turns it on with `"job_number_scope": "prefix"` in its
	site_config.json. Otherwise one counter per year serves every prefix."""
	return (frappe.conf.get("job_number_scope") or "").strip().lower() == "prefix"


def job_prefix(doc, pattern=None):
	"""The job's name up to its number: "R-IM-S-26-" for R-IM-S-26-00136."""
	pattern = pattern or job_name_format(doc.doctype)
	head = re.split(r"\{#+\}", pattern, maxsplit=1)[0]
	return build_job_name(doc, 0, head)


def _prefix_matcher(prefix):
	# An amended job carries "-1", "-2"... after its number.
	return re.compile("^" + re.escape(prefix) + r"(\d+)(?:-\d+)?$", re.IGNORECASE)


def highest_prefix_number(prefix, doctype="Operations"):
	"""The highest number a job named `prefix` + number carries (0 if none)."""
	matcher = _prefix_matcher(prefix)
	highest = 0
	for name in frappe.get_all(doctype, filters={"name": ["like", prefix + "%"]}, pluck="name"):
		match = matcher.match(cstr(name))
		if match:
			highest = max(highest, cint(match.group(1)))
	return highest


def _counter(doc, pattern):
	"""(series key, number to start it at when it is new) for the job."""
	year = job_date(doc).year
	if numbers_per_prefix():
		prefix = job_prefix(doc, pattern)
		return job_counter_key(year, prefix), lambda: highest_prefix_number(prefix, doc.doctype)
	return job_counter_key(year), lambda: highest_job_number(year, doc.doctype, pattern)


def _digits(pattern):
	return len(re.search(r"\{(#+)\}", pattern).group(1))


def build_job_name(doc, number, pattern=None):
	"""The job's name for counter value `number`: J-IM-S-27-00001."""
	pattern = pattern or job_name_format(doc.doctype)
	date = job_date(doc)

	def part(match):
		key = match.group(1)
		if key.startswith("#"):
			return ("%0" + str(len(key)) + "d") % cint(number)
		if key in DATE_PARTS:
			return date.strftime(DATE_PARTS[key])
		return cstr(doc.get(key)).strip()

	return BRACED.sub(part, pattern)


def highest_job_number(year, doctype="Operations", pattern=None):
	"""The highest number any job named for `year` carries (0 if none):
	a year's counter never starts below a number already in use."""
	pattern = pattern or job_name_format(doctype)
	if not pattern:
		return 0
	date = getdate(f"{cint(year)}-01-01")
	regex = ""
	for index, chunk in enumerate(BRACED.split(pattern)):
		if index % 2 == 0:
			regex += re.escape(chunk)
		elif chunk.startswith("#"):
			regex += r"(\d+)"
		elif chunk in DATE_PARTS and chunk not in ("MM", "DD"):
			regex += re.escape(date.strftime(DATE_PARTS[chunk]))
		else:
			regex += r".*?"
	# An amended job carries "-1", "-2"... after its number.
	matcher = re.compile("^" + regex + r"(?:-\d+)?$", re.IGNORECASE)
	highest = 0
	for name in frappe.get_all(doctype, pluck="name"):
		match = matcher.match(cstr(name))
		if match:
			highest = max(highest, cint(match.group(1)))
	return highest


def ensure_job_counter(year, start=None, key=None):
	"""Create the year's counter (or the one named `key`) if it is not there
	yet, at `start` or else at the highest number already used for that year."""
	key = key or job_counter_key(year)
	if frappe.db.sql("select 1 from `tabSeries` where name = %s", key):
		return key
	if start is None:
		start = highest_job_number(year)
	# Two first jobs of a year saved at once: the second insert is ignored.
	frappe.db.sql("insert ignore into `tabSeries` (`name`, `current`) values (%s, %s)", (key, cint(start)))
	return key


def peek_job_name(doc, pattern=None):
	"""The name the job will most likely get, without drawing a number."""
	pattern = pattern or job_name_format(doc.doctype)
	key, highest = _counter(doc, pattern)
	current = frappe.db.sql("select current from `tabSeries` where name = %s", key)
	current = cint(current[0][0]) if current else highest()
	return build_job_name(doc, current + 1, pattern)


def take_job_name(doc, pattern=None):
	"""Draw the next number from the job's counter (locking it until this
	request commits or rolls back) and return the name it makes."""
	from frappe.model.naming import getseries

	pattern = pattern or job_name_format(doc.doctype)
	key, highest = _counter(doc, pattern)
	if not frappe.db.sql("select 1 from `tabSeries` where name = %s", key):
		ensure_job_counter(job_date(doc).year, highest(), key)
	number = getseries(key, _digits(pattern))
	return build_job_name(doc, number, pattern)


def reset_job_counters():
	"""Each year's job counter back down to the highest number a job of that
	year still carries (golive's clean start), never up."""
	for key, current in frappe.db.sql("select name, current from `tabSeries` where name like 'Operations %%'"):
		parts = key.split(" ", 2)
		if len(parts) < 2 or not parts[1].isdigit():
			continue
		year = parts[1]
		# "Operations 2026 R-IM-S-26-": a prefix's own counter.
		highest = highest_prefix_number(parts[2]) if len(parts) == 3 else highest_job_number(int(year))
		if cint(current) > highest:
			frappe.db.sql("update `tabSeries` set current = %s where name = %s", (highest, key))
			print(f"Job numbering {year}: next job is {highest + 1:05d}")
