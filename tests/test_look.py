import unittest
from pathlib import Path
from engine import np
import look


def unit(*v):
    v = np.array(v, np.float32)
    return v / np.linalg.norm(v)


class LookTests(unittest.TestCase):
    def setUp(self):
        # Outside (0-100 s), inside (100-200 s), back outside (200-300 s), then a new place.
        t = np.arange(0, 400, 2, dtype=np.float32)
        places = [unit(1, 0, 0), unit(0, 1, 0), unit(1, .05, 0), unit(0, 0, 1)]
        scene = np.stack([places[min(3, int(x // 100))] for x in t])
        red, blue = np.zeros(128, np.float32), np.zeros(128, np.float32)
        red[3], blue[90] = 1, 1
        # Person 7 wears red until 300 s, then blue (a different day).
        torso_t = np.array([90, 110, 290, 310], np.float32)
        self.look = dict(t=t, scene=scene, torso_t=torso_t, torso_group=np.array([7, 7, 7, 7], np.int32),
                         torso_hist=np.stack([red, red, red, blue]))

    def test_returning_place_and_clothes(self):
        rows = [dict(t=100.0), dict(t=200.0), dict(t=300.0)]
        f = dict(zip(look.NAMES, look.features(rows, self.look).T))
        # Going back outside at 200 s: the place after it was seen before.
        self.assertGreater(f['after_seen_before'][1], .99)
        # Going inside at 100 s: the place left comes back later.
        self.assertGreater(f['before_seen_after'][0], .99)
        # The new place at 300 s was never seen, and nothing before it returns.
        self.assertLess(f['place_returns'][2], .1)
        self.assertGreater(f['place_change'][2], .9)
        # Same red clothes across 100 s; red then blue across 300 s.
        self.assertEqual(f['clothes_match'][0], 1.0)
        self.assertEqual(f['clothes_differ'][2], 1.0)

    def test_no_scan_gives_zeros(self):
        self.assertFalse(look.features([dict(t=5.0)], None).any())

    def test_torso_box(self):
        self.assertEqual(look.torso_box((100, 100, 40, 50), 720, 540), (84, 165, 156, 250))
        self.assertIsNone(look.torso_box((100, 500, 40, 50), 720, 540))  # face at the bottom edge

    def test_suggestions_use_the_look_model_only_with_a_look_scan(self):
        import json, tempfile
        from pathlib import Path
        from unittest.mock import patch
        import engine, grouping
        f = np.tile([3., 110, 38, 8, 2], (800, 1))
        f[400, 0] = 90  # one strong change at 50 s
        db = np.full(800, -30.)
        with tempfile.TemporaryDirectory() as d, patch('engine.CACHE', Path(d)):
            rows = engine.suggest(f, db)
            width = grouping.features(f, db, rows).shape[1]
            # Standard says no event; Look says every cut is an event.
            Path(d, 'expanded-Standard.json').write_text(json.dumps(dict(weights=[0]*width, bias=-5, threshold=.5)))
            Path(d, 'expanded-Look.json').write_text(json.dumps(
                dict(weights=[0]*(width+len(look.NAMES)), bias=5, threshold=.5)))
            modes = lambda saved: {r['mode'] for r in engine.suggested_events(f, db, 'tape.mpg')
                                   if r['t'] in {x['t'] for x in rows}}
            with patch('look.load', lambda path: None):
                self.assertNotIn('Event', modes(None))
            with patch('look.load', lambda path: self.look):
                self.assertIn('Event', modes(self.look))


class ScanAndTimeTests(unittest.TestCase):
    def test_reports_the_device_used_and_logs_one_line(self):
        import tempfile
        from unittest.mock import MagicMock, patch
        import mobileclip
        net = MagicMock()
        net.get_providers.return_value = ['CPUExecutionProvider']
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(mobileclip, 'session', return_value=net), \
                patch.object(look.face_finder, 'load', return_value=None), \
                patch.object(look, 'scan') as scan:
            log = Path(folder) / 'ai-timings.log'
            result = look.scan_and_time('Tape 3.mpg', 100.0, log=log)
            line = log.read_text(encoding='utf8')
        self.assertEqual(scan.call_args.kwargs['net'], net)
        self.assertEqual(result['device'], 'CPU')
        self.assertTrue(result['faces_scanned'])
        self.assertIn('look scan  Tape 3.mpg', line)
        self.assertIn('CPU  with face scan', line)


if __name__ == '__main__':
    unittest.main()
