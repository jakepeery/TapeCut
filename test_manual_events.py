import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import json
import manual_events as m
from engine import np
from batch import identity
import learn_events as learn
import mobileclip

class EventExamples(unittest.TestCase):
    def test_event_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            path=root/'Tape 20.5[1].mpg'
            path.touch()
            rows=[dict(t=t,mode=mode) for t,mode in enumerate(
                ('Event','Shot','Event','Ignore','Event','Shot','Event'))]
            file=m.save_example(path,identity(path),rows,(1,5),root)
            info=json.loads(file.read_text())
            self.assertEqual(info['edges'],[[2],[4]])
            self.assertEqual(info['group'],'Tape 20')
            m.save_example(path,identity(path),[],(1,5),root)
            self.assertEqual(m.include_examples({},root)[path.name]['edges'],[])
            path.write_bytes(b'changed')
            with self.assertRaises(ValueError):m.include_examples({},root)

    def test_parts(self):
        for name in ('Tape 18_1.mpg','Tape 18.5.mpg','Tape 18[1].mpg','Tape 018'):
            self.assertEqual(m.tape_id(name),'Tape 18')

    def test_contained_export(self):
        rows=[['preview','a',3,29,.96,.4],['full','a',3,226,.97,.5],
              ['unclear','b',0,130,.51,.1],['next','a',226,300,.86,.2]]
        self.assertEqual(m.matched_spans(rows),{'a':[(3,226),(226,300)]})
        self.assertEqual([r[-1] for r in rows],['Contained','Matched','Check','Matched'])

    def test_reference(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'Tape 4.mpg'
            p.touch()
            info=m.reference(p,[(30,80),(5,20),(80,100)])
            self.assertEqual(info['edges'],[[20,30],[80]])
            with self.assertRaises(ValueError):m.reference(p,[(5,30),(20,40)])

    def test_find_source(self):
        f=np.random.default_rng(9).normal(size=(100,108))
        f=mobileclip.normalize(f)
        result=m.align({'a':f,'b':f[::-1]},f[20:40])
        self.assertEqual(result[0],(1.0,'a',20))
        self.assertFalse(m.align({'a':f},f[:4]))

    def test_mask_gaps(self):
        rows=[dict(t=t) for t in (25,45,60,80)]
        s=dict(rows=rows,keep=np.ones(4,bool),x=np.ones((4,36)),y=np.array([1,0,0,0]))
        with patch.object(learn,'identity',return_value=[]),patch.object(learn,'scan'),patch.object(learn.grouping,'sample',return_value=s):
            data=learn.sample(dict(path='file',source=[],edges=[[25,60]],start=0,end=100))
            self.assertEqual([r['t'] for r in data['rows']],[25,60,80])
            self.assertEqual(data['keep'].tolist(),[True,False,True,True])

    def test_features(self):
        frames=np.tile([1.,0.],(8,1))
        rows=[dict(t=60)]
        t=60+mobileclip.OFFSETS
        self.assertTrue(np.allclose(mobileclip.distances(rows,t,frames),0))
        frames[4:]=[0,1]
        self.assertTrue(np.allclose(mobileclip.distances(rows,t,frames),4))


class ImportSectionsTests(unittest.TestCase):
    def test_sections_become_events_and_suggestions_become_scenes(self):
        suggested = [dict(t=4.0, mode='Event', why='Motion'), dict(t=10.4, mode='Event', why='Motion'),
                     dict(t=30.0, mode='Ignore', why='Motion')]
        rows = m.section_rows([[10.0, 20.0], [20.5, 40.0]], suggested)
        self.assertEqual([(r['t'], r['mode']) for r in rows],
                         [(4.0, 'Shot'), (10.0, 'Event'), (20.0, 'Event'), (30.0, 'Ignore'), (40.0, 'Event')])
        self.assertTrue(all(r['why'] == 'Manual' and r['reviewed'] for r in rows if r['mode'] == 'Event'))

    def test_import_skips_edited_and_changed_captures(self):
        import tempfile, json
        from unittest.mock import patch
        from engine import base, np
        from batch import identity
        with tempfile.TemporaryDirectory() as folder, patch('engine.CACHE', Path(folder) / 'reviews'):
            tapes = []
            for name in ('Tape 1.mpg', 'Tape 2.mpg', 'Tape 3.mpg'):
                path = Path(folder) / name
                path.write_bytes(name.encode())
                np.savez(base(path).with_suffix('.npz'), f=np.zeros((80, 5), 'f'), db=np.full(80, -80, 'f'))
                tapes.append(path)
            base(tapes[1]).with_suffix('.json').write_text('[]')
            manifest = {p.name: dict(path=str(p), source=identity(p), spans=[[1.0, 5.0]]) for p in tapes}
            manifest['Tape 3.mpg']['source'] = [0, 0]
            report = m.import_sections(manifest)
            self.assertEqual(report['Tape 1.mpg'], '2 events from 1 sections')
            self.assertIn('already edited', report['Tape 2.mpg'])
            self.assertIn('changed', report['Tape 3.mpg'])
            self.assertEqual(base(tapes[1]).with_suffix('.json').read_text(), '[]')
            rows = json.loads(base(tapes[0]).with_suffix('.json').read_text())
            self.assertEqual([r['t'] for r in rows if r['mode'] == 'Event'], [1.0, 5.0])
