from datetime import datetime, timezone
from decimal import Decimal
import json
import unittest

from domain import Payment, make_json, parse_time


ID = "4a7901b8-7d26-4d9d-aa19-4dc1c7cf60b3"


class DomainTest(unittest.TestCase):
    def test_exact_amount_and_normalized_id(self):
        source = '{"correlationId":"%s","amount":19.90}' % ID.upper()
        payment = Payment.read(source, lambda: datetime(2025, 7, 15, 12, 34, 56, 123456, timezone.utc))
        self.assertEqual(payment.cents, 1990)
        self.assertEqual(payment.key, ID)
        self.assertEqual(payment.requested_at, "2025-07-15T12:34:56.123Z")
        self.assertIn(b'"amount":19.90', payment.processor_body())
        self.assertEqual(json.loads(payment.processor_body(), parse_float=Decimal)["amount"], Decimal("19.90"))

    def test_invalid_values(self):
        for invalid in ('"2.00"', "true", "0", "-0.01", "1.005", "NaN", "Infinity", "1e1000"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Payment.read('{"correlationId":"%s","amount":%s}' % (ID, invalid))

    def test_time_uses_microseconds_for_bounds(self):
        self.assertEqual(parse_time("1970-01-01T00:00:00.000001Z"), 1)
        self.assertEqual(parse_time("1969-12-31T23:59:59.999999+00:00"), -1)
        for invalid in ("2025-01-01", "2025-01-01T00:00:00", "2025-01-01T00:00:00-03:00"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_time(invalid)

    def test_summary_decimal_stays_json_number(self):
        self.assertEqual(make_json({"totalAmount": Decimal("0.30")}), '{"totalAmount":0.30}')
