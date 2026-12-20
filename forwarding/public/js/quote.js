// Copyright (c) 2026, DVNKS Systems and contributors
// A quote line's currency (S20): choosing it fills the line's Ex Rate, 1 for
// the company's currency, else the day's rate from Currency Exchange. The rate
// stays editable; the server (forwarding.quote.set_amounts) works Amount, VAT
// and Est. Cost Amount out from it on save, and looks a rate up itself for a
// foreign line saved without one.

frappe.ui.form.on("Quote Item", {
	async currency(frm, cdt, cdn) {
		const row = (locals[cdt] || {})[cdn];
		if (!row || !row.currency) return;
		const currency = row.currency;
		const r = await frappe.call({
			method: "forwarding.line_currency.get_line_rate",
			args: { currency: currency, date: frm.doc.date || frappe.datetime.get_today() },
		});
		const rate = flt(r && r.message && r.message.exchange_rate);
		// Changed again while we asked: that change fills its own.
		if ((locals[cdt] || {})[cdn] !== row || row.currency !== currency) return;
		if (rate > 0) {
			if (rate !== flt(row.ex_rate)) await frappe.model.set_value(cdt, cdn, "ex_rate", rate);
		} else {
			frappe.show_alert({
				message: __("No exchange rate found for {0}. Enter the Ex Rate on the line.", [currency]),
				indicator: "orange",
			});
		}
	},
});
