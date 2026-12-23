// Copyright (c) 2026, DVNKS Systems and contributors
// Internal Payment Request: Draft -> Submit (Pending) -> Approve / Reject -> Make Payment (Paid).

const IPR = "forwarding.forwarding.doctype.internal_payment_request.internal_payment_request";

function ipr_action(frm, method, args, done) {
	frappe.call({
		method: `${IPR}.${method}`,
		args: Object.assign({ name: frm.doc.name }, args || {}),
		freeze: true,
		callback: (r) => {
			frm.reload_doc();
			if (done) done(r.message);
		},
	});
}

function ipr_text(value) {
	return String(value || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function ipr_fill_defaults(frm) {
	if (frm.doc.docstatus !== 0 || !frm.doc.company) return;
	frappe.call({
		method: `${IPR}.defaults`,
		args: { company: frm.doc.company, branch: frm.doc.branch, pay_by: frm.doc.pay_by },
		callback: (r) => {
			const d = r.message || {};
			if (d.pay_from_account) frm.set_value("pay_from_account", d.pay_from_account);
			if (d.expense_account && !frm.doc.expense_account) frm.set_value("expense_account", d.expense_account);
			if (d.requested_by && !frm.doc.requested_by) frm.set_value("requested_by", d.requested_by);
		},
	});
}

frappe.ui.form.on("Internal Payment Request", {
	setup(frm) {
		frm.set_query("pay_from_account", () => ({
			filters: {
				company: frm.doc.company,
				is_group: 0,
				account_type: frm.doc.pay_by === "Bank" ? "Bank" : "Cash",
			},
		}));
		frm.set_query("expense_account", () => ({
			filters: { company: frm.doc.company, is_group: 0, root_type: ["in", ["Expense", "Asset", "Liability"]] },
		}));
		frm.set_query("cost_center", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
	},

	onload(frm) {
		if (frm.is_new()) ipr_fill_defaults(frm);
	},

	company: ipr_fill_defaults,
	branch: ipr_fill_defaults,
	pay_by: ipr_fill_defaults,

	refresh(frm) {
		const s = frm.doc.status;
		if (frm.doc.docstatus !== 1) return;
		if (s === "Pending") {
			frm.add_custom_button(__("Approve"), () => ipr_action(frm, "approve_request"));
			frm.add_custom_button(__("Reject"), () =>
				frappe.prompt(
					{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
					(v) => ipr_action(frm, "reject_request", { reason: v.reason }),
					__("Reject request"),
					__("Reject")
				)
			);
		}
		if (s === "Approved") {
			frm.add_custom_button(__("Make Payment"), () =>
				frappe.confirm(
					__("Pay {0} to {1} from {2}?", [
						ipr_text(`${frm.doc.currency || ""} ${Number(frm.doc.amount || 0).toFixed(2)}`),
						ipr_text(frm.doc.paid_to),
						ipr_text(frm.doc.pay_from_account || __("the cash or bank account")),
					]),
					() =>
						ipr_action(frm, "pay_request", {}, (je) => {
							if (je) frappe.show_alert({ message: __("Paid with {0}", [je]), indicator: "green" });
						})
				)
			).addClass?.("btn-primary");
		}
	},
});
