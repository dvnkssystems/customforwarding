# -*- coding: utf-8 -*-
from __future__ import unicode_literals
from . import __version__ as app_version

app_name = "forwarding"
app_title = "Forwarding"
app_publisher = "FirstERP"
app_description = "forwarding"
app_icon = "octicon octicon-file-directory"
app_color = "grey"
app_email = "basant@criscocnsulting.in"
app_license = "MIT"

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
#app_include_css = "/assets/forwarding/css/style.css"
# app_include_js = "/assets/forwarding/js/forwarding.js"

# include js, css files in header of web template
#web_include_css = "/assets/forwarding/css/style.css"
# web_include_js = "/assets/forwarding/js/forwarding.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "forwarding/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# A bill's job decides its Project, Branch and Cost Center (A-02, A-03); a
# Purchase Invoice's supplier its currency and price list (A-07, A-08).
doctype_js = {
	"Purchase Invoice": ["public/js/job_bill.js", "public/js/purchase_invoice.js"],
	"Sales Invoice": ["public/js/job_bill.js", "public/js/sales_invoice.js"],
	"Payment Entry": "public/js/payment_entry.js",
	# A currency on every estimate line (S20): its Exchange Rate and the
	# company figures follow it on the form, as forwarding.line_currency on save.
	"Operations": "public/js/line_currency.js",
	"Transportation": "public/js/line_currency.js",
	"Custom Clearance": "public/js/line_currency.js",
	# A quote line's Ex Rate filled from Currency Exchange when its currency is chosen.
	"Quote": "public/js/quote.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
#	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Installation
# ------------

# before_install = "forwarding.install.before_install"
# after_install = "forwarding.install.after_install"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "forwarding.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Jinja
# -----
# Used by the "Freight Tax Invoice", "Bilingual Tax Invoice", "Proof of Delivery" and "Transport Order" print formats.
jinja = {
	"methods": [
		"forwarding.invoice_print.get_tax_invoice_context",
		"forwarding.invoice_print.invoice_buyer_vat",
		"forwarding.invoice_print.invoice_contact_phone",
		"forwarding.pod_print.get_pod_context",
		"forwarding.pod_print.port_label",
		"forwarding.quote_print.quote_money",
		"forwarding.quote_print.print_qty",
		"forwarding.quote_print.quote_vat_label",
		"forwarding.quote_print.quote_header",
		"forwarding.transport_print.get_transport_order_context",
		"forwarding.print_letterhead.letterhead_company",
	],
}

# Fixtures
# --------
fixtures = [
	"Freight Activity Code",
	"Permit Type",
	{
		"dt": "Role",
		"filters": [["name", "in", [
			"Freight Admin", "Freight Manager", "Freight Operator",
			"Freight Finance", "Freight Sales", "Freight Viewer",
		]]],
	},
	# Quote and its Quote Item rows are custom DocTypes: they live in the
	# database, not on disk, so without this their fields never reach
	# another site.
	{
		"dt": "DocType",
		"filters": [["name", "in", ["Quote", "Quote Item"]]],
	},
	# The quote's print: Customer, Incoterms, ports by name; Est. Cost is
	# never printed (R3-44). Site data, not a standard format.
	{
		"dt": "Print Format",
		"filters": [["name", "in", ["Quote"]]],
	},
]

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	"Sales Invoice": {
		"before_insert": "forwarding.purchase_invoice.branch_for_naming",
		"before_validate": [
			"forwarding.invoice_guard.require_items",
			"forwarding.purchase_invoice.fill_from_job",
			"forwarding.invoice_currency.fill_exchange_rate",
			"forwarding.purchase_invoice.due_from_credit_period",
			"forwarding.invoice_dates.keep_due_date",
			"forwarding.party_accounts.debit_to_from_job",
			"forwarding.line_vat.apply",
		],
		"validate": [
			"forwarding.subscription.enforce_limit",
			"forwarding.invoice_guard.validate",
			"forwarding.customer_credit.validate_blocked",
			"forwarding.sales_invoice.enforce_overseas_zero_rating",
			"forwarding.credit_note.validate",
			"forwarding.line_vat.fill_choices",
		],
		"before_submit": [
			"forwarding.customer_credit.refuse_blocked",
			"forwarding.customer_credit.check_invoice_limit",
			"forwarding.sales_invoice.block_zero_value_job_invoice",
			"forwarding.sales_invoice.stamp_seller",
		],
		"on_update": "forwarding.job_events.on_sales_invoice_change",
		"on_submit": [
			"forwarding.job_events.on_sales_invoice_change",
			"forwarding.job_actuals.on_invoice_change",
			"forwarding.sales_invoice.warn_missing_seller_details",
			"forwarding.sales_invoice.warn_missing_buyer_vat",
		],
		"on_cancel": [
			"forwarding.job_events.on_sales_invoice_change",
			"forwarding.job_actuals.on_invoice_change",
		],
		"on_update_after_submit": [
			"forwarding.job_events.on_sales_invoice_change",
			"forwarding.job_actuals.on_invoice_change",
		],
		"on_trash": "forwarding.job_events.on_sales_invoice_change",
	},
    "Purchase Invoice": {
		"before_insert": "forwarding.purchase_invoice.branch_for_naming",
		"before_validate": [
			"forwarding.invoice_guard.require_items",
			"forwarding.purchase_invoice.fill_from_job",
			"forwarding.invoice_currency.fill_exchange_rate",
			"forwarding.party_accounts.credit_to_in_bill_currency",
			"forwarding.party_accounts.credit_to_from_branch",
			"forwarding.purchase_invoice.due_from_credit_period",
			"forwarding.invoice_dates.keep_due_date",
		],
		"validate": [
			"forwarding.subscription.enforce_limit",
			"forwarding.invoice_guard.validate",
			"forwarding.purchase_invoice.warn_unlinked",
		],
		"on_update": "forwarding.job_events.on_linked_change",
		"on_submit": ["forwarding.job_events.on_linked_change", "forwarding.job_actuals.on_invoice_change"],
		"on_cancel": ["forwarding.job_events.on_linked_change", "forwarding.job_actuals.on_invoice_change"],
		"on_update_after_submit": [
			"forwarding.job_events.on_linked_change",
			"forwarding.job_actuals.on_invoice_change",
		],
		"on_trash": "forwarding.job_events.on_linked_change",
	},
	"Payment Entry": {
		"before_validate": [
			"forwarding.purchase_invoice.payment_branch_from_bill",
			"forwarding.job_actuals.payment_project",
		],
		"on_update": "forwarding.job_events.clear_payment_party_cache",
		"on_trash": "forwarding.job_events.clear_payment_party_cache",
		"on_submit": ["forwarding.job_events.on_payment_change", "forwarding.job_actuals.on_payment_change"],
		"on_cancel": ["forwarding.job_events.on_payment_change", "forwarding.job_actuals.on_payment_change"],
		"on_update_after_submit": "forwarding.job_actuals.on_payment_reconciled",
	},
	"Journal Entry": {
		"on_submit": ["forwarding.job_events.on_payment_change", "forwarding.job_actuals.on_payment_change"],
		"on_cancel": [
			"forwarding.job_events.on_payment_change",
			"forwarding.job_actuals.on_payment_change",
			# A paid Internal Payment Request goes back to Approved.
			"forwarding.forwarding.doctype.internal_payment_request.internal_payment_request.on_journal_entry_cancel",
		],
		"on_update_after_submit": "forwarding.job_actuals.on_payment_reconciled",
	},
	"Expense Claim": {
		"before_validate": "forwarding.expense_claim.payable_from_job_branch",
	},
	"Unreconcile Payment": {
		"on_submit": "forwarding.job_actuals.on_payment_change",
	},
	"Operations": {
		"before_insert": ["forwarding.job_form.refuse_resent", "forwarding.job_actuals.reset_copied"],
		"after_insert": ["forwarding.job_request.on_created", "forwarding.job_form.remember"],
		"validate": [
			"forwarding.customer_credit.validate_blocked",
			"forwarding.subscription.enforce_limit",
			"forwarding.child_tables.apply",
			"forwarding.customer_credit.warn_over_limit",
			"forwarding.job_actuals.keep_current",
			"forwarding.duplicates.warn",
		],
		"before_submit": "forwarding.customer_credit.refuse_blocked",
		"before_update_after_submit": ["forwarding.job_actuals.keep_current", "forwarding.duplicates.warn"],
		# The clearance's Documents table mirrors the job's customs rows (R3-36).
		"on_update": ["forwarding.clearance_documents.sync_from_job", "forwarding.job_events.on_job_change"],
		"on_update_after_submit": [
			"forwarding.clearance_documents.sync_from_job",
			"forwarding.job_events.on_job_change",
		],
		"on_cancel": "forwarding.job_events.on_job_change",
		"on_trash": ["forwarding.job_request.on_deleted", "forwarding.job_events.on_job_change"],
	},
	"Freight Job Request": {
		"after_insert": "forwarding.job_request.notify_staff",
	},
	"Transportation": {
		"validate": "forwarding.child_tables.apply",
		"on_update": "forwarding.job_events.on_linked_change",
		# Its charges leave the job's cost sheet with it.
		"on_trash": ["forwarding.child_tables.remove_costs_from_job", "forwarding.job_events.on_linked_change"],
	},
	"Custom Clearance": {
		"validate": "forwarding.child_tables.apply",
		"on_update": "forwarding.job_events.on_linked_change",
		# Its charges leave the job's cost sheet with it.
		"on_trash": ["forwarding.child_tables.remove_costs_from_job", "forwarding.job_events.on_linked_change"],
	},
	"Freight Voucher": {
		"validate": "forwarding.subscription.enforce_limit",
	},
	"Freight Tracking": {
		"validate": "forwarding.subscription.enforce_limit",
	},
	"Customer": {
		"before_insert": [
			"forwarding.naming.set_customer_code",
			"forwarding.customer_contact.set_primary_contact_email",
		],
		# The currency first: it picks the receivable account.
		"before_validate": [
			"forwarding.party_validation.default_customer_currency",
			"forwarding.party_accounts.set_party_accounts",
		],
		"validate": [
			"forwarding.party_documents.validate",
			"forwarding.party_validation.validate_cr_no",
			"forwarding.party_validation.validate_customer_branch",
			"forwarding.duplicates.warn",
		],
		"on_update": [
			"forwarding.job_events.on_customer_change",
			"forwarding.customer_consignee.sync_consignee",
		],
		"on_trash": "forwarding.job_events.on_customer_change",
	},
	"Quote": {
		# Submit approves the quote (M-08); status follows docstatus.
		# The credit checks after it: they read the party and total it sets.
		"validate": [
			"forwarding.quote.validate",
			"forwarding.customer_credit.validate_blocked",
			"forwarding.customer_credit.warn_over_limit",
		],
		"before_submit": ["forwarding.customer_credit.refuse_blocked", "forwarding.quote.before_submit"],
		"before_cancel": "forwarding.quote.before_cancel",
		# Validity can be extended after submit, never moved into the past (H15).
		"before_update_after_submit": "forwarding.quote.before_update_after_submit",
		"after_insert": "forwarding.job_request.on_created",
		"on_update": "forwarding.job_events.on_quote_change",
		"on_submit": "forwarding.job_events.on_quote_change",
		"on_cancel": "forwarding.job_events.on_quote_change",
		"on_update_after_submit": "forwarding.job_events.on_quote_change",
		"on_trash": ["forwarding.job_request.on_deleted", "forwarding.job_events.on_quote_change"],
	},
	"Contact": {
		"on_update": "forwarding.job_events.on_party_detail_change",
		"on_trash": "forwarding.job_events.on_party_detail_change",
	},
	"Address": {
		"on_update": "forwarding.job_events.on_party_detail_change",
		"on_trash": "forwarding.job_events.on_party_detail_change",
	},
	"File": {
		# Private first (R3-10), so on_file_change sees the final URL.
		"after_insert": ["forwarding.private_files.on_file_insert", "forwarding.job_events.on_file_change"],
		"on_trash": "forwarding.job_events.on_file_change",
	},
	"Supplier": {
		"before_insert": "forwarding.naming.set_supplier_code",
		"before_validate": "forwarding.party_accounts.set_party_accounts",
		"validate": [
			"forwarding.supplier.validate",
			"forwarding.party_documents.validate",
			"forwarding.party_validation.validate_cr_no",
		],
		"on_update": "forwarding.job_events.on_supplier_change",
		"on_trash": "forwarding.job_events.on_supplier_change",
	},
	"Vehicle": {
		# Ahead of ERPNext's own validate, which reads a blank date as today (A-33).
		"before_validate": "forwarding.vehicle.before_validate",
		"on_update": "forwarding.job_events.on_fleet_change",
		"on_trash": "forwarding.job_events.on_fleet_change",
	},
	"Driver": {
		"on_update": "forwarding.job_events.on_fleet_change",
		"on_trash": "forwarding.job_events.on_fleet_change",
	},
	"Item Price": {
		"on_update": "forwarding.job_events.on_item_price_change",
		"on_trash": "forwarding.job_events.on_item_price_change",
	},
	# The custom_ui records forwarding.api.ui_config reads. Child rows (tabs,
	# wizard fields) are saved through their parent, which fires these; the
	# Dashboard Tab entry covers a row saved on its own.
	"Custom UI Dashboard": {
		"on_update": "forwarding.api.ui_config.clear_cache",
		"on_trash": "forwarding.api.ui_config.clear_cache",
	},
	"Custom UI Dashboard Tab": {
		"on_update": "forwarding.api.ui_config.clear_cache",
		"on_trash": "forwarding.api.ui_config.clear_cache",
	},
	"Custom UI Wizard Layout": {
		"on_update": "forwarding.api.ui_config.clear_cache",
		"on_trash": "forwarding.api.ui_config.clear_cache",
	},
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"forwarding.tasks.all"
# 	],
# 	"daily": [
# 		"forwarding.tasks.daily"
# 	],
# 	"hourly": [
# 		"forwarding.tasks.hourly"
# 	],
# 	"weekly": [
# 		"forwarding.tasks.weekly"
# 	]
# 	"monthly": [
# 		"forwarding.tasks.monthly"
# 	]
# }

scheduler_events = {
	"daily": [
		"forwarding.tasks.send_shipment_reminders",
	],
}

# Testing
# -------

# before_tests = "forwarding.install.before_tests"

# Overriding Methods
# ------------------------------
#
# The website Contact Us endpoint is a Guest path that can create Leads
# (ERPNext's override inserts a Lead + Opportunity). Route both dotted paths
# through the guarded version; see forwarding/contact_us.py.
override_whitelisted_methods = {
	"frappe.www.contact.send_message": "forwarding.contact_us.send_message",
	"erpnext.templates.utils.send_message": "forwarding.contact_us.send_message",
	"frappe.utils.print_format.download_pdf": "forwarding.print_pdf.download_pdf",
	# Uploads to freight records are private (R3-10).
	"upload_file": "forwarding.private_files.upload_file",
	"frappe.handler.upload_file": "forwarding.private_files.upload_file",
	# Lead > Create > Quotation makes the app's Quote, not ERPNext's Quotation (R4).
	"erpnext.crm.doctype.lead.lead.make_quotation": "forwarding.quote.make_quote_from_lead",
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "forwarding.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# ERPNext's Ledger Summary treats Sales Partner as a tree (forwarding/ledger_summary_fix.py).
before_request = ["forwarding.ledger_summary_fix.apply"]
before_job = ["forwarding.ledger_summary_fix.apply"]

# ksa_compliance ships a Payment Entry field order that every migrate syncs
# again after patches run, putting Reference No / Date back in the hidden
# Tax Withholding section. Moving them once more after the migrate keeps them
# beside the accounts (forwarding/patches/v1_0/r4_payment_reference_fields.py).
after_migrate = ["forwarding.patches.v1_0.r4_payment_reference_fields.execute"]
