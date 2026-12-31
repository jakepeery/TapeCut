"""Recover abrupt transitions masked by a burst of camera motion."""
import json
import re
import subprocess
from engine import FPS, base, ff, np
import tapes
from motion import align

def candidates(f):
    d=f[:,0]
    peaks=[]
    for i in np.flatnonzero(d>=40):
        if i<12 or i+12>=len(f):continue
        before=f[i-10:i-1]
        after=f[i+2:i+12]
        fast=np.median(before[:,0])
        slow=np.median(after[:,0])
        if fast<16 or slow>fast*.5 or d[i]<4*max(3,slow):continue
        shift=np.abs(np.median(before,0)-np.median(after,0))
        if shift[4]<30 and shift[1]<50 and shift[2]<24:continue
        if np.median(after[:,2])<8:continue
        peaks.append((float(d[i]),i))
    selected=[]
    for _,i in sorted(peaks,reverse=True):
        if all(abs(i-j)>=FPS for j in selected):selected.append(i)
    return sorted(i/FPS for i in selected)

def locate(frames,pts,center):
    """Look for a break in tracking on both steady and moving backgrounds."""
    if len(frames)<10 or len(pts)!=len(frames):return None
    frames=frames[:,6:-6,8:-8].astype('f')
    diff=np.abs(np.diff(frames,axis=0)).mean((1,2,3))
    gray=frames.mean(3)
    for j in np.argsort(-diff):
        if diff[j]<25:break
        if j<3 or j+4>=len(frames) or abs(pts[j+1]-center)>.32:continue
        context=np.r_[diff[j-3:j-1],diff[j+2:j+4]]
        if diff[j]<1.6*max(3,np.median(context)):continue
        corr=align(gray[j],gray[j+1])[0]
        # Interlaced captures sometimes blend the two scenes for one frame.
        if corr>.65 and align(gray[j],gray[j+2])[0]>.55:continue
        if align(gray[j-1],gray[j+3])[0]>.68:continue
        if align(gray[j+2],gray[j+3])[0]<.7:continue
        return round(float(pts[j+1]),3)
    return None

def verify(path,t):
    start=t-.6
    cmd=ff('-loglevel','info','-threads',2,*tapes.seek_input(path,start),'-an','-t',1.2,
           '-vf','scale=96:72:flags=area,showinfo','-fps_mode','passthrough',
           '-pix_fmt','rgb24','-f','rawvideo','pipe:1')
    result=subprocess.run(cmd,capture_output=True,check=True,timeout=20)
    frames=np.frombuffer(result.stdout,np.uint8).reshape(-1,72,96,3)
    pts=[start+float(v) for v in re.findall(rb'\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:([-+0-9.eE]+)',result.stderr)]
    return locate(frames,pts[:len(frames)],t)

def recover(path,f):
    cache=base(path).with_suffix('.after-motion-v1.json')
    if cache.exists():return json.loads(cache.read_text())
    found=[]
    complete=True
    for t in candidates(f):
        try:cut=verify(path,t)
        except (subprocess.SubprocessError,OSError,ValueError):
            complete=False
            continue
        if cut is not None:found.append(cut)
    if complete:
        tmp=cache.with_suffix('.tmp')
        tmp.write_text(json.dumps(found))
        tmp.replace(cache)
    return found

def merge(rows,times):
    result=list(rows)
    for t in times:
        if any(abs(r['t']-t)<1 or r.get('detected_at')==t for r in result):continue
        result.append(dict(t=t,mode='Event',why='After motion',detected_at=t))
    return sorted(result,key=lambda r:r['t'])


# Suggested events shorter than this are merged into the event before them.
# Measured on 30 tapes reviewed by hand: of 24 suggested
# events under 30 s, the cut starting the event was dropped in 21 and the cut
# after it kept in 13, so dropping the starting cut is the usual right answer.
# Most are blackouts between acts, a few seconds of blue between two recordings,
# or a camera swing.
SHORT_EVENT_SECONDS = 30
# At START and END only a sliver is merged. A real event can be short there, such
# as 39 s of kids at the table before a school program (Tape 41).
SHORT_EDGE_SECONDS = 10


def merge_short_events(rows, bounds):
    """Turn the starting cut of each too-short suggested event into an inactive marker.

    Only suggestions change: a reviewed or manual cut is never touched, and it
    still counts as an edge for its neighbours. A merged cut keeps its time and
    reason with mode 'Ignore' and merged='Short event', so it stays visible and
    can be turned back on.
    """
    start, end = bounds
    result = [dict(r) for r in rows]

    def editable(row):
        return not row.get('reviewed') and row.get('why') != 'Manual'

    while True:
        events = sorted((r for r in result if r['mode'] == 'Event' and start < r['t'] < end),
                        key=lambda r: r['t'])
        edges = [start] + [r['t'] for r in events] + [end]
        merged = False
        for i, row in enumerate(events):
            if not editable(row):
                continue
            length = edges[i + 2] - row['t']
            last = i == len(events) - 1
            first_gap = row['t'] - start if i == 0 else None
            if last and length < SHORT_EDGE_SECONDS:
                pass  # a sliver before END
            elif first_gap is not None and first_gap < SHORT_EDGE_SECONDS:
                pass  # a sliver after START
            elif not last and length < SHORT_EVENT_SECONDS:
                pass  # a short event in the middle
            else:
                continue
            row['mode'] = 'Ignore'
            row['merged'] = 'Short event'
            merged = True
            break  # edges changed, so measure again
        if not merged:
            return result
