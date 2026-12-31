"""Carry the edits made on separate captures over to the tape they are joined into.

A join keeps part 1 up to the join point and part 2 from its start point, so every
saved time maps onto the joined tape: a time inside a kept stretch moves to where
that stretch plays, and a time in the overlap the join removed has no place and is
left out. This module copies, for the joined tape:

- cuts (events and shots), from the saved review or, for a capture that was
  scanned but never edited, from its automatic suggestions;
- the trim: START from part 1, END from the last part;
- metadata for events and shots, and highlights with their titles.

Both the normal and the tuned review are carried. Export approvals, sessions,
date readings and faces are not: approve the joined tape again, and run the
date and face scans on it again. Existing files for the joined tape are never
replaced, and the source captures' own edits are not changed.
"""
import json
from dataclasses import dataclass, replace
from pathlib import Path

import metadata as md
import trim
from engine import base, np, suggest

# Keys of the review files, by kind: (rows file, metadata file).
VARIANTS = (('.json', '.metadata.json'), ('.tuned.json', '.tuned-metadata.json'))


@dataclass(frozen=True)
class Part:
    """One stretch of a source capture as it plays in the joined tape."""
    path: object       # the source capture
    start: float       # source seconds where the stretch begins
    length: float      # seconds kept
    offset: float      # joined-tape seconds where the stretch begins

    def place(self, t):
        """Joined-tape time for source time t, or None if t was cut away."""
        if self.start - 1e-6 <= t < self.start + self.length:
            return self.offset + max(0.0, t - self.start)
        return None


def parts_of(pieces):
    """Turn (source, source start, length) stretches in playback order into Parts."""
    parts, offset = [], 0.0
    for path, start, length in pieces:
        parts.append(Part(path, float(start), float(length), offset))
        offset += float(length)
    return parts


def for_tape(tape):
    """Parts for a tapes.Tape."""
    return parts_of([(p.path, p.start, p.length) for p in tape.pieces])


def for_join(join):
    """Parts for a tape_join.Join rendered into one video file."""
    a, b = join.left, join.right
    return parts_of([(a.path, 0.0, float(join.out_frame / a.rate)),
                     (b.path, float(join.in_frame / a.rate), float((b.frames - join.in_frame) / a.rate))])


def _read(file):
    try:
        return json.loads(file.read_text(encoding='utf8')) if file.exists() else None
    except (OSError, ValueError):
        return None


def _write_new(file, data):
    """Write `data` as JSON only if `file` does not exist yet."""
    with file.open('x', encoding='utf8') as out:
        json.dump(data, out, indent=2)


def _rows(source, rows_suffix):
    """Saved rows of a source, else its automatic suggestions, else None."""
    key = base(source)
    saved = _read(key.with_suffix(rows_suffix))
    if isinstance(saved, list):
        return saved, True
    try:
        with np.load(key.with_suffix('.npz')) as z:
            return suggest(z['f'], z['db']), False
    except (OSError, KeyError, ValueError):
        return [], False


def _bounds(source):
    """A source's hand-set trim, or None."""
    saved = _read(base(source).with_suffix('.trim.json'))
    return tuple(saved) if isinstance(saved, list) and len(saved) == 2 else None


def with_twins(parts, library):
    """Use an identical copy's edits for a source that has none of its own.

    The same capture is sometimes kept in two folders (VHS 2.mpg on D: and on F:).
    Edits are stored per path, so a join made from the unedited copy would lose
    them. A twin has the same file name and size and is somewhere in `library`.
    """
    def edited(path):
        key = base(path)
        return any(key.with_suffix(s).exists() for s in ('.json', '.metadata.json', '.trim.json'))
    result = []
    for part in parts:
        source = Path(part.path)
        try:
            if not edited(source):
                size = source.stat().st_size
                for other in map(Path, library):
                    if (other.name.casefold() == source.name.casefold() and other != source
                            and other.is_file() and other.stat().st_size == size and edited(other)):
                        part = replace(part, path=other)
                        break
        except OSError:
            pass
        result.append(part)
    return result


def carry(target, parts):
    """Write the joined tape's review files from its sources' edits.

    Returns a short summary for the user, or '' when there was nothing to carry.
    """
    key = base(target)
    notes = []
    for rows_suffix, meta_suffix in VARIANTS:
        note = _carry_variant(key, parts, rows_suffix, meta_suffix)
        if note:
            notes.append(note)
    trimmed = _carry_trim(key, parts)
    if not notes and not trimmed:
        return ''
    return 'Edits from the separate tapes were carried over' + (f' ({notes[0]})' if notes else '') + '.'


