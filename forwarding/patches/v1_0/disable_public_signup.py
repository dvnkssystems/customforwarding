# Copyright (c) 2026, DVNKS Systems and contributors
"""No public sign-up (H19): anyone could create a login on the site. Staff
logins are made on the Users screen."""

import frappe


def execute():
	frappe.db.set_single_value("Website Settings", "disable_signup", 1)
	frappe.clear_cache(doctype="Website Settings")
