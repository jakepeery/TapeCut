import unittest
from unittest.mock import Mock,patch
from engine import np
import app
import sensitive
import trim

class SensitiveTests(unittest.TestCase):
    def test_short_gap_and_low_contrast_change(self):
        f=np.tile([2.,80,30,6,0],(160,1))
        f[20:47]=[0,10,0,0,0]
        f[47,0]=17
        f[100,0]=23
        f[101:,1]=75
        new=sensitive.additions(f,np.full(160,-22.),[dict(t=20/8)])
        self.assertEqual({r['t']:r['why'] for r in new},{47/8:'Picture returns',100/8:'Quiet change'})
        self.assertTrue(all(sensitive.pending(r) for r in new))

    def test_motion_burst_requires_onset(self):
        f=np.tile([15.,85,70,8,-20],(120,1))
        f[50:54,0]=[43,55,59,45]
        f[54:,0]=26
        self.assertIn(('Motion burst',52/8),list(sensitive.overlooked(f)))
        f[:50,0]=40
        self.assertEqual(list(sensitive.overlooked(f)),[])
    def test_stop_after_pan(self):
        f=np.tile([24,90,45,10,10],(100,1)).astype(float)
        f[50:]=[5,130,65,6,-18]
        f[50,0]=65
        rows=sensitive.additions(f,np.full(100,-30),[])
        self.assertEqual([r['t'] for r in rows],[6.25])
        self.assertTrue(sensitive.pending(rows[0]))
        self.assertEqual(trim.cuts(rows,False,None),[])
        self.assertFalse(sensitive.additions(f,np.full(100,-30),rows))

    def test_stationary(self):
        self.assertEqual(sensitive.ranked(np.zeros((100,5)),np.full(100,-30)),[])

    def test_moved_or_dismissed(self):
        rows=[dict(t=10.1,detected_at=3,mode='Ignore',reviewed=True)]
        points=[(22,3),(21,12),(20,15),(19,16),(14,20)]
        self.assertEqual(sensitive.select(points,rows,17),[(20,15)])

    def test_pending_does_not_change_export(self):
        a=Mock(job=None,path='sample',source=[1,2],bounds=(0,50),metadata={})
        a.rows=[dict(t=15,mode='Event')]
        a.tuned.get.return_value=False
        before=trim.cuts(a.rows,False,a.bounds)
        a.run.side_effect=lambda fn,done,msg:done(fn())
        extra=[dict(t=4,mode='Ignore',extra_score=22,why='Priority')]
        with patch.object(app,'identity',return_value=a.source),patch.object(app,'save'),patch.object(sensitive,'check',return_value=extra):
            app.App.find_more(a)
        self.assertEqual(before,trim.cuts(a.rows,False,a.bounds))
        a.tree.selection.return_value=('0',)
        a.tree.focus.return_value='0'
        a.valid.return_value=True
        app.App.edit(a,None,.125)
        self.assertTrue(sensitive.pending(a.rows[0]))
        app.App.edit(a,'Shot')
        self.assertFalse(sensitive.pending(a.rows[0]))
        self.assertEqual(len(trim.cuts(a.rows,False,a.bounds)),2)
        self.assertEqual(trim.cuts(a.rows,True,a.bounds),before)
