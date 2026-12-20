# Copyright (c) 2026, DVNKS Systems and contributors
"""A currency on every estimate line (forwarding.line_currency, S20).

The arithmetic only: pure functions, no database, so these run before the
migrate that adds the fields (and outside a site:
`python -m unittest forwarding.tests.test_line_currency` from the app root).
The whole-save behaviour is in test_job_currency.py, which needs a site.
"""

import unittest
from unittest.mock import patch

import frappe

from forwarding.line_currency import amount_in, convert_line, convert_pair, follows_parent, line_defaults

HOME = "SAR"


def setUpModule():
	# Outside a site frappe.get_system_settings raises, and flt(x, precision)
	# then answers 0. Inside one this is the site's own setting.
	if not getattr(frappe.local, "site", None):
		settings = {"rounding_method": "Commercial Rounding", "time_zone": "Asia/Riyadh"}
		patcher = patch.object(frappe, "get_system_settings", lambda key, *a, **k: settings.get(key))
		patcher.start()
		unittest.addModuleCleanup(patcher.stop)


class TestLineDefaults(unittest.TestCase):
	def test_no_currency_takes_the_job(self):
		self.assertEqual(line_defaults(None, None, HOME, "USD", 3.75), ("USD", 3.75))

	def test_no_currency_and_no_job_currency_is_the_company(self):
		self.assertEqual(line_defaults("", 0, HOME), (HOME, 1.0))

	def test_company_currency_is_always_rate_1(self):
		self.assertEqual(line_defaults(HOME, 4.2, HOME, "USD", 3.75), (HOME, 1.0))

	def test_own_rate_wins(self):
		self.assertEqual(line_defaults("EUR", 4.1, HOME, "USD", 3.75), ("EUR", 4.1))

	def test_job_currency_without_a_rate_takes_the_jobs(self):
		self.assertEqual(line_defaults("USD", 0, HOME, "USD", 3.75), ("USD", 3.75))

	def test_other_currency_without_a_rate_needs_a_lookup(self):
		self.assertEqual(line_defaults("EUR", None, HOME, "USD", 3.75), ("EUR", 0.0))


class TestFollowsParent(unittest.TestCase):
	def test_same_currency_and_rate(self):
		self.assertTrue(follows_parent("USD", 3.75, "USD", 3.75))

	def test_own_rate(self):
		self.assertFalse(follows_parent("USD", 3.7, "USD", 3.75))

	def test_other_currency(self):
		self.assertFalse(follows_parent("EUR", 3.75, "USD", 3.75))


class TestConvertPair(unittest.TestCase):
	def test_new_line_line_figure_wins(self):
		self.assertEqual(convert_pair(0, 100, 3.75), (375, 100))
		self.assertEqual(convert_pair(999, 100, 3.75), (375, 100))

	def test_company_figure_alone_is_worked_back(self):
		self.assertEqual(convert_pair(100, 0, 3.75), (100, 26.67))

	def test_company_figure_edited_keeps_what_was_typed(self):
		# Saved as USD 100 = SAR 375; SAR 100 typed: not rounded to 100.01.
		self.assertEqual(convert_pair(100, 100, 3.75, old=(375, 100)), (100, 26.67))

	def test_line_figure_edited(self):
		self.assertEqual(convert_pair(375, 200, 3.75, old=(375, 100)), (750, 200))

	def test_unchanged_line_stays(self):
		self.assertEqual(convert_pair(100, 26.67, 3.75, old=(100, 26.67)), (100, 26.67))

	def test_new_rate_reprices_from_the_line_figure(self):
		self.assertEqual(convert_pair(375, 100, 3.8, old=(375, 100), rate_changed=True), (380, 100))

	def test_company_currency_mirrors(self):
		self.assertEqual(convert_pair(456, 0, 1), (456, 456))
		self.assertEqual(convert_pair(0, 456, 1), (456, 456))
		self.assertEqual(convert_pair(500, 456, 1, old=(456, 456)), (500, 500))

	def test_no_rate_changes_nothing(self):
		self.assertEqual(convert_pair(10, 20, 0), (10, 20))


