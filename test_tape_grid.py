"""Tests for the whole-tape picture grid: picture times, layout and the cache."""
import tempfile
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch

import tape_grid


class TileTimesTests(TestCase):
    def test_each_event_starts_with_a_picture_after_its_cut(self):
        groups = tape_grid.tile_times([{'start': 0, 'end': 22}, {'start': 22, 'end': 31}], 5)
        self.assertEqual(groups[0], [0.5, 5.0, 10.0, 15.0, 20.0])
        self.assertEqual(groups[1], [22.5, 25.0, 30.0])

    def test_a_grid_time_too_close_to_the_start_picture_is_left_out(self):
        self.assertEqual(tape_grid.tile_times([{'start': 9, 'end': 16}], 5), [[9.5, 15.0]])

    def test_moving_a_cut_keeps_most_picture_times(self):
        before = tape_grid.tile_times([{'start': 0, 'end': 100}], 5)[0]
        after = tape_grid.tile_times([{'start': 0, 'end': 41}, {'start': 41, 'end': 100}], 5)
        new = set(after[0] + after[1]) - set(before)
        self.assertEqual(new, {41.5})

    def test_long_tapes_space_pictures_out(self):
        self.assertEqual(tape_grid.step_for(600), 5)
        self.assertEqual(tape_grid.step_for(7200), 8)


class LayoutTests(TestCase):
    def test_pictures_wrap_and_each_event_starts_a_new_row(self):
        headings, tiles, height = tape_grid.layout([[1, 2, 3], [4]], 2)
        rows = sorted({y for _, _, _, y in tiles})
        self.assertEqual(len(rows), 3)
        self.assertEqual([t for _, t, _, y in tiles if y == rows[2]], [4])
        self.assertLess(headings[1][1], rows[2])
        self.assertGreater(height, rows[2] + tape_grid.TILE_HEIGHT)


class CacheTests(TestCase):
    def test_pictures_survive_a_save_and_are_dropped_when_the_capture_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'tape.grid.npz'
            with patch.object(tape_grid, 'cache_file', return_value=file):
                tape_grid.save('tape', ('a', 1), {0.5: b'one', 5.0: b'second'})
                self.assertEqual(tape_grid.load('tape', ('a', 1)), {0.5: b'one', 5.0: b'second'})
                self.assertEqual(tape_grid.load('tape', ('a', 2)), {})
                self.assertFalse(file.with_name(file.name + '.tmp').exists())


if __name__ == '__main__':
    main()
