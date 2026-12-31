import sys, os, subprocess as sp, tempfile, re, json, hashlib, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from threading import Lock
from collections import defaultdict
# The program's folder: the repository when run from source (this file is in src/),
# the bundled files when installed.
HERE = Path(__file__).resolve().parent
ROOT = HERE if getattr(sys,'frozen',False) else HERE.parent
sys.path.insert(0,str(HERE.parent/'lib'))  # packages when run from source; absent when installed
import imageio_ffmpeg, numpy as np
import tapes
FF = imageio_ffmpeg.get_ffmpeg_exe()
CACHE = (Path(os.environ['LOCALAPPDATA'])/'TapeCut'/'reviews'
         if getattr(sys,'frozen',False) else ROOT/'reviews')
# A fresh install has no LocalAppData/TapeCut yet; everything saved goes under it.
CACHE.mkdir(parents=True, exist_ok=True)
# Optional AI models (ai_setup.py downloads them). The installed app keeps them
# beside the reviews, since its own folder is replaced on every update.
AI_DIR = (Path(os.environ['LOCALAPPDATA'])/'TapeCut'/'models'
          if getattr(sys,'frozen',False) else ROOT/'lib')
FPS = 8
def _hide_console_windows():
    """Start child processes without a console window on Windows.

    The installed app is a windowed program, so every FFmpeg run would otherwise
    flash a black console window. Rather than pass creationflags at each of the
    many call sites, default it here for every subprocess this app starts. A call
    that sets its own creationflags keeps them.
    """
    if sys.platform != 'win32':
        return
    original = sp.Popen.__init__
    if getattr(original, 'hides_console', False):
        return

    def init(self, *args, **kwargs):
        if not kwargs.get('creationflags'):
            kwargs['creationflags'] = sp.CREATE_NO_WINDOW
        original(self, *args, **kwargs)

    init.hides_console = True
    sp.Popen.__init__ = init


_hide_console_windows()


def ff(*args):
    return [FF,'-nostdin','-hide_banner',*map(str,args)]

DURATION_TIMEOUT = 60  # seconds to wait for FFmpeg to open a capture and report its length

def duration(path):
    """(seconds, has audio). A virtual tape's length comes from its pieces."""
    if tapes.is_tape(path):
        return tapes.load(path).length, True
    try:
        s=sp.run(ff('-i',path),capture_output=True,timeout=DURATION_TIMEOUT).stderr.decode(errors='replace')
    except sp.TimeoutExpired:
        # A sleeping drive or a lost network share would otherwise hang the scan for good.
        raise ValueError(f'{Path(path).name} could not be read in {DURATION_TIMEOUT} seconds. '
                         'Check that its drive or network folder is connected.') from None
    m=re.search(r'Duration: (\d+):(\d+):([\d.]+)',s)
    if not m: raise ValueError(s[-500:])
    return int(m[1])*3600+int(m[2])*60+float(m[3]), 'Audio:' in s

def base(path):
    p=Path(path).resolve()
    if tapes.is_tape(p):
        # A virtual tape's cache must also go stale when one of its sources changes.
        size,mtime=tapes.load(p).identity()
    else:
        stat=p.stat()
        size,mtime=stat.st_size,stat.st_mtime_ns
    key=hashlib.sha256(f'{p}|{size}|{mtime}'.encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True,exist_ok=True)
    return CACHE/key

def audio_levels(stream):
    # One 125 ms mono block per analysis frame. Discard samples immediately.
    blocks=[]
    while data:=stream.read(2000*256):
        n=len(data)//2000
        if n:
            samples=np.frombuffer(data,dtype='<i2',count=n*1000).astype('f').reshape(n,1000)
            blocks.append(10*np.log10(1e-10+(samples**2).mean(1)/32768**2))
    return np.concatenate(blocks) if blocks else np.empty(0)

_capture_locks = defaultdict(Lock)

