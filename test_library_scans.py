"""AI scans started from the Tape library, with made-up scans so no models or video are needed."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
from engine import np
import library_scans as scans


class LibraryScanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        for module in (scans, scans.face_finder, scans.date_reader, scans.look):
            patcher = patch.object(module, 'base', lambda path: self.cache / Path(path).stem)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.tape = 'Tape 9.mpg'

    def scanned(self, length=120.0):
        np.savez(self.cache / 'Tape 9.npz', length=length)

    def test_a_tape_must_be_scanned_for_events_first(self):
        with self.assertRaisesRegex(ValueError, 'Scan the tape for events first'):
            scans.run(self.tape, scans.FACES)

    def test_label_lists_the_scans_a_tape_has(self):
        self.assertEqual(scans.label(self.tape), '')
        (self.cache / 'Tape 9.dates.json').write_text('{}')
        (self.cache / 'Tape 9.faces.npz').write_bytes(b'')
        self.assertEqual(scans.label(self.tape), 'Faces · Dates')

    def test_faces_are_found_once_and_reported(self):
        self.scanned()
        found = dict(t=np.array([4, 6, 8], np.float32), group=np.array([0, 0, 0]))
        lines = []

        def scan(path, length, progress, cancelled):
            progress(60, length)
            return found

        events = [dict(start=0, end=120)]
        with patch.object(scans.face_finder, 'scan', scan), patch.object(scans, 'events_of', lambda *_: events):
            self.assertEqual(scans.run(self.tape, scans.FACES, lines.append), '3 faces found, 1 person in events')
        self.assertEqual(lines, ['Finding faces in Tape 9.mpg   50%'])
        with patch.object(scans.face_finder, 'load', lambda path: found):
            self.assertEqual(scans.run(self.tape, scans.FACES), 'faces were already found')

    def test_a_stopped_scan_says_so(self):
        self.scanned()
        with patch.object(scans.face_finder, 'scan', lambda *args: None):
            self.assertEqual(scans.run(self.tape, scans.FACES, cancelled=lambda: True), 'stopped')

    def test_dates_count_the_events_that_got_one(self):
        self.scanned()
        events = [dict(start=0, end=60), dict(start=60, end=120)]
        results = {'a': dict(date='12/25/94'), 'b': dict(date='')}
        with patch.object(scans, 'events_of', lambda *_: events), \
                patch.object(scans.date_reader, 'suggest', lambda *args: results):
            self.assertEqual(scans.run(self.tape, scans.DATES), 'dates read for 1 of 2 events')


if __name__ == '__main__':
    unittest.main()
