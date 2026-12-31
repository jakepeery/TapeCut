import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch
import trim,batch
from engine import np,ff,sp,scan,review,duration,export
from trim_ui import parse

class TrimTests(unittest.TestCase):
    def setUp(self):
        self.f=np.tile([3.,110,38,8,2],(160,1))
        self.db=np.full(160,-80.)
        self.blue=[0,22,0,0,190]
        self.dark=[0,10,0,0,0]

    def test_keep_internal(self):
        self.f[40:90]=self.blue
        self.assertEqual(trim.detect(self.f,self.db,20),(0,20))
        self.f[:16]=self.blue
        self.f[-32:-16]=self.blue
        self.f[-16:]=self.dark
        self.assertEqual(trim.detect(self.f,self.db,20),(2,16))

    def test_blue_screen_with_vcr_display_is_trimmed(self):
        # "VCR Rewind" text on the blue screen adds a little contrast (VHS 4).
        self.f[-40:] = [0, 33, 10.5, 1.7, 146]
        self.assertEqual(trim.detect(self.f, self.db, 20), (0, 15))

    def test_long_flat_tail_is_trimmed_even_with_a_click_or_hiss(self):
        tail = trim.FLAT_TAIL_SECONDS * 8
        f = np.vstack([self.f, np.tile(self.dark, (tail, 1))])
        db = np.concatenate([self.db, np.full(tail, -30.)])  # hiss
        db[-1] = -20  # a click at the very end
        length = len(f) / 8
        self.assertEqual(trim.detect(f, db, length), (0, 20))

    def test_short_dark_tail_without_blue_is_kept(self):
        # A quiet dark scene at the end may be real footage.
        self.f[-80:] = self.dark
        self.assertEqual(trim.detect(self.f, self.db, 20), (0, 20))

    def test_flicker_inside_the_leading_blank_is_skipped(self):
        flicker = [0, 30, 9, 0, 0]
        self.f[:16] = self.dark
        self.f[16] = flicker
        self.f[17:33] = self.dark
        self.f[33:57] = self.blue
        self.assertEqual(trim.detect(self.f, self.db, 20), (57 / 8, 20))

    def test_a_second_of_picture_is_where_the_tape_begins(self):
        self.f[:16] = self.blue
        self.f[24:40] = self.blue  # picture at samples 16-23 is kept
        self.assertEqual(trim.detect(self.f, self.db, 20), (2, 20))

    def test_all_blank(self):
        self.f[:]=self.blue
        self.assertEqual(trim.detect(self.f,self.db,20),(0,20))

    def test_manual(self):
        self.assertEqual(parse('1:02:03.125'),3723.125)
        with self.assertRaises(ValueError):trim.validate((9,8))
        rows=[dict(t=t,mode='Shot') for t in (1,3,4,6,9)]
        self.assertEqual(trim.cuts(rows,False,(3,6)),[rows[2]])

    def test_end_rounded_past_the_length_is_kept_at_the_end(self):
        with tempfile.TemporaryDirectory() as d,patch('trim.base',lambda path:Path(d)/'tape'):
            np.savez(Path(d)/'tape.npz',f=self.f,db=self.db)
            Path(d,'tape.trim.json').write_text('[9.666, 20.0005]')
            with patch('trim.refine',lambda path,t,start:t):
                self.assertEqual(trim.load('tape.mpg',20)[0],(9.666,20))
                Path(d,'tape.trim.json').write_text('[9.666, 20.5]')
                with self.assertRaises(ValueError):trim.load('tape.mpg',20)

    def test_export(self):
        with tempfile.TemporaryDirectory() as d,patch('engine.CACHE',Path(d)):
            src=Path(d)/'example.mpg'
            spec='color=blue:size=320x240:rate=25:d=2[b];testsrc2=size=320x240:rate=25:d=5[t];[b][t]concat=n=2:v=1:a=0, tpad=stop_duration=2:color=blue'
            Path(src).write_bytes(sp.run(ff('-v','error','-f','lavfi','-i',spec,'-c:v','mpeg2video','-g',1,
                                          '-f','mpeg','pipe:1'),capture_output=True,check=True).stdout)
            scan(src,lambda msg:None)
            length,rows=review(src)
            bounds,auto=trim.load(src,length)
            self.assertAlmostEqual(bounds[0],2,delta=.1)
            self.assertAlmostEqual(bounds[1],7,delta=.1)
            trim.save(src,(2.5,6.5))
            self.assertEqual(trim.load(src,length)[0],(2.5,6.5))
            out=export(src,[],d,False,bounds)
            self.assertAlmostEqual(duration(next(out.rglob('*.mkv')))[0],5,delta=.12)
            q=batch.Batch(Path(d)/'jobs.json')
            q.approve(src,[dict(t=t,mode='Event',why='Manual') for t in (1,4,8)],False,True,batch.identity(src),bounds)
            q=batch.Batch(q.file)
            item=q.ready()[0]
            self.assertEqual(len(item['cuts']),1)
            self.assertEqual(q.process(item,d),'Done')
            durations=[duration(p)[0] for p in sorted(Path(item['note']).rglob('*.mkv'))]
            self.assertEqual(len(durations),2)
            for a,b in zip(durations,[2,3]):self.assertAlmostEqual(a,b,delta=.12)
