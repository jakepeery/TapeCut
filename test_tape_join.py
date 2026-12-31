from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

import tape_join
from unittest.mock import patch

from tape_join import (Capture, Join, HZ, encode, frame_shift, match_audio, match_edges, np, pair,
                       overlap_runs, prepare,
                       render, verify, samples)
from batch import identity


class FakeProcess:
    def __init__(self,lines,code):
        self.stderr=iter(lines)
        self.code=code
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def wait(self):return self.code
    def poll(self):return self.code
    def kill(self):pass


class JoinTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a = Path(temp.name)/'Tape 3.mpg'
        self.b = self.a.with_name('Tape 3.5.mpg')
        self.a.touch()
        self.b.touch()
        def capture(path):
            return Capture(path,tuple(identity(path)),Fraction(30),900,(720,480,1),'top first')
        self.join = Join(capture(self.a),capture(self.b),600,300,9.976)
        self.rng = np.random.default_rng(74)

    def test_sibling_and_order(self):
        self.assertEqual(pair([self.b]),(self.a,self.b))
        self.assertEqual(pair([self.a,self.b]),pair([self.b,self.a]))
        self.a.with_suffix('.mpeg').touch()
        with self.assertRaises(ValueError):pair([self.b])

    def test_pairs_beyond_point_five(self):
        first = self.a.with_name('Tape 46.5.mpg')
        second = self.a.with_name('Tape 46.6.mpg')
        first.touch()
        second.touch()
        self.assertEqual(pair([second]), (first, second))
        self.assertEqual(pair([first]), (first, second))
        self.assertEqual(pair([second, first]), (first, second))
        # Any two captures chosen together are allowed, in name order.
        self.assertEqual(pair([second, self.a]), (self.a, second))
        with self.assertRaises(ValueError):
            pair([first, first])

    def test_later_capture_with_underscore_number(self):
        later = self.a.with_name('Tape 3_1.mpg')
        later.touch()
        self.b.unlink()
        self.assertEqual(pair([later]), (self.a, later))
        self.assertEqual(pair([self.a]), (self.a, later))

    def test_join_accepted_by_eye_skips_the_final_seam_check(self):
        from types import SimpleNamespace
        from contextlib import nullcontext
        from dataclasses import replace
        stream = SimpleNamespace(metadata={})
        video = SimpleNamespace(duration=40e6, streams=SimpleNamespace(audio=[stream], video=[stream]))
        with patch('tape_join.encode', return_value=(0, '')), \
                patch('tape_join.av.open', return_value=nullcontext(video)), \
                patch('tape_join.shutil.disk_usage', return_value=SimpleNamespace(free=10**12)), \
                patch('tape_join.verify', side_effect=ValueError('frames differ')) as check:
            with self.assertRaisesRegex(ValueError, 'frames differ'):
                render(self.join, self.a.with_name('strict.mkv'))
            accepted = replace(self.join, accepted_by_eye=True)
            self.assertTrue(accepted.adjusted(600, 300, 0.0).accepted_by_eye)
            render(accepted, self.a.with_name('by eye.mkv'))
        self.assertEqual(check.call_count, 1)

    def test_detect_offset_either_direction(self):
        a = self.rng.normal(0,300,14*HZ).astype('f')
        self.assertAlmostEqual(match_audio(a,a[12345:])[0],12345/HZ)
        self.assertAlmostEqual(match_audio(a[12345:],a)[0],-12345/HZ)

    def test_silence_unrelated_and_too_short(self):
        a,b = self.rng.normal(0,300,(2,12*HZ))
        for x,y in [(a,b),(a,a[-2*HZ:]),(a*0,b*0)]:
            with self.assertRaises(ValueError):match_audio(x,y)

    def test_short_overlap_retry_keeps_correct_source_time(self):
        x,y=self.rng.normal(0,300,(2,80*HZ)).astype('f')
        y[:9*HZ]=x[-9*HZ:]
        with patch('tape_join.match_audio',side_effect=[ValueError(),ValueError(),
                   match_audio(x[-24*HZ:],y[:24*HZ])]):
            self.assertEqual(match_edges(x,y),(71,0,9))

    def test_encoder_uses_preopened_handle(self):
        test=self
        class Encoder(FakeProcess):
            def __init__(self,cmd,stdout,stderr,creationflags=0):
                test.assertEqual(cmd[-3:],['-fd','1','fd:'])
                test.assertTrue(stdout.seekable())
                test.assertNotIn(stdout.name,cmd)
                super().__init__([b'test encoder error\n'],1)
        with patch('tape_join.subprocess.Popen',Encoder):
            with self.assertRaisesRegex(ValueError,'test encoder error'):
                render(self.join,self.a.with_suffix('.mkv'),5)

    def test_encode_reports_progress_and_keeps_errors(self):
        lines=[b'frame=10\n',b'out_time_us=2500000\n',b'progress=continue\n',
               b'[matroska @ 0x1] something odd\n',b'out_time_us=5000000\n',b'progress=end\n']
        seen=[]
        handles=[]
        with patch('tape_join.subprocess.Popen',lambda *a,**k:FakeProcess(lines,0)):
            code,errors=encode(['ffmpeg'],None,10.0,seen.append,handles.append)
        self.assertEqual(code,0)
        self.assertEqual(seen,['Saving 25%','Saving 50%'])
        self.assertEqual(errors,'[matroska @ 0x1] something odd')
        self.assertEqual(len(handles),1)

    def test_frame_offset_and_flat_leader(self):
        x = self.rng.normal(100,30,(60,12,16))
        self.assertEqual(frame_shift(x,np.roll(x,-3,axis=0)),3)
        self.assertIsNone(frame_shift(x*0,x*0))
        still = np.repeat(x[:1],60,axis=0)
        self.assertIsNone(frame_shift(still,still))

    def test_refuse_bad_timing_and_changed_source(self):
        self.join.validate()
        self.assertAlmostEqual(self.join.mismatch,.024)
        with self.assertRaises(ValueError):replace(self.join,audio_offset=9.94).validate()
        with self.assertRaises(FileExistsError):render(self.join,self.a)
        self.b.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.join.validate()

    def test_keep_video_clock_when_sampling(self):
        with patch('tape_join.read',return_value=bytes(16)) as read:
            samples(self.a,0,4)
            args=read.call_args.args[0]
            self.assertIn('0:v:0',args)
            self.assertIn('0:a:0',args)

    def test_verify_rejects_post_join_delay_and_frame_skip(self):
        ref = self.rng.normal(100,30,(240,8,10))
        audio = self.rng.normal(0,300,8*HZ)
        def audit(frames,wave):
            with patch('tape_join.pictures',side_effect=[ref,frames]), \
                 patch('tape_join.samples',side_effect=[audio,wave]):
                return verify(self.join,'out.mkv',5)
        self.assertEqual(audit(ref,audio),(0,0))
        bad=audio.copy()
        bad[4*HZ:]=np.roll(bad[4*HZ:],192)
        with self.assertRaisesRegex(ValueError,'-24.000 ms'):audit(ref,bad)
        frames=ref.copy()
        frames[120:]=np.roll(frames[120:],1,axis=0)
        with self.assertRaisesRegex(ValueError,'video'):audit(frames,audio)

    def test_large_delay_requires_explicit_review(self):
        proposed=replace(self.join,audio_offset=10.063917)
        with self.assertRaisesRegex(ValueError,'Manual review'):proposed.validate()
        self.assertAlmostEqual(proposed.sound_delay,63.917)
        manual=proposed.adjusted(601,301,63.917)
        self.assertEqual(manual.offset,proposed.offset)
        self.assertEqual(round(manual.sound_delay*48),3068)
        self.assertIsNone(proposed.delay_ms)
        for delay in (251,-251,float('nan')):
            with self.assertRaises(ValueError):proposed.adjusted(600,300,delay)

    def test_unmatched_requires_explicit_points_and_audio(self):
        unmatched=replace(self.join,audio_offset=None)
        with self.assertRaises(ValueError):unmatched.validate()
        self.assertEqual(unmatched.adjusted(601,302,-5).sound_delay,-5)
        for out_frame,in_frame in ((0,0),(901,5),(20,-1),(20,900)):
            with self.assertRaises(ValueError):unmatched.adjusted(out_frame,in_frame,0)


