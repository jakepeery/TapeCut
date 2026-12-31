"""Turn camcorder date-stamp text into dates.

Camcorders burn the date into the picture, usually in a bottom corner, for a few
seconds after recording starts or while a button is held. Text recognition gives
back strings such as 'OCT.301994' (the space is often lost), 'OCT 30,1994',
'30.OCT.1994', '10/30/94' or '1994.10.30'. parse() turns one string into a date.
event_date() picks the date for an event from many readings, because single
readings are sometimes wrong.

This module only reads text. Finding and reading the text in frames lives in
date_reader.py.
"""
from collections import Counter
from datetime import date
import re

MONTHS = {name: number for number, name in enumerate(
    ('JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'), 1)}

# Camcorders sold for home video: anything outside these years is a misreading
# or a clock that was never set.
FIRST_YEAR = 1978
LAST_YEAR = 2015

# Letters that text recognition confuses with digits in date stamps.
LOOKALIKES = str.maketrans({'O': '0', 'o': '0', 'D': '0', 'Q': '0', 'I': '1', 'l': '1', '|': '1',
                            'Z': '2', 'S': '5', 'B': '8'})

MONTH_NAME = '(' + '|'.join(MONTHS) + r')[A-Z]*'
YEAR = r'((?:19|20)\d\d|\d\d)'
PATTERNS = [
    # OCT.30 1994, OCT 30,1994, OCT.301994
    ('mdy', re.compile(MONTH_NAME + r'\W*(\d{1,2})\W*' + YEAR + r'$')),
    # 30.OCT.1994, 30 OCT 94
    ('dmy', re.compile(r'(\d{1,2})\W*' + MONTH_NAME + r'\W*' + YEAR + r'$')),
    # 1994.10.30, 1994-10-30
    ('ymd_numbers', re.compile(r'((?:19|20)\d\d)\W+(\d{1,2})\W+(\d{1,2})$')),
    # 10/30/94, 10.30.1994 (US camcorders put the month first)
    ('mdy_numbers', re.compile(r'(\d{1,2})\W+(\d{1,2})\W+' + YEAR + r'$')),
]


def full_year(text):
    year = int(text)
    if len(text) == 2:
        year += 1900 if year >= 50 else 2000
    return year


def make_date(year, month, day):
    """A real date in the camcorder years, or None."""
    if not FIRST_YEAR <= year <= LAST_YEAR:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse(text):
    """The date in one piece of recognised text, or None.

    Only the whole string counts, so a clock time or a stray number does not
    turn into a date.
    """
    text = ' '.join(text.upper().split())
    for kind, pattern in PATTERNS:
        # Month names need letters, numeric forms need digits, so fix
        # lookalike letters only in the numeric forms.
        candidate = text if kind in ('mdy', 'dmy') else text.translate(LOOKALIKES)
        match = pattern.match(candidate)
        if not match:
            continue
        if kind == 'mdy':
            month, day, year = MONTHS[match[1][:3]], int(match[2]), full_year(match[3])
        elif kind == 'dmy':
            day, month, year = int(match[1]), MONTHS[match[2][:3]], full_year(match[3])
        elif kind == 'ymd_numbers':
            year, month, day = int(match[1]), int(match[2]), int(match[3])
        else:
            month, day, year = int(match[1]), int(match[2]), full_year(match[3])
        found = make_date(year, month, day)
        if found:
            return found
    return None


def event_date(readings, minimum=2):
    """The date most readings agree on, or None.

    readings is a list of dates (None for frames with no date). A date needs at
    least `minimum` readings, so one misread frame cannot set an event's date.
    """
    counts = Counter(d for d in readings if d)
    if not counts:
        return None
    best, votes = counts.most_common(1)[0]
    return best if votes >= minimum else None


def find(texts):
    """The date in one frame's recognised text pieces, or None.

    Text recognition often splits a stamp such as 'OCT.30 1994' into 'OCT.30'
    and '1994', so neighbouring pieces (in reading order) are also tried
    together.
    """
    for size in (1, 2, 3):
        for i in range(len(texts) - size + 1):
            found = parse(' '.join(texts[i:i + size]))
            if found:
                return found
    return None
