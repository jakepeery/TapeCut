"""Frame-addressed joins for matching MPEG captures. All times use the video clock."""
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
import subprocess
import tempfile
import shutil

from engine import ff, np
from batch import identity
import av

HZ = 8000
AUDIO = 48000
FLAC_BLOCK = 4608  # FFmpeg's usual FLAC block size for 48 kHz sound


CAPTURE_SUFFIXES = ('.mpg', '.mpeg')


def part_of(stem):
    """Split a capture name into (name, part): 'Tape 46' -> ('tape 46', 0),
    'Tape 46.5' -> ('tape 46', 5), 'Tape 46.6' -> ('tape 46', 6).

    Parts 5 to 9 continue the capture before them: Tape 46, then Tape 46.5,
    then Tape 46.6. Other names are their own part 0.
    """
    import re
    stem = stem.casefold()
    found = re.fullmatch(r'(.*\d)\.([5-9])', stem)
    if found:
        return found[1], int(found[2])
    # A later capture of the rest of a tape: Tape 28_1, Tape 28_2.
    found = re.fullmatch(r'(.*\d)_([1-4])', stem)
    return (found[1], int(found[2])) if found else (stem, 0)


def previous_part(stem):
    """The (name, part) of the capture this one continues, or None if it starts a tape."""
    name, part = part_of(stem)
    if not part:
        return None
    return (name, 0) if part in (1, 5) else (name, part - 1)


def pair(paths):
    """The two captures to join, in order.

    One selected capture is paired with the single capture it continues or that
    continues it (Tape 2 with Tape 2.5, Tape 46.5 with Tape 46.6). Two selected
    captures from one folder are joined in name order; the join check compares
    the overlap itself before anything is saved.
    """
    paths = list(map(Path, paths))
    if len(paths) == 1:
        p = paths[0]
        siblings = [q for q in p.parent.iterdir() if q.suffix.lower() in CAPTURE_SUFFIXES and q != p]
        before = [q for q in siblings if previous_part(p.stem) == part_of(q.stem)]
        after = [q for q in siblings if previous_part(q.stem) == part_of(p.stem)]
        if len(before) + len(after) == 1:
            paths = [*before, p, *after]
    if len(paths) == 2:
        a, b = sorted(paths, key=lambda q: part_of(q.stem))
        if (a.parent == b.parent and all(q.suffix.lower() in CAPTURE_SUFFIXES for q in (a, b))
                and a.is_file() and b.is_file() and not a.samefile(b)):
            return a, b
    raise ValueError('Select two captures from one folder, such as Tape 2.mpg and Tape 2.5.mpg.')


@dataclass(frozen=True)
class Capture:
    path: Path
    source: tuple
    rate: Fraction
    frames: int
    size: tuple
    fields: str

    def check(self):
        if tuple(identity(self.path)) != self.source:
            raise ValueError('A capture changed. Reopen the join.')

    @property
    def length(self):
        return float(self.frames/self.rate)


def probe(path):
    source = tuple(identity(path))
    with av.open(str(path)) as c:
        if not c.streams.video or not c.streams.audio:
            raise ValueError('Join review needs both picture and audio in each capture.')
        v = c.streams.video[0]
        rate = v.average_rate
        if not v.duration or not rate or not 20 <= rate <= 60:
            raise ValueError('Could not establish the video clock.')
        frames = round(v.duration*v.time_base*rate)
        size = (v.cctx.width,v.cctx.height,v.sample_aspect_ratio)
    info = subprocess.run(ff('-i',path),capture_output=True).stderr.decode(errors='replace')
    line = next((s for s in info.splitlines() if 'Video:' in s),'')
    order = next((f for f in ('top first','bottom first','progressive') if f in line),'unknown')
    return Capture(Path(path),source,rate,frames,size,order)


def read(args):
    result = subprocess.run(ff('-v','error',*args,'pipe:1'),capture_output=True,timeout=90)
    if result.returncode or not result.stdout:
        raise ValueError(result.stderr.decode(errors='replace')[-300:] or 'Unreadable media window.')
    return result.stdout


