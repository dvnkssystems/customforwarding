// Copyright (c) 2026, DVNKS Systems and contributors
// For license information, please see license.txt

frappe.ui.form.on("Freight Job Request", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.status === "Rejected") return;
		// The server checks who may create them, and says so.
		const make = (label, method) =>
			frm.add_custom_button(label, () => frappe.model.open_mapped_doc({ method, frm }), __("Create"));
		if (!frm.doc.linked_quote) make(__("Quote"), "forwarding.job_request.make_quote");
		if (!frm.doc.linked_job) make(__("Job"), "forwarding.job_request.make_job");
	},
});
