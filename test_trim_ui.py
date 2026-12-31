import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from engine import base, np
from trim_ui import TapeOverview


class TapeOverviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.enterContext(patch('engine.CACHE', folder / 'reviews'))
        self.tape = folder / 'Tape 9.mpg'
        self.tape.write_bytes(b'x')
        # 100 s at 8 samples a second: 20 s of blue no-signal screen, then picture.
        f = np.zeros((800, 5), 'f')
        f[:160] = (0, 60, 2, 1, 120)
        f[160:] = (5, 110, 40, 12, 0)
        np.savez(base(self.tape).with_suffix('.npz'), f=f, db=np.full(800, -20, 'f'))
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.looks, self.moves = [], []
        self.strip = TapeOverview(self.root, self.tape, 100.0, self.looks.append,
                                  lambda i, t, done: self.moves.append((i, round(t), done)))
        self.addCleanup(self.strip.close)
        self.strip.set_markers(20.0, 90.0)

    def colour_at(self, t):
        x = self.strip.x(t)
        line = next(i for i in self.strip.canvas.find_overlapping(x, 30, x, 30)
                    if self.strip.canvas.type(i) == 'line' and not self.strip.canvas.gettags(i))
        return self.strip.canvas.itemcget(line, 'fill')

    def test_blank_and_picture_are_coloured(self):
        self.assertEqual(self.colour_at(5), TapeOverview.COLOURS['blue'])
        self.assertEqual(self.colour_at(60), TapeOverview.COLOURS['picture'])

    def test_dragging_looks_and_moves_markers(self):
        with patch.object(self.strip, 'show_frame'):
            at = lambda t: SimpleNamespace(x=self.strip.x(t))
            self.strip.press(at(50))
            self.strip.release(at(55))
            self.assertEqual([round(t) for t in self.looks], [55])
            self.strip.press(at(20))          # on the START marker
            self.strip.drag(at(25))
            self.strip.release(at(26))
        self.assertEqual(self.moves[-1], (0, 26, True))
        self.assertTrue(all(i == 0 for i, _, _ in self.moves))


if __name__ == '__main__':
    unittest.main()
