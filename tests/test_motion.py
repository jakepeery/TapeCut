import unittest
from unittest.mock import patch
import motion
from motion import np

class MotionTests(unittest.TestCase):
    def setUp(self):
        self.rng=np.random.default_rng(80)
        self.frames=np.stack([np.roll(self.picture(),i*2,axis=1) for i in range(180)])

    def picture(self):
        if not hasattr(self,'scene'):
            self.scene=self.rng.integers(15,240,(72,96),dtype=np.uint8)
        return self.scene

    def test_continuous_pan(self):
        self.assertTrue(motion.continuous(motion.evidence(self.frames,90)))

    def test_cut_during_pan(self):
        self.frames[90:]=255-self.frames[90:]
        self.assertFalse(motion.continuous(motion.evidence(self.frames,90)))

    def test_incomplete_or_blank(self):
        self.assertIsNone(motion.evidence(self.frames,3))
        self.assertIsNone(motion.evidence(np.zeros_like(self.frames),90))
        self.assertFalse(motion.continuous(None))

    def test_preserve_review_and_gaps(self):
        original=dict(t=90,why='Scene change',mode='Event')
        for r in [dict(original,reviewed=True),dict(original,why='Manual'),dict(original,why='Signal gap')]:
            self.assertEqual(motion.flagged([r],{90}),[r])
        for mode in ('Event','Shot'):
            flagged=motion.flagged([dict(original,mode=mode)],{90})[0]
            self.assertEqual(flagged['mode'],mode)
            self.assertEqual(flagged['why'],'Possible motion')
        self.assertEqual(original['why'],'Scene change')
        self.assertEqual(original['mode'],'Event')

    def test_cache_and_failed_decode(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d, patch('motion.base',return_value=Path(d)/'cache'):
            rows=[dict(t=90,why='Scene change',mode='Event')]
            with patch('motion.decode',side_effect=OSError()):
                self.assertEqual(motion.check('file',rows),(set(),[90]))
            with patch('motion.decode',return_value=(self.frames,90)) as decoder:
                self.assertEqual(motion.check('file',rows),({90},[]))
                self.assertEqual(motion.check('file',rows),({90},[]))
                self.assertEqual(decoder.call_count,1)