def carry_safely(target, parts):
    """carry(), but a problem only produces a note: the join itself is already saved.

    parts may be a function that returns the parts, so working them out is covered too.
    """
    try:
        return carry(target, parts() if callable(parts) else parts)
    except Exception as exc:  # noqa: BLE001 - never lose a saved join over its edits
        return f'Edits from the separate tapes could not be carried over: {exc}'


def _carry_variant(key, parts, rows_suffix, meta_suffix):
    sources = [(_rows(p.path, rows_suffix), _read(base(p.path).with_suffix(meta_suffix)) or {}) for p in parts]
    edited = any(saved for (_, saved), _ in sources) or any(meta for _, meta in sources)
    rows_file, meta_file = key.with_suffix(rows_suffix), key.with_suffix(meta_suffix)
    if not edited or rows_file.exists() or meta_file.exists():
        return ''
    rows, data, dropped = [], {}, 0
    highlights, titles = [], set()
    for part, ((source_rows, _), meta) in zip(parts, sources):
        bounds = _bounds(part.path)
        # The anchor 'start' names the event that begins at the source's START.
        start_anchor = md.key(bounds[0]) if bounds else None
        for row in source_rows:
            t = part.place(row['t'])
            if t is None:
                dropped += 1
                continue
            rows.append(dict(row, t=round(t, 6)))
        for anchor, sections in meta.items():
            if anchor == 'highlights':
                continue
            if anchor == 'start':
                if part.offset == 0:
                    data['start'] = sections
                    continue
                anchor = start_anchor or md.key(part.start)
            t = part.place(float(anchor))
            if t is None:
                # The event began in the removed overlap, so in the joined tape it
                # begins at the join point: give it an event cut there unless it says
                # the same as the event it continues.
                t = part.offset
                if _same_as_previous(data, rows, t, sections):
                    continue
                if not any(abs(r['t'] - t) < 1e-3 for r in rows):
                    rows.append(dict(t=round(t, 6), mode='Event', why='Manual', reviewed=True))
            data[md.key(t)] = sections
        for item in meta.get('highlights', []):
            # A highlight running into the removed overlap keeps the part that remains.
            start = part.place(max(item[0], part.start))
            end = part.offset + min(item[1], part.start + part.length) - part.start
            if start is None or end - start < .1:
                dropped += 1
                continue
            title = item[2] if len(item) == 3 else ''
            title = _unique(title, titles)
            highlights.append([round(start, 6), round(end, 6)] + ([title] if title else []))
    if highlights:
        data['highlights'] = sorted(highlights)
    rows.sort(key=lambda r: r['t'])
    md.validate(data)
    _write_new(rows_file, rows)
    if data:
        _write_new(meta_file, data)
    events = sum(r['mode'] == 'Event' for r in rows)
    return f'{events} events' + (f', {dropped} items in the removed overlap left out' if dropped else '')


def _same_as_previous(data, rows, t, sections):
    """True when the event running at time t already has exactly these details."""
    earlier = [r['t'] for r in rows if r['mode'] == 'Event' and r['t'] < t]
    anchor = md.key(max(earlier)) if earlier else 'start'
    return data.get(anchor) == sections


def _unique(title, taken):
    """Keep highlight titles unique across the joined tape: 'Cake', 'Cake (2)'."""
    if not title:
        return ''
    name, n = title, 1
    while md.title_key(name) in taken:
        n += 1
        name = f'{title} ({n})'
    taken.add(md.title_key(name))
    return name


def _carry_trim(key, parts):
    """START from part 1's trim and END from the last part's, when either was set by hand."""
    file = key.with_suffix('.trim.json')
    first, last = _bounds(parts[0].path), _bounds(parts[-1].path)
    if file.exists() or not (first or last):
        return False
    total = parts[-1].offset + parts[-1].length
    start = parts[0].place(first[0]) if first else None
    end = parts[-1].place(last[1]) if last else None
    bounds = [round(start or 0.0, 3), round(end if end is not None else total, 3)]
    try:
        trim.validate(bounds)
    except ValueError:
        return False
    _write_new(file, bounds)
    return True
