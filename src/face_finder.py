"""Find the faces on a tape, group them by person, and suggest names.

Experimental (branch experiment/local-ai). Uses two small OpenCV models from
lib/faces, both licensed for redistribution:
  - YuNet finds faces (face_detection_yunet_2023mar.onnx, MIT)
  - SFace turns each face into a 128-number vector; two vectors of the same
    person point the same way (face_recognition_sface_2021dec.onnx, Apache 2.0)

How it is meant to be used:
  1. scan() reads one frame every STEP seconds, keeps faces big enough to
     recognise, and groups them by person. On Tape 3 this found 1,937 faces in
     about 6 minutes, and every group was one person (some people were split
     into two groups, which naming both the same merges).
  2. ranked_groups() orders the groups by how many events each appears in, so
     the people who matter come first and the user can stop when the rest are
     strangers.
  3. The user names groups (People window). Names are kept in people.json in
     the cache, per tape, so every named group on every tape becomes a
     reference for the next tape.
  4. suggest_names() compares a tape's groups with all references and offers a
     name only when the match is clear. Faces change over the years, but each
     tape covers a short time, so matching neighbouring tapes is what matters.
  5. event_people() lists the named people seen in each event, for the People
     field.

Everything stays on this computer.
"""
import json
import sys

from engine import AI_DIR, CACHE, ROOT, base, ff, np, sp
import tapes

# OpenCV is installed with the other optional AI packages.
sys.path.insert(0, str(ROOT / 'lib' / 'inference'))

MODELS = AI_DIR / 'faces'
DETECTOR = MODELS / 'face_detection_yunet_2023mar.onnx'
RECOGNIZER = MODELS / 'face_recognition_sface_2021dec.onnx'
PEOPLE = CACHE / 'people.json'

STEP = 2            # seconds between frames
# The picture a face was found in is this long after the face's saved time.
# FFmpeg's fps filter gives, for sample i, the frame nearest the middle of its
# 2-second slot, not the one at its start (measured 2026-12-30: saved boxes match
# the frame 1.0 s later, and no other offset). Saved times keep the old meaning,
# so tapes already scanned stay valid; code that shows the exact frame adds this.
FRAME_DELAY = STEP / 2
WIDTH, HEIGHT = 720, 540   # square pixels for 4:3 video
SMALLEST = 36       # faces narrower than this (pixels) are too blurry on VHS
SAME_GROUP = 0.40   # cosine similarity to join a group (SFace suggests 0.363)
MERGE_GROUPS = 0.70 # merge two groups whose average faces are this similar
SAME_NAME = 0.45    # median similarity needed to suggest a name
CLEAR_LEAD = 0.05   # how far ahead of the next name a suggestion must be
MIN_FRAMES = 2      # frames a person must appear in for an event to list them
MIN_SUGGEST = 4     # faces a group needs before a name is suggested; tiny groups mislead
SAME_TAPE = 0.55    # score to suggest a name to another group on the same tape; at 0.50
                    # Tape 3 showed some wrong matches (checked by eye 2026-12-25)


def available():
    if not (DETECTOR.exists() and RECOGNIZER.exists()):
        return False
    try:
        import cv2  # noqa: F401
        return True
    except ImportError:
        return False


def cache_file(path):
    return base(path).with_suffix('.faces.npz')


def frames(path, length, step=STEP):
    """(time, BGR frame) every `step` seconds through the tape."""
    for source, start, seconds, offset in tapes.spans(path, 0, length):
        cmd = ff('-v', 'error', '-ss', start, '-i', source, '-t', seconds, '-an',
                 '-vf', f'fps=1/{step},yadif,scale={WIDTH}:{HEIGHT}', '-pix_fmt', 'bgr24', '-f', 'rawvideo', 'pipe:1')
        size = WIDTH * HEIGHT * 3
        with sp.Popen(cmd, stdout=sp.PIPE) as proc:
            i = 0
            while True:
                raw = proc.stdout.read(size)
                if len(raw) < size:
                    break
                yield offset + i * step, np.frombuffer(raw, np.uint8).reshape(HEIGHT, WIDTH, 3)
                i += 1


def group_faces(vectors, times=None):
    """Group number for each face. Greedy: each face joins the group it matches best on average.

    times (one per face) adds a rule that is never wrong: two faces in the same
    frame are two different people, so a face never joins a group that already
    has a face from its frame, and groups that share a frame are never merged.
    It matters most for relatives, who look alike.
    """
    if times is None:
        times = np.arange(len(vectors), dtype=float)   # every face in its own frame: no rule
    members, frames = [], []
    for k, v in enumerate(vectors):
        best, score = None, 0.0
        for g, index in enumerate(members):
            if times[k] in frames[g]:
                continue
            s = float(np.mean(vectors[index] @ v))
            if s > score:
                best, score = g, s
        if best is not None and score >= SAME_GROUP:
            members[best].append(k)
            frames[best].add(times[k])
        else:
            members.append([k])
            frames.append({times[k]})
    members = merge_similar(vectors, members, times)
    # Number the groups biggest first.
    members.sort(key=len, reverse=True)
    label = np.full(len(vectors), -1)
    for g, index in enumerate(members):
        label[index] = g
    return label


