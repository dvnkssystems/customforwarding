// Copyright (c) 2026, DVNKS Systems and contributors
// For license information, please see license.txt

// A collection or payment voucher (BCV/CCV/BPV/CPV) is booked as a Payment
// Entry, which needs a Mode of Payment for the account: only accounts that are
// the default account of one, for the voucher's company, are offered (R4).
(() => {
	const PAYMENT_TYPES = ["BCV", "CCV", "BPV", "CPV"];

	function set_account_query(frm) {
		frm.set_query("bank_cash_account", () => {
			if (PAYMENT_TYPES.includes(frm.doc.voucher_type)) {
				return {
					query: "forwarding.forwarding.doctype.freight_voucher.freight_voucher.bank_cash_accounts",
					filters: { company: frm.doc.company || "" },
				};
			}
			return { filters: frm.doc.company ? { company: frm.doc.company, is_group: 0 } : { is_group: 0 } };
		});
	}

	frappe.ui.form.on("Freight Voucher", {
		setup: set_account_query,
		refresh: set_account_query,
	});
})();