class TestConvertLine(unittest.TestCase):
	def line(self, **values):
		base = {"currency": "USD", "exchange_rate": 3.75, "rate": 0, "cost": 0, "rate_in_currency": 0, "cost_in_currency": 0}
		base.update(values)
		return base

	def test_new_usd_line(self):
		out = convert_line(self.line(rate_in_currency=100, cost_in_currency=40))
		self.assertEqual(out, {"rate": 375, "rate_in_currency": 100, "cost": 150, "cost_in_currency": 40})

	def test_mixed_lines_add_up_in_company_currency(self):
		lines = [
			convert_line(self.line(rate_in_currency=100, cost_in_currency=40)),  # USD at 3.75
			convert_line(self.line(currency="EUR", exchange_rate=4.1, rate_in_currency=50, cost_in_currency=20)),
			convert_line(self.line(currency=HOME, exchange_rate=1, rate_in_currency=500, cost_in_currency=300)),
		]
		self.assertEqual(round(sum(x["rate"] for x in lines), 2), 375 + 205 + 500)
		self.assertEqual(round(sum(x["cost"] for x in lines), 2), 150 + 82 + 300)

	def test_currency_change_reprices(self):
		old = self.line(rate=375, rate_in_currency=100)
		out = convert_line(self.line(currency="EUR", exchange_rate=4.1, rate=375, rate_in_currency=100), old)
		self.assertEqual((out["rate"], out["rate_in_currency"]), (410, 100))

	def test_rate_edit_reprices(self):
		old = self.line(rate=375, rate_in_currency=100)
		out = convert_line(self.line(exchange_rate=3.8, rate=375, rate_in_currency=100), old)
		self.assertEqual(out["rate"], 380)

	def test_resave_is_stable(self):
		old = self.line(rate=100, rate_in_currency=26.67)
		out = convert_line(self.line(rate=100, rate_in_currency=26.67), old)
		self.assertEqual((out["rate"], out["rate_in_currency"]), (100, 26.67))


class TestAmountIn(unittest.TestCase):
	def test_line_in_the_invoice_currency_gives_its_own_figure(self):
		self.assertEqual(amount_in("USD", "USD", 100, 375, 3.75), 100)

	def test_line_in_another_currency_converts_its_company_figure(self):
		# A EUR 50 line (SAR 205) on a USD invoice at 3.75.
		self.assertEqual(amount_in("USD", "EUR", 50, 205, 3.75), 54.67)

	def test_company_currency_line(self):
		self.assertEqual(amount_in("USD", HOME, 375, 375, 3.75), 100)


class _Row(frappe._dict):
	def precision(self, fieldname):
		return 2


class _Meta:
	def has_field(self, fieldname):
		return True

	def get_field(self, fieldname):
		return frappe._dict(options="Cost Table")

	def get_label(self, fieldname):
		return "Estimate"


class _Doc(frappe._dict):
	"""Just enough of a Document for line_currency.apply."""

	meta = _Meta()

	def is_new(self):
		return self._before is None

	def get_doc_before_save(self):
		return self._before


def _doc(rows, before_rows=None, **values):
	doc = _Doc(cost_table=[_Row(r) for r in rows], **values)
	doc._before = _Doc(cost_table=[_Row(r) for r in before_rows]) if before_rows is not None else None
	return doc


class TestApply(unittest.TestCase):
	"""line_currency.apply on a stand-in job: no database, the rate lookup
	and the meta patched."""

	def setUp(self):
		for target, value in (
			("frappe.get_meta", lambda *a, **k: _Meta()),
			("forwarding.line_currency.lookup_rate", self.lookup),
			("forwarding.line_currency._", lambda text, *a, **k: text),
		):
			patcher = patch(target, value)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.looked_up = []

	def lookup(self, currency, home, date=None):
		self.looked_up.append(currency)
		return {"EUR": 4.1}.get(currency, 0)

	def apply(self, doc, **kwargs):
		from forwarding import line_currency

		kwargs.setdefault("home", HOME)
		line_currency.apply(doc, **kwargs)
		return doc

	def test_mixed_currencies_on_one_job(self):
		doc = self.apply(
			_doc(
				[
					{"name": "a", "idx": 1, "rate_in_currency": 100},  # no currency: the job's USD
					{"name": "b", "idx": 2, "currency": "EUR", "rate_in_currency": 50},  # looked up
					{"name": "c", "idx": 3, "currency": HOME, "exchange_rate": 9, "rate": 500},
				]
			),
			default_currency="USD",
			default_rate=3.75,
		)
		self.assertEqual(
			[(r.currency, r.exchange_rate, r.rate, r.rate_in_currency) for r in doc.cost_table],
			[("USD", 3.75, 375, 100), ("EUR", 4.1, 205, 50), (HOME, 1.0, 500, 500)],
		)
		self.assertEqual(self.looked_up, ["EUR"])

	def test_lines_at_the_job_rate_follow_it(self):
		saved = [
			{"name": "a", "idx": 1, "currency": "USD", "exchange_rate": 3.75, "rate": 375, "rate_in_currency": 100},
			{"name": "b", "idx": 2, "currency": "USD", "exchange_rate": 3.7, "rate": 370, "rate_in_currency": 100},
		]
		doc = self.apply(
			_doc([dict(r) for r in saved], before_rows=saved),
			default_currency="USD",
			default_rate=3.8,
			old_parent=("USD", 3.75),
		)
		# Row a was at the job's rate and moves; row b had its own and keeps it.
		self.assertEqual([(r.exchange_rate, r.rate) for r in doc.cost_table], [(3.8, 380), (3.7, 370)])

	def test_old_line_without_a_currency_moves_with_the_job(self):
		saved = [{"name": "a", "idx": 1, "rate": 375, "rate_in_currency": 100}]
		doc = self.apply(
			_doc([dict(r) for r in saved], before_rows=saved),
			default_currency="USD",
			default_rate=3.8,
			old_parent=("USD", 3.75),
		)
		self.assertEqual((doc.cost_table[0].currency, doc.cost_table[0].rate), ("USD", 380))

	def test_transport_line_defaults_to_company_currency(self):
		doc = self.apply(_doc([{"name": "a", "idx": 1, "cost": 250}]))
		row = doc.cost_table[0]
		self.assertEqual((row.currency, row.exchange_rate, row.cost, row.cost_in_currency), (HOME, 1.0, 250, 250))

	def test_no_rate_found_is_refused(self):
		with patch("frappe.throw", side_effect=frappe.ValidationError) as throw:
			with self.assertRaises(frappe.ValidationError):
				self.apply(_doc([{"name": "a", "idx": 4, "currency": "JPY", "rate_in_currency": 1000}]))
		self.assertIn("Row 4", throw.call_args[0][0])


