"""Find faces and read date stamps for every tape in a folder, for overnight runs.

Usage:

    py -3.12 tools/local_ai_batch.py "D:/Captures" [report.md]

In tape-number order, two passes:
  1. face_finder.scan for every tape, unless its faces are already cached, then
     look.scan (places and clothes, for event suggestions), unless cached
  2. date_reader.suggest for the events of each tape's cached scan (tapes
     that were never scanned for events are skipped for dates)
Captures that are pieces of a .tapejoin in the same folder are skipped; the
joined tape covers them. Work already cached is not repeated, so the run can be
stopped and started again. Writes a Markdown report as it goes.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))  # the program's modules
from datetime import datetime
from pathlib import Path
import re
import sys
import time
import traceback

import date_reader
import engine
import face_finder
import look
import grouping
import tapes

SUFFIXES = {*tapes.CAPTURE_SUFFIXES, tapes.SUFFIX}


def tape_number(path):
    """Sort key: 'Tape 5.5' -> (0, 5.5, name); names without numbers go last."""
    match = re.search(r'(\d+(?:\.\d+)?)', path.stem)
    return (0, float(match[1]), path.stem) if match else (1, 0.0, path.stem)


def tapes_in(folder):
    files = [p for p in Path(folder).iterdir() if p.suffix.lower() in SUFFIXES]
    pieces = set()
    for tape in (p for p in files if tapes.is_tape(p)):
        try:
            pieces.update(Path(piece.path).resolve() for piece in tapes.load(tape).pieces)
        except (OSError, ValueError):
            pass
    return sorted((p for p in files if p.resolve() not in pieces), key=tape_number)


def events_for(path, length):
    """Events from the tape's cached scan, or None if it was never scanned."""
    try:
        rows = grouping.review(str(path))[1]
    except Exception:
        return None
    starts = sorted({0.0, *(r['t'] for r in rows if r['mode'] == 'Event')})
    return [dict(start=a, end=b, shots=[]) for a, b in zip(starts, starts[1:] + [length])]


def people_summary(paths):
    """Markdown lines: for each named person, the tapes they are named or suggested on.

    Counts are faces. A "?" marks a suggestion from matching, not a name the
    user gave on that tape. Suggestions far from the named tapes in time are
    the least reliable (children grow, relatives look alike).
    """
    found = {}
    for path in paths:
        faces = face_finder.load(str(path))
        if faces is None:
            continue
        named = face_finder.names_for(str(path))
        guesses = {g: name for g, (name, _) in face_finder.suggest_names(str(path), faces).items() if g not in named}
        counts = {}
        for groups, mark in ((named, ''), (guesses, '?')):
            for g, name in groups.items():
                key = (name, mark)
                counts[key] = counts.get(key, 0) + int((faces['group'] == g).sum())
        for (name, mark), count in counts.items():
            found.setdefault(name, []).append((count, f'{path.stem} ({count}{mark})'))
    lines = ['', '## People across tapes', '', 'Faces per tape. "?" means suggested, not yet confirmed.', '']
    for name in sorted(found):
        tapes = [label for _, label in sorted(found[name], reverse=True)]
        lines.append(f'- **{name}** ({len(tapes)} tapes): ' + ', '.join(tapes))
    return lines


def run(folder, report):
    """Two passes: faces for every tape first (faster), then dates, so a night's run
    gives faces everywhere even if the dates do not finish."""
    paths = tapes_in(folder)
    rows = {p: dict(faces='', look='', people='', suggested='', dated='', dates='') for p in paths}
    net = []  # One MobileCLIP session for every look scan.

    def write():
        lines = [f'# Local AI pass over {folder} (started {began:%Y-%m-%d %H:%M}, updated {datetime.now():%H:%M})', '',
                 '| Tape | Faces | Look | People in events | Names suggested | Events dated | Dates |', '|---|---|---|---|---|---|---|']
        lines += [f"| {p.stem} | {r['faces']} | {r['look']} | {r['people']} | {r['suggested']} | {r['dated']} | {r['dates']} |"
                  for p, r in rows.items()]
        if people:
            lines += people
        Path(report).write_text('\n'.join(lines) + '\n', encoding='utf8')

    people = []
    began = datetime.now()
    for path in paths:
        started, row = time.time(), rows[path]
        try:
            length = engine.duration(str(path))[0]
            faces = face_finder.load(str(path))
            if faces is None:
                faces = face_finder.scan(str(path), length)
            events = events_for(path, length) or [dict(start=0, end=length)]
            row['faces'] = len(faces['t'])
            row['people'] = len([r for r in face_finder.ranked_groups(faces, events) if r[1]])
            row['suggested'] = len(face_finder.suggest_names(str(path), faces))
        except Exception as exc:
            traceback.print_exc()
            row['faces'] = f'error: {exc}'
        try:
            if look.load(str(path)) is None:
                import mobileclip as mc
                if not net:
                    net.append(mc.session())
                look.scan(str(path), length, net=net[0])
                row['look'] = 'scanned'
            else:
                row['look'] = 'cached'
        except Exception as exc:
            traceback.print_exc()
            row['look'] = f'error: {exc}'
        print(f'{datetime.now():%H:%M:%S} faces {path.stem}: {row["faces"]}, look {row["look"]} ({time.time() - started:.0f} s)', flush=True)
        write()

    people = people_summary(paths)
    write()
    if not date_reader.available():
        return
    for path in paths:
        started, row = time.time(), rows[path]
        try:
            length = engine.duration(str(path))[0]
            events = events_for(path, length)
            if events is None:
                row['dated'] = 'not scanned'
            else:
                found = date_reader.suggest(str(path), events)
                with_date = [s['date'] for s in found.values() if s['date']]
                row['dated'] = f'{len(with_date)} of {len(events)}'
                row['dates'] = ', '.join(sorted(set(with_date), key=lambda d: (d[6:], d[:5]))[:8])
        except Exception as exc:
            traceback.print_exc()
            row['dated'] = f'error: {exc}'
        print(f'{datetime.now():%H:%M:%S} dates {path.stem}: {row["dated"]} {row["dates"]} ({time.time() - started:.0f} s)', flush=True)
        write()


if __name__ == '__main__':
    folder = sys.argv[1]
    report = sys.argv[2] if len(sys.argv) > 2 else str(engine.ROOT / 'reviews' / 'local-ai-pass.md')
    run(folder, report)
