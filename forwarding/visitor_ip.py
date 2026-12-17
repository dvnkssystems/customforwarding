# Copyright (c) 2026, DVNKS Systems and contributors
"""The visitor's own address, for rate limits behind the Vue app's proxy.

The Vue app is served by Vercel, which forwards /api to this site, so every
visitor reaches Frappe from a handful of Vercel addresses and a per-IP limit is
shared between all of them. The app's middleware sends the visitor's address
in X-Portal-Visitor-IP along with a key only it and this site know.

The address is believed only with the right key: anyone can send a header, and
a made-up address would walk around the limit. With no `portal_proxy_key` in
site_config, or a wrong one, the connecting address is used, as before.

Older Frappe names a limit's counter after `form_dict.cmd`, which /api/v2 takes
from the caller: a new name each time meant no limit at all. The counter is
named after the function here, with or without a key.
"""

import hmac
from functools import wraps
from ipaddress import IPv6Address, ip_address, ip_network

import frappe

KEY_HEADER = "X-Portal-Proxy-Key"
IP_HEADER = "X-Portal-Visitor-IP"
CONF_KEY = "portal_proxy_key"
MIN_KEY_LENGTH = 32


def get_visitor_ip() -> str | None:
	"""The address the proxy vouches for, or None."""
	expected = frappe.conf.get(CONF_KEY)
	if not isinstance(expected, str) or len(expected) < MIN_KEY_LENGTH or not frappe.request:
		return None
	given = frappe.get_request_header(KEY_HEADER) or ""
	if not hmac.compare_digest(given.encode(), expected.encode()):
		return None
	try:
		address = ip_address((frappe.get_request_header(IP_HEADER) or "").strip())
	except ValueError:
		return None
	if isinstance(address, IPv6Address):
		# One connection usually holds a whole /64, so it counts as one visitor.
		return str(ip_network((int(address), 64), strict=False).network_address)
	return str(address)


def use_visitor_ip(fn):
	"""Put above `@rate_limit` so it counts the visitor, on one counter."""
	counter = f"{fn.__module__}.{fn.__qualname__}"

	@wraps(fn)
	def wrapper(*args, **kwargs):
		connecting = getattr(frappe.local, "request_ip", None)
		cmd = frappe.form_dict.get("cmd")
		frappe.local.request_ip = get_visitor_ip() or connecting
		frappe.form_dict.cmd = counter
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.local.request_ip = connecting
			frappe.form_dict.cmd = cmd

	return wrapper