def merge_similar(vectors, members, times=None):
    """Merge groups whose average faces are very similar.

    The first pass splits a person when the lighting or angle changes. On Tape 3
    the same person's groups scored 0.87 and 0.92 against each other, and
    different people at most 0.45, so MERGE_GROUPS = 0.70 leaves a wide margin.
    """
    members = [list(m) for m in members]
    frames = [set(times[m].tolist()) if times is not None else set() for m in members]
    while len(members) > 1:
        centres = np.array([vectors[m].mean(axis=0) for m in members])
        centres /= np.maximum(np.linalg.norm(centres, axis=1, keepdims=True), 1e-9)
        similarity = centres @ centres.T
        np.fill_diagonal(similarity, -1)
        # Groups seen in the same frame are different people.
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                if frames[a] & frames[b]:
                    similarity[a, b] = similarity[b, a] = -1
        i, j = np.unravel_index(int(np.argmax(similarity)), similarity.shape)
        if similarity[i, j] < MERGE_GROUPS:
            break
        members[min(i, j)] += members.pop(max(i, j))
        frames[min(i, j)] |= frames.pop(max(i, j))
    return members


def scan(path, length, progress=None, cancelled=lambda: False):
    """Find and group every face on the tape, save them, and return the saved arrays.

    progress(seconds_done, length) is called as frames are read. Nothing is
    saved when cancelled.
    """
    import cv2
    detector = cv2.FaceDetectorYN.create(str(DETECTOR), '', (WIDTH, HEIGHT), 0.85, 0.3, 5000)
    recognizer = cv2.FaceRecognizerSF.create(str(RECOGNIZER), '')
    times, boxes, vectors, crops = [], [], [], []
    for t, image in frames(path, length):
        if cancelled():
            return None
        _, found = detector.detect(image)
        for face in (found if found is not None else []):
            if min(face[2], face[3]) < SMALLEST:
                continue
            aligned = recognizer.alignCrop(image, face)
            vector = recognizer.feature(aligned)[0]
            times.append(t)
            boxes.append(face[:4].astype(int))
            vectors.append(vector / max(np.linalg.norm(vector), 1e-9))
            # Keep a small picture for the People window.
            crops.append(cv2.resize(aligned, (72, 72))[:, :, ::-1])
        if progress:
            progress(t, length)
    vectors = np.array(vectors, np.float32).reshape(-1, 128)
    result = dict(t=np.array(times, np.float32), box=np.array(boxes, np.int16).reshape(-1, 4),
                  vec=vectors, crop=np.array(crops, np.uint8).reshape(-1, 72, 72, 3),
                  group=group_faces(vectors, np.array(times, np.float32)))
    with open(cache_file(path), 'wb') as file:
        np.savez_compressed(file, **result)
    return result


def load(path):
    """The saved faces for a tape, or None if it has not been scanned."""
    file = cache_file(path)
    if not file.exists():
        return None
    with np.load(file) as saved:
        return {k: saved[k] for k in saved.files}


def ranked_groups(faces, events):
    """[(group, events it appears in, seconds on screen)] with the most important first."""
    ranked = []
    for g in range(int(faces['group'].max()) + 1 if len(faces['group']) else 0):
        times = faces['t'][faces['group'] == g]
        seen_in = sum(1 for e in events if np.count_nonzero((times >= e['start']) & (times < e['end'])) >= MIN_FRAMES)
        ranked.append((g, seen_in, len(np.unique(times)) * STEP))
    ranked.sort(key=lambda r: (-r[1], -r[2]))
    return ranked


# Names ----------------------------------------------------------------------------

def read_people():
    """{tape key: {'faces': path of its faces file, 'names': {group: name}}}."""
    try:
        return json.loads(PEOPLE.read_text(encoding='utf8'))
    except (OSError, ValueError):
        return {}


def names_for(path):
    """{group number: name} the user gave on this tape."""
    entry = read_people().get(cache_file(path).stem, {})
    return {int(g): n for g, n in entry.get('names', {}).items()}


def save_names(path, names):
    """Store {group number: name} for this tape. Empty names are left out."""
    people = read_people()
    key = cache_file(path).stem
    kept = {str(g): ' '.join(n.split()) for g, n in names.items() if n.strip()}
    if kept:
        people[key] = {'faces': str(cache_file(path)), 'names': kept}
    else:
        people.pop(key, None)
    tmp = PEOPLE.with_suffix('.tmp')
    tmp.write_text(json.dumps(people, indent=2), encoding='utf8')
    tmp.replace(PEOPLE)


def references(skip=None):
    """{name: array of face vectors} from every tape the user has named, except `skip`."""
    found = {}
    for key, entry in read_people().items():
        if key == skip:
            continue
        try:
            with np.load(entry['faces']) as saved:
                vectors, groups = saved['vec'], saved['group']
        except (OSError, ValueError, KeyError):
            continue
        for g, name in entry['names'].items():
            found.setdefault(name, []).append(vectors[groups == int(g)])
    return {name: np.concatenate(parts) for name, parts in found.items()}


