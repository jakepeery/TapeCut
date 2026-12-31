"""How far the owner has got with each tape, and the owner's own plan and note for it.

The library shows both, so the owner can see which tapes they have worked on without
opening them, and can mark tapes to leave for later (long plays and concerts) or to
upload whole.

Progress is read from the review files, never written:

- Not started: no saved cuts, START/END or metadata.
- 2013 cuts: the only saved cuts are the 2013 hand-cut sections that TapeCut imported
  (CACHE/manual-events.json, also as carried into joined tapes).
- Cuts edited: the owner changed cuts or START/END in TapeCut, but titled no events.
- Titled n/m: n of the tape's m events have a title.
- Looks done: START/END are set and every event has a title.

The plan and note are the owner's: CACHE/tape-notes.json, keyed like the library
(batch.key), so they follow the tape into every library.
"""
import json
from pathlib import Path

from engine import CACHE, base
from batch import key
import metadata as md
import tapes
import trim

NOTES = CACHE/'tape-notes.json'
MANIFEST = CACHE/'manual-events.json'
PLANS = ('', 'Edit now', 'Later', 'Upload whole', 'Finished')
SAME_CUT = 1.0  # seconds; matches manual_events.SAME_CUT
NOT_STARTED, IMPORTED, CUTS, TITLED, DONE = 'Not started', '2013 cuts', 'Cuts edited', 'Titled', 'Looks done'


def load_notes(file=None):
    """{library key: {'plan': str, 'note': str}}. A missing or bad file has no notes."""
    try:
        saved = json.loads((file or NOTES).read_text(encoding='utf8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    notes = {}
    for k, v in saved.items():
        if isinstance(k, str) and isinstance(v, dict):
            plan = v.get('plan', '')
            note = v.get('note', '')
            if plan in PLANS and isinstance(note, str) and (plan or note.strip()):
                notes[k] = dict(plan=plan, note=note.strip())
    return notes


def save_notes(notes, file=None):
    """Save notes in one step, dropping empty ones."""
    file = file or NOTES
    kept = {k: v for k, v in sorted(notes.items()) if v.get('plan') or v.get('note', '').strip()}
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix('.tmp')
    tmp.write_text(json.dumps(kept, indent=2, ensure_ascii=False), encoding='utf8')
    tmp.replace(file)


def note_for(notes, path):
    return notes.get(key(path), dict(plan='', note=''))


def set_note(notes, path, plan=None, note=None):
    """Change one tape's plan and/or note (None leaves it as it is)."""
    current = dict(note_for(notes, path))
    if plan is not None:
        if plan not in PLANS:
            raise ValueError(f'Unknown plan: {plan}')
        current['plan'] = plan
    if note is not None:
        current['note'] = note.strip()
    if current['plan'] or current['note']:
        notes[key(path)] = current
    else:
        notes.pop(key(path), None)


def imported_sections(manifest=None):
    """{library key: sorted 2013 section edge times} from the import manifest."""
    try:
        items = json.loads((manifest or MANIFEST).read_text(encoding='utf8'))
    except (OSError, ValueError):
        return {}
    found = {}
    for info in items.values() if isinstance(items, dict) else ():
        try:
            spans = info.get('spans') or []
            found[key(info['path'])] = sorted({float(t) for span in spans for t in span})
        except (KeyError, TypeError, ValueError, OSError):
            continue
    return found


def section_times(path, sections):
    """2013 section edge times in this tape's own time, mapped through a joined tape's parts."""
    if not tapes.is_tape(path):
        return sections.get(key(path), [])
    from carry_edits import for_tape
    try:
        parts = for_tape(tapes.load(path))
    except (OSError, ValueError):
        return []
    times = []
    for part in parts:
        for t in sections.get(key(part.path), []):
            placed = part.place(t)
            if placed is not None:
                times.append(placed)
    return sorted(times)


def read_json(file):
    try:
        return json.loads(file.read_text(encoding='utf8'))
    except (OSError, ValueError):
        return None


def progress(path, sections):
    """(label, titled, events) for a tape. titled and events are None unless the owner edited it."""
    target = base(path)
    rows = read_json(target.with_suffix('.json'))
    bounds = read_json(target.with_suffix('.trim.json'))
    data = read_json(target.with_suffix('.metadata.json'))
    rows = rows if isinstance(rows, list) else None
    bounds = tuple(bounds) if isinstance(bounds, list) and len(bounds) == 2 else None
    data = data if isinstance(data, dict) else {}
    if rows is None and bounds is None and not data:
        return NOT_STARTED, None, None
    titled_any = any(isinstance(v, dict) and v.get('event', {}).get('Title')
                     for a, v in data.items() if a != 'highlights')
    imported = section_times(path, sections)
    own_cuts = any(r.get('reviewed') and all(abs(r['t'] - t) > SAME_CUT for t in imported)
                   for r in rows or [])
    if not (bounds or titled_any or own_cuts):
        return (IMPORTED if imported and rows else CUTS), None, None
    if rows is None:
        return (TITLED if titled_any else CUTS), None, None
    try:
        events = md.spans(rows, bounds or (0.0, 1e9))
    except ValueError:  # START/END saved in a form TapeCut no longer accepts
        return CUTS, None, None
    titled = sum(1 for e in events if data.get(e['key'], {}).get('event', {}).get('Title'))
    if bounds and titled >= len(events):
        return DONE, titled, len(events)
    return (TITLED if titled else CUTS), titled, len(events)


def label(state):
    """The library's Edits column text."""
    name, titled, events = state
    if name == DONE:
        return '✓  Looks done'
    if name == TITLED and events:
        return f'Titled {titled}/{events}'
    return '—' if name == NOT_STARTED else name


def explain(state):
    """A sentence for the library's details line."""
    name, titled, events = state
    return {
        NOT_STARTED: 'Not edited yet.',
        IMPORTED: 'Only the 2013 hand-cut sections so far; not edited in TapeCut.',
        CUTS: 'Cuts or START/END edited in TapeCut; no titles yet.',
        TITLED: f'{titled} of {events} events titled.' if events else 'Some events titled.',
        DONE: f'START/END set and all {events} events titled.',
    }[name]
