"""Virtual tapes: timing math, change detection and a real export across a seam."""
import csv
import os
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import tapes
from engine import ff


def write_capture(path, start, seconds):
    """A test-pattern MPEG with seeded noise sound, cut from one shared 60 s source.

    Two captures cut from overlapping windows repeat the same picture and sound,
    like a tape captured twice. FFmpeg writes through a pipe because it may not be
    allowed to create files itself (see docs/notes.md).
    """
    cmd = ff('-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=30:d=60',
             '-f', 'lavfi', '-i', 'anoisesrc=d=60:c=pink:a=0.3:r=48000:seed=7',
             '-ss', start, '-t', seconds, '-c:v', 'mpeg2video', '-g', 15, '-flags', '+ilme+ildct',
             '-vf', 'setfield=tff', '-c:a', 'mp2', '-ar', 48000, '-f', 'mpeg', 'pipe:1')
    path.write_bytes(subprocess.run(cmd, capture_output=True, check=True).stdout)


class TapeModelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.part1 = self.folder / 'Tape 9.mpg'
        self.part2 = self.folder / 'Tape 9.5.mpg'
        self.part1.write_bytes(b'one')
        self.part2.write_bytes(b'two')
        # Part 1 frames 0-780 (26 s), then part 2 from frame 120 (4 s) to 900 (30 s).
        self.tape = tapes.save(self.folder / 'Tape 9 joined.tapejoin', Fraction(30),
                               [(self.part1, 0, 780, 0.0), (self.part2, 120, 900, 12.5)])

    def test_timing(self):
        tape = self.tape
        self.assertEqual(tape.length, 52.0)
        self.assertEqual(tape.seams(), [26.0])
        piece, local = tape.locate(25.0)
        self.assertEqual((piece.path.name, local), ('Tape 9.mpg', 25.0))
        piece, local = tape.locate(27.0)
        self.assertEqual((piece.path.name, local), ('Tape 9.5.mpg', 5.0))
        spans = [(p.path.name, local, seconds, begin) for p, local, seconds, begin in tape.between(20, 30)]
        self.assertEqual(spans, [('Tape 9.mpg', 20.0, 6.0, 20.0), ('Tape 9.5.mpg', 4.0, 4.0, 26.0)])
        self.assertEqual(tape.pieces[1].audio_delay_ms, 12.5)

    def test_seek_input_opens_the_right_source(self):
        args = tapes.seek_input(self.tape.file, 30.0)
        self.assertEqual(args[:2], ['-ss', 8.0])
        self.assertEqual(Path(args[3]).name, 'Tape 9.5.mpg')
        self.assertEqual(tapes.seek_input('plain.mpg', -1), ['-ss', 0, '-i', 'plain.mpg'])

    def test_changed_source_reads_as_missing(self):
        from batch import identity
        before = identity(self.tape.file)
        self.part2.write_bytes(b'replaced capture')
        os.utime(self.part2, ns=(1, 1))
        with self.assertRaises(OSError) as caught:
            identity(self.tape.file)
        self.assertIn('Tape 9.5.mpg changed', str(caught.exception))
        self.assertEqual(len(before), 2)

    def test_moved_drive_finds_sources_beside_the_tape(self):
        data = self.tape.file.read_text().replace(str(self.folder.resolve()).replace('\\', '/'), 'Z:/Gone')
        moved = self.folder / 'Moved.tapejoin'
        moved.write_text(data)
        self.assertEqual(tapes.load(moved).pieces[0].path, self.folder / 'Tape 9.mpg')

    def test_invalid_and_existing_files(self):
        bad = self.folder / 'Bad.tapejoin'
        bad.write_text('{"format": "something else"}')
        with self.assertRaises(tapes.TapeError):
            tapes.load(bad)
        with self.assertRaises(FileExistsError):
            tapes.save(self.tape.file, 30, [(self.part1, 0, 10, 0)])
        with self.assertRaises(ValueError):
            tapes.save(self.folder / 'wrong.json', 30, [(self.part1, 0, 10, 0)])


