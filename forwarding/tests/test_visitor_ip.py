# Copyright (c) 2026, DVNKS Systems and contributors
"""Rate limits count the visitor behind the Vue app's proxy, and cannot be fooled.

No records are made: the limited function here is a stand-in.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.rate_limiter import rate_limit

from forwarding.visitor_ip import CONF_KEY, IP_HEADER, KEY_HEADER, get_visitor_ip, use_visitor_ip

KEY = "k" * 40
PROXY = "198.51.100.7"
CMD = "forwarding.tests.test_visitor_ip.limited"


@use_visitor_ip
@rate_limit(limit=2, seconds=60)
def limited():
	return frappe.local.request_ip


class TestVisitorIP(unittest.TestCase):
	def setUp(self):
		self._saved = {k: getattr(frappe.local, k, None) for k in ("request", "request_ip", "response_headers")}
		self._cmd = frappe.form_dict.get("cmd")
		frappe.local.response_headers = {}
		frappe.form_dict.cmd = CMD  # older Frappe names the counter after it
		self._clear()

	def tearDown(self):
		self._clear()
		for k, v in self._saved.items():
			setattr(frappe.local, k, v)
		frappe.form_dict.cmd = self._cmd

	def _clear(self):
		frappe.cache.delete_keys(f"rl:{CMD}")

	def call(self, visitor=None, key=None, conf=KEY, fn=limited):
		headers = {}
		if visitor is not None:
			headers[IP_HEADER] = visitor
		if key is not None:
			headers[KEY_HEADER] = key
		frappe.local.request = SimpleNamespace(method="POST", headers=headers)
		frappe.local.request_ip = PROXY
		with patch.dict(frappe.local.conf, {CONF_KEY: conf}):
			return fn()

	def test_each_visitor_has_their_own_limit(self):
		for _ in range(2):
			self.assertEqual(self.call("203.0.113.1", KEY), "203.0.113.1")
		with self.assertRaises(frappe.RateLimitExceededError):
			self.call("203.0.113.1", KEY)
		self.assertEqual(self.call("203.0.113.2", KEY), "203.0.113.2")

	def test_connecting_address_is_put_back(self):
		self.call("203.0.113.1", KEY)
		self.assertEqual(frappe.local.request_ip, PROXY)

	def test_caller_cannot_name_the_counter(self):
		seen = use_visitor_ip(lambda: frappe.form_dict.cmd)
		names = set()
		for cmd, key in (("one", KEY), ("two", KEY), ("three", None), (None, None)):
			frappe.form_dict.cmd = cmd
			names.add(self.call("203.0.113.1", key, fn=seen))
			self.assertEqual(frappe.form_dict.cmd, cmd)
		self.assertEqual(len(names), 1)
		self.assertTrue(names.pop().startswith(__name__))

	def test_made_up_addresses_do_not_escape_the_limit(self):
		for bad in (None, "", "wrong" * 8, KEY + "x", "é" * 40):
			with self.subTest(key=bad):
				self._clear()
				self.assertEqual(self.call("203.0.113.1", bad), PROXY)
				self.call("203.0.113.2", bad)
				with self.assertRaises(frappe.RateLimitExceededError):
					self.call("203.0.113.3", bad)

	def test_unset_or_short_site_key_is_never_matched(self):
		for conf in (None, "", "short"):
			with self.subTest(conf=conf):
				self.assertIsNone(self.call("203.0.113.1", conf or "", conf=conf, fn=get_visitor_ip))

	def test_bad_addresses_fall_back(self):
		for bad in (None, "", "nonsense", "203.0.113.1, 10.0.0.1"):
			with self.subTest(ip=bad):
				self.assertIsNone(self.call(bad, KEY, fn=get_visitor_ip))

	def test_ipv6_counts_per_network(self):
		one = self.call("2001:db8:1:2:aaaa::1", KEY, fn=get_visitor_ip)
		self.assertEqual(one, self.call("2001:db8:1:2:bbbb::9", KEY, fn=get_visitor_ip))
		self.assertNotEqual(one, self.call("2001:db8:1:3::1", KEY, fn=get_visitor_ip))