def samples(path, start, seconds, hz=HZ):
    # Keep video mapped. Audio-only decoding can rebase an initial 24 ms MP2 delay to zero.
    data = read(['-ss',start,'-t',seconds,'-i',path,
                 '-map','0:v:0','-c:v','copy','-f','null','-','-map','0:a:0','-af',
                 f'aresample={hz}:async=1:first_pts=0','-ac',1,'-f','s16le'])
    return np.frombuffer(data,'<i2').astype('f')


def match_audio(x,y):
    """Phase correlation for delay, then verify waveform agreement in separate windows."""
    n = 1 << (len(x)+len(y)-1).bit_length()
    cross = np.fft.rfft(np.diff(x),n)*np.fft.rfft(np.diff(y),n).conj()
    corr = np.fft.irfft(cross/np.maximum(abs(cross),1),n)
    peak = int(corr.argmax())
    if corr[peak] < .012:
        raise ValueError('No reliable audio overlap. The files may have a gap or a different transfer.')
    delay = peak if peak < n//2 else peak-n
    lo,hi = max(0,-delay),min(len(y),len(x)-delay)
    if hi-lo < 6*HZ:
        raise ValueError('Too little common audio to verify this join.')
    scores=[]
    for i in np.linspace(lo,hi-2*HZ,5,dtype=int):
        a,b = x[i+delay:i+delay+2*HZ],y[i:i+2*HZ]
        if min(a.std(),b.std())>10:
            scores.append(float(np.corrcoef(a,b)[0,1]))
    if sum(s>.55 for s in scores)<3:
        raise ValueError('Audio does not agree across enough independent samples.')
    return delay/HZ,lo/HZ,hi/HZ


def match_edges(x,y):
    """Retry shorter suffix/prefix pairs when unrelated material buries a short repeat."""
    try:
        return match_audio(x,y)
    except ValueError as original:
        for seconds in (60,24):
            length=seconds*HZ
            skip=max(0,len(x)-length)
            if not skip and len(y)<=length:
                continue
            try:
                delay,lo,hi=match_audio(x[skip:],y[:length])
            except ValueError:
                continue
            return delay+skip/HZ,lo,hi
        raise original


def pictures(cap, frame, count):
    data = read(['-ss',float(frame/cap.rate),'-i',cap.path,'-an','-vf',
                 f'fps={cap.rate}:start_time=0,scale=80:60:flags=area',
                 '-frames:v',count,'-pix_fmt','gray','-f','rawvideo'])
    return np.frombuffer(data,'u1').reshape(-1,60,80)[:,4:-5,5:-5].astype('f')


def boundary_picture(cap,frame):
    from PIL import Image
    if not 0<=frame<cap.frames:
        raise ValueError('Frame outside capture.')
    seek=max(0,frame-30)
    data=read(['-ss',float(seek/cap.rate),'-i',cap.path,'-an','-vf',
               f'fps={cap.rate}:start_time=0,trim=start_frame={frame-seek},scale=352:264',
               '-frames:v',1,'-pix_fmt','rgb24','-f','rawvideo'])
    return Image.frombytes('RGB',(352,264),data)


def frame_shift(x,y,limit=8):
    """Compare moving picture detail. Flat leaders and ambiguous repeats get no vote."""
    if len(x)!=len(y) or len(x)<2*limit+10:
        return None
    mid=y[limit:-limit]
    if mid.std(axis=(1,2)).mean()<9:
        return None
    errors=np.array([np.abs(x[i:i+len(mid)]-mid).mean() for i in range(2*limit+1)])
    best,second=np.argsort(errors)[:2]
    if errors[best]>6 or errors[second]-errors[best]<max(.08,.12*errors[best]):
        return None
    return int(best)-limit


