"""Optional small preview copies, so large captures play and scrub quickly.

Every jump in the player decodes ten seconds of the capture from the keyframe
before it. For a VHS capture that takes about a third of a second. For a 1080p
MP4 with keyframes ten seconds apart it took 0.8 to 1.2 s on the owner's
desktop and much longer on a laptop (measured 2026-12-30).

A preview copy is the same video at the size the player already shows (400x300,
24 pictures a second, a keyframe every half second, mono sound). A jump read
from it takes about 0.3 s whatever the original is. It costs one full read of
the capture to make and about 290 MB per hour of tape.

The owner's rules (2026-12-30):
- It is optional and made per capture, from the Tape library. Without one the
  capture plays from the original, slowly, as before.
- TapeCut may suggest one, with the trade-off explained, when a capture is
  likely to be slow (suggest_for) or was slow (the player's on_slow).
- Only the player and the small still pictures (timeline, picture grid) read the
  copy. Export, the event scan, faces, dates and titles always read the original:
  they need its full detail or must copy it exactly.

A copy belongs to one file. It is kept beside the capture's review files, and
its name holds the capture's size and date (engine.base), so a capture that
changes simply has no copy. A joined tape uses the copies of its pieces.
"""
import json
import re
import subprocess
from pathlib import Path

import engine
from engine import ff
import tapes

WIDTH, HEIGHT, RATE = 400, 300, 24      # what player.decode_file asks for
BYTES_PER_SECOND = 85_000               # measured: 19.5 MB for 240 s
SLOW_SECONDS = 2.5                      # a preview window that took this long to load is slow
# A capture taller than standard definition (576 lines) is likely to be slow.
SLOW_HEIGHT = 576


def file_for(source):
    """Where the preview copy of one capture file is kept."""
    return engine.base(source).with_suffix('.preview.mkv')


def sources(path):
    """The capture files behind a path: itself, or the pieces of a joined tape."""
    if tapes.is_tape(path):
        return [piece.path for piece in tapes.load(path).pieces]
    return [Path(path)]


def ready(source):
    """The preview copy of one capture file, or None when it has none."""
    try:
        copy = file_for(source)
        return copy if copy.is_file() else None
    except OSError:
        return None


def has(path):
    """True when every capture behind the path has a preview copy."""
    try:
        return all(ready(source) for source in sources(path))
    except (OSError, ValueError):
        return False


def playable(source):
    """The file the player should read for one capture: its copy if it has one."""
    return ready(source) or source


def seek_input(path, t):
    """Like tapes.seek_input, but reads the preview copy when there is one.

    For small still pictures only. The copy starts at the same moment as the
    capture, so the same time finds the same picture.
    """
    if tapes.is_tape(path):
        piece, local = tapes.load(path).locate(t)
        return ['-ss', max(0, local), '-i', playable(piece.path)]
    return ['-ss', max(0, t), '-i', playable(path)]


def picture_height(source):
    """Lines of picture in a capture (1080 for HD), or 0 when it cannot be read."""
    try:
        text = subprocess.run(ff('-i', source), capture_output=True,
                              timeout=engine.DURATION_TIMEOUT).stderr.decode(errors='replace')
    except (OSError, subprocess.TimeoutExpired):
        return 0
    line = next((s for s in text.splitlines() if 'Video:' in s), '')
    found = re.search(r'\b(\d{3,5})x(\d{3,5})\b', line)
    return int(found[2]) if found else 0


def likely_slow(path):
    """True for a capture bigger than standard definition that has no preview copy.

    VHS captures (.mpg, .mpeg) are never looked at, so adding tapes stays quick
    and people with only those never see the suggestion.
    """
    try:
        if has(path):
            return False
        return any(Path(source).suffix.lower() not in ('.mpg', '.mpeg') and picture_height(source) > SLOW_HEIGHT
                   for source in sources(path))
    except (OSError, ValueError):
        return False


# Suggestions are made once per capture, and never again after "don't suggest".

def _asked_file():
    return engine.CACHE / 'preview-suggested.json'


