# Copyright (c) 2026, DVNKS Systems and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt


class FreightVoucher(Document):
	RECEIVE = ("BCV", "CCV")
	PAY = ("BPV", "CPV")
	JOURNAL = ("N", "TV", "IV")

	def validate(self):
		# The picker leaves cancelled jobs out; this covers every other way in.
		if self.freight_job and frappe.db.get_value("Operations", self.freight_job, "docstatus") == 2:
			frappe.throw(frappe._("Job {0} is cancelled. Choose another job.").format(frappe.bold(self.freight_job)))

	def before_save(self):
		# flt: before_save runs ahead of Frappe's own numeric casting, so a client
		# that sends a default as text ("1") would make this Python string
		# repetition: 50 * "1" is fifty 1s, and the save failed with
		# "Out of range value for column 'local_amount'" (ONE Freight, Dec 2026).
		self.local_amount = flt(self.amount) * (flt(self.exchange_rate) or 1)
		self.sync_party()

	def sync_party(self):
		"""Party and the Customer / Supplier field are the same thing: filling
		either is enough. When both are filled and differ, the one just changed
		wins, else Customer / Supplier."""
		if self.party_type not in ("Customer", "Supplier"):
			return
		field = self.party_type.lower()
		before = self.get_doc_before_save()
		if (
			before
			and self.party
			and before.party_type == self.party_type
			and before.party != self.party
			and before.get(field) == self.get(field)
		):
			self.set(field, self.party)
		self.party = self.get(field) or self.party
		self.set(field, self.party)

	def on_submit(self):
		if self.voucher_type in self.RECEIVE + self.PAY:
			self._make_payment_entry()
		elif self.voucher_type in self.JOURNAL:
			self._make_journal_entry()

	def on_cancel(self):
		self._cancel_internal()

	def _make_payment_entry(self):
		from erpnext.accounts.party import get_party_account
		receive = self.voucher_type in self.RECEIVE
		party_type = "Customer" if receive else "Supplier"
		party = self.customer if receive else self.supplier
		if not party:
			frappe.throw(frappe._("Set the {0} for this voucher").format(party_type))
		if not self.bank_cash_account:
			frappe.throw(frappe._("Set the Bank/Cash Account"))

		party_account = get_party_account(party_type, party, self.company)
		pe = frappe.new_doc("Payment Entry")
		pe.payment_type = "Receive" if receive else "Pay"
		pe.company = self.company
		pe.posting_date = self.posting_date
		pe.party_type = party_type
		pe.party = party
		pe.paid_amount = self.amount
		pe.received_amount = self.amount
		pe.source_exchange_rate = self.exchange_rate or 1
		pe.target_exchange_rate = self.exchange_rate or 1
		if receive:
			pe.paid_from = party_account
			pe.paid_to = self.bank_cash_account
		else:
			pe.paid_from = self.bank_cash_account
			pe.paid_to = party_account
		pe.reference_no = self.reference_no or self.name
		pe.reference_date = self.reference_date or self.posting_date
		# Required on Payment Entry on these sites (Property Setter / Custom
		# Field): Mode of Payment, and Type, fetched from it. abb picks the
		# naming series (CPV/BPV/CRV/BRV), as the site's Payment Entry script does.
		pe.mode_of_payment = self._mode_of_payment()
		pe.type = frappe.db.get_value("Mode of Payment", pe.mode_of_payment, "type")
		pe.abb = payment_abb(pe.payment_type, pe.type)
		if self.freight_job:
			# The job's Project is what lists the payment on the job.
			from forwarding.purchase_invoice import job_dimensions

			for field, value in job_dimensions(self.freight_job, self.company).items():
				if value and pe.meta.has_field(field):
					pe.set(field, value)
		pe.flags.ignore_permissions = True
		pe.insert()
		pe.submit()
		self.db_set("internal_voucher_type", "Payment Entry")
		self.db_set("internal_voucher", pe.name)

	def _mode_of_payment(self):
		"""The Mode of Payment whose default account, for this company, is the
		voucher's Bank/Cash Account."""
		modes = frappe.get_all(
			"Mode of Payment Account",
			filters={"company": self.company, "default_account": self.bank_cash_account, "parenttype": "Mode of Payment"},
			pluck="parent",
		)
		enabled = [m for m in modes if frappe.db.get_value("Mode of Payment", m, "enabled")]
		if not enabled:
			frappe.throw(
				frappe._(
					"No Mode of Payment uses {0} as its account for {1}. Set it as the default account of a Mode of Payment first."
				).format(frappe.bold(self.bank_cash_account), self.company)
			)
		return enabled[0]

	def _make_journal_entry(self):
		if not (self.bank_cash_account and self.contra_account):
			frappe.throw(frappe._("Set both Bank/Cash Account and Contra Account"))
		je = frappe.new_doc("Journal Entry")
		je.voucher_type = "Journal Entry"
		je.company = self.company
		je.posting_date = self.posting_date
		je.user_remark = self.text or self.name
		je.append("accounts", {"account": self.contra_account, "debit_in_account_currency": self.amount})
		je.append("accounts", {"account": self.bank_cash_account, "credit_in_account_currency": self.amount})
		je.flags.ignore_permissions = True
		je.insert()
		je.submit()
		self.db_set("internal_voucher_type", "Journal Entry")
		self.db_set("internal_voucher", je.name)

	def _cancel_internal(self):
		if self.internal_voucher and self.internal_voucher_type:
			if frappe.db.exists(self.internal_voucher_type, self.internal_voucher):
				doc = frappe.get_doc(self.internal_voucher_type, self.internal_voucher)
				if doc.docstatus == 1:
					doc.flags.ignore_permissions = True
					doc.cancel()


def payment_abb(payment_type, mode_type):
	"""The Payment Entry abb (naming) code: Cash or Bank, Pay or Receive."""
	cash = mode_type == "Cash"
	if payment_type == "Pay":
		return "CPV" if cash else "BPV"
	return "CRV" if cash else "BRV"