def serialized_capture(fn):
    """The library and foreground editor may request the same cache files."""
    @wraps(fn)
    def locked(path, *args, **kwargs):
        with _capture_locks[Path(path).resolve()]:
            return fn(path, *args, **kwargs)
    return locked

@serialized_capture
def scan(path, progress=print):
    """Measure picture and sound eight times a second and cache the result.

    A virtual tape is scanned one piece at a time and the pieces are joined, so
    its features line up with tape time.
    """
    dest = base(path).with_suffix('.npz')
    if dest.exists():
        return
    length, audio = duration(path)
    started = time.monotonic()
    state = dict(count=0, previous=None)
    features, levels = [], []

    def report():
        done = state['count'] / FPS
        progress(f'{Path(path).name}   {done / length:.0%}   {done / (time.monotonic() - started):.1f}x')

    if tapes.is_tape(path):
        for source, begin, seconds, _ in tapes.spans(path, 0, length):
            before = state['count']
            piece_features, piece_levels = _scan_source(source, audio, ['-ss', begin, '-t', seconds], state, report)
            frames = state['count'] - before
            features += piece_features
            # Keep each piece's sound the same length as its picture so later pieces stay aligned.
            fitted = np.full(frames, -20.)
            fitted[:min(frames, len(piece_levels))] = piece_levels[:frames]
            levels.append(fitted)
    else:
        features, piece_levels = _scan_source(path, audio, [], state, report)
        levels.append(piece_levels)

    count = state['count']
    db = np.full(count, -20.)
    if audio:
        result = np.concatenate(levels) if levels else np.empty(0)
        if not len(result):
            raise ValueError('No audio samples decoded. Check the capture.')
        n = min(count, len(result))
        db[:n] = result[:n]
    temp = dest.with_suffix('.tmp.npz')
    np.savez(temp, f=np.concatenate(features), db=db, length=length, elapsed=time.monotonic() - started)
    temp.replace(dest)


