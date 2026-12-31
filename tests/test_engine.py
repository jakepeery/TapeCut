import unittest
from unittest.mock import patch
from engine import suggest, np, export, Path, tempfile
from app import order,stamp

class Tests(unittest.TestCase):
    def setUp(self):
        self.f=np.tile([2.,100.,40.,10.,0.],(120,1))
        self.db=np.full(120,-32.)

    def test_steady(self):
        self.assertEqual(suggest(self.f,self.db),[])

    def test_fresh_events_only_preserves_existing_edits(self):
        import engine
        # No event model at all, not even the starter one, so suggestions pass through as given.
        with tempfile.TemporaryDirectory() as tmp,patch('engine.CACHE',Path(tmp)),patch('engine.ROOT',Path(tmp)):
            p=Path(tmp)/'Tape.mpg'
            p.touch()
            np.savez(engine.base(p).with_suffix('.npz'),length=15,f=self.f,db=self.db)
            rows=[dict(t=i,mode=m,why='Test') for i,m in [(4,'Shot'),(7,'Event'),(10,'Ignore')]]
            # The 15 s test tape is all slivers; this test is about keeping edits.
            with patch('engine.suggest',return_value=rows),patch('transitions.recover',return_value=[]),\
                 patch('transitions.merge_short_events',lambda rows,bounds:rows):
                self.assertEqual(engine.review(p,events_only=True)[1],[rows[1]])
                self.assertEqual(engine.review(p)[1],rows)
                engine.save(p,rows)
                cleared=engine.review(p,events_only=True)[1]
                self.assertEqual([r['mode'] for r in cleared],['Ignore','Event','Ignore'])
                rows[0]['manual_scene']=True
                engine.save(p,rows)
                self.assertEqual(engine.review(p,events_only=True)[1],rows)

    def test_starter_model_is_used_until_the_owner_trains_one(self):
        import engine
        with tempfile.TemporaryDirectory() as tmp,patch('engine.CACHE',Path(tmp)):
            self.assertEqual(engine.event_model('expanded-Standard.json'),engine.ROOT/'models'/'expanded-Standard.json')
            self.assertTrue(engine.event_model('expanded-Standard.json').is_file())
            Path(tmp,'expanded-Standard.json').write_text('{}')
            self.assertEqual(engine.event_model('expanded-Standard.json'),Path(tmp)/'expanded-Standard.json')

    def test_motion(self):
        self.f[:,0]=26
        self.f[40,0]=47
        self.assertEqual(suggest(self.f,self.db),[])

    def test_dropout(self):
        self.f[32:72]=0
        self.assertEqual([r['t'] for r in suggest(self.f,self.db)],[4,9])

    def test_event(self):
        self.f[48,0]=90
        self.f[48:,1]+=80
        self.db[48:]=-48
        self.assertEqual(suggest(self.f,self.db)[0]['mode'],'Event')

    def test_order(self):
        names=['VHS 2.mpg','VHS 2.5.mpg','VHS 10.mpg']
        self.assertEqual(sorted(reversed(names),key=order),names)
        self.assertEqual(stamp(3601.125),'01:00:01.125')

    def test_grouping(self):
        def segment(cmd,cwd,stderr):
            lines=[]
            for i in range(len(cmd[cmd.index('-segment_times')+1].split(','))+1):
                name=f'part{i:05}.mkv'
                (cwd/name).touch()
                lines.append(f'{name},{i},{i+1}\n')
            (cwd/'segments.csv').write_text(''.join(lines))
            return type('Result',(),{'returncode':0})
        with tempfile.TemporaryDirectory() as tmp, patch('engine.sp.run',segment):
            p=Path(tmp)/'VHS 2.5.mpg'
            p.touch()
            rows=[dict(t=i+1,mode=m,why='Test') for i,m in enumerate(['Shot','Ignore','Event'])]
            out=export(p,rows,tmp)
            self.assertTrue((out/'VHS 2.5_Event 001_Shot 002.mkv').exists())
            self.assertTrue((out/'VHS 2.5_Event 002.mkv').exists())
            self.assertFalse(any(p.is_dir() for p in out.iterdir()))
            self.assertEqual(len(list(out.rglob('*.mkv'))),3)
            self.assertEqual(len(list(export(p,rows,out,True).rglob('*.mkv'))),2)

    def test_exact_duplicates(self):
        from engine import duplicates
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'more').mkdir()
            a=root/'first.MPG'
            b=root/'more'/'second.mpeg'
            for file in (a,b,root/'other.txt'): file.write_bytes(b'1234')
            (root/'different.mpg').write_bytes(b'4321')
            groups,errors=duplicates(folder,lambda _:None)
            self.assertEqual(errors,[])
            self.assertEqual(len(groups),1)
            self.assertEqual(set(groups[0][1]),{str(a),str(b)})
            self.assertEqual(a.read_bytes(),b.read_bytes())

if __name__=='__main__': unittest.main()
