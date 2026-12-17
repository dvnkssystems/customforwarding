# Copyright (c) 2026, DVNKS Systems and contributors
"""One New Job form makes one job (H18).

D-EX-A-26-00014 was the same unsaved form as D-EX-A-26-00013, sent again 35
seconds later, and became a second job under the next number. The app marks
each New Job form with its own `form_token`; a form that already made a job is
refused, and the message names that job.

The token is not a field: it is kept in the cache for a day, and only once the
job is committed, so a save that failed can be tried again.
"""

import frappe
from frappe import _

KEEP_SECONDS = 24 * 60 * 60


def _key(doc):
	token = doc.get("form_token")
	if not isinstance(token, str) or not 0 < len(token) <= 64:
		return None
	return f"freight_job_form:{token}"


def refuse_resent(doc, method=None):
	"""Operations before_insert."""
	key = _key(doc)
	job = frappe.cache.get_value(key, expires=True) if key else None
	if job and frappe.db.exists("Operations", job):
		frappe.throw(
			_("This job is already saved as {0}. Open that job to change or submit it.").format(frappe.bold(job)),
			title=_("Job already saved"),
		)


def remember(doc, method=None):
	"""Operations after_insert."""
	key, job = _key(doc), doc.name
	if key:
		frappe.db.after_commit.add(lambda: frappe.cache.set_value(key, job, expires_in_sec=KEEP_SECONDS))