@dataclass(frozen=True)
class Join:
    left: Capture
    right: Capture
    out_frame: int  # first excluded on the left
    in_frame: int   # first included on the right
    audio_offset: float | None
    # Explicit manual adjustment in presentation time. Positive means play B later.
    delay_ms: float | None = None
    # Set when the user saved a join the sync check could not confirm, after watching it.
    # Separate captures of one tape (Tape 28 and Tape 28_1) never match frame for frame.
    accepted_by_eye: bool = False

    @property
    def offset(self):
        return float((self.out_frame-self.in_frame)/self.left.rate)

    @property
    def overlap(self):
        return self.left.length-self.offset

    @property
    def mismatch(self):
        if self.audio_offset is None:
            raise ValueError('No measured sound offset. Choose a manual delay.')
        return self.offset-self.audio_offset

    @property
    def sound_delay(self):
        return -1000*self.mismatch if self.delay_ms is None else self.delay_ms

    def adjusted(self,out_frame,in_frame,delay_ms):
        updated=replace(self,out_frame=out_frame,in_frame=in_frame,delay_ms=delay_ms)
        updated.validate()
        return updated

    def validate(self):
        a,b=self.left,self.right
        a.check()
        b.check()
        if not (0<self.out_frame<=a.frames and 0<=self.in_frame<b.frames):
            raise ValueError('Cut outside capture.')
        if self.delay_ms is None and abs(self.mismatch)*float(a.rate)>1:
            raise ValueError(f'Picture and sound disagree by {abs(self.mismatch)*1000:.1f} ms. Manual review required.')
        if not -250<=self.sound_delay<=250:
            raise ValueError('Set the part 2 audio delay between −250 and +250 ms.')


# Longest stretch of a picture match used for the sound search. Longer windows
# cost more time without making the delay estimate any better.
RUN_SECONDS = 240


def prepare(a, b, window=240, fingerprints=None):
    """Probe both captures and propose a join.

    Returns (join, reason). reason is None for a confident match. Otherwise the
    join holds starting points for manual review and reason says what failed.

    Two searches run in order:
    1. Sound at the edges: the last `window` seconds of part 1 against the first
       `window` seconds of part 2. Fast, and enough for most continuations.
    2. Picture fingerprints across both whole files (the same cached one-per-second
       fingerprints that Find visual overlaps uses). This finds overlaps of any
       length and overlaps broken up by skips. Each matching stretch is then checked
       with sound and frames exactly like the first search.

    fingerprints is for tests: a function from path to fingerprint array.
    """
    a, b = probe(a), probe(b)
    if (a.size, a.rate, a.fields) != (b.size, b.rate, b.fields) or a.fields == 'unknown':
        raise ValueError('Join needs matching picture sizes, frame rates and field order.')
    unmatched = Join(a, b, a.frames, 0, None, 0.)

    try:
        return propose(a, b, window), None
    except ValueError as exc:
        edge_reason = str(exc)

    try:
        runs = overlap_runs(a, b, fingerprints)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return unmatched, f'{edge_reason} The picture search also failed: {exc}'
    if not runs:
        return unmatched, f'{edge_reason} No matching pictures were found anywhere in part 1 either.'

    run_reason = ''
    for run in runs:
        try:
            return propose_from_run(a, b, run), None
        except ValueError as exc:
            run_reason = run_reason or str(exc)

    # Pictures line up but the sound disagrees with them. That happens when one
    # capture's sound and picture drifted apart (Tape 42 has about 100 dropouts that
    # skip slightly different amounts of each). Line up the frames exactly and let
    # each part keep its own sound; the user watches the preview and decides.
    for run in runs:
        try:
            join = picture_join(a, b, run)
        except (ValueError, OSError, subprocess.SubprocessError):
            continue
        a_start, b_start, seconds = run
        return join, (f'The pictures match exactly (part 1 {clock(a_start)} = part 2 {clock(b_start)} for {seconds} s), '
                      'but the sound does not line up with them. One capture\'s sound has probably '
                      'drifted from its picture, often after dropouts. The points line up the pictures and each part '
                      'keeps its own sound, so the sound may jump slightly at the join. Preview it, try another spot '
                      'if needed, and save if it looks and sounds right.')

    # Pictures line up roughly but could not be verified. Start manual review at
    # the latest picture match instead of at the very end of part 1.
    a_start, b_start, seconds = runs[0]
    middle = seconds / 2
    join = Join(a, b, round((a_start + middle) * a.rate), round((b_start + middle) * b.rate), None, 0.)
    reason = (f'Pictures line up at part 1 {clock(a_start)} = part 2 {clock(b_start)} for {seconds} s, '
              f'but the automatic check failed: {run_reason} The points start inside that match.')
    return join, reason


def clock(seconds):
    seconds = int(seconds)
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'


