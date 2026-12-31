import unittest
from visual import np,index,matches

def normalize(x):
    return x/np.linalg.norm(x,axis=1,keepdims=True)

class VisualTests(unittest.TestCase):
    def setUp(self):
        self.rng=np.random.default_rng(217)
        self.frames=self.rng.normal(size=(300,108)).astype('f')

    def test_offset_and_noise(self):
        x=self.frames
        y=x[43:175]+self.rng.normal(0,.15,(132,108))
        self.assertEqual(matches(index(normalize(x)),index(normalize(y)))[0][:3],(43,0,132))

    def test_unrelated(self):
        a,b=np.split(normalize(self.frames),2)
        self.assertEqual(matches(index(a),index(b)),[])

    def test_static_and_blank(self):
        for x in (np.zeros_like(self.frames),np.tile(self.frames[0],(300,1))):
            self.assertFalse(matches(index(x),index(x)))

    def test_two_sections(self):
        x=normalize(self.frames)
        y=np.concatenate([x[80:120],x[180:240]])
        self.assertEqual({m[:3] for m in matches(index(x),index(y))},{(80,0,40),(180,40,60)})

    def test_only_aligned_edges(self):
        from visual import edge_errors
        self.assertEqual(edge_errors(81,1,77,80,[79,161]),(-1,1))
        self.assertEqual(edge_errors(81,8,33,80,[79,161]),('',''))
