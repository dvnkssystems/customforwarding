// Copyright (c) 2021, FirstERP and contributors
// For license information, please see license.txt

// Picking a Shipment Payment Request adds the line it is paid from, for the
// same amount, from the cash or bank account it is most likely paid from (C5). The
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

	// The request's Default Credit Account, else the branch's Cash account
	// (its Bank account for a Bank Entry; the jobs' branch until the payment
	// has one), else the company's: requests carry no account of their own on
	// these sites, so the line was left blank for the user to pick.
	async function paid_from_account(frm) {
		if (!frm.doc.company) return null;
		const r = await frappe.call({
			method: "forwarding.forwarding.doctype.direct_payment.direct_payment.paid_from_account",
			args: {
				company: frm.doc.company,
				voucher_type: frm.doc.voucher_type || null,
				requests: (frm.doc.shipping_payment || []).map((row) => row.shipment_payment_request).filter(Boolean),
				branch: frm.doc.branch || null,
				jobs: (frm.doc.shipping_payment_request_details || [])
					.map((row) => row.operations || row.project)
					.filter(Boolean),
			},
		});
		return (r && r.message !== undefined ? r.message : r) || null;
	}

	// Fill the paid-from line's account, or move it to the new default when
	// the one there is still the default filled earlier.
	async function fill_paid_from(frm) {
		const rows = frm.doc.account || [];
		if (frm.doc.docstatus || rows.length !== 1) return;
		const row = rows[0];
		if (row.account && row.account !== frm.__paid_from_account) return;
		const account = await paid_from_account(frm);
		if (!account || row.account === account) return;
		row.account = account;
		frm.__paid_from_account = account;
		frm.refresh_field("account");
	}

	// The paid-from line follows the requests' amount until it is edited.
	async function paid_from_line(frm) {
		if (frm.doc.docstatus) return;
		const amount = sum(frm.doc.shipping_payment_request_details, "amount");
		const rows = frm.doc.account || [];
		if (amount && !rows.length) {
			frm.add_child("account", { credit_amount: amount, cost_center: frm.doc.cost_center || null });
			frm.__paid_from = amount;
			await fill_paid_from(frm);
		} else if (rows.length === 1 && frm.__paid_from && flt(rows[0].credit_amount) === frm.__paid_from) {
			rows[0].credit_amount = amount;
			frm.__paid_from = amount;
		}
		frm.refresh_field("account");
		await set_totals(frm);
	}

	frappe.ui.form.on("Direct Payment", {
		amt: (frm) => paid_from_line(frm),
		voucher_type: (frm) => fill_paid_from(frm),
		company: (frm) => fill_paid_from(frm),
		branch: (frm) => fill_paid_from(frm),
		validate: (frm) => set_totals(frm),
	});

	frappe.ui.form.on("Shipment Account Table", {
		debit_amount: set_totals_after,
		credit_amount: set_totals_after,
		account_add: set_totals_after,
		account_remove: set_totals_after,
	});
})();
