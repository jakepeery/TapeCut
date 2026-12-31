"""date_reader logic with made-up readings, so the tests need no models or video."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import date_reader as dr


class SampleTimeTests(unittest.TestCase):
    def test_reads_after_each_start_then_every_step(self):
        event = dict(start=100.0, end=140.0, shots=[dict(start=120.0)])
        self.assertEqual(dr.sample_times(event), [100.5, 102.0, 105.0, 110.0, 120.0, 120.5, 122.0, 125.0, 130.0])

    def test_long_events_keep_the_starts(self):
        event = dict(start=0.0, end=3600.0, shots=[dict(start=1800.0)])
        times = dr.sample_times(event)
        self.assertLessEqual(len(times), dr.LIMIT)
        for t in (0.5, 2.0, 5.0, 1800.5, 1802.0, 1805.0):
            self.assertIn(t, times)


class SuggestionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = patch.object(dr, 'cache_file', lambda path: Path(tmp.name) / 'tape.dates.json')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_agreeing_frames_give_the_event_date(self):
        event = dict(start=0.0, end=30.0, shots=[])
        readings = {'0.5': '1992-06-21', '2.0': '1992-06-21', '5.0': '', '10.0': '1992-06-21', '20.0': '1992-07-04'}
        found = dr.summarize(event, readings)
        self.assertEqual(found, dict(date='06/21/92', votes=3, samples=5, first=0.5))

    def test_unread_times_and_lone_readings(self):
        event = dict(start=0.0, end=30.0, shots=[])
        self.assertEqual(dr.summarize(event, {})['samples'], 0)
        self.assertEqual(dr.summarize(event, {'0.5': '1992-06-21'})['date'], '')

    def test_suggest_reads_only_new_times(self):
        events = [dict(start=0.0, end=12.0, shots=[])]
        read = []

        class Reader:
            def __call__(self, image, use_cls=False):
                return [[None, 'JUN.21 1992', 0.99]], None

        def frame(path, t):
            read.append(t)
            return object()

        with patch.object(dr, 'reader', Reader), patch.object(dr, 'frame', frame):
            first = dr.suggest('tape', events)
            self.assertEqual(first[f'{0.0:.6f}-{12.0:.6f}']['date'], '06/21/92')
            self.assertEqual(read, [0.5, 2.0, 5.0, 10.0])
            # A second run finds everything cached and reads nothing.
            dr.suggest('tape', events)
            self.assertEqual(len(read), 4)


class NearbyDateTests(unittest.TestCase):
    def test_nearest_stamped_events_on_each_side(self):
        events = [dict(start=float(i * 10), end=float(i * 10 + 10)) for i in range(5)]
        results = {dr.md.span_id(events[0]): dict(date='06/21/92'), dr.md.span_id(events[3]): dict(date='06/23/92')}
        self.assertEqual(dr.nearby_dates(events, results, 1), ('06/21/92', '06/23/92'))
        self.assertEqual(dr.nearby_dates(events, results, 4), ('06/23/92', ''))
        self.assertEqual(dr.nearby_dates(events, {}, 2), ('', ''))


if __name__ == '__main__':
    unittest.main()
