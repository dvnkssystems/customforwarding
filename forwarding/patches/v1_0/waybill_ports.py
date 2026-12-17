# Copyright (c) 2026, DVNKS Systems and contributors
"""Waybill ports are the job's own Port records, no longer Freight Seaports (H11).

The old name of every port already on a waybill moves to Old Port of Loading /
Discharge, so nothing is lost. The port itself becomes the Port with the same
UN/LOCODE. Where no Port has the code, or several do and none has the port's
name, nothing is guessed: the port is left blank for a person to choose, the
old name still prints, and the waybill is listed here.
"""

import frappe

from forwarding.forwarding.doctype.freight_waybill.freight_waybill import OLD_PORTS


def matching_port(seaport):
	"""(Port name, None), or (None, why there is none)."""
	row = frappe.db.get_value("Freight Seaport", seaport, ["un_locode", "port_name"], as_dict=True)
	if not row or not (row.un_locode or "").strip():
		return None, "it has no UN/LOCODE"
	ports = frappe.get_all("Port", filters={"port_code": row.un_locode.strip()}, fields=["name", "port_name"])
	if len(ports) > 1:
		title = (row.port_name or "").strip().lower()
		ports = [p for p in ports if (p.port_name or "").strip().lower() == title] or ports
	if len(ports) == 1:
		return ports[0].name, None
	return None, f"{len(ports) or 'no'} Ports have the code {row.un_locode}"


def execute():
	for field, old_field in OLD_PORTS.items():
		for row in frappe.get_all(
			"Freight Waybill", filters={field: ["is", "set"]}, fields=["name", field], order_by="name"
		):
			old = row[field]
			if frappe.db.exists("Port", old):
				continue
			port, reason = matching_port(old)
			frappe.db.set_value("Freight Waybill", row.name, {field: port, old_field: old}, update_modified=False)
			if not port:
				print(f"Freight Waybill {row.name}: choose a Port for {field} {old!r}, {reason}")