def suggest_names(path, faces):
    """{group: (name, score)} for groups that clearly match someone named on another tape.

    Each face is compared with every reference face of a person and keeps its
    best match; the group's score is the median of those. A person has many
    reference faces (several tapes, several ages), so a new face only needs to
    look like one of them.
    """
    known = references(skip=cache_file(path).stem)
    if not known:
        return {}
    suggestions = {}
    for g in range(int(faces['group'].max()) + 1 if len(faces['group']) else 0):
        vectors = faces['vec'][faces['group'] == g]
        if len(vectors) < MIN_SUGGEST:
            continue
        scores = sorted(((float(np.median((vectors @ ref.T).max(axis=1))), name) for name, ref in known.items()), reverse=True)
        best, name = scores[0]
        runner_up = scores[1][0] if len(scores) > 1 else 0.0
        if best >= SAME_NAME and best - runner_up >= CLEAR_LEAD:
            suggestions[g] = (name, best)
    return suggestions


def boxes_near(faces, group, start, end):
    """Where a person's face is in each sampled frame from start to end, for drawing
    a box on the video: [(tape time of the frame, (x, y, w, h))], earliest first.

    x, y, w and h are fractions of the picture, so they fit any display size.
    """
    times = faces['t'] + FRAME_DELAY
    inside = np.flatnonzero((faces['group'] == group) & (times >= start) & (times <= end))
    scale = np.array([WIDTH, HEIGHT, WIDTH, HEIGHT], np.float32)
    return [(float(times[i]), tuple((faces['box'][i] / scale).tolist())) for i in sorted(inside, key=lambda i: times[i])]


def event_people(faces, names, event):
    """Names seen in at least MIN_FRAMES frames of the event, most seen first."""
    inside = (faces['t'] >= event['start']) & (faces['t'] < event['end'])
    counts = {}
    for g, name in names.items():
        frames_seen = len(np.unique(faces['t'][inside & (faces['group'] == g)]))
        counts[name] = counts.get(name, 0) + frames_seen
    return [name for name, n in sorted(counts.items(), key=lambda x: -x[1]) if n >= MIN_FRAMES]


def regroup(path):
    """Group a scanned tape again with the current rules, keeping its names.

    Use after changing the grouping. Each old named group passes its name to
    the new group that holds most of its faces. Returns the new faces dict.
    """
    faces = load(path)
    if faces is None:
        return None
    old_names = names_for(path)
    new_group = group_faces(faces['vec'], faces['t'])
    names = {}
    for old, name in old_names.items():
        inside = new_group[faces['group'] == old]
        if len(inside):
            names.setdefault(int(np.bincount(inside).argmax()), name)
    faces['group'] = new_group
    with open(cache_file(path), 'wb') as file:
        np.savez_compressed(file, **faces)
    save_names(path, names)
    return faces


def matching_groups(faces, named, candidates):
    """{candidate group: name} for unnamed groups on the same tape that clearly look like a named one.

    named is {group: name}. When the user names a group, other groups of the
    same person (split by lighting or angle, but not similar enough for
    merge_similar) get the name as a suggestion. A candidate is scored against
    each name like suggest_names, needs SAME_TAPE, and must lead the next name
    by CLEAR_LEAD.
    """
    by_name = {}
    for g, name in named.items():
        by_name.setdefault(name, []).append(faces['vec'][faces['group'] == g])
    references = {name: np.concatenate(parts) for name, parts in by_name.items()}
    found = {}
    for g in candidates:
        vectors = faces['vec'][faces['group'] == g]
        if g in named or len(vectors) < MIN_SUGGEST or not references:
            continue
        scores = sorted(((float(np.median((vectors @ ref.T).max(axis=1))), name) for name, ref in references.items()), reverse=True)
        best, name = scores[0]
        runner_up = scores[1][0] if len(scores) > 1 else 0.0
        if best >= SAME_TAPE and best - runner_up >= CLEAR_LEAD:
            found[g] = name
    return found


def remove_faces(path, faces, indices):
    """Move faces the user marked "not this person" out of their groups and save.

    The marked faces from one group move together into one new group, numbered
    after the existing groups so the names already given keep their numbers.
    They are often one other person (a grandfather mixed in with a father, for
    example), so the new group can then be named. Nothing is deleted. Returns a
    new faces dict; the caller's is left alone.
    """
    indices = sorted(set(int(i) for i in indices))
    if not indices:
        return faces
    groups = faces['group'].copy()
    next_group = int(groups.max()) + 1
    new_group = {}
    for i in indices:
        old = int(faces['group'][i])
        if old not in new_group:
            new_group[old] = next_group
            next_group += 1
        groups[i] = new_group[old]
    faces = dict(faces, group=groups)
    with open(cache_file(path), 'wb') as file:
        np.savez_compressed(file, **faces)
    return faces
