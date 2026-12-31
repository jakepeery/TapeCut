import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import carry_edits
import metadata as md
import tapes
from engine import base


class CarryEditsTests(unittest.TestCase):
    """Part 1 keeps 0-90 s of Tape 7; part 2 keeps 30-60 s of Tape 7.5, playing at 90-120 s."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.enterContext(patch('engine.CACHE', self.folder / 'reviews'))
        self.a = self.folder / 'Tape 7.mpg'
        self.b = self.folder / 'Tape 7.5.mpg'
        self.a.write_bytes(b'a')
        self.b.write_bytes(b'bb')
        self.write(self.a, '.json', [dict(t=10.0, mode='Event', why='Manual'),
                                     dict(t=20.0, mode='Shot', why='Motion'),
                                     dict(t=95.0, mode='Event', why='Manual')])
        self.write(self.a, '.trim.json', [1.0, 89.0])
        self.write(self.a, '.metadata.json', {
            'start': {'event': {'Title': 'Opening'}},
            md.key(10): {'event': {'Title': 'Party'}},
            'highlights': [[12.0, 15.0, 'Cake'], [88.0, 93.0, 'Edge']]})
        self.write(self.b, '.json', [dict(t=5.0, mode='Event', why='Manual'),
                                     dict(t=40.0, mode='Event', why='Manual')])
        self.write(self.b, '.trim.json', [2.0, 55.0])
        self.write(self.b, '.metadata.json', {
            'start': {'event': {'Title': 'Pool'}},
            md.key(40): {'event': {'Title': 'Swim'}},
            'highlights': [[41.0, 44.0, 'Cake']]})
        self.tape = tapes.save(self.folder / 'Tape 7 joined.tapejoin', 30,
                               [(self.a, 0, 2700, 0.0), (self.b, 900, 1800, 0.0)])
        self.originals = {f: f.read_bytes() for f in (self.folder / 'reviews').iterdir()}

    def write(self, source, suffix, data):
        base(source).with_suffix(suffix).write_text(json.dumps(data), encoding='utf8')

    def read(self, suffix):
        return json.loads(base(self.tape.file).with_suffix(suffix).read_text(encoding='utf8'))

    def test_cuts_metadata_highlights_and_trim_move_to_tape_time(self):
        note = carry_edits.carry(self.tape.file, carry_edits.for_tape(self.tape))
        self.assertIn('carried over', note)
        rows = self.read('.json')
        # 95 s on Tape 7 and 5 s on Tape 7.5 were in the removed overlap.
        self.assertEqual([(r['t'], r['mode']) for r in rows],
                         [(10.0, 'Event'), (20.0, 'Shot'), (90.0, 'Event'), (100.0, 'Event')])
        data = self.read('.metadata.json')
        self.assertEqual(data['start'], {'event': {'Title': 'Opening'}})
        self.assertEqual(data[md.key(10)]['event']['Title'], 'Party')
        # Tape 7.5's first event began in the overlap, so it now begins at the join point.
        self.assertEqual(data[md.key(90)]['event']['Title'], 'Pool')
        self.assertEqual(data[md.key(100)]['event']['Title'], 'Swim')
        self.assertEqual([h[2] for h in data['highlights']], ['Cake', 'Edge', 'Cake (2)'])
        edge = data['highlights'][1]
        self.assertEqual(edge[0], 88.0)
        self.assertAlmostEqual(edge[1], 90.0, places=3)
        self.assertEqual(data['highlights'][2][:2], [101.0, 104.0])
        self.assertEqual(self.read('.trim.json'), [1.0, 115.0])

    def test_matching_details_at_the_join_stay_one_event(self):
        self.write(self.b, '.metadata.json', {'start': {'event': {'Title': 'Party'}}})
        carry_edits.carry(self.tape.file, carry_edits.for_tape(self.tape))
        self.assertNotIn(90.0, [r['t'] for r in self.read('.json')])
        self.assertNotIn(md.key(90), self.read('.metadata.json'))

    def test_never_replaces_or_changes_existing_files(self):
        carry_edits.carry(self.tape.file, carry_edits.for_tape(self.tape))
        first = self.read('.json')
        self.write(self.a, '.json', [dict(t=30.0, mode='Event', why='Manual')])
        self.assertEqual(carry_edits.carry(self.tape.file, carry_edits.for_tape(self.tape)), '')
        self.assertEqual(self.read('.json'), first)
        for f, content in self.originals.items():
            if f.name.startswith(base(self.b).name):
                self.assertEqual(f.read_bytes(), content)

    def test_nothing_written_without_edits(self):
        for f in (self.folder / 'reviews').iterdir():
            f.unlink()
        self.assertEqual(carry_edits.carry(self.tape.file, carry_edits.for_tape(self.tape)), '')
        self.assertFalse(base(self.tape.file).with_suffix('.json').exists())

    def test_edits_on_an_identical_copy_are_used(self):
        # The edits were made on a copy of Tape 7 in another folder (VHS 2 on D: and F:).
        other = self.folder / 'elsewhere'
        other.mkdir()
        copy = other / 'Tape 7.mpg'
        copy.write_bytes(b'a')
        for suffix in ('.json', '.trim.json', '.metadata.json'):
            base(self.a).with_suffix(suffix).rename(base(copy).with_suffix(suffix))
        parts = carry_edits.with_twins(carry_edits.for_tape(self.tape), [self.a, copy, self.b])
        self.assertEqual(parts[0].path, copy)
        self.assertEqual(parts[1].path, self.b)
        carry_edits.carry(self.tape.file, parts)
        self.assertEqual(self.read('.metadata.json')[md.key(10)]['event']['Title'], 'Party')
        # A different size is a different capture, not a copy.
        copy.write_bytes(b'aa')
        self.assertEqual(carry_edits.with_twins(carry_edits.for_tape(self.tape), [copy])[0].path, self.a)

    def test_a_problem_never_blocks_the_join(self):
        with patch('carry_edits.carry', side_effect=ValueError('bad file')):
            note = carry_edits.carry_safely(self.tape.file, [])
        self.assertIn('could not be carried over', note)


if __name__ == '__main__':
    unittest.main()