def overlap_runs(a, b, fingerprints=None):
    """Stretches where part 2 repeats the end of part 1, latest first.

    Each run is (part 1 start, part 2 start, length), all in whole seconds.
    Runs that would not make part 2 continue past the end of part 1 are dropped:
    those are repeated title cards, look-alike scenes or a duplicate transfer.
    Latest first, so the join keeps as much of part 1 as possible.
    """
    from visual import signature, index, matches
    fingerprint = fingerprints or signature
    found = matches(index(fingerprint(a.path)), index(fingerprint(b.path)))
    runs = []
    for a_start, b_start, seconds, _hits in found:
        offset = a_start - b_start  # part 1 time minus part 2 time
        if offset > 0 and offset + b.length > a.length:
            runs.append((a_start, b_start, seconds))
    return sorted(runs, key=lambda run: run[0] + run[2], reverse=True)


def propose_from_run(a, b, run):
    """Verify one picture-matched stretch with sound and frames."""
    a_start, b_start, seconds = run
    # Fingerprint edges are only accurate to about a second, so stay inside.
    # Use the end of the run, the part closest to the end of part 1.
    length = min(seconds - 2, RUN_SECONDS)
    if length < 8:
        raise ValueError('The matching stretch is too short to check the sound.')
    a_from = a_start + seconds - 1 - length
    b_from = b_start + seconds - 1 - length
    x = samples(a.path, a_from, length)
    y = samples(b.path, b_from, length)
    delay, lo, hi = match_audio(x, y)
    return verified_join(a, b, a_from + delay - b_from, b_from + lo, b_from + hi)


# How far (in frames) a picture-first search looks around the fingerprint match,
# which is only accurate to about a second.
PICTURE_SEARCH = 45


