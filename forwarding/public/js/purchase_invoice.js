// A bill's supplier fills its currency, exchange rate, payable account and
// buying price list (A-07, A-08). The desk gets these from ERPNext's buying
// controller on the supplier's change; the app's form does not load that
// controller, so a bill opened from the supplier page had no currency
// ("Exchange Rate is mandatory… None to SAR"). Only empty fields are filled,
// so on the desk this follows ERPNext's own handler rather than fighting it.
// The payable account is the exception: it is hidden and always the supplier's,
// so choosing a supplier replaces the one left by the previous supplier (C7).
// Wrapped: the desk evaluates doctype JS at global scope, once per DocType.
(() => {
	async function bill_party_details(frm, supplier_changed) {
		const doc = frm.doc;
		const supplier = doc.supplier;
		if (!supplier || !doc.company || doc.docstatus) return;
		const r = await frappe.call({
			method: "erpnext.accounts.party.get_party_details",
			args: {
				party: supplier,
				party_type: "Supplier",
				company: doc.company,
				posting_date: doc.posting_date,
				bill_date: doc.bill_date,
				currency: doc.currency,
				price_list: doc.buying_price_list,
				doctype: doc.doctype,
			},
		});
		const details = (r && r.message) || {};
		if (frm.doc.supplier !== supplier) return;

		if (supplier_changed && details.credit_to && frm.doc.credit_to !== details.credit_to) {
			await frm.set_value("credit_to", details.credit_to);
		}
		for (const field of ["currency", "credit_to", "buying_price_list", "supplier_name"]) {
			if (details[field] && !frm.doc[field]) await frm.set_value(field, details[field]);
		}
		await bill_exchange_rate(frm);
		await bill_price_list(frm);
	}

	// The app's new bill has no buying price list (the desk prefills the site
	// default), so get_party_details has none to return and the price list
	// rate stays 0 — Net Total (Company Currency) read 50 for 500 (A-08
	// retest). Fall back to Buying Settings' list, and set its rate.
	async function bill_price_list(frm) {
		if (!frm.doc.buying_price_list) {
			const r = await frappe.db.get_single_value("Buying Settings", "buying_price_list");
			const list = r && r.message !== undefined ? r.message : r;
			if (list) await frm.set_value("buying_price_list", list);
		}
		const list = frm.doc.buying_price_list;
		if (!list || flt(frm.doc.plc_conversion_rate)) return;
		const r1 = await frappe.db.get_value("Price List", list, "currency");
		const plc = ((r1 && r1.message !== undefined ? r1.message : r1) || {}).currency;
		const r2 = await frappe.db.get_value("Company", frm.doc.company, "default_currency");
		const base = ((r2 && r2.message !== undefined ? r2.message : r2) || {}).default_currency;
		if (!plc || !base) return;
		if (frm.doc.price_list_currency !== plc) await frm.set_value("price_list_currency", plc);
		let rate = 1;
		if (plc !== base) {
			const r = await frappe.call({
				method: "erpnext.setup.utils.get_exchange_rate",
				args: { from_currency: plc, to_currency: base, transaction_date: frm.doc.posting_date },
			});
			rate = (r && r.message) || 0;
		}
		if (rate) await frm.set_value("plc_conversion_rate", rate);
	}

	async function bill_exchange_rate(frm) {
		const currency = frm.doc.currency;
		if (!currency || !frm.doc.company) return;
		const r0 = await frappe.db.get_value("Company", frm.doc.company, "default_currency");
		const base = ((r0 && r0.message !== undefined ? r0.message : r0) || {}).default_currency;
		if (!base) return;
		if (currency === base) {
			if (flt(frm.doc.conversion_rate) !== 1) await frm.set_value("conversion_rate", 1);
			return;
		}
		if (flt(frm.doc.conversion_rate) && flt(frm.doc.conversion_rate) !== 1) return;
		const r = await frappe.call({
			method: "erpnext.setup.utils.get_exchange_rate",
			args: { from_currency: currency, to_currency: base, transaction_date: frm.doc.posting_date },
		});
		if (r && r.message) await frm.set_value("conversion_rate", r.message);
	}

	// Create → Debit Note on a submitted bill, as Credit Note is on a Sales
	// Invoice: a draft return for all or part of it, opened for review.
	// What an empty amount debits (forwarding.credit_note.default_amount): the
	// whole bill, or only what is still owed once part of it is paid.
	function debit_note_default(doc) {
		const total = flt(doc.grand_total);
		const owed = flt(doc.outstanding_amount);
		return owed > 0.01 && owed < total - 0.01 ? owed : total;
	}

	function debit_note_dialog(frm) {
		const total = flt(frm.doc.grand_total);
		const money = (value) => `${frm.doc.currency} ${flt(value).toFixed(2)}`;
		const shown = money(total);
		const fallback = debit_note_default(frm.doc);
		const empty_means =
			fallback === total
				? __("empty: the full {0}", [shown])
				: __("empty: the {0} still owed of {1}", [money(fallback), shown]);
		const dialog = new frappe.ui.Dialog({
			title: __("Debit Note for {0}", [frm.doc.name]),
			fields: [
				{
					fieldname: "amount",
					fieldtype: "Currency",
					label: __("Amount to debit, incl. VAT ({0})", [empty_means]),
				},
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason (kept in Remarks)"), reqd: 1 },
			],
			primary_action_label: __("Create Debit Note"),
			async primary_action(values) {
				const amount = flt(values.amount);
				if (amount < 0 || amount > total) {
					frappe.msgprint(__("Enter an amount up to {0}.", [shown]));
					return;
				}
				let r;
				try {
					r = await frappe.call({
						method: "forwarding.credit_note.make_debit_note",
						args: { source_name: frm.doc.name, reason: values.reason, amount: amount || null },
						freeze: true,
					});
				} catch (e) {
					// The desk has already shown the server's message; the app throws an Error.
					if (e instanceof Error) frappe.msgprint(e.message);
					return;
				}
				dialog.hide();
				const name = r && r.message !== undefined ? r.message : r;
				if (name) frappe.set_route("Form", "Purchase Invoice", name);
			},
		});
		dialog.show();
	}

	frappe.ui.form.on("Purchase Invoice", {
		refresh(frm) {
			if (frm.doc.docstatus === 1 && !frm.doc.is_return) {
				frm.add_custom_button(__("Debit Note"), () => debit_note_dialog(frm), __("Create"));
			}
			if (frm.is_new() && frm.doc.supplier && !frm.doc.currency) bill_party_details(frm);
		},
		supplier: (frm) => bill_party_details(frm, true),
		currency: bill_exchange_rate,
	});
})();
