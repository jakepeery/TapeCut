import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from batch import key
import tape_progress as tp
from tape_library import wanted


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.folder = Path(self.dir.name)
        self.path = str(self.folder / 'Tape 9.mpg')
        self.key = self.folder / 'review'
        patcher = patch('tape_progress.base', lambda path: self.key)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.dir.cleanup)

    def write(self, suffix, data):
        self.key.with_suffix(suffix).write_text(json.dumps(data))

    def test_progress_from_nothing_to_looks_done(self):
        sections = {key(self.path): [10.0, 60.0]}
        self.assertEqual(tp.progress(self.path, sections)[0], tp.NOT_STARTED)
        # The 2013 import: cuts at the section edges, plus a suggested scene that is not reviewed.
        rows = [dict(t=10.0, mode='Event', why='Manual', reviewed=True),
                dict(t=30.0, mode='Shot', why='Change'),
                dict(t=60.0, mode='Event', why='Manual', reviewed=True)]
        self.write('.json', rows)
        self.assertEqual(tp.progress(self.path, sections)[0], tp.IMPORTED)
        self.assertEqual(tp.label(tp.progress(self.path, sections)), '2013 cuts')
        # The owner adds a cut of their own.
        rows.append(dict(t=90.0, mode='Event', why='Manual', reviewed=True))
        self.write('.json', rows)
        self.assertEqual(tp.progress(self.path, sections)[0], tp.CUTS)
        # Titles: events are start, 10, 60 and 90 inside START/END 5..120.
        self.write('.trim.json', [5.0, 120.0])
        self.write('.metadata.json', {'start': {'event': {'Title': 'Arriving'}, 'shot': {}},
                                      '10.000000': {'event': {'Title': 'Swimming'}, 'shot': {}}})
        state = tp.progress(self.path, sections)
        self.assertEqual(state, (tp.TITLED, 2, 4))
        self.assertEqual(tp.label(state), 'Titled 2/4')
        self.write('.metadata.json', {a: {'event': {'Title': a}, 'shot': {}}
                                      for a in ('start', '10.000000', '60.000000', '90.000000')})
        self.assertEqual(tp.label(tp.progress(self.path, sections)), '✓  Looks done')

    def test_all_titled_without_start_end_is_not_done(self):
        self.write('.json', [dict(t=10.0, mode='Event', why='Manual', reviewed=True)])
        self.write('.metadata.json', {a: {'event': {'Title': 'x'}, 'shot': {}} for a in ('start', '10.000000')})
        self.assertEqual(tp.progress(self.path, {}), (tp.TITLED, 2, 2))

    def test_notes_round_trip_and_empty_notes_are_dropped(self):
        file = self.folder / 'notes.json'
        notes = tp.load_notes(file)
        tp.set_note(notes, self.path, plan='Later', note='  School plays, 2 hours. ')
        tp.set_note(notes, str(self.folder / 'Other.mpg'), note='')
        tp.save_notes(notes, file)
        again = tp.load_notes(file)
        self.assertEqual(again, {key(self.path): dict(plan='Later', note='School plays, 2 hours.')})
        tp.set_note(again, self.path, plan='', note='')
        self.assertEqual(again, {})
        with self.assertRaises(ValueError):
            tp.set_note(again, self.path, plan='Someday')
        file.write_text('{"x": {"plan": "Someday"}, "y": 3}')
        self.assertEqual(tp.load_notes(file), {})

    def test_library_filters(self):
        done, started, imported = (tp.DONE, 3, 3), (tp.TITLED, 1, 3), (tp.IMPORTED, None, None)
        self.assertTrue(wanted('To edit', imported, ''))
        self.assertFalse(wanted('To edit', imported, 'Later'))
        self.assertFalse(wanted('To edit', done, ''))
        self.assertTrue(wanted('Started', started, ''))
        self.assertFalse(wanted('Started', imported, ''))
        self.assertTrue(wanted('Plan: Upload whole', None, 'Upload whole'))
        self.assertFalse(wanted('Looks done', None, ''))


if __name__ == '__main__':
    unittest.main()