class OverlapSearchTests(unittest.TestCase):
    """The picture-fingerprint fallback used when the edge sound search fails."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        part1 = Path(temp.name) / 'Tape 5.mpg'
        part2 = Path(temp.name) / 'Tape 5.5.mpg'
        part1.touch()
        part2.touch()
        # Part 1 is 2 hours long and part 2 is 20 minutes long, both at 30 fps.
        self.part1 = Capture(part1, tuple(identity(part1)), Fraction(30), 7200 * 30, (720, 480, 1), 'top first')
        self.part2 = Capture(part2, tuple(identity(part2)), Fraction(30), 1200 * 30, (720, 480, 1), 'top first')
        probe = patch('tape_join.probe', side_effect=[self.part1, self.part2])
        probe.start()
        self.addCleanup(probe.stop)

    def test_runs_keep_only_continuations_latest_first(self):
        found = [
            (6480, 0, 700, 600),    # part 2 starts at 1:48:00 in part 1: a continuation
            (6900, 60, 40, 30),     # a later stretch of the same continuation
            (100, 50, 30, 25),      # a repeated title card near the start: not a continuation
        ]
        with patch('visual.index', side_effect=lambda frames: frames), \
             patch('visual.matches', return_value=found):
            runs = overlap_runs(self.part1, self.part2, fingerprints=lambda path: path)
        self.assertEqual(runs, [(6480, 0, 700), (6900, 60, 40)])

    def test_edge_success_skips_the_picture_search(self):
        expected = object()
        with patch('tape_join.propose', return_value=expected), \
             patch('tape_join.overlap_runs') as search:
            self.assertEqual(prepare('a', 'b'), (expected, None))
        search.assert_not_called()

    def test_falls_back_to_the_next_run_that_verifies(self):
        expected = object()
        runs = [(6900, 60, 40), (6480, 0, 700)]
        with patch('tape_join.propose', side_effect=ValueError('No reliable audio overlap.')), \
             patch('tape_join.overlap_runs', return_value=runs), \
             patch('tape_join.propose_from_run', side_effect=[ValueError('too quiet'), expected]) as check:
            self.assertEqual(prepare('a', 'b'), (expected, None))
        self.assertEqual(check.call_args.args[2], (6480, 0, 700))

    def test_unverified_pictures_start_manual_review_inside_the_match(self):
        with patch('tape_join.propose', side_effect=ValueError('No reliable audio overlap.')), \
             patch('tape_join.overlap_runs', return_value=[(6900, 60, 40)]), \
             patch('tape_join.propose_from_run', side_effect=ValueError('too quiet')):
            join, reason = prepare('a', 'b')
        self.assertEqual((join.out_frame, join.in_frame), (6920 * 30, 80 * 30))
        self.assertIn('1:55:00', reason)
        self.assertIn('too quiet', reason)

    def test_sound_drift_falls_back_to_lining_up_pictures(self):
        # Tape 42: frames match 25 frames away from where the sound matches.
        def shift(x, y, limit):
            self.assertEqual(limit, tape_join.PICTURE_SEARCH)
            return 25
        with patch('tape_join.propose', side_effect=ValueError('No reliable audio overlap.')), \
             patch('tape_join.overlap_runs', return_value=[(6546, 1, 600)]), \
             patch('tape_join.propose_from_run', side_effect=ValueError('No stable picture match')), \
             patch('tape_join.pictures', return_value=None), \
             patch('tape_join.frame_shift', side_effect=shift):
            join, reason = prepare('a', 'b')
        self.assertEqual(join.in_frame, 301 * 30)
        self.assertEqual(join.out_frame - join.in_frame, 6545 * 30 + 25)
        self.assertEqual(join.delay_ms, 0.0)
        self.assertIn('pictures match exactly', reason)

    def test_picture_search_needs_agreeing_places(self):
        with patch('tape_join.pictures', return_value=None), \
             patch('tape_join.frame_shift', side_effect=[25, 3, None]):
            with self.assertRaises(ValueError):
                tape_join.picture_join(self.part1, self.part2, (6546, 1, 600))

    def test_no_pictures_found_keeps_the_original_reason(self):
        with patch('tape_join.propose', side_effect=ValueError('No reliable audio overlap.')), \
             patch('tape_join.overlap_runs', return_value=[]):
            join, reason = prepare('a', 'b')
        self.assertEqual((join.out_frame, join.in_frame), (self.part1.frames, 0))
        self.assertIn('No reliable audio overlap.', reason)
        self.assertIn('anywhere in part 1', reason)


class AnotherSpotTests(unittest.TestCase):
    """Try another spot moves both points 30 s earlier, wrapping to the latest point."""

    def window(self, out_s, in_s):
        import tkinter as tk
        from types import SimpleNamespace
        from join_ui import JoinWindow
        from trim_ui import stamp
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        class Rate(Fraction):
            """Like PyAV's frame rate: no round()."""
            def __round__(self, ndigits=None):
                raise TypeError('no __round__')
        left = SimpleNamespace(rate=Rate(30), frames=7200 * 30)
        right = SimpleNamespace(rate=Rate(30), frames=800 * 30)
        values = [tk.StringVar(root, stamp(out_s)), tk.StringVar(root, stamp(in_s)), tk.StringVar(root, '+0.000')]
        shown = []
        fake = SimpleNamespace(original=SimpleNamespace(left=left, right=right), values=values,
                               preview=lambda: shown.append([v.get() for v in values[:2]]),
                               message=lambda text, error=False: shown.append(text))
        fake.positions = lambda: JoinWindow.positions(fake)
        return fake, shown

    def test_steps_earlier_then_wraps_to_the_latest_point(self):
        from join_ui import JoinWindow
        fake, shown = self.window(6900, 300)
        JoinWindow.another_spot(fake)
        self.assertEqual(shown[-1], ['01:54:30.000', '00:04:30.000'])
        fake, shown = self.window(6620, 20)
        JoinWindow.another_spot(fake)
        # Latest point: part 1 ends at 7200 s, 2 s of margin.
        self.assertEqual(shown[-1], ['01:59:57.967', '00:09:57.967'])
