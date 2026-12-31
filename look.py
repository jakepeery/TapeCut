"""What a tape looks like over time, for telling events apart the way the owner does.

The owner's own rules for whether a cut starts a new event:
  - Same clothes on both sides means the same day.
  - A background that comes back means the same event. The camera often goes
    outside at a gathering, then inside, then back outside.

scan() reads one frame every face_finder.STEP seconds (the same frames the face
scan reads) and saves <review>.look.npz:
  - t, scene: a MobileCLIP vector of each whole frame (the place).
  - torso_t, torso_group, torso_hist: a colour histogram of the area below each
    face (the clothes), with the face's person group from the face scan.

features() turns these into numbers for each candidate cut, which grouping.py
can add to its other evidence. Everything stays on this computer.
"""
from pathlib import Path

from engine import base, np  # engine puts the bundled numpy on the path
import face_finder

LOCAL = 20       # seconds on each side of a cut that show the place it leaves and enters
RECENT = 900     # how far to look for the same place before or after (15 minutes)
CLOTHES = 300    # how far to look for the same person on both sides (5 minutes)
BATCH = 128      # frames per MobileCLIP batch
NAMES = ('place_change', 'after_seen_before', 'before_seen_after', 'place_returns',
         'same_person_both_sides', 'clothes_match', 'clothes_differ', 'has_look')


def cache_file(path):
    return base(path).with_suffix('.look.npz')


def load(path):
    file = cache_file(path)
    if not file.exists():
        return None
    with np.load(file) as saved:
        return {k: saved[k] for k in saved.files}


def torso_box(box, width, height):
    """The area below a face (x0, y0, x1, y1), or None if too little of it is in the frame."""
    x, y, w, h = (int(v) for v in box)
    x0, x1 = max(0, int(x - .4 * w)), min(width, int(x + 1.4 * w))
    y0, y1 = max(0, int(y + 1.3 * h)), min(height, int(y + 3.0 * h))
    if x1 - x0 < w or y1 - y0 < .8 * h:
        return None
    return x0, y0, x1, y1


def histogram(image):
    """A 128-bin hue/saturation/brightness histogram (sums to 1) of a BGR picture."""
    import cv2
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
    return (hist / max(hist.sum(), 1)).astype(np.float32)


def scene_frame(image):
    """MobileCLIP input from a 720x540 BGR frame: 256x256 RGB centre."""
    import cv2
    small = cv2.resize(image, (342, 256), interpolation=cv2.INTER_AREA)
    return small[:, 43:299, ::-1]


def scan(path, length, progress=None, net=None, cancelled=lambda: False):
    """Read the tape once and save its look. Needs the face scan (runs it first if missing).

    Returns None, with nothing saved, when cancelled() becomes true.
    """
    import mobileclip as mc
    faces = face_finder.load(path)
    if faces is None:
        faces = face_finder.scan(path, length, cancelled=cancelled)
        if faces is None:
            return None
    net = net or mc.session()
    times, scenes, pending = [], [], []
    torso_t, torso_group, torso_hist = [], [], []
    face_times = faces['t']

    def flush():
        if pending:
            scenes.append(mc.encode(net, np.stack(pending)).astype(np.float16))
            pending.clear()

    for t, image in face_finder.frames(path, length):
        if cancelled():
            return None
        times.append(t)
        pending.append(scene_frame(image))
        if len(pending) >= BATCH:
            flush()
        for i in np.flatnonzero(np.abs(face_times - t) < .5):
            box = torso_box(faces['box'][i], image.shape[1], image.shape[0])
            if box:
                x0, y0, x1, y1 = box
                torso_t.append(t)
                torso_group.append(int(faces['group'][i]))
                torso_hist.append(histogram(image[y0:y1, x0:x1]))
        if progress:
            progress(t, length)
    flush()
    result = dict(t=np.array(times, np.float32),
                  scene=np.concatenate(scenes) if scenes else np.zeros((0, 512), np.float16),
                  torso_t=np.array(torso_t, np.float32), torso_group=np.array(torso_group, np.int32),
                  torso_hist=np.array(torso_hist, np.float32).reshape(-1, 128))
    with open(cache_file(path), 'wb') as file:
        np.savez_compressed(file, **result)
    return result


def scan_and_time(path, length, progress=None, log=None):
    """Run the look scan for the app (Review > Scan places and clothes) and time it.

    Returns {'seconds', 'device', 'faces_scanned'}. device is the ONNX Runtime
    device MobileCLIP actually used: DirectML when the graphics chip took the
    model, the CPU when it did not. When the tape had no face scan, scan() runs
    one first, and its time is included. One line per run is added to `log`
    (CACHE/ai-timings.log in the app), so timings from different computers can
    be compared without watching the screen.
    """
    import platform
    import time
    import mobileclip as mc
    started = time.perf_counter()
    faces_scanned = face_finder.load(path) is None
    net = mc.session()
    device = net.get_providers()[0].replace('ExecutionProvider', '')
    scan(path, length, progress, net=net)
    seconds = time.perf_counter() - started
    if log is not None:
        line = (f'{time.strftime("%Y-%m-%d %H:%M")}  {platform.node()}  look scan  {Path(path).name}  '
                f'{seconds:.0f} s  {device}  {"with" if faces_scanned else "without"} face scan\n')
        with open(log, 'a', encoding='utf8') as file:
            file.write(line)
    return dict(seconds=seconds, device=device, faces_scanned=faces_scanned)


def best_match(a, b):
    """Mean over a of each vector's best cosine similarity in b."""
    return float((a @ b.T).max(axis=1).mean())


def clothes(look, t):
    """(same person both sides, best clothes match) around a cut at t."""
    tt, groups, hists = look['torso_t'], look['torso_group'], look['torso_hist']
    before = (tt >= t - CLOTHES) & (tt < t)
    after = (tt > t) & (tt <= t + CLOTHES)
    shared = set(groups[before].tolist()) & set(groups[after].tolist())
    shared.discard(-1)
    best = 0.0
    for g in shared:
        a = hists[before & (groups == g)]
        b = hists[after & (groups == g)]
        # Histogram intersection: 1 when the colours match exactly.
        overlap = np.minimum(a[:, None, :], b[None, :, :]).sum(axis=2)
        best = max(best, float(overlap.max()))
    return float(bool(shared)), best


def features(rows, look):
    """One row of len(NAMES) numbers per candidate cut. Zeros when the tape has no look scan."""
    out = np.zeros((len(rows), len(NAMES)), np.float32)
    if look is None or not len(look['t']):
        return out
    times = look['t']
    scene = look['scene'].astype(np.float32)
    for i, row in enumerate(rows):
        t = row['t']
        before = scene[(times >= t - LOCAL) & (times < t)]
        after = scene[(times > t) & (times <= t + LOCAL)]
        past = scene[(times >= t - RECENT) & (times < t - LOCAL)]
        future = scene[(times > t + LOCAL) & (times <= t + RECENT)]
        change = 1 - best_match(after, before) if len(before) and len(after) else 0.0
        seen = best_match(after, past) if len(after) and len(past) else 0.0
        returns = best_match(before, future) if len(before) and len(future) else 0.0
        person, match = clothes(look, t)
        out[i] = (change, seen, returns, max(seen, returns), person, match, person * (1 - match), 1.0)
    return out
