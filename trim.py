"""Shared, non-destructive tape limits. All values are source seconds."""
import json
import math
import re
import subprocess
from engine import base, np, FPS, ff
import tapes

# A silent, perfectly flat stretch this long at an edge is blank even without any
# blue: some VCRs output flat grey or black after the tape ends (Tapes 11 and 17).
# Shorter black is only trimmed when it leads into blue, so a quiet dark scene
# at the very start or end is never cut.
FLAT_TAIL_SECONDS = 30

# Inside a blank stretch, a flicker shorter than this is ignored. Most captures
# start with grey, one flickering frame, grey again, then blue (Tapes 6, 14, 31,
# 34, 38 and 47), and a mixed field can separate the capture card's black and
# blue screens. Picture that lasts this long is where the tape begins.
FLICKER_SAMPLES = FPS


def leading_blank(blank):
    """Samples before the first non-blank run of at least FLICKER_SAMPLES."""
    run = 0
    for i, value in enumerate(blank):
        if value:
            run = 0
            continue
        run += 1
        if run >= FLICKER_SAMPLES:
            return i - run + 1
    # Only flickers, or nothing at all, after the blank start.
    trailing = 0
    for value in blank[::-1]:
        if value:
            break
        trailing += 1
    return len(blank) - trailing


def blank_screens(f, db):
    """(blue screen, silent black) masks for each 1/8 s of a scan."""
    _, light, contrast, texture, blue = f.T
    solid_blue = (blue > 80) & (contrast < 8) & (texture < 4)
    # A VCR's on-screen display ("VCR Rewind" and a counter) adds some contrast
    # to the blue screen, but it is still blank (VHS 4 and VHS 6).
    blue_with_text = (blue > 120) & (contrast < 14) & (texture < 3)
    silent_black = (light < 25) & (contrast < 2) & (texture < 1) & (db < -60)
    # A VCR with no signal outputs a perfectly flat picture. Camera footage always
    # has some noise, so this is blank whatever the sound does: the flat grey tails
    # end with a click (Tapes 19, 39 and 45) or carry hiss (Tape 41).
    no_signal = (contrast < .3) & (texture < .3)
    return solid_blue | blue_with_text, silent_black | no_signal


def detect(f, db, length):
    """Automatic (START, END): skip blank screens at both ends of a capture."""
    blue, black = blank_screens(f, db)

    def edge(blue, black):
        """How many samples from the start of these masks are blank."""
        blank = blue | black
        if not len(blank) or not blank[0]:
            return 0
        count = leading_blank(blank)
        if blue[:count].sum() >= FPS // 2:
            return count
        if count >= FLAT_TAIL_SECONDS * FPS:
            return count
        return 0

    first = edge(blue, black)
    last = edge(blue[::-1], black[::-1])
    if first + last >= len(f) - FPS:
        return (0., float(length))
    return first / FPS, (len(f) - last) / FPS if last else float(length)

def validate(bounds):
    a,b=bounds
    if not (math.isfinite(a) and math.isfinite(b) and a>=0 and b-a>=1):
        raise ValueError('Keep at least one second between START and END.')
    return a,b

def refine(path,t,start):
    # Resolve the 8 fps estimate against individual source frames.
    seek=max(0,t-.6)
    cmd=ff('-v','info',*tapes.seek_input(path,seek),'-an','-t',1.2,
           '-vf','scale=80:60:flags=area,showinfo','-fps_mode','passthrough',
           '-pix_fmt','rgb24','-f','rawvideo','pipe:1')
    try:
        result=subprocess.run(cmd,check=True,capture_output=True,timeout=15)
        x=np.frombuffer(result.stdout,np.uint8).reshape(-1,60,80,3)[:,3:55,4:76].astype('f')
        pts=[seek+float(v) for v in re.findall(rb'pts_time:([-+0-9.eE]+)',result.stderr)]
        pts=pts[:len(x)]
        if len(pts)!=len(x) or len(pts)<6:return t
        avg=x.mean((1,2))
        flat=x.std((1,2)).mean(1)<10
        blank=((avg[:,2]-avg[:,0]>80) & (avg[:,1]<45)) | (flat & (avg.max(1)<24))
        transitions=np.where((blank[:-1]==start)&(blank[1:]!=start))[0]+1
        if not len(transitions):return t
        i=min(transitions,key=lambda i:abs(pts[i]-t))
        if abs(pts[i]-t)>.16:return t
        # MPEG stream-copy can include a following frame at its decode timestamp.
        # Use the final content frame as the END stop, just before the blank.
        return round(max(0,pts[i if start else i-1]-.001),3)
    except (subprocess.SubprocessError,OSError,ValueError):
        return t

def load(path,length):
    key=base(path)
    with np.load(key.with_suffix('.npz')) as z:
        auto=detect(z['f'],z['db'],length)
    a,b=auto
    refined=(refine(path,a,True) if a else a,refine(path,b,False) if b<length else b)
    if refined[1]-refined[0]>=1:auto=refined
    manual=key.with_suffix('.trim.json')
    current=tuple(json.loads(manual.read_text())) if manual.exists() else auto
    validate(current)
    # Saved times are rounded to the millisecond, so an END at the very end can
    # sit up to half a millisecond past the measured length.
    if current[1]>length+.001:raise ValueError('END is past the end of this capture.')
    if current[1]>length:current=(current[0],length)
    return current,auto

def save(path,bounds):
    validate(bounds)
    file=base(path).with_suffix('.trim.json')
    tmp=file.with_suffix('.tmp')
    tmp.write_text(json.dumps(bounds))
    tmp.replace(file)

def included(row,bounds):
    if bounds is None:return True
    a,b=bounds
    # A detector can mark the same return or dropout as the trim marker.
    margin=.2 if row.get('why')!='Manual' and not row.get('reviewed') else 0
    return a+margin<row['t']<b-margin

def cuts(rows,only,bounds):
    if bounds is not None:validate(bounds)
    return [dict(r) for r in rows if included(r,bounds) and
            (r['mode']=='Event' or (not only and r['mode']=='Shot'))]
