import json,tempfile,unittest
from pathlib import Path
from engine import np
import metadata_ai as ai

def unit(*values):
    v=np.array(values,dtype=np.float32)
    return v/np.linalg.norm(v)

class LearnedTitleTests(unittest.TestCase):
    def test_titles_the_owner_gave_similar_events_come_first(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            np.savez(folder/('one'+ai.VECTORS),anchors=np.array(['10.000000','50.000000','90.000000']),
                     vectors=np.stack([unit(1,0,0),unit(0,1,0),unit(0,0,1)]))
            (folder/'one.metadata.json').write_text(json.dumps({
                '10.000000':{'event':{'Title':'Christmas Morning','Categories':'Holidays'},'shot':{}},
                '50.000000':{'event':{'Title':'Tee Ball'},'shot':{}},
                '90.000000':{'event':{},'shot':{}}}))
            np.savez(folder/('two'+ai.VECTORS),anchors=np.array(['start']),vectors=unit(1,.1,0)[None])
            (folder/'two.metadata.json').write_text(json.dumps({
                'start':{'event':{'Title':'christmas  morning'},'shot':{}}}))
            examples=ai.learned_examples(folder)
            self.assertEqual(sorted(examples[1]),['Christmas Morning','Tee Ball','christmas  morning'])
            # Titles that differ only in case and spaces count as one vote; the closest spelling wins.
            self.assertEqual(ai.learned_choices(unit(1,0,0),examples),[('Christmas Morning','Holidays')])
            # The same tape's own events can be left out, and unlike pictures give nothing.
            self.assertEqual(ai.learned_choices(unit(1,0,0),examples,skip_key='one'),[('christmas  morning','')])
            self.assertEqual(ai.learned_choices(unit(0,0,1),examples),[])

    def test_saved_vectors_merge_with_earlier_ones(self):
        with tempfile.TemporaryDirectory() as d:
            key=Path(d)/'tape'
            from unittest.mock import patch
            with patch('metadata_ai.base',lambda path:key):
                ai.save_vectors('tape.mpg',{'start':unit(1,0)})
                ai.save_vectors('tape.mpg',{'20.000000':unit(0,1)})
            with np.load(key.with_suffix(ai.VECTORS)) as z:
                self.assertEqual(z['anchors'].tolist(),['20.000000','start'])


class DateVoteTests(unittest.TestCase):
    """Events from about the same calendar day in other years help pick a title."""

    def examples(self):
        vectors = np.stack([unit(1, 0, 0), unit(.75, .66, 0)])
        return vectors, ['Tee Ball', 'Christmas Morning'], ['Sports', 'Holidays'], ['a', 'b'], ['06/10/93', '12/25/91']

    def test_reading_dates(self):
        self.assertEqual(ai.day_of_year('01/03/95'), 3)
        self.assertIsNone(ai.day_of_year(''))
        self.assertIsNone(ai.day_of_year('13/40/95'))
        self.assertTrue(ai.near_in_year(ai.day_of_year('12/30/94'), ai.day_of_year('01/01/95')))
        self.assertFalse(ai.near_in_year(ai.day_of_year('12/20/94'), ai.day_of_year('12/25/94')))

    def test_an_event_from_the_same_day_another_year_counts_at_a_lower_bar(self):
        examples = self.examples()
        vector = unit(1, 0, 0)
        # Christmas Morning looks only 0.75 alike: too little on pictures alone.
        self.assertEqual(ai.learned_choices(vector, examples[:4]), [('Tee Ball', 'Sports')])
        found = ai.learned_choices(vector, examples[:4], date='12/24/94', dates=examples[4])
        self.assertEqual([t for t, _ in found], ['Tee Ball', 'Christmas Morning'])

    def test_no_date_changes_nothing(self):
        examples = self.examples()
        self.assertEqual(ai.learned_choices(unit(1, 0, 0), examples[:4], date='', dates=examples[4]),
                         [('Tee Ball', 'Sports')])


if __name__=='__main__':unittest.main()
