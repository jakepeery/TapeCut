"""A fresh install starts with no LocalAppData/TapeCut folder.

Version 0.2.0 failed silently there: adding a tape did nothing, because saving the
library made reviews/ without its missing parent folder, and the installed app
has no console to show the error.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import TestCase, main

import batch

HERE = Path(__file__).resolve().parents[1] / 'src'


class FreshInstallTests(TestCase):
    def test_installed_app_creates_its_data_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, LOCALAPPDATA=folder)
            code = 'import sys; sys.frozen = True; import engine; print(engine.CACHE)'
            out = subprocess.run([sys.executable, '-c', code], cwd=HERE, env=env,
                                 capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(Path(out), Path(folder) / 'TapeCut' / 'reviews')
            self.assertTrue(Path(out).is_dir())

    def test_queue_saves_into_missing_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'tape.mpg'
            source.write_bytes(b'capture')
            queue = batch.Batch(Path(folder) / 'TapeCut' / 'reviews' / 'queue.json')
            queue.approve(source, [dict(t=1, mode='Event')], False, True, batch.identity(source))
            self.assertTrue((Path(folder) / 'TapeCut' / 'reviews' / 'queue.json').is_file())


if __name__ == '__main__':
    main()