def _asked():
    try:
        saved = json.loads(_asked_file().read_text(encoding='utf8'))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def may_suggest(path):
    """True when the user has not been asked about this capture and has not said never."""
    saved = _asked()
    try:
        return not saved.get('never') and engine.base(path).name not in saved.get('asked', [])
    except OSError:
        return False  # a missing capture: nothing to suggest


def remember_asked(paths, never=False):
    saved = _asked()
    names = set(saved.get('asked', []))
    for path in paths:
        try:
            names.add(engine.base(path).name)
        except OSError:
            pass
    saved['asked'] = sorted(names)
    if never:
        saved['never'] = True
    file = _asked_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_suffix('.tmp')
    temporary.write_text(json.dumps(saved, indent=2), encoding='utf8')
    temporary.replace(file)


TRADE_OFF = ('A preview copy is a small, low-detail copy that TapeCut plays and scrubs instead of the '
             'original, so jumping around is quick. It takes about as long to make as scanning the tape '
             'and uses about 290 MB of disk per hour of video. Exports, faces and dates still use the '
             'original, so their quality does not change. You can remove a copy at any time in the Tape library.')


def make(path, progress=lambda text: None, cancelled=lambda: False):
    """Make the preview copy of every capture behind `path` that has none.

    Returns a short result for the status line. A stopped or failed copy leaves
    nothing behind. FFmpeg writes into a file opened here, never to a path: on
    some PCs Windows will not let it create files.
    """
    import shutil
    made = 0
    for source in sources(path):
        if ready(source):
            continue
        length = engine.duration(source)[0]
        target = file_for(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        needed = length * BYTES_PER_SECOND * 1.5
        if shutil.disk_usage(target.parent).free < needed:
            raise ValueError(f'The preview copy needs about {needed / 1e9:.1f} GB free on the drive that holds '
                             f'{target.parent}.')
        partial = target.with_name(target.name + '.part')
        cmd = ff('-v', 'error', '-nostats', '-progress', 'pipe:2', '-i', Path(source).resolve(),
                 '-map', '0:v:0', '-map', '0:a:0?',
                 '-vf', f'fps={RATE},scale={WIDTH}:{HEIGHT}:flags=bilinear',
                 '-c:v', 'mpeg2video', '-g', RATE // 2, '-bf', 0, '-q:v', 6,
                 '-ac', 1, '-ar', 24000, '-c:a', 'mp2', '-b:a', '64k',
                 '-f', 'matroska', '-fd', 1, 'fd:')
        name = Path(source).name
        try:
            with partial.open('wb') as out:
                code, errors = _run(cmd, out, length, cancelled,
                                    lambda share: progress(f'Making a preview copy of {name}   {share:.0%}'))
            if cancelled():
                return 'stopped'
            if code:
                raise ValueError(f'Could not make the preview copy of {name}. {errors[-300:]}')
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        made += 1
    return 'preview copy made' if made else 'it already had a preview copy'


def _run(cmd, out, length, cancelled, progress):
    """Run FFmpeg, reporting the share done from its -progress lines. Returns (exit code, errors)."""
    errors = []
    last = -1
    with subprocess.Popen(cmd, stdout=out, stderr=subprocess.PIPE) as process:
        for raw in process.stderr:
            if cancelled():
                process.kill()
                break
            line = raw.decode(errors='replace').rstrip()
            found = re.fullmatch(r'out_time_us=(\d+)', line)
            if found:
                percent = min(99, int(int(found[1]) / 1e6 / max(length, 1e-6) * 100))
                if percent != last:
                    progress(percent / 100)
                    last = percent
            elif not re.fullmatch(r'\w+=\S*', line):
                errors.append(line)
        code = process.wait()
    return code, '\n'.join(errors[-40:])


def remove(path):
    """Delete the preview copies behind `path`. Only TapeCut's own copies; never a capture."""
    removed = 0
    for source in sources(path):
        copy = ready(source)
        if copy:
            copy.unlink()
            removed += 1
    return removed