class TapeExportTests(unittest.TestCase):
    """Real FFmpeg run: two overlapping captures, one event crossing the seam."""

    def test_export_copies_inside_pieces_and_encodes_across_the_seam(self):
        import engine
        from tape_join import probe, Join
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        write_capture(folder / 'Tape 9.mpg', 0, 30)
        write_capture(folder / 'Tape 9.5.mpg', 22, 30)
        with patch('engine.CACHE', folder / 'reviews'):
            a, b = probe(folder / 'Tape 9.mpg'), probe(folder / 'Tape 9.5.mpg')
            # Part 2 frame 120 (its 4 s) repeats part 1 frame 780 (its 26 s).
            tape = tapes.from_join(Join(a, b, 780, 120, None, 0.0), folder / 'Tape 9 joined.tapejoin')
            expected = (780 + b.frames - 120) / 30
            self.assertAlmostEqual(engine.duration(tape.file)[0], expected)
            engine.scan(tape.file, progress=lambda _: None)
            length, _ = engine.review(tape.file)
            self.assertAlmostEqual(length, expected)
            rows = [dict(t=10.0, mode='Event', why='test'), dict(t=40.0, mode='Event', why='test')]
            out = folder / 'out'
            out.mkdir()
            result = engine.export(tape.file, rows, out, True, (0.0, expected), None)
        with (result / 'index.csv').open(encoding='utf-8-sig') as file:
            index = list(csv.DictReader(file))
        self.assertEqual(len(index), 3)
        import av
        lengths = []
        for row in index:
            with av.open(str(result / row['file'])) as container:
                lengths.append(container.duration / 1e6)
        # The middle event crosses the seam and is encoded to the exact frame.
        self.assertAlmostEqual(lengths[1], 30.0, delta=.05)
        self.assertAlmostEqual(sum(lengths), expected, delta=1.0)
        self.assertFalse(list(result.glob('.piece*')))

    def test_mp4_capture_with_b_frames_exports(self):
        """MP4 captures (H.264 with B-frames, AAC) export like MPEG ones.

        The exporter once spooled through Matroska, which drops decode times, so
        writing the first B-frame failed with "Invalid argument".
        """
        import engine
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        source = folder / 'Camcorder.mp4'
        cmd = ff('-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=640x480:rate=30000/1001:d=30',
                 '-f', 'lavfi', '-i', 'anoisesrc=d=30:c=pink:a=0.3:r=48000:seed=7',
                 '-c:v', 'libx264', '-preset', 'veryfast', '-c:a', 'aac',
                 '-f', 'mp4', '-movflags', 'frag_keyframe+empty_moov', 'pipe:1')
        source.write_bytes(subprocess.run(cmd, capture_output=True, check=True).stdout)
        rows = [dict(t=10.0, mode='Event', why='test'), dict(t=20.0, mode='Event', why='test')]
        with patch('engine.CACHE', folder / 'reviews'):
            out = folder / 'out'
            out.mkdir()
            # A START between keyframes is what failed: x264 spaces them up to 250 frames apart.
            result = engine.export(source, rows, out, True, (2.5, 30.0), {})
        self.assertEqual(len(list(result.glob('*.mkv'))), 3)

    def test_cut_after_the_last_keyframe_still_exports_every_event(self):
        """One keyframe in the whole capture, as some MP4 devices nearly have.

        No copied clip can start at the cuts, so the export used to fail with
        "Incomplete export". The clips without a keyframe are now re-encoded.
        """
        import engine
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        source = folder / 'Device.mp4'
        cmd = ff('-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=25:d=12',
                 '-f', 'lavfi', '-i', 'anoisesrc=d=12:c=pink:a=0.3:r=48000:seed=7',
                 '-c:v', 'libx264', '-preset', 'veryfast', '-g', 1000, '-sc_threshold', 0, '-bf', 0, '-c:a', 'aac',
                 '-f', 'mp4', '-movflags', 'frag_keyframe+empty_moov', 'pipe:1')
        source.write_bytes(subprocess.run(cmd, capture_output=True, check=True).stdout)
        rows = [dict(t=4.0, mode='Event', why='test'), dict(t=9.0, mode='Event', why='test')]
        with patch('engine.CACHE', folder / 'reviews'):
            out = folder / 'out'
            out.mkdir()
            result = engine.export(source, rows, out, True, (0, 12.0), {})
        files = sorted(result.glob('*.mkv'))
        lengths = [engine.duration(f)[0] for f in files]
        self.assertEqual(len(files), 3)
        for got, want in zip(lengths, (4, 5, 3)):
            self.assertAlmostEqual(got, want, delta=.15)
        self.assertIn('Re-encoding that clip', (result / 'decoder.log').read_text())

    def test_in_app_writer_space_is_for_the_part_exported(self):
        import engine
        with patch('engine.duration', return_value=(100.0, True)):
            self.assertEqual(engine.copied_share('x.mpg', None, None), 1.0)
            self.assertAlmostEqual(engine.copied_share('x.mpg', 20, 30), .1)
            self.assertAlmostEqual(engine.copied_share('x.mpg', 90, None), .1)
        with patch('engine.duration', side_effect=ValueError('unreadable')):
            self.assertEqual(engine.copied_share('x.mpg', 20, 30), 1.0)

    def test_a_capture_that_never_opens_gives_an_error_instead_of_hanging(self):
        import engine
        def stuck(cmd, **options):
            raise subprocess.TimeoutExpired(cmd, options['timeout'])
        with patch('engine.sp.run', stuck):
            with self.assertRaisesRegex(ValueError, 'could not be read in 60 seconds'):
                engine.duration('Z:/Tape 1.mpg')

    def test_skipped_events_are_never_written(self):
        """Skip the first and middle events of an ordinary capture and a virtual tape."""
        import engine
        import metadata as md
        from tape_join import probe, Join
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        write_capture(folder / 'Tape 8.mpg', 0, 30)
        write_capture(folder / 'Tape 8.5.mpg', 22, 30)
        rows = [dict(t=6.0, mode='Event', why='test'), dict(t=12.0, mode='Event', why='test'),
                dict(t=18.0, mode='Event', why='test')]
        data = {'start': {'event': {'Title': 'Delete Me'}},
                md.key(6.0): {'event': {'Title': 'Party'}},
                md.key(12.0): {'event': {'Title': 'Blank', 'Skip': 'Yes'}},
                md.key(18.0): {'event': {'Title': 'Cake'}}}
        with patch('engine.CACHE', folder / 'reviews'):
            a, b = probe(folder / 'Tape 8.mpg'), probe(folder / 'Tape 8.5.mpg')
            tape = tapes.from_join(Join(a, b, 600, 60, None, 0.0), folder / 'Tape 8 joined.tapejoin')
            for source, end in ((folder / 'Tape 8.mpg', 30.0), (tape.file, 20.0 + 28.0)):
                out = folder / ('out ' + source.stem)
                out.mkdir()
                result = engine.export(source, rows, out, True, (0.0, end), data)
                videos = sorted(p.name for p in result.glob('*.mkv'))
                self.assertEqual(videos, [f'{source.stem}_Cake.mkv', f'{source.stem}_Party.mkv'])
                with (result / 'index.csv').open(encoding='utf-8-sig') as file:
                    index = list(csv.DictReader(file))
                self.assertEqual([float(row['requested_seconds']) for row in index], [6.0, 18.0])
                with (result / 'metadata.csv').open(encoding='utf-8-sig') as file:
                    titles = [row['Title'] for row in csv.DictReader(file)]
                self.assertEqual(titles, ['Party', 'Cake'])
                self.assertFalse(list(result.glob('.run*')) + list(result.glob('.piece*')))
                import av
                with av.open(str(result / f'{source.stem}_Party.mkv')) as container:
                    self.assertAlmostEqual(container.duration / 1e6, 6.0, delta=.6)


if __name__ == '__main__':
    unittest.main()
