"""Virtual tapes: one recording made of pieces of several captures, without re-encoding.

A virtual tape is a small JSON file with the suffix .tapejoin. It lists pieces in
playback order. Each piece names a source capture and the frames to use from it.
TapeCut treats the .tapejoin path like any other recording path: reviews, trims,
metadata and approvals are keyed to it. Code that reads media asks this module
which source file and which source time to open.

Tape time is the playback clock of the whole tape. Piece 1 starts at 0 and each
later piece starts where the previous one ends.

Example file:

    {
      "format": "TapeCut tape/1",
      "rate": "30000/1001",
      "pieces": [
        {"file": "F:/Captures/Tape 5.mpg", "size": 5804941312, "mtime_ns": 1333574400000000000,
         "start_frame": 0, "end_frame": 212124, "audio_delay_ms": 0.0},
        {"file": "F:/Captures/Tape 5.5.mpg", "size": 811352064, "mtime_ns": 1333574400000000000,
         "start_frame": 17838, "end_frame": 37713, "audio_delay_ms": 55.571}
      ]
    }

audio_delay_ms is the join's sound correction for that piece. Positive plays the
piece's sound later. It is applied where a seam is re-encoded. Previews, scans and
stream-copied events use each capture's own sound timing, which differs by at most
a few frames.
"""
import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

SUFFIX = '.tapejoin'
# Video files TapeCut opens as captures. MPEG-2 is what most VHS capture boxes
# make; MP4 and MOV come from newer capture devices and phones.
CAPTURE_SUFFIXES = ('.mpg', '.mpeg', '.mp4', '.m4v', '.mov', '.mkv', '.avi', '.ts')
# File type filter for the Open dialogs: every capture type and virtual tapes.
OPEN_TYPES = ('Tape captures', ' '.join('*' + s for s in CAPTURE_SUFFIXES + (SUFFIX,)))
FORMAT = 'TapeCut tape/1'


class TapeError(OSError):
    """A tape file is unreadable or one of its captures is missing or changed.

    It is an OSError so the library shows the tape as Missing, the same as a
    missing capture file, instead of failing.
    """


def is_tape(path):
    return Path(path).suffix.lower() == SUFFIX


@dataclass(frozen=True)
class Piece:
    path: Path
    size: int
    mtime_ns: int
    start_frame: int  # first frame used from the source
    end_frame: int    # first frame not used
    audio_delay_ms: float
    rate: Fraction

    @property
    def start(self):
        """Source seconds where this piece begins."""
        return float(self.start_frame / self.rate)

    @property
    def length(self):
        return float((self.end_frame - self.start_frame) / self.rate)

    def check(self):
        """Raise if the source capture is missing or was replaced."""
        stat = self.path.stat()
        if (stat.st_size, stat.st_mtime_ns) != (self.size, self.mtime_ns):
            raise TapeError(f'{self.path.name} changed since this tape was joined. Join the tape again.')


@dataclass(frozen=True)
class Tape:
    file: Path
    rate: Fraction
    pieces: tuple

    @property
    def length(self):
        return sum(piece.length for piece in self.pieces)

    def offsets(self):
        """Tape seconds where each piece begins."""
        starts, total = [], 0.0
        for piece in self.pieces:
            starts.append(total)
            total += piece.length
        return starts

    def seams(self):
        """Tape seconds where one piece hands over to the next."""
        return self.offsets()[1:]

    def locate(self, t):
        """(piece, source seconds) for tape time t. Times past the end use the last piece."""
        t = max(0.0, float(t))
        for piece, begin in zip(self.pieces, self.offsets()):
            if t < begin + piece.length:
                return piece, piece.start + (t - begin)
        last, begin = self.pieces[-1], self.offsets()[-1]
        return last, last.start + (t - begin)

    def between(self, start, end):
        """Split tape seconds [start, end) into per-piece spans.

        Returns a list of (piece, source start, seconds, tape start).
        """
        spans = []
        for piece, begin in zip(self.pieces, self.offsets()):
            lo = max(start, begin)
            hi = min(end, begin + piece.length)
            if hi - lo > 1e-6:
                spans.append((piece, piece.start + (lo - begin), hi - lo, lo))
        return spans

    def check(self):
        for piece in self.pieces:
            piece.check()

    def identity(self):
        """Stand-in for a file's [size, modification time].

        It changes when the tape file or any source capture changes, so scans and
        approvals made against an older version are recognized as stale.
        """
        self.check()
        stat = self.file.stat()
        size = stat.st_size + sum(piece.size for piece in self.pieces)
        newest = max([stat.st_mtime_ns] + [piece.mtime_ns for piece in self.pieces])
        return [size, newest]


