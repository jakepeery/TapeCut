"""Lets the tests import the program (src/) and the hand-run tools (tools/).

Run them from the repository folder: py -3.12 -m unittest discover -s tests -t .
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ('tools', 'src'):
    sys.path.insert(0, str(ROOT / folder))
