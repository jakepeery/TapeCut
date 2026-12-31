"""Teach the title suggestions from every titled event, and measure how well they do.

Title suggestions learn from events the owner has titled, but an event only counts
once its picture fingerprint is saved, and that used to happen only when Apply was
pressed in the metadata editor. Most of the library was titled before that, or
outside the editor, so the learner knew a small part of it.

  py -3.12 tools/learn_titles.py            fingerprint every titled event that has none yet
  py -3.12 tools/learn_titles.py --check    measure suggestions with each tape held out

The check suggests a title for every titled event using only the other tapes, and
counts how often the owner's title is the first choice or one of the choices.
Everything stays on this computer.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))  # the program's modules
import argparse
import json
from pathlib import Path

from engine import CACHE, base
import metadata as md
import metadata_ai


def library_tapes(cache=CACHE):
    """Captures in the tape library that still exist, once each."""
    file = cache / 'library.json'
    if not file.exists():
        return []
    seen = set()
    found = []
    for name in json.loads(file.read_text(encoding='utf8')):
        path = Path(name)
        if not path.exists():
            continue
        key = base(path)
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
    return found


def tape_events(path):
    """(events, metadata) for a reviewed tape, or None if it has no review or titles."""
    key = base(path)
    rows_file = key.with_suffix('.json')
    trim_file = key.with_suffix('.trim.json')
    if not rows_file.exists() or not trim_file.exists():
        return None
    data = md.load(path, False)
    if not any(v.get('event', {}).get('Title') for v in data.values() if isinstance(v, dict)):
        return None
    rows = json.loads(rows_file.read_text(encoding='utf8'))
    bounds = tuple(json.loads(trim_file.read_text(encoding='utf8')))
    return md.spans(rows, bounds), data


def remember_all(progress=print):
    """Fingerprint every titled event in the library that has no fingerprint yet."""
    total = 0
    for path in library_tapes():
        found = tape_events(path)
        if found is None:
            continue
        events, data = found
        added = metadata_ai.remember(path, events, data)
        total += added
        progress(f'{path.name}: {added} new')
    return total


def check(choose, examples):
    """Hold out each tape in turn and count how often the owner's title comes back.

    choose(vector, date, examples, skip_key) returns [(title, categories)]. Returns
    {events, first, any, offered}: events checked, owner's title first, owner's title
    anywhere in the choices, and events that got any choice at all.
    """
    vectors, titles, _, keys, dates = examples
    counts = dict(events=0, first=0, any=0, offered=0)
    for i in range(len(titles)):
        choices = [md.title_key(t) for t, _ in choose(vectors[i], dates[i], examples, keys[i])]
        wanted = md.title_key(titles[i])
        counts['events'] += 1
        counts['offered'] += bool(choices)
        counts['first'] += bool(choices) and choices[0] == wanted
        counts['any'] += wanted in choices
    return counts


def report(name, counts):
    n = max(1, counts['events'])
    print(f"{name:<22} {counts['events']:>4} events   first {counts['first'] / n:6.1%}   "
          f"any {counts['any'] / n:6.1%}   offered {counts['offered'] / n:6.1%}")


def pictures_only(vector, date, examples, skip_key):
    return metadata_ai.learned_choices(vector, examples[:4], skip_key)


def pictures_and_dates(vector, date, examples, skip_key):
    return metadata_ai.learned_choices(vector, examples[:4], skip_key, date=date, dates=examples[4])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--check', action='store_true', help='measure suggestions instead of learning')
    args = parser.parse_args()
    if args.check:
        examples = metadata_ai.learned_examples(with_dates=True)
        if examples is None:
            parser.error('No titled events have fingerprints yet. Run without --check first.')
        report('Pictures only', check(pictures_only, examples))
        report('Pictures and dates', check(pictures_and_dates, examples))
    else:
        print(f'{remember_all()} events learned')
