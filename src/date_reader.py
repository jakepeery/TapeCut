"""Read camcorder date stamps from a tape and suggest a date for each event.

Experimental (branch experiment/local-ai). Uses RapidOCR, the PaddleOCR text
models packaged for ONNX Runtime (Apache 2.0), from lib/inference. It runs on
the graphics card through DirectML when that is available. On a GTX 1050 Ti a
full 720x480 frame takes about 0.4 s; on the CPU about 0.8 to 1.6 s.

Where to look: camcorders show the date for a few seconds when recording
starts, or the whole time if the owner left it on. So each event is read just
after it starts, just after each shot inside it starts, and then every
STEP seconds. A date needs at least two agreeing frames (date_stamp.event_date).

Readings are cached per tape by time in <review>.dates.json, so moving event
boundaries does not read frames again; only new sample times are read.
"""
import json
from datetime import date
import sys

from engine import ROOT, base, ff, np, sp
import date_stamp
import metadata as md
import tapes

sys.path.insert(0, str(ROOT / 'lib' / 'inference'))

STEP = 10            # seconds between samples inside an event
AFTER_START = (0.5, 2.0, 5.0)  # seconds after an event or shot starts
LIMIT = 60           # most samples per event
WIDTH, HEIGHT = 720, 480


def available():
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def reader():
    """A RapidOCR instance, on the graphics card when DirectML is installed."""
    import onnxruntime
    from rapidocr_onnxruntime import RapidOCR
    gpu = 'DmlExecutionProvider' in onnxruntime.get_available_providers()
    return RapidOCR(det_use_dml=gpu, cls_use_dml=gpu, rec_use_dml=gpu)


def sample_times(event):
    """Times to read for one event, earliest first, at most LIMIT."""
    start, end = event['start'], event['end']
    starts = [start] + [shot['start'] for shot in event.get('shots', [])]
    wanted = {round(s + dt, 1) for s in starts for dt in AFTER_START}
    wanted.update(round(t, 1) for t in np.arange(start + STEP, end, STEP))
    times = sorted(t for t in wanted if start <= t < end - 0.2)
    if len(times) > LIMIT:
        # Keep the times right after starts, then thin the regular samples.
        first = [t for t in times if any(0 <= t - s <= 5.1 for s in starts)]
        rest = [t for t in times if t not in first]
        keep = max(0, LIMIT - len(first))
        rest = rest[::max(1, len(rest) // keep)][:keep] if keep else []
        times = sorted(first + rest)[:LIMIT]
    return times


def frame(path, t):
    """One deinterlaced RGB frame at time t, or None."""
    cmd = ff('-v', 'error', '-threads', 2, *tapes.seek_input(path, t), '-an', '-frames:v', 1,
             '-vf', f'yadif,scale={WIDTH}:{HEIGHT}', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1')
    try:
        raw = sp.run(cmd, capture_output=True, timeout=20).stdout
    except sp.TimeoutExpired:
        return None
    if len(raw) != WIDTH * HEIGHT * 3:
        return None
    return np.frombuffer(raw, np.uint8).reshape(HEIGHT, WIDTH, 3)


def cache_file(path):
    return base(path).with_suffix('.dates.json')


def load_readings(path):
    """{time text: 'YYYY-MM-DD' or ''} from earlier runs on this tape."""
    file = cache_file(path)
    try:
        return json.loads(file.read_text(encoding='utf8')).get('readings', {})
    except (OSError, ValueError, AttributeError):
        return {}


def summarize(event, readings):
    """The suggestion for one event from the cached readings."""
    times = sample_times(event)
    seen = [readings.get(f'{t:.1f}') for t in times]
    dates = [date.fromisoformat(d) if d else None for d in seen if d is not None]
    best = date_stamp.event_date(dates)
    votes = sum(d == best for d in dates) if best else 0
    first = next((t for t, d in zip(times, seen) if best and d == best.isoformat()), None)
    return dict(date=best.strftime('%m/%d/%y') if best else '', votes=votes,
                samples=len(dates), first=first)


def suggest(path, events, progress=None, cancelled=lambda: False):
    """Read every event's sample frames and return {span_id: suggestion}.

    progress(done, total) is called as frames are read. Returns early, with what
    it has, when cancelled() becomes true.
    """
    readings = load_readings(path)
    todo = sorted({t for event in events for t in sample_times(event)} - {float(k) for k in readings})
    ocr = reader() if todo else None
    for done, t in enumerate(todo, 1):
        if cancelled():
            break
        image = frame(path, t)
        if image is not None:
            result, _ = ocr(image, use_cls=False)
            found = date_stamp.find([r[1] for r in (result or [])])
            readings[f'{t:.1f}'] = found.isoformat() if found else ''
        if progress:
            progress(done, len(todo))
        if done % 25 == 0:
            md.write(cache_file(path), {'readings': readings})
    md.write(cache_file(path), {'readings': readings})
    return {md.span_id(event): summarize(event, readings) for event in events}


def suggestions(path, events):
    """Suggestions from cached readings only, without reading any frames."""
    readings = load_readings(path)
    return {md.span_id(event): summarize(event, readings) for event in events}


def nearby_dates(events, results, index):
    """(date before, date after): the nearest stamped events on either side of events[index].

    For an event with no stamp of its own. A tape usually runs in date order,
    so when both sides agree that date is a good guess; when they differ, the
    event is probably between them. Either may be '' when there is none.
    """
    def date_of(i):
        return results.get(md.span_id(events[i]), {}).get('date', '')
    before = next((date_of(i) for i in range(index - 1, -1, -1) if date_of(i)), '')
    after = next((date_of(i) for i in range(index + 1, len(events)) if date_of(i)), '')
    return before, after
