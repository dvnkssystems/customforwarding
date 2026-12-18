// Choosing a job fills the waybill from it (H11). Moving to another job (or to
// none) replaces only what is blank or still the last job's value, so typed
// values stay. `filled_from_job` tells the server this is done, so a field
// cleared before the first save stays blank. The server follows the same rule
// for waybills made elsewhere, in FreightWaybill.fill_from_job.
(() => {
	async function job_values(job) {
		const r = await frappe.call({
			method: "forwarding.forwarding.doctype.freight_waybill.freight_waybill.get_job_values",
			args: { job: job || "" },
		});
		return (r && r.message !== undefined ? r.message : r) || {};
	}

	frappe.ui.form.on("Freight Waybill", {
		async freight_job(frm) {
			const doc = frm.doc;
			const job = doc.freight_job || "";
			const last_job = doc.filled_from_job || "";
			if (job === last_job) return;
			const [values, last] = await Promise.all([job_values(job), job_values(last_job)]);
			// Another job was chosen, another waybill opened, or it was saved
			// (and filled by the server) while this loaded.
			if (frm.doc !== doc || (doc.freight_job || "") !== job || (doc.filled_from_job || "") !== last_job) return;
			// A new waybill opens as Import: until a job fills it, that is not a choice (H10).
			if (!last_job && frm.is_new()) last.waybill_type = "Import";
			await frm.set_value("filled_from_job", job);
			for (const [field, value] of Object.entries(values)) {
				// A job of no matching type leaves the waybill's type as it is.
				if (field === "waybill_type" && !value) continue;
				const current = frm.doc[field] || "";
				if (current !== value && (!current || current === last[field])) await frm.set_value(field, value);
			}
		},
	});
})();
