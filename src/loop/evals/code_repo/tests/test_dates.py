import datetime as dt
import unittest

from shoplist.dates import parse_due

WEDNESDAY = dt.date(2026, 12, 9)
FRIDAY = dt.date(2026, 12, 11)


class Due(unittest.TestCase):
    def test_none(self):
        self.assertIsNone(parse_due("milk\neggs", WEDNESDAY))

    def test_iso_date(self):
        self.assertEqual(parse_due("due: 2026-12-24\nmilk", WEDNESDAY), dt.date(2026, 12, 24))

    def test_tomorrow(self):
        self.assertEqual(parse_due("Due: tomorrow", WEDNESDAY), dt.date(2026, 12, 10))

    def test_weekday_ahead(self):
        self.assertEqual(parse_due("due: friday", WEDNESDAY), FRIDAY)

    def test_same_weekday_means_next_week(self):
        self.assertEqual(parse_due("due: friday", FRIDAY), dt.date(2026, 12, 18))

    def test_nonsense(self):
        self.assertIsNone(parse_due("due: someday", WEDNESDAY))


if __name__ == "__main__":
    unittest.main()
