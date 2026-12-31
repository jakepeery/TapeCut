import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import grouping as g
from engine import np,save

class GroupingTests(unittest.TestCase):
    def test_more_events_keeps_primary_and_close_candidates(self):
        rows=[dict(t=t,mode='Shot') for t in (5,18,20,50,70)]
        with patch('grouping.scores',return_value=np.array([.9,.7,.4,.28,.1])):
            chosen=g.possible_events(rows,None,dict(threshold=.45))
        self.assertEqual(chosen,{5,18,50})
        self.assertTrue(all(r['mode']=='Shot' for r in rows))
    def test_cluster(self):
        rows=[dict(t=t) for t in (5,12,21,45)]
        self.assertEqual(g.select_events(rows,np.array([.6,.9,.8,.7]),.5),[1,3])

    def test_one_transition_one_hit(self):
        s=dict(keep=[False,True,True,True],edges=[[100,115],[180]])
        rows=[dict(t=t,mode='Event') for t in (4,100,115,189)]
        self.assertEqual(g.evaluate(s,rows),([100,None],[115,189]))

    def test_keeps_original_reviews(self):
        with TemporaryDirectory() as d,patch('engine.CACHE',Path(d)):
            path=Path(d)/'test.mpg'
            path.touch()
            save(path,[dict(t=10,mode='Shot')])
            original=g.base(path).with_suffix('.json')
            before=original.read_bytes()
            save(path,[dict(t=10,mode='Event')],tuned=True)
            self.assertEqual(original.read_bytes(),before)
            self.assertEqual(g.review_rows(path,True)[0]['mode'],'Event')

    def test_preserves_shots(self):
        rows=[dict(t=5,mode='Event'),dict(t=90,mode='Ignore'),dict(t=130,mode='Shot')]
        with patch('grouping.scores',return_value=np.array([.1,.8,.1])):
            result=g.classify(rows,None,dict(threshold=.5))
        self.assertEqual([r['mode'] for r in result],['Shot','Event','Shot'])
        self.assertEqual(rows[1]['mode'],'Ignore')
        self.assertEqual(g.classify([],None,{}),[])

    def test_training(self):
        x=np.zeros((6,36))
        x[-2:,:]=1
        rows=[dict(t=30*i) for i in range(6)]
        s=dict(x=x,rows=rows,y=np.array([False]*4+[True]*2))
        m=g.fit([s])
        self.assertEqual(g.select_events(rows,g.scores(x,m),m['threshold']),[4,5])