def _scan_source(path, audio, window, state, report):
    """Decode one file (or one window of it) and return (feature chunks, sound levels).

    state carries the frame count and the last frame between calls, so motion is
    measured continuously across the pieces of a virtual tape.
    """
    cmd = ff('-loglevel', 'quiet' if audio else 'error', '-threads', '4', '-lowres', '2', *window, '-i', path,
             '-map', '0:v:0', '-vf', 'fps=8,scale=80:60:flags=bilinear', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1')
    if audio:
        cmd += ['-map', '0:a:0', '-af', 'aresample=8000:async=1:first_pts=0', '-ac', '1', '-f', 's16le', 'pipe:2']
    chunks = []
    first = state['count']
    # Reserve descriptor 2 for binary audio with FFmpeg logging disabled.
    # Drain both pipes concurrently so neither output can block the other.
    with sp.Popen(cmd, stdout=sp.PIPE, stderr=sp.PIPE) as proc, ThreadPoolExecutor(1) as pool:
        reader = pool.submit(audio_levels if audio else lambda stream: stream.read(), proc.stderr)
        try:
            while data := proc.stdout.read(80 * 60 * 3 * 128):
                x = np.frombuffer(data, np.uint8).reshape(-1, 60, 80, 3)[:, 3:55, 4:76].astype('f')
                y = x @ np.array([.299, .587, .114], dtype='f')
                spatial = np.abs(np.diff(y, axis=2)).mean((1, 2))
                small = x.reshape(len(x), 13, 4, 18, 4, 3).mean((2, 4))
                previous = small[:1] if state['previous'] is None else state['previous']
                change = np.abs(np.diff(small, axis=0, prepend=previous)).mean((1, 2, 3))
                state['previous'] = small[-1:].copy()
                chunks.append(np.column_stack([change, y.mean((1, 2)), y.std((1, 2)), spatial,
                                               x[:, :, :, 2].mean((1, 2)) - x[:, :, :, 0].mean((1, 2))]))
                state['count'] += len(x)
                report()
            if proc.wait() or state['count'] - first < 16:
                detail = '' if audio else reader.result()[-600:].decode(errors='replace')
                raise ValueError(detail or 'FFmpeg could not decode the capture. Check the source and retry.')
            result = reader.result()
        finally:
            if proc.poll() is None:
                proc.kill()
    return chunks, (result if audio else np.empty(0))


if __name__=='__main__':
    for p in sys.argv[1:]: scan(p)

def suggest(f,db):
    """Identify changes relative to local motion on either side."""
    d,light,contrast,texture,blue=f.T
    blank=(contrast<5)&((light<32)|(blue>85)|(light>230))
    silent=db<-62
    points=[]
    def runs(mask):
        return np.flatnonzero(np.diff(np.r_[False,mask,False])).reshape(-1,2)
    for a,b in runs(blank):
        if b-a>=3:
            points.append((120,a,'Signal gap','Event'))
            if b-a>32: points.append((121,b,'Picture returns','Event'))
    for a,b in runs(silent):
        if b-a>=5 and b<len(d) and np.max(d[max(0,b-5):b+4])>18:
            points.append((90,b,'Sound returns','Event' if b-a>=12 else 'Shot'))
    for i in np.flatnonzero(d>21):
        if i<12 or i>=len(d)-12 or d[i]<max(d[i-3:i+4]): continue
        before=slice(i-12,i-2)
        after=slice(i+2,i+12)
        local=max(5,np.median(d[before]),np.median(d[after]))
        ratio=d[i]/local
        change=np.abs(np.median(f[before,1:],0)-np.median(f[after,1:],0))
        shift=change @ [1,.65,.6,.55]
        sound=abs(np.median(db[before])-np.median(db[after]))
        mute=np.min(db[i-3:i+4])<-58
        if ratio<2.4 or (ratio<4 and shift<28 and not mute): continue
        score=min(40,ratio*6)+min(30,shift*.45)+min(15,sound)+15*mute
        if score<38: continue
        event=shift>48 and (sound>=8 or mute) and score>=68
        reason='Picture + audio' if mute or sound>=8 else 'Scene change'
        points.append((score,i,reason,'Event' if event else 'Shot' if score>=53 else 'Ignore'))
    picks=[]
    occupied=np.zeros(len(d),bool)
    for score,i,why,mode in sorted(points,reverse=True):
        if i<8 or i>=len(d)-8 or occupied[i]: continue
        occupied[max(0,i-23):i+24]=True
        picks.append(dict(t=float(i/FPS),why=why,mode=mode))
    return sorted(picks,key=lambda x:x['t'])

def event_model(name):
    """The event model file `name`: the owner's own trained one in the cache, else the
    starter model that ships with TapeCut (trained on one family's 218 cuts), so a
    new user gets learned suggestions too. The path may not exist."""
    own=CACHE/name
    return own if own.is_file() else ROOT/'models'/name

def suggested_events(f,db,path=None):
    """Cut suggestions for a tape nobody has edited yet.

    The detector finds candidate cuts; the event model trained on the owner's own
    edits (learn_events.py) then picks which are events, and the rest become scenes.
    Measured 2026-12-25 on the owner's cuts, each tape held out: the detector alone
    found 31%; CACHE/expanded-Standard.json finds 50 to 52%; CACHE/expanded-Look.json,
    which also checks for places that come back and the same clothes (look.py),
    finds 55% with fewer extra cuts. Look is used when the tape has its look scan.
    Without a trained model the detector's own choice is used.
    """
    rows=suggest(f,db)
    if not rows:
        return rows
    import grouping
    try:
        x=grouping.features(f,db,rows)
        model=event_model('expanded-Standard.json')
        if path is not None and event_model('expanded-Look.json').is_file():
            import look
            saved=look.load(path)
            if saved is not None:
                model=event_model('expanded-Look.json')
                x=np.column_stack([x,look.features(rows,saved)])
        if not model.is_file():
            return rows
        return grouping.classify(rows,x,json.loads(model.read_text()))
    except (ValueError,KeyError,OSError):
        return rows

def save(path,rows,*,tuned=False):
    target=base(path).with_suffix('.tuned.json' if tuned else '.json')
    tmp=target.with_suffix('.tmp')
    tmp.write_text(json.dumps(rows,indent=2))
    tmp.replace(target)

def manual_scenes(rows):
    """Keep rejected and recovered candidates as inactive markers so rescans
    do not promote a previously merged motion cut back into an event."""
    return [dict(r,mode='Ignore') if r['mode']=='Shot' and r.get('manual_scene') is not True
            else r for r in rows]

def suggestion_bounds(target, scan, length):
    """START and END for judging suggestions: the saved trim, else the automatic one."""
    import trim
    saved = target.with_suffix('.trim.json')
    if saved.exists():
        try:
            return tuple(json.loads(saved.read_text()))
        except (OSError, ValueError):
            pass
    return trim.detect(scan['f'], scan['db'], length)


@serialized_capture
def review(path,*,events_only=False):
    target=base(path)
    with np.load(target.with_suffix('.npz')) as z:
        length=float(z['length'])
        if abs(len(z['db'])/8-length)>max(3,length*.01):
            raise ValueError('Stream timing differs from reported duration. Check this capture manually.')
        j=target.with_suffix('.json')
        saved=j.exists()
        rows=json.loads(j.read_text()) if saved else suggested_events(z['f'],z['db'],path)
        from transitions import merge,recover,merge_short_events
        rows=merge(rows,recover(path,z['f']))
        if not saved:
            rows=merge_short_events(rows,suggestion_bounds(target,z,length))
        if events_only:
            rows=manual_scenes(rows) if saved else [r for r in rows if r['mode']=='Event']
    return length,rows

def preview(path,t):
    from PIL import Image
    import io
    import previews  # small stills come from the preview copy when a capture has one
    data=sp.run(ff('-v','error',*previews.seek_input(path,max(0,t)),'-frames:v','1',
                   '-vf','scale=352:264','-f','image2pipe','-c:v','png','pipe:1'),
                capture_output=True,timeout=12).stdout
    return Image.open(io.BytesIO(data)).convert('RGB')

def estimated_bytes(source_size,metadata):
    return source_size+sum(int((b-a)*750000) for a,b,*_ in (metadata or {}).get('highlights',[]))


def export_highlight(path,dst,start,end,log):
    if tapes.is_tape(path):
        spans = tapes.spans(path, start, end)
        if len(spans) == 1:
            # Entirely inside one piece: read the source capture directly.
            source, begin, seconds, _ = spans[0]
            return export_highlight(source, dst, begin, begin + seconds, log)
        from tape_export import encode_highlight
        return encode_highlight(path, dst, start, end, log)
    # Decode from the preceding keyframe for precise in/out points. Pipe the MP4
    # through Python so Windows can restrict ffmpeg's access to output folders.
    cmd=ff('-v','error','-ss',start,'-i',path.resolve(),'-t',round(end-start,3),
           '-map','0:v:0','-map','0:a:0?','-vf','yadif=deint=interlaced,format=yuv420p',
           '-c:v','libx264','-preset','veryfast','-crf',18,'-c:a','aac','-b:a','160k',
           '-movflags','+frag_keyframe+empty_moov+default_base_moof','-f','mp4','pipe:1')
    tmp=dst.with_suffix('.partial')
    with tmp.open('xb') as out,log.open('ab') as err:
        result=sp.run(cmd,stdout=out,stderr=err)
    if result.returncode or not tmp.stat().st_size:
        raise ValueError(f'Highlight export failed for {dst.name}. See {log}')
    import av
    with av.open(str(tmp)) as video:
        if next(video.decode(video=0),None) is None:
            raise ValueError(f'No picture in {dst.name}. See {log}')
    tmp.rename(dst)


def source_size(path):
    """Bytes of media behind a path. For a virtual tape, the total of its source captures."""
    if tapes.is_tape(path):
        return tapes.load(path).identity()[0]
    return Path(path).stat().st_size


def copy_parts(source, start, end, times, work, log, _retry=False):
    """Stream-copy source[start:end] into part files in `work`, split at `times`.

    start and end are source seconds (end None means the end of the file). times
    are seconds after start. Returns [(file, actual start, actual end)] with the
    actual times in seconds after start, as reported by the muxer. Cuts land on
    the nearest available keyframe.
    """
    import csv, shutil
    work = Path(work)
    cmd = ff('-v', 'error', '-n', '-fflags', '+genpts', '-i', Path(source).resolve())
    if start:
        cmd += ['-ss', str(start)]
    if end is not None:
        cmd += ['-to', str(end)]
    cmd += ['-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy', '-f', 'segment']
    if times:
        cmd += ['-segment_times', ','.join(f'{t:.6f}' for t in times)]
    else:
        # One retained event is valid, including a tape with no internal cuts.
        cmd += ['-segment_time', str((end or 0) + 1 if end else 10 ** 7)]
    # Relative output pattern also permits percent signs in parent names.
    cmd += ['-reset_timestamps', '1', '-segment_list', 'segments.csv', 'part%05d.mkv']
    # The log is shared by every export, so look only at what this run adds: an old
    # "permission denied" must not send a different failure to the in-app writer.
    logged_before = log.stat().st_size if log.exists() else 0
    with log.open('ab') as err:
        failed = sp.run(cmd, cwd=work, stderr=err).returncode
    this_run = log.read_bytes()[logged_before:].lower() if failed else b''
    if failed and b'permission denied' in this_run and not any(work.glob('part*.mkv')):
        # Windows may refuse to let FFmpeg create files. Write them from Python instead.
        from stream_export import stream_parts
        # It first copies the wanted stretch to a temporary file and then writes the
        # clips from that, so it needs room for that stretch twice, not the whole capture.
        needed = Path(source).stat().st_size * 2.1 * copied_share(source, start, end)
        if shutil.disk_usage(work).free < needed:
            raise ValueError(f'The in-app writer needs {needed / 1e9:.1f} GB of temporary space, twice the '
                             'part of the capture being exported. Choose a larger destination.')
        with log.open('ab') as err:
            err.write(b'\nRetrying with TapeCut writing the clips directly.\n')
            err.flush()
            stream_parts(cmd[:cmd.index('-f')], work, list(times), err)
            err.write(b'In-app writer completed successfully.\n')
        failed = False
    listing = work / 'segments.csv'
    if failed or not listing.exists():
        raise ValueError(f'Export failed. {log.read_text(errors="replace")[-300:]}\nSee {log}')
    with listing.open() as file:
        parts = [(work / name, float(a), float(b)) for name, a, b in csv.reader(file)]
    listing.unlink()
    if 0 < len(parts) <= len(times) and not _retry:
        return _copy_then_encode(source, start, end, times, work, log, parts)
    if len(parts) != len(times) + 1 or any(b <= a for _, a, b in parts):
        raise ValueError(f'Incomplete export. Review files in {work}')
    return parts


def _copy_then_encode(source, start, end, times, work, log, parts):
    """Finish an export whose last cuts had no keyframe to start a copied clip on.

    A copied clip must start on a keyframe. MPEG captures have one every half
    second, but some MP4 devices space them many seconds apart, and a cut after
    the last keyframe before the end then got no clip: the whole tape failed with
    "Incomplete export". Here the clips that did get a keyframe are copied again,
    ending at the first cut that did not, and each clip after that is re-encoded
    from the source so it starts exactly on its cut.
    """
    made = len(parts)
    for file, _, _ in parts:
        file.unlink()
    begin = start or 0
    finish = end if end is not None else duration(source)[0]
    parts = copy_parts(source, start, begin + times[made - 1], times[:made - 1], work, log, _retry=True)
    edges = [*times[made - 1:], finish - begin]
    for a, b in zip(edges, edges[1:]):
        target = work / f'part{len(parts):05d}.mkv'
        with target.open('xb') as handle, log.open('ab') as err:
            err.write(f'\nNo keyframe for the cut at {begin + a:.3f} s. Re-encoding that clip.\n'.encode())
            err.flush()
            # -ss before -i with a re-encode is frame exact. FFmpeg writes to the open
            # file, never to a path (see the notes: it may not create files here).
            # Sound is re-encoded too (lossless FLAC in even blocks, as for a clip that
            # crosses a tape join): copied sound kept its old start time, which made
            # the clip start late and look as long as the tape up to its end.
            cmd = ff('-v', 'error', '-ss', begin + a, '-i', Path(source).resolve(), '-t', b - a,
                     '-map', '0:v:0', '-map', '0:a:0?', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', 16,
                     '-af', 'asetnsamples=n=4608:p=0', '-c:a', 'flac', '-f', 'matroska', '-fd', 1, 'fd:')
            if sp.run(cmd, stdout=handle, stderr=err).returncode:
                raise ValueError(f'Could not re-encode the clip at {begin + a:.0f} s. See {log}')
        parts.append((target, a, b))
    return parts


def copied_share(source, start, end):
    """The share (0 to 1) of a capture's length that lies between start and end."""
    if not start and end is None:
        return 1.0
    try:
        length = duration(source)[0]
    except ValueError:
        return 1.0
    if length <= 0:
        return 1.0
    return max(0.0, min(1.0, ((length if end is None else end) - (start or 0)) / length))


def copy_kept_parts(source, start, end, cut_times, keep, folder, log):
    """Stream-copy only the kept clips of an ordinary capture into `folder`.

    cut_times are the cut times in source seconds and keep has one True or False
    per clip (len(cut_times) + 1). Each run of kept clips next to each other is
    copied in one pass, so a tape with nothing skipped is still a single pass.
    Returns [(file, actual start, actual end)] in source seconds, in order.
    """
    edges = [start] + list(cut_times) + [end]
    runs = []  # [(first clip, last clip)]
    for index, wanted in enumerate(keep):
        if not wanted:
            continue
        if runs and runs[-1][1] == index - 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    parts = []
    for number, (first, last) in enumerate(runs):
        run_start, run_end = edges[first], edges[last + 1]
        times = [t - run_start for t in edges[first + 1:last + 1]]
        work = folder / f'.run{number}'
        work.mkdir()
        for file, a, b in copy_parts(source, run_start, run_end, times, work, log):
            target = folder / f'part{len(parts):05d}.mkv'
            file.rename(target)
            parts.append((target, run_start + a, run_start + b))
        work.rmdir()
    return parts


def export(path, rows, parent, events_only=False, bounds=None, metadata=None):
    """Export one video per event (and extra highlight videos) into a new folder.

    Ordinary captures are stream-copied in one pass. A virtual tape is exported
    piece by piece from its source captures. Only an event that crosses a seam is
    re-encoded (see tape_export.py).
    """
    import csv, shutil
    path = Path(path)
    from trim import cuts as select_cuts
    from metadata import highlight_files, export_names, kept_clips
    cuts = select_cuts(rows, events_only, bounds)
    stems, names = export_names(path.stem, cuts, metadata)
    highlights = highlight_files(rows, bounds, metadata, stems)
    origin = bounds[0] if bounds else 0
    if not cuts and not bounds:
        raise ValueError('No active boundaries for this export mode.')
    # Clips marked Skip (or titled Delete Me) are never written. File names are
    # planned for every clip first, so the kept clips' names do not change.
    keep = kept_clips(rows, bounds, metadata, events_only)
    if not any(keep) and not highlights:
        raise ValueError('Every event on this tape is marked to skip. Nothing to export.')
    if shutil.disk_usage(parent).free < estimated_bytes(source_size(path), metadata) * 1.05:
        raise ValueError('Insufficient space for the tape and highlights.')
    folder = Path(parent) / (path.stem + ' - ' + time.strftime('%Y%m%d-%H%M%S'))
    root = folder
    for attempt in range(1, 1001):
        try:
            folder.mkdir()
            break
        except FileExistsError:
            folder = root.with_name(f'{root.name} ({attempt})')
    else:
        raise FileExistsError('Could not allocate a fresh export folder.')
    log = folder / 'decoder.log'

    starts = [dict(t=origin, mode='Event', why='Start')] + cuts
    if tapes.is_tape(path):
        from tape_export import tape_parts
        end = bounds[1] if bounds else tapes.load(path).length
        edges = [origin] + [r['t'] for r in cuts] + [end]
        spans = [span for span, wanted in zip(zip(edges, edges[1:]), keep) if wanted]
        parts = tape_parts(path, spans, folder, log) if spans else []
    else:
        parts = copy_kept_parts(path, origin, bounds[1] if bounds else None,
                                [r['t'] for r in cuts], keep, folder, log)
    if len(parts) != sum(keep):
        raise ValueError(f'Incomplete export. Review files in {folder}')
    starts = [row for row, wanted in zip(starts, keep) if wanted]
    kept_names = [name for name, wanted in zip(names, keep) if wanted]

    with (folder / 'index.csv').open('w', newline='', encoding='utf-8-sig') as file:
        writer = csv.writer(file)
        writer.writerow(['file', 'requested_seconds', 'actual_start', 'actual_end', 'reason'])
        for (part, actual_start, actual_end), row, target in zip(parts, starts, kept_names):
            dst = folder / target
            part.rename(dst)
            writer.writerow([dst.relative_to(folder), row['t'], round(actual_start, 6), round(actual_end, 6), row['why']])
        for name, a, b, _event, _title in highlights:
            export_highlight(path, folder / name, a, b, log)
            writer.writerow([name, a, '', '', 'Highlight'])
    if metadata and bounds:
        from metadata import export_csv
        export_csv(folder / 'metadata.csv', rows, bounds, metadata, events_only, (stems, names))
        # Experimental: a Kodi .nfo beside each video so media centres show the details.
        import kodi_nfo
        kodi_nfo.write_all(folder, path.stem, rows, bounds, metadata, events_only, (stems, names))
    if bounds:
        # Experimental: a poster picture per clip for Kodi. Never stops the export.
        try:
            import face_finder, kodi_nfo
            kodi_nfo.write_posters(folder, path, rows, bounds, metadata or {}, events_only, (stems, names),
                                   face_finder.load(path))
        except Exception as exc:
            with log.open('a', encoding='utf8') as file:
                file.write(f'Poster pictures skipped: {exc}\n')
    return folder


def duplicates(folder, progress=print):
    """Read only same-sized candidates. Return matches and unstable paths."""
    from collections import defaultdict
    sizes=defaultdict(list)
    hashes=defaultdict(list)
    skipped=[]
    for root,dirs,files in os.walk(folder,onerror=lambda e:skipped.append(str(e))):
        for name in files:
            path=Path(root)/name
            if path.suffix.lower() not in tapes.CAPTURE_SUFFIXES: continue
            try:
                s=path.stat()
                if s.st_size: sizes[s.st_size].append((path,s.st_mtime_ns))
            except OSError: skipped.append(str(path))
    for size,items in sizes.items():
        if len(items)<2: continue
        for path,mtime in items:
            try:
                progress(f'Checking exact duplicates   /   {path.name}')
                with path.open('rb') as stream:
                    digest=hashlib.file_digest(stream,'sha256').hexdigest()
                hashes[size,digest].append((path,mtime))
            except OSError: skipped.append(str(path))
    groups=[]
    for (size,digest),items in hashes.items():
        matches=[]
        for path,mtime in items:
            try:
                s=path.stat()
                if (s.st_size,s.st_mtime_ns)==(size,mtime):
                    matches.append(str(path))
                    continue
            except OSError: pass
            skipped.append(str(path))
        if len(matches)>1: groups.append((size,matches))
    return groups,skipped
