"""Conservative motion check for potential cuts on MPEG tape transfers."""
import subprocess
from engine import ff, np, base
import tapes

RATE=30
RADIUS=3
SHAPE=(72,96)

def decode(path,t):
    start=max(0,t-RADIUS)
    cmd=ff('-v','error','-threads',2,*tapes.seek_input(path,start),'-an','-t',2*RADIUS,
           '-vf','fps=30,scale=96:72:flags=area','-pix_fmt','gray','-f','rawvideo','pipe:1')
    data=subprocess.run(cmd,check=True,capture_output=True,timeout=20).stdout
    return np.frombuffer(data,np.uint8).reshape(-1,*SHAPE),round((t-start)*RATE)

def align(a,b):
    """Best normalized correlation after a small horizontal or vertical pan."""
    target=a[8:-8:2,10:-10:2]
    target=target-target.mean()
    patches=np.lib.stride_tricks.sliding_window_view(b,(44,60))[:,:,::2,::2]
    dots=np.einsum('ijkl,kl->ij',patches,target)
    variance=np.einsum('ijkl,ijkl->ij',patches,patches)-patches.sum((2,3))**2/target.size
    denom=np.sqrt(np.maximum(1,variance)*(target*target).sum()+1)
    corr=dots/denom
    y,x=np.unravel_index(corr.argmax(),corr.shape)
    return float(corr[y,x]),int(x)-10,int(y)-8

def evidence(frames,center):
    if center<30 or len(frames)-center<30:return None
    frames=frames[:,6:-6,8:-8].astype('f')
    window=frames[center-9:center+10]
    if window.std((1,2)).min()<8:return None
    changes=np.abs(np.diff(frames,axis=0)).mean((1,2))
    near=changes[center-9:center+9]
    peak=near.max()
    flank=np.r_[changes[:center-9],changes[center+9:]]
    # Include both flanks and the immediate burst. A hard cut often occupies
    # one or two frames on an interlaced capture.
    background=max(1,np.percentile(flank,90),np.median(near))
    tracks=np.array([align(a,b) for a,b in zip(window,window[1:])])
    # Only the central 0.4 seconds must be uninterrupted. A separate cut
    # near the end of the burst should not disqualify a continuous pan.
    correlation=tracks[3:15,0]
    j=int(near[3:15].argmax())+3
    bridge=min(align(window[j-k],window[j+1+k])[0] for k in (1,2,3))
    motion=np.linalg.norm(tracks[:,1:],axis=1)
    return dict(bridge=bridge,peak=float(peak),ratio=float(peak/background),
                sustained=float(np.median(near)/max(1,peak)),
                weakest=float(correlation.min()),moving=int((motion>=1).sum()),
                typical=float(np.median(correlation)))

def continuous(e):
    if not e or e['weakest']<.80 or e['typical']<.92:
        return False
    # A pan can cover the whole image in a few frames. For a shorter jolt
    # require the picture to match on both sides of the largest change.
    pan=e['moving']>=5 and e['sustained']>=.3 and e['ratio']<3
    jolt=e['bridge']>=.80 and (e['moving']>=4 or e['sustained']>=.5)
    return pan or jolt

def eligible(row):
    return (row['mode']!='Ignore' and not row.get('reviewed')
            and row['why'] in ('Scene change','Picture + audio'))

def check(path,rows,progress=lambda message:None):
    """Flag likely motion without changing export decisions. Store numeric evidence only, never frames."""
    import json
    from concurrent.futures import ThreadPoolExecutor
    cache=base(path).with_suffix('.motion-v1.json')
    saved=json.loads(cache.read_text()) if cache.exists() else {}
    candidates=[r['t'] for r in rows if eligible(r)]
    pending=[t for t in candidates if str(t) not in saved]
    failed=[]
    def measure(t):
        try:
            return evidence(*decode(path,t)),False
        except (subprocess.SubprocessError,OSError,ValueError):
            return None,True
    if pending:
        with ThreadPoolExecutor(2) as pool:
            for i,(t,(data,error)) in enumerate(zip(pending,pool.map(measure,pending)),1):
                progress(f'Checking motion   {i} / {len(pending)}')
                if error:failed.append(t)
                else:saved[str(t)]=data
        if base(path).with_suffix('.motion-v1.json')!=cache:
            raise ValueError('The source changed during the motion check. Reopen the tape.')
        temp=cache.with_suffix('.tmp')
        temp.write_text(json.dumps(saved))
        temp.replace(cache)
    return {t for t in candidates if continuous(saved.get(str(t)))},failed

def flagged(rows,flags):
    return [dict(r,why='Possible motion')
            if r['t'] in flags and eligible(r) else r for r in rows]
