from decimal import Decimal
from django.test import SimpleTestCase
from core_app.measurements import measurement, quantity, line_total, money

class MeasurementTests(SimpleTestCase):
    def test_fractional_weight(self):
        self.assertEqual(quantity('0.25', measurement('kg')), Decimal('0.25'))

    def test_invalid_quantities(self):
        for value in ('NaN', 'Infinity', '-1', '0', '0.26', '2147483648', 0.25):
            with self.subTest(value=value), self.assertRaises(ValueError):
                quantity(value, measurement('kg'))

    def test_piece_quantity(self):
        with self.assertRaises(ValueError):
            quantity('1.5', measurement('piece'), inventory=True)

    def test_rounding(self):
        self.assertEqual(line_total(Decimal('10.02'), Decimal('0.25')), Decimal('2.51'))

    def test_money_bounds(self):
        for value in ('NaN', '-1', '100000000'):
            with self.assertRaises(ValueError):
                money(value)