def _resolve(file, name):
    """Find a source by its saved path, or beside the tape file if the drive letter changed."""
    path = Path(name)
    if path.exists():
        return path
    nearby = file.parent / path.name
    return nearby if nearby.exists() else path


_loaded = {}


def load(file):
    """Read and validate a .tapejoin file. Cached until the file changes."""
    file = Path(file).resolve()
    stat = file.stat()
    cache_key = (str(file).casefold(), stat.st_size, stat.st_mtime_ns)
    if cache_key in _loaded:
        return _loaded[cache_key]
    if stat.st_size > 1024 * 1024:
        raise TapeError('This tape file is too large to be a TapeCut tape.')
    try:
        data = json.loads(file.read_text(encoding='utf-8-sig'))
        if data.get('format') != FORMAT:
            raise ValueError
        rate = Fraction(data['rate'])
        if not 20 <= rate <= 60:
            raise ValueError
        pieces = []
        for item in data['pieces']:
            start, end = item['start_frame'], item['end_frame']
            delay = float(item.get('audio_delay_ms', 0))
            if not (type(start) is int and type(end) is int and 0 <= start < end and -250 <= delay <= 250):
                raise ValueError
            if not (type(item['size']) is int and type(item['mtime_ns']) is int):
                raise ValueError
            pieces.append(Piece(_resolve(file, item['file']), item['size'], item['mtime_ns'],
                                start, end, delay, rate))
        if not pieces:
            raise ValueError
    except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        raise TapeError(f'{file.name} is not a valid TapeCut tape.') from exc
    tape = Tape(file, rate, tuple(pieces))
    _loaded[cache_key] = tape
    return tape


def save(file, rate, pieces):
    """Write a new tape file. Never replaces an existing file.

    pieces: (source path, start frame, end frame, audio delay ms) in playback order.
    """
    file = Path(file)
    if not is_tape(file):
        raise ValueError(f'Choose a {SUFFIX} filename.')
    items = []
    for source, start, end, delay in pieces:
        source = Path(source).resolve()
        stat = source.stat()
        items.append(dict(file=str(source).replace('\\', '/'), size=stat.st_size, mtime_ns=stat.st_mtime_ns,
                          start_frame=int(start), end_frame=int(end), audio_delay_ms=round(float(delay), 3)))
    data = dict(format=FORMAT, rate=str(Fraction(rate)), pieces=items)
    with file.open('x', encoding='utf8') as out:
        json.dump(data, out, indent=2)
    return load(file)


def from_join(join, file):
    """Save a checked tape_join.Join as a two-piece virtual tape."""
    join.validate()
    return save(file, join.left.rate, [
        (join.left.path, 0, join.out_frame, 0.0),
        (join.right.path, join.in_frame, join.right.frames, join.sound_delay),
    ])


def seek_input(path, t):
    """FFmpeg input arguments that start reading `path` at time t.

    For an ordinary capture this is just -ss t -i path. For a virtual tape it opens
    the piece that contains t at the matching source time. A short read that runs
    past a seam keeps reading the same source, which still holds the overlap that
    the join removed, so the picture continues correctly for at least the length
    of the overlap.
    """
    if not is_tape(path):
        return ['-ss', max(0, t), '-i', path]
    piece, local = load(path).locate(t)
    return ['-ss', max(0, local), '-i', piece.path]


def spans(path, start, end):
    """Per-source spans for [start, end): (source path, source start, seconds, tape start)."""
    if not is_tape(path):
        return [(Path(path), start, end - start, start)]
    return [(piece.path, local, seconds, begin)
            for piece, local, seconds, begin in load(path).between(start, end)]


def digest(path, read_digest):
    """Fingerprint of a virtual tape: its pieces plus a digest of each source.

    read_digest(path) returns the hex SHA-256 of one source file.
    """
    tape = load(path)
    checksum = hashlib.sha256(FORMAT.encode())
    for piece in tape.pieces:
        checksum.update(read_digest(piece.path).encode())
        checksum.update(f'{piece.start_frame}:{piece.end_frame}:{piece.audio_delay_ms}:{piece.rate}'.encode())
    return checksum.hexdigest()