if __name__ == "__main__":
	unittest.main()


class TestJobRate(unittest.TestCase):
	"""The job's own Exchange Rate on save (forwarding.job_currency.job_rate)."""

	def rate(self, *args, found=3.75, **kwargs):
		from forwarding.job_currency import job_rate

		calls = []

		def lookup():
			calls.append(1)
			return found

		result = job_rate(*args, lookup=lookup, **kwargs)
		return result, bool(calls)

	def test_company_currency_is_1(self):
		self.assertEqual(self.rate(HOME, HOME, 3.75, before_currency="USD")[0], (1.0, False))

	def test_no_currency_is_1(self):
		self.assertEqual(self.rate(None, HOME, 0)[0], (1.0, False))

	def test_switched_to_usd_at_the_default_1_takes_the_days_rate(self):
		(result, asked) = self.rate("USD", HOME, 1, before_currency=HOME, before_rate=1)
		self.assertEqual(result, (3.75, False))
		self.assertTrue(asked)

	def test_new_usd_job_at_1_takes_the_days_rate(self):
		self.assertEqual(self.rate("USD", HOME, 1, is_new=True)[0], (3.75, False))

	def test_zero_takes_the_days_rate(self):
		self.assertEqual(self.rate("USD", HOME, 0, before_currency="USD", before_rate=3.7)[0], (3.75, False))

	def test_typed_rate_is_kept(self):
		(result, asked) = self.rate("USD", HOME, 3.8, before_currency=HOME, before_rate=1)
		self.assertEqual(result, (3.8, False))
		self.assertFalse(asked)

	def test_unchanged_foreign_job_keeps_its_rate(self):
		(result, asked) = self.rate("USD", HOME, 3.7, before_currency="USD", before_rate=3.7)
		self.assertEqual(result, (3.7, False))
		self.assertFalse(asked)

	def test_unchanged_foreign_job_at_1_is_left_alone(self):
		# An older job already saved at 1 still saves; only a change is checked.
		(result, asked) = self.rate("USD", HOME, 1, before_currency="USD", before_rate=1)
		self.assertEqual(result, (1.0, False))
		self.assertFalse(asked)

	def test_old_currencys_rate_is_replaced_on_a_change(self):
		self.assertEqual(self.rate("EUR", HOME, 3.75, before_currency="USD", before_rate=3.75, found=4.1)[0], (4.1, False))

	def test_no_rate_found_refuses_1(self):
		self.assertEqual(self.rate("USD", HOME, 1, before_currency=HOME, before_rate=1, found=0)[0], (1.0, True))

	def test_no_rate_found_refuses_0(self):
		self.assertEqual(self.rate("USD", HOME, 0, is_new=True, found=0)[0], (0.0, True))

	def test_no_rate_found_keeps_an_old_typed_rate(self):
		self.assertEqual(self.rate("EUR", HOME, 3.75, before_currency="USD", before_rate=3.75, found=0)[0], (3.75, False))
