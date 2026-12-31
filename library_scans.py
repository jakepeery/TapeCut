"""AI scans for several tapes at once, started from the Tape library.

Testers asked to scan faces and dates on many tapes in one go from the library
page (2026-12-30). Until then each tape had to be opened and scanned from its
Metadata window, or the whole folder run from local_ai_batch.py at a command
prompt. The library queues one task per tape and kind and runs them one at a
time in the background; this module is the work of one task. It has no window
code, so it can be tested.

Work already saved is not repeated, so a batch can be stopped and started again.
"""
from pathlib import Path

from engine import base, np, review
import date_reader
import face_finder
import look
import metadata as md
import trim

FACES, DATES, LOOK = 'faces', 'dates', 'look'
# Not an AI scan, but queued and shown the same way: a small copy for quick playback (previews.py).
PREVIEW = 'preview'

# Menu label for each kind, in the order they run for one tape. The look scan
# needs the faces, so faces come first.
KINDS = {
    FACES: 'Find faces',
    DATES: 'Read dates on screen',
    LOOK: 'Scan places and clothes',
}


def unavailable(kind):
    """Why a kind of scan cannot run on this computer, or '' when it can."""
    import mobileclip
    if kind in (FACES, LOOK) and not face_finder.available():
        return 'The face models are not downloaded. See Help > Download AI models.'
    if kind == LOOK and not mobileclip.available():
        return 'The picture model is not downloaded. See Help > Download AI models.'
    if kind == DATES and not date_reader.available():
        return 'Date reading is not included in this copy of TapeCut.'
    return ''


NAMES = {FACES: 'Faces', DATES: 'Dates', LOOK: 'Places', PREVIEW: 'Preview'}
TITLES = {**KINDS, PREVIEW: 'Make preview copy'}


def done(path):
    """The kinds of scan already saved for a tape, in KINDS order, then PREVIEW."""
    import previews
    target = base(path)
    saved = {FACES: '.faces.npz', DATES: '.dates.json', LOOK: '.look.npz'}
    found = [kind for kind in KINDS if target.with_suffix(saved[kind]).exists()]
    return found + ([PREVIEW] if previews.has(path) else [])


def label(path):
    """Library column text: 'Faces · Dates · Places · Preview' for what a tape has."""
    return ' · '.join(NAMES[kind] for kind in done(path))


def tape_length(path):
    """Seconds of tape, from the event scan. Raises ValueError if the tape was never scanned."""
    scan = base(path).with_suffix('.npz')
    if not scan.exists():
        raise ValueError('Scan the tape for events first (Scan selected).')
    with np.load(scan) as saved:
        return float(saved['length'])


def events_of(path, length):
    """The tape's events as the owner left them, the same ones Metadata shows."""
    rows = review(path, events_only=True)[1]
    bounds = trim.load(path, length)[0]
    return md.spans(rows, bounds)


def run(path, kind, progress=lambda text: None, cancelled=lambda: False):
    """Do one scan for one tape and return a short result for the status line.

    progress(text) gets a line such as 'Finding faces in Tape 3.mpg   40%'.
    When cancelled() becomes true the scan stops early: a stopped face or look
    scan saves nothing, and a stopped date scan keeps the frames it has read.
    """
    name = Path(path).name
    if kind == PREVIEW:
        import previews
        return previews.make(path, progress, cancelled)
    length = tape_length(path)

    def percent(text):
        return lambda finished, total: progress(f'{text} in {name}   {finished / max(total, 1):.0%}')

    if kind == FACES:
        if face_finder.load(path) is not None:
            return 'faces were already found'
        found = face_finder.scan(path, length, percent('Finding faces'), cancelled)
        if found is None:
            return 'stopped'
        people = len([row for row in face_finder.ranked_groups(found, events_of(path, length)) if row[1]])
        return (f'{len(found["t"])} face{"s" * (len(found["t"]) != 1)} found, '
                f'{people} {"person" if people == 1 else "people"} in events')
    if kind == DATES:
        events = events_of(path, length)
        found = date_reader.suggest(path, events, percent('Reading dates'), cancelled)
        if cancelled():
            return 'stopped'
        dated = sum(1 for suggestion in found.values() if suggestion['date'])
        return f'dates read for {dated} of {len(events)} events'
    if kind == LOOK:
        if look.load(path) is not None:
            return 'places and clothes were already scanned'
        if look.scan(path, length, percent('Scanning places and clothes'), cancelled=cancelled) is None:
            return 'stopped'
        return 'places and clothes scanned'
    raise ValueError(f'Unknown scan: {kind}')
