from unittest import TestCase

from ..exchange_rates import _parse, conversion_factor


class ExchangeRatesTests(TestCase):
    def test_monthly_rate_per_unit_and_cross_conversion(self):
        xml = b"""<ValCurs ID="R01335">
        <Record Date="01.03.2026"><Nominal>100</Nominal><Value>18,00</Value></Record>
        <Record Date="04.03.2026"><Nominal>100</Nominal><Value>22,00</Value></Record>
        </ValCurs>"""
        rates = {'KZT': _parse(xml, 'R01335'), 'USD': {'2026-03': 100}}
        self.assertEqual(rates['KZT'], {'2026-03': .2})
        self.assertEqual(conversion_factor('2026-03', 'kzt', 'USD', rates=rates), .002)
        self.assertEqual(conversion_factor('2026-03', 'РУБ', 'RUR', rates=rates), 1)
        self.assertIsNone(conversion_factor('2026-02', 'KZT', 'USD', rates=rates))
        self.assertIsNone(conversion_factor('2026-03', '', rates=rates))
        with self.assertRaises(ValueError):
            _parse(xml, 'R01235')
