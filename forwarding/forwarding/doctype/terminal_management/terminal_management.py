# Copyright (c) 2021, FirstERP and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_link_to_form


class TerminalManagement(Document):
	def before_insert(self):
		refuse_second_for_job(self)


def refuse_second_for_job(doc):
	"""One Terminal Management per job: it is named TM-{job}, so a second one
	failed with a raw "Duplicate Name" (Simran, 17 Dec). Say which to open."""
	if not doc.get("operations"):
		return
	existing = f"TM-{doc.operations}"
	if frappe.db.exists("Terminal Management", existing):
		frappe.throw(
			_("Job {0} already has its Terminal Management, {1}. Open that one to change it.").format(
				frappe.bold(doc.operations), get_link_to_form("Terminal Management", existing)
			),
			frappe.DuplicateEntryError,
			title=_("Already exists"),
		)
