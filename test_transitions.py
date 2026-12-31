import unittest
from unittest.mock import Mock
from app import App
from transitions import candidates, locate, merge, np

class TransitionTests(unittest.TestCase):
    def test_fast_then_still(self):
        f=np.tile([3,120,40,11,0.],(64,1))
        f[14:26,0]=32
        f[26,0]=72
        f[26:,4]=75
        self.assertIn(26/8,candidates(f))
        f[:,4]=0
        self.assertFalse(candidates(f))

    def test_pan_into_cut(self):
        rng=np.random.default_rng(123)
        img=rng.integers(0,256,(72,96,3),dtype=np.uint8)
        clip=np.array([np.roll(img,i*2,axis=1) for i in range(36)])
        times=[i/30 for i in range(len(clip))]
        self.assertIsNone(locate(clip,times,.6))
        # Stable new scene after the last moving frame.
        clip[18:]=rng.integers(0,256,img.shape,dtype=np.uint8)
        self.assertEqual(locate(clip,times,.6),.6)

    def test_saved_marker_and_adjustments(self):
        marker={'t':42.55,'mode':'Ignore','why':'Manual'}
        self.assertEqual(merge([marker],[42.53]),[marker])
        rows=merge([],[42.53])
        rows[0].update(t=47,mode='Shot')
        self.assertEqual(merge(rows,[42.53]),rows)

class BulkTests(unittest.TestCase):
    def test_disjoint_selection(self):
        app=Mock(job=None)
        app.tree.selection.return_value=('1','3')
        app.tree.focus.return_value='3'
        app.rows=[dict(t=i,mode='Shot') for i in range(5)]
        App.edit(app,None,.125)
        app.persist.assert_not_called()
        for mode in ('Event','Ignore','Shot'):
            App.edit(app,mode)
            self.assertEqual([r['mode'] for r in app.rows],['Shot',mode,'Shot',mode,'Shot'])
        self.assertEqual(app.persist.call_count,3)
        self.assertEqual([r['t'] for r in app.rows],list(range(5)))


class MergeShortEventsTests(unittest.TestCase):
    def rows(self, *times, **extra):
        return [dict(t=t, mode='Event', why='Scene change', **extra) for t in times]

    def modes(self, rows):
        return [(r['t'], r['mode']) for r in rows]

    def test_a_short_event_in_the_middle_merges_into_the_one_before(self):
        from transitions import merge_short_events
        result = merge_short_events(self.rows(100, 400, 420, 900), (0, 1000))
        self.assertEqual(self.modes(result), [(100, 'Event'), (400, 'Ignore'), (420, 'Event'), (900, 'Event')])
        self.assertEqual(result[1]['merged'], 'Short event')

    def test_slivers_at_start_and_end_merge_but_short_real_events_stay(self):
        from transitions import merge_short_events
        result = merge_short_events(self.rows(5, 300, 995), (0, 1000))
        self.assertEqual(self.modes(result), [(5, 'Ignore'), (300, 'Event'), (995, 'Ignore')])
        result = merge_short_events(self.rows(20, 300, 980), (0, 1000))
        self.assertEqual(self.modes(result), [(20, 'Event'), (300, 'Event'), (980, 'Event')])

    def test_reviewed_and_manual_cuts_are_kept(self):
        from transitions import merge_short_events
        rows = self.rows(100, 400, reviewed=True) + [dict(t=410, mode='Event', why='Manual')]
        result = merge_short_events(rows + self.rows(900), (0, 1000))
        self.assertEqual([r['mode'] for r in result], ['Event'] * 4)

    def test_a_run_of_slivers_becomes_one_event(self):
        from transitions import merge_short_events
        result = merge_short_events(self.rows(100, 400, 410, 420, 430, 900), (0, 1000))
        self.assertEqual([r['t'] for r in result if r['mode'] == 'Event'], [100, 430, 900])

    def test_rows_outside_the_trim_and_scenes_are_left_alone(self):
        from transitions import merge_short_events
        rows = self.rows(2, 500) + [dict(t=505, mode='Shot', why='Scene change')]
        result = merge_short_events(rows, (10, 1000))
        self.assertEqual(self.modes(result), [(2, 'Event'), (500, 'Event'), (505, 'Shot')])
