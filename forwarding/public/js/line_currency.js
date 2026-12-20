// Copyright (c) 2026, DVNKS Systems and contributors
// A currency on every estimate line (S20; forwarding/line_currency.py).
//
// Loaded (hooks.py doctype_js) on every form with an estimate: Operations,
// Transportation, Custom Clearance. The Vue app runs it too, as it runs each
// DocType's own JS. The server works the same figures out again on save, so
// this only keeps the form right while it is being edited:
//
// * choosing a Currency fills the line's Exchange Rate: 1 for the company's
//   currency, the job's rate for the job's currency, else the day's rate from
//   Currency Exchange (editable);
// * the line figures (Est. Cost / Est. Selling (Line Currency)) and the
//   company figures (Est. Cost / Est. Selling) follow each other at that rate.

(function () {
	const PAIRS = [
		["rate", "rate_in_currency"],
		["cost", "cost_in_currency"],
	];
	// Rows being written by this script: their own events are not ours to answer.
	const busy = new Set();

	// The desk's precision(); 2 where it is missing (the Vue app).
	function prec(fieldname, row) {
		try {
			if (typeof precision === "function") return precision(fieldname, row);
		} catch (e) {
			// fall through
		}
		return 2;
	}

	function row_of(cdt, cdn) {
		return (locals[cdt] || {})[cdn];
	}

	async function set_quietly(cdt, cdn, values) {
		busy.add(cdn);
		try {
			await frappe.model.set_value(cdt, cdn, values);
		} finally {
			busy.delete(cdn);
		}
	}

	// The company currency and the line currency's rate in it, from the
	// server (forwarding.line_currency.get_line_rate), so desk and app agree.
	async function rate_for(frm, currency) {
		// The job's own currency: the job's rate, as the server would take it.
		if (frm.doctype === "Operations" && currency === frm.doc.currency && flt(frm.doc.conversion_rate) > 0) {
			return flt(frm.doc.conversion_rate);
		}
		const r = await frappe.call({
			method: "forwarding.line_currency.get_line_rate",
			args: {
				currency: currency,
				company: frm.doc.company || null,
				operations: frm.doc.operations || null,
				date: frm.doc.posting_date || frm.doc.date || frappe.datetime.get_today(),
			},
		});
		return flt(r && r.message && r.message.exchange_rate);
	}

	// The company figures from the line figures at the line's rate. A line
	// with only a company figure (an Item's default price) gets its line
	// figure worked back instead.
	async function from_line(cdt, cdn) {
		const row = row_of(cdt, cdn);
		const rate = flt(row && row.exchange_rate);
		if (!row || rate <= 0) return;
		const values = {};
		for (const [base, twin] of PAIRS) {
			if (flt(row[twin])) {
				const value = flt(flt(row[twin]) * rate, prec(base, row));
				if (value !== flt(row[base])) values[base] = value;
			} else if (flt(row[base])) {
				values[twin] = flt(flt(row[base]) / rate, prec(twin, row));
			}
		}
		if (Object.keys(values).length) await set_quietly(cdt, cdn, values);
	}

	function from_company(base, twin) {
		return async function (frm, cdt, cdn) {
			if (busy.has(cdn)) return;
			const row = row_of(cdt, cdn);
			const rate = flt(row && row.exchange_rate);
			if (!row || rate <= 0) return;
			const value = flt(flt(row[base]) / rate, prec(twin, row));
			if (value !== flt(row[twin])) await set_quietly(cdt, cdn, { [twin]: value });
		};
	}

	function from_twin(frm, cdt, cdn) {
		if (busy.has(cdn)) return;
		return from_line(cdt, cdn);
	}

	frappe.ui.form.on("Cost Table", {
		async currency(frm, cdt, cdn) {
			if (busy.has(cdn)) return;
			const row = row_of(cdt, cdn);
			if (!row || !row.currency) return;
			const currency = row.currency;
			const rate = await rate_for(frm, currency);
			// Changed again while we asked: that change fills its own.
			if (row_of(cdt, cdn) !== row || row.currency !== currency) return;
			if (rate > 0) {
				if (rate !== flt(row.exchange_rate)) await set_quietly(cdt, cdn, { exchange_rate: rate });
				await from_line(cdt, cdn);
			} else {
				frappe.show_alert({
					message: __("No exchange rate found for {0}. Enter it on the line.", [currency]),
					indicator: "orange",
				});
			}
		},
		exchange_rate: from_twin,
		rate_in_currency: from_twin,
		cost_in_currency: from_twin,
		rate: from_company("rate", "rate_in_currency"),
		cost: from_company("cost", "cost_in_currency"),
	});

	// A new job rate moves the lines in the job's currency that were at the
	// old one, as the server does on save.
	const job_rates = new WeakMap();
	frappe.ui.form.on("Operations", {
		refresh(frm) {
			job_rates.set(frm, [frm.doc.currency, flt(frm.doc.conversion_rate)]);
		},
		// The job's own currency (S20): its Exchange Rate follows, 1 for the
		// company's currency, else the day's rate (editable). Setting it moves
		// the lines that follow the job, below. Left as it was, the rate stayed
		// at 1 and a USD job was priced at SAR 1 per USD.
		async currency(frm) {
			const currency = frm.doc.currency;
			if (frm.doc.docstatus !== 0 || !currency) return;
			const r = await frappe.call({
				method: "forwarding.line_currency.get_line_rate",
				args: {
					currency: currency,
					company: frm.doc.company || null,
					date: frm.doc.posting_date || frappe.datetime.get_today(),
				},
			});
			// Changed again while we asked: that change fills its own.
			if (frm.doc.currency !== currency) return;
			const rate = flt(r && r.message && r.message.exchange_rate);
			if (rate > 0) {
				if (rate !== flt(frm.doc.conversion_rate)) await frm.set_value("conversion_rate", rate);
			} else {
				frappe.show_alert({
					message: __("No exchange rate found for {0}. Enter the job's Exchange Rate.", [currency]),
					indicator: "orange",
				});
			}
		},
		async conversion_rate(frm) {
			const [old_currency, old_rate] = job_rates.get(frm) || [];
			const rate = flt(frm.doc.conversion_rate);
			job_rates.set(frm, [frm.doc.currency, rate]);
			if (frm.doc.docstatus !== 0 || rate <= 0) return;
			for (const row of frm.doc.cost_table || []) {
				const following = row.currency === frm.doc.currency && (!flt(row.exchange_rate) || (old_currency === frm.doc.currency && flt(row.exchange_rate) === old_rate));
				if (!following) continue;
				await set_quietly(row.doctype, row.name, { exchange_rate: rate });
				await from_line(row.doctype, row.name);
			}
		},
	});
})();
