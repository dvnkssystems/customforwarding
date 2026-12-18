# Copyright (c) 2026, DVNKS Systems and contributors
"""Job numbers counted per year (forwarding.naming, R3).

Until now every job drew its number from the series row named "" (blank),
shared with every other DocType named format:...{#...}. Jobs now count in a
row per year ("Operations 2026"). The year the latest job was numbered in
carries on from the blank counter, so the next job follows the last number
handed out (never one that was used, even by a job since deleted); any other
year starts from the highest number its jobs already carry, created as it is
first needed.
"""

import re

import frappe
from frappe.utils import cint

from forwarding.naming import ensure_job_counter, highest_job_number, job_name_format


def execute():
	if not frappe.db.table_exists("Operations") or not job_name_format():
		return
	year = latest_job_year()
	if not year:
		return
	blank = frappe.db.sql("select current from `tabSeries` where name = ''")
	start = max(cint(blank[0][0]) if blank else 0, highest_job_number(year))
	ensure_job_counter(year, start)


def latest_job_year():
	"""The four-digit year in the newest job's name (J-IM-S-26-00021 -> 2026)."""
	for name in frappe.get_all("Operations", pluck="name", order_by="creation desc", limit=20):
		parts = str(name).split("-")
		if len(parts) >= 5 and re.fullmatch(r"\d{2}", parts[3]) and parts[4].isdigit():
			return 2000 + cint(parts[3])
	return None
