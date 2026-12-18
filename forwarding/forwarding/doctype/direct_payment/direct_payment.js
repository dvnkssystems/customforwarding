// Copyright (c) 2021, FirstERP and contributors
// For license information, please see license.txt

// Picking a Shipment Payment Request adds the line it is paid from, for the
// same amount, so only the cash or bank account is left to choose (C5). The
// totals are worked out here before the site's own check compares them: that
// script read an empty amount as "not a number" and refused a balanced payment.
(() => {
	const sum = (rows, field) => (rows || []).reduce((total, row) => total + flt(row[field]), 0);

	async function set_totals(frm) {
		const doc = frm.doc;
		const amt = sum(doc.shipping_payment_request_details, "amount");
		const debit = flt(amt + sum(doc.account, "debit_amount"), 2);
		const credit = flt(sum(doc.account, "credit_amount"), 2);
		for (const [field, value] of [["amt", amt], ["total_debit_amount", debit], ["total_credit_amount", credit]]) {
			if (doc[field] !== value) await frm.set_value(field, value);
		}
	}

	// After the site's own handlers for the same event, which write the totals too.
	const set_totals_after = (frm) => setTimeout(() => !frm.doc.docstatus && set_totals(frm), 0);

	async function request_account(frm) {
		for (const row of frm.doc.shipping_payment || []) {
			if (!row.shipment_payment_request) continue;
			const r = await frappe.db.get_value("Shipment Payment Request", row.shipment_payment_request, "credit_account");
			const value = r && r.message !== undefined ? r.message : r;
			if (value && value.credit_account) return value.credit_account;
		}
		return null;
	}

	// The paid-from line follows the requests' amount until it is edited.
	async function paid_from_line(frm) {
		if (frm.doc.docstatus) return;
		const amount = sum(frm.doc.shipping_payment_request_details, "amount");
		const rows = frm.doc.account || [];
		if (amount && !rows.length) {
			const row = frm.add_child("account", { credit_amount: amount, cost_center: frm.doc.cost_center || null });
			frm.__paid_from = amount;
			const account = await request_account(frm);
			if (account && row && !row.account) row.account = account;
		} else if (rows.length === 1 && frm.__paid_from && flt(rows[0].credit_amount) === frm.__paid_from) {
			rows[0].credit_amount = amount;
			frm.__paid_from = amount;
		}
		frm.refresh_field("account");
		await set_totals(frm);
	}

	frappe.ui.form.on("Direct Payment", {
		amt: (frm) => paid_from_line(frm),
		validate: (frm) => set_totals(frm),
	});

	frappe.ui.form.on("Shipment Account Table", {
		debit_amount: set_totals_after,
		credit_amount: set_totals_after,
		account_add: set_totals_after,
		account_remove: set_totals_after,
	});
})();