def picture_join(a, b, run):
    """Line up the frames of a picture-matched stretch exactly, ignoring the sound.

    Three places in the stretch must agree on the same frame shift (within one
    frame). The cut goes in the middle of the stretch with no audio delay, so each
    part plays its own sound.
    """
    a_start, b_start, seconds = run
    if seconds < 12:
        raise ValueError('The matching stretch is too short.')
    rate = a.rate
    rough = round((a_start - b_start) * rate)
    count = 2 * PICTURE_SEARCH + 40
    votes = []
    for t in np.linspace(b_start + 2, b_start + seconds - 6, 3):
        frame = round(t * rate)
        shift = frame_shift(pictures(a, rough + frame - PICTURE_SEARCH, count),
                            pictures(b, frame - PICTURE_SEARCH, count), PICTURE_SEARCH)
        if shift is not None:
            votes.append(shift)
    if len(votes) < 2 or max(votes) - min(votes) > 1:
        raise ValueError('No stable picture match across the overlap.')
    shift = sorted(votes)[len(votes) // 2]
    first = round((b_start + seconds / 2) * rate)
    join = Join(a, b, first + rough + shift, first, None, 0.0)
    join.validate()
    return join


def propose(a, b, window=240):
    """Match sound at the edges: the end of part 1 against the start of part 2."""
    start = max(0, a.length - window)
    x = samples(a.path, start, window)
    y = samples(b.path, 0, window)
    delay, lo, hi = match_edges(x, y)
    return verified_join(a, b, start + delay, lo, hi)


def verified_join(a, b, audio_offset, lo, hi):
    """Confirm a coarse sound match with pictures, refine it and place the cut.

    audio_offset is part 1 time minus part 2 time from the 8 kHz sound match.
    lo and hi bound the shared stretch in part 2 seconds. The cut goes in its middle.
    """
    rate = a.rate
    rough = round(audio_offset * rate)
    if rough <= 0 or rough + b.frames <= a.frames:
        raise ValueError('Possible duplicate or reversed captures. No new ending verified.')

    # Three independent picture checks must agree on the same frame shift.
    votes = []
    count = round(2 * rate)
    for t in np.linspace(lo + .4, hi - 2.5, 3):
        frame = round(t * rate)
        shift = frame_shift(pictures(a, rough + frame, count), pictures(b, frame, count))
        if shift is not None:
            votes.append(shift)
    if len(votes) < 2 or len(set(votes)) != 1:
        raise ValueError('No stable picture match across the overlap. Review both originals.')

    first = round((lo + hi) / 2 * rate)
    # Refine the coarse 8 kHz delay against native-rate samples near the cut.
    start_b = round(((lo + hi) / 2 - 1) * AUDIO)
    start_a = start_b + round(audio_offset * AUDIO)
    u = samples(a.path, start_a / AUDIO, 2, AUDIO)
    v = samples(b.path, start_b / AUDIO, 2, AUDIO)
    if len(u) == len(v) == 2 * AUDIO and min(u.std(), v.std()) > 10:
        scores = [np.corrcoef(u[8 + k:len(u) - 8 + k], v[8:-8])[0, 1] for k in range(-6, 7)]
        if max(scores) > .75:
            audio_offset = (start_a - start_b + int(np.argmax(scores)) - 6) / AUDIO
    return Join(a, b, first + rough + votes[0], first, audio_offset)


def detect(a,b,window=240):
    join,reason=prepare(a,b,window)
    if reason:raise ValueError(reason)
    join.validate()
    return join


def encode(cmd,stream,total,progress=None,started=None):
    """Run FFmpeg, report percent from -progress lines and keep other stderr for errors."""
    import collections
    import re
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    with subprocess.Popen(cmd,stdout=stream,stderr=subprocess.PIPE,creationflags=flags) as proc:
        if started:started(proc)
        errors=collections.deque(maxlen=40)
        last=-1
        for raw in proc.stderr:
            line=raw.decode(errors='replace').rstrip()
            match=re.fullmatch(r'out_time_us=(\d+)',line)
            if match:
                percent=min(99,int(int(match[1])/1e6/max(total,1e-6)*100))
                if progress and percent!=last:
                    progress(f'Saving {percent}%')
                    last=percent
            elif not re.fullmatch(r'\w+=\S*',line):
                errors.append(line)
        code=proc.wait()
    return code,'\n'.join(errors)


def render(join,target,seconds=None,*,progress=None,started=None):
    """Write a new file only. Preview and full export use the same source time filters.
    progress receives short status text; started receives the FFmpeg process so a
    caller can stop it. A stopped encode raises and leaves no output file."""
    join.validate()
    a,b=join.left,join.right
    target=Path(target)
    if target.exists():raise FileExistsError('Choose a new file. Existing files are never replaced.')
    if target.suffix.lower()!='.mkv':raise ValueError('Choose a .mkv output.')
    rate=a.rate
    count=round(seconds*rate) if seconds else max(a.frames,b.frames)
    ranges=[(a,max(0,join.out_frame-count),join.out_frame),
            (b,join.in_frame,min(b.frames,join.in_frame+count))]
    if not seconds and shutil.disk_usage(target.parent).free<2*(a.source[0]+b.source[0]):
        raise ValueError('Please choose a drive with more free space for the new video.')
    args=[]
    filters=[]
    for i,(cap,first,end) in enumerate(ranges):
        # Seek early, then trim both tracks on one clock. Retain the original audio start delay.
        seek=max(0,first-round(2*rate))
        length=end-first
        args.extend(['-ss',float(seek/rate),'-t',float((end-seek)/rate)+.5,'-i',cap.path])
        skip=first-seek
        # Delay B by reading earlier samples from the overlap, without adding silence.
        begin=round(skip*AUDIO/rate)-(round(join.sound_delay*AUDIO/1000) if i else 0)
        if begin<0:raise ValueError('Insufficient audio before this join.')
        size=round(length*AUDIO/rate)
        filters.extend([
            f'[{i}:v:0]fps={rate}:start_time=0,trim=start_frame={skip}:end_frame={skip+length},setpts=PTS-STARTPTS[v{i}]',
            f'[{i}:a:0]aresample={AUDIO}:async=1:first_pts=0,aformat=channel_layouts=stereo,'
            f'atrim=start_sample={begin}:end_sample={begin+size},asetpts=PTS-STARTPTS,'
            f'apad=pad_len={AUDIO//8},atrim=end_sample={size}[a{i}]'])
    # FLAC takes its block size from the first sound frame. A seek can start on a
    # scrap of a broken MP2 frame (2 samples on Tape 42), which FLAC refuses, so
    # re-pack the sound into even blocks first. This changes no samples or timing.
    filters.extend(['[v0][v1]concat=n=2:v=1:a=0[v]',
                    f'[a0][a1]concat=n=2:v=0:a=1,asetnsamples=n={FLAC_BLOCK}:p=0[a]'])
    field={'top first':['-x264-params','tff=1'],'bottom first':['-x264-params','bff=1']}.get(a.fields,[])
    expected=sum(end-first for _,first,end in ranges)/rate
    with tempfile.TemporaryDirectory(dir=target.parent,ignore_cleanup_errors=True) as tmp:
        output=Path(tmp)/'joined.mkv'
        cmd=ff('-v','error','-nostats','-progress','pipe:2','-n',*args,'-filter_complex',';'.join(filters),
               '-map','[v]','-map','[a]',
               '-c:v','libx264','-preset','veryfast','-crf',16,*field,'-c:a','flac',
               '-f','matroska','-fd',1,'fd:')
        # TapeCut owns the file. Unlike pipe:1, fd: lets FFmpeg seek back to
        # finalize MKV duration and cues without opening a Windows path itself.
        with output.open('xb') as stream:
            code,errors=encode(cmd,stream,float(expected),progress,started)
        if code:
            raise ValueError(errors[-400:] or f'FFmpeg stopped (exit code {code}).')
        if progress:progress('Checking seam')
        join.validate()
        with av.open(str(output)) as c:
            if (not c.duration or abs(c.duration/1e6-float(expected))>.05
                or not c.streams.audio or not c.streams.video):
                raise ValueError('Unexpected joined duration or missing track. Check source timing.')
            for stream in (c.streams.video[0],c.streams.audio[0]):
                duration=stream.metadata.get('DURATION')
                if duration:
                    h,m,s=duration.split(':')
                    if abs(int(h)*3600+int(m)*60+float(s)-float(expected))>.05:
                        raise ValueError(f'Unexpected {stream.type} length. Check source timing.')
        if seconds is None and not join.accepted_by_eye:
            verify(join,output,float(join.out_frame/rate))
        # Windows rename fails if another file appeared after the initial check.
        if target.exists():raise FileExistsError(target)
        output.rename(target)
    return float((ranges[0][2]-ranges[0][1])/rate)

def verify(join,output,seam):
    """Audit the rendered join against continuous original material on both sides."""
    rate=join.left.rate
    # Stay inside the shared material so both sides have a continuous reference.
    half=min(round(4*rate),join.left.frames-join.out_frame-4,join.in_frame-4,
             round(seam*rate)-2,join.right.frames-join.in_frame-4)
    if half<round(1.5*rate):
        raise ValueError('Not enough overlap around the join for a sync test.')
    index=round(seam*rate)-half
    first=join.out_frame-half
    reference=pictures(join.left,first,2*half)
    from types import SimpleNamespace
    result=pictures(SimpleNamespace(path=output,rate=rate),index,2*half)
    for side in (slice(None,half),slice(half,None)):
        shift=frame_shift(reference[side],result[side],3)
        if shift is None or shift!=0:
            raise ValueError('Cannot confirm matching video frames on both sides. Check the originals.')
    seconds=float(2*half/rate)
    x=samples(join.left.path,float(first/rate),seconds)
    y=samples(output,float(index/rate),seconds)
    center=round(seconds*HZ/2)
    delays=[]
    for lo,hi in ((HZ//4,center-HZ//8),(center+HZ//8,2*center-HZ//4)):
        a,b=x[lo:hi],y[lo:hi]
        if len(a)!=hi-lo or len(b)!=hi-lo or min(a.std(),b.std())<10:
            raise ValueError('Too little audible material for a sync test.')
        n=1<<(2*len(a)-1).bit_length()
        cc=np.fft.irfft(np.fft.rfft(a,n)*np.fft.rfft(b,n).conj(),n)
        k=int(cc.argmax())
        lag=k if k<n//2 else k-n
        if cc[k]/(np.linalg.norm(a)*np.linalg.norm(b))<.55:
            raise ValueError('Audio does not match the continuous recording closely enough.')
        if abs(lag)>HZ*.002:
            if lo>center:
                raise ValueError(f'Part 2 needs {1000*lag/HZ:+.3f} ms more audio delay. '
                                 f'Try {join.sound_delay+1000*lag/HZ:+.3f} ms.')
            raise ValueError('Part 1 audio differs from the reference by more than 2 ms.')
        delays.append(1000*lag/HZ)
    return tuple(delays)
