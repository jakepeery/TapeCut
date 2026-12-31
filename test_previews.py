"""Preview copies: a real small copy is made, used by the player and removed again."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
from engine import ff, np
import player
import previews


class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        cls.source = cls.folder / 'Phone.mp4'
        # 720 lines, so it counts as likely to be slow. FFmpeg writes to a pipe:
        # it may not create files on the owner's PC.
        cmd = ff('-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=30:d=8',
                 '-f', 'lavfi', '-i', 'anoisesrc=d=8:c=pink:a=0.3:r=48000:seed=7',
                 '-c:v', 'libx264', '-preset', 'veryfast', '-g', 240, '-c:a', 'aac',
                 '-f', 'mp4', '-movflags', 'frag_keyframe+empty_moov', 'pipe:1')
        cls.source.write_bytes(subprocess.run(cmd, capture_output=True, check=True).stdout)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        patcher = patch('engine.CACHE', Path(cache.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_copy_is_made_played_instead_of_the_original_and_removed(self):
        source = str(self.source)
        self.assertTrue(previews.likely_slow(source))
        original, _ = player.decode_file(source, 2, 5)
        lines = []
        self.assertEqual(previews.make(source, lines.append), 'preview copy made')
        self.assertIn('Making a preview copy of Phone.mp4', lines[-1])
        self.assertTrue(previews.has(source))
        self.assertFalse(previews.likely_slow(source))
        self.assertEqual(previews.make(source), 'it already had a preview copy')
        self.assertEqual(previews.playable(source), previews.file_for(source))
        self.assertEqual(previews.seek_input(source, 3)[-1], previews.file_for(source))
        # The player now reads the copy: the same pictures at the same times.
        copy, sound = player.decode_file(source, 2, 5)
        self.assertEqual(len(copy), len(original))
        self.assertTrue(sound)
        a = np.frombuffer(original, np.uint8).astype(np.int16).reshape(-1, player.STRIDE)
        b = np.frombuffer(copy, np.uint8).astype(np.int16).reshape(-1, player.STRIDE)
        same_time = np.abs(a[10:60] - b[10:60]).mean()
        one_frame_off = np.abs(a[10:60] - b[11:61]).mean()
        self.assertLess(same_time, one_frame_off)
        self.assertLess(same_time, 12)
        self.assertEqual(previews.remove(source), 1)
        self.assertFalse(previews.has(source))
        self.assertTrue(self.source.is_file())

    def test_a_stopped_copy_leaves_nothing_behind(self):
        source = str(self.source)
        self.assertEqual(previews.make(source, cancelled=lambda: True), 'stopped')
        self.assertFalse(previews.has(source))
        self.assertFalse(list(engine.CACHE.glob('*.part')))

    def test_vhs_captures_are_never_probed_or_suggested(self):
        tape = self.folder / 'Tape 1.mpg'
        tape.write_bytes(b'x')
        with patch('previews.picture_height', side_effect=AssertionError('should not look')):
            self.assertFalse(previews.likely_slow(str(tape)))

    def test_a_capture_is_suggested_once_and_never_after_dont_suggest(self):
        source = str(self.source)
        other = self.folder / 'Other.mp4'
        other.write_bytes(b'x')
        self.assertTrue(previews.may_suggest(source))
        previews.remember_asked([source])
        self.assertFalse(previews.may_suggest(source))
        self.assertTrue(previews.may_suggest(str(other)))
        previews.remember_asked([], never=True)
        self.assertFalse(previews.may_suggest(str(other)))
        self.assertFalse(previews.may_suggest(str(self.folder / 'missing.mp4')))


if __name__ == '__main__':
    unittest.main()
