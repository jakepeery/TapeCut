from datetime import date
import unittest

import date_stamp as ds


class ParseTests(unittest.TestCase):
    def test_month_name_forms(self):
        # 'OCT.301994' is what text recognition read from Tape 18 at 40:51.
        for text in ('OCT.301994', 'OCT.30 1994', 'OCT 30,1994', 'Oct. 30 1994', 'OCTOBER 30 1994', '30.OCT.1994', '30 OCT 94'):
            self.assertEqual(ds.parse(text), date(1994, 10, 30), text)

    def test_numeric_forms(self):
        self.assertEqual(ds.parse('10/30/94'), date(1994, 10, 30))
        self.assertEqual(ds.parse('10.30.1994'), date(1994, 10, 30))
        self.assertEqual(ds.parse('1994.10.30'), date(1994, 10, 30))
        # Lookalike letters in a numeric stamp
        self.assertEqual(ds.parse('1O.3O.94'), date(1994, 10, 30))

    def test_not_dates(self):
        for text in ('', '2', '7:45 PM', 'SP', 'FEB 30 1994', '13/40/94', 'JAN 1 1950', 'OCT 30 1994 extra', 'REC 0:12:30'):
            self.assertIsNone(ds.parse(text), text)

    def test_find_joins_split_pieces(self):
        # Real readings from Tape 18 around 38:00
        self.assertEqual(ds.find(['OCT.30', '1994']), date(1994, 10, 30))
        self.assertEqual(ds.find(['16.500', 'OCT.30', '1994', '87TS']), date(1994, 10, 30))
        self.assertIsNone(ds.find(['TVS', 'SUPER']))

    def test_event_date_needs_agreement(self):
        a, b = date(1994, 10, 30), date(1994, 10, 31)
        self.assertEqual(ds.event_date([a, None, a, b]), a)
        self.assertIsNone(ds.event_date([a, None, b]))
        self.assertIsNone(ds.event_date([]))


if __name__ == '__main__':
    unittest.main()
