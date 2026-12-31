"""Local visual matching for duplicate transfers and partial captures."""

from pathlib import Path
import os
import subprocess
import tempfile
from engine import ff, np, base

def signature(path):
    """One normalized, border-cropped luminance map per second."""
    path = Path(path)
    cache = base(path).with_suffix('.visual-v2.npy')
    if cache.is_file():
        return np.load(cache, allow_pickle=False)
    opts = [] if path.suffix.lower()=='.mp4' else ['-lowres','2']
    cmd = ff('-v','error','-threads','4',*opts,'-i',path,
             '-an','-vf','fps=6,crop=iw*0.9:ih*0.86,scale=12:9:flags=area',
             '-pix_fmt','gray','-f','rawvideo','pipe:1')
    before = path.stat()
    with tempfile.TemporaryFile() as log:
        result = subprocess.run(cmd,stdout=subprocess.PIPE,stderr=log)
        if result.returncode or not result.stdout:
            log.seek(0)
            raise ValueError(log.read(240).decode(errors='replace') or 'No frames')
    after = path.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
        raise ValueError('File changed during scan')
    maps = np.frombuffer(result.stdout,np.uint8).reshape(-1,108).astype('f')
    maps = maps[:len(maps)//6*6].reshape(-1,6,108).mean(1)
    maps -= maps.mean(1,keepdims=True)
    contrast = maps.std(1)
    maps /= np.maximum(1,np.linalg.norm(maps,axis=1,keepdims=True))
    maps[contrast<11] = 0
    tmp = cache.with_suffix('.tmp.npy')
    np.save(tmp,maps)
    tmp.replace(cache)
    return maps

# Four independent groups of random projections index similar frames.
PROJ = np.random.default_rng(55).normal(size=(108,64)).astype('f')

def index(frames):
    flags = np.packbits((frames @ PROJ)>0,axis=1).view('<u2')
    valid = np.flatnonzero(np.any(frames,axis=1))
    bands = []
    for col in flags.T:
        order = valid[np.argsort(col[valid])]
        keys = col[order]
        # Discard repeated keys from static shots and leaders.
        if len(keys):
            keep = np.r_[True,keys[1:]!=keys[:-1]] & np.r_[keys[1:]!=keys[:-1],True]
            order = order[keep]
        bands.append((col[order],order))
    return frames,bands

def matches(a,b):
    """Vote on time offsets, then require sustained, changing picture detail."""
    x,ix = a
    y,iy = b
    votes = np.zeros(len(x)+len(y)+1,dtype=int)
    for (ka,ta),(kb,tb) in zip(ix,iy):
        if not len(ka) or not len(kb): continue
        j = np.minimum(np.searchsorted(kb,ka),len(kb)-1)
        ok = kb[j]==ka
        p,q = ta[ok],tb[j[ok]]
        similar = np.einsum('ij,ij->i',x[p],y[q])>.83
        np.add.at(votes,(q-p)[similar]+len(x),1)
    found = []
    for k in np.argsort(-votes)[:32]:
        if votes[k]<3: break
        offset = int(k)-len(x)
        start = max(0,-offset)
        end = min(len(x),len(y)-offset)
        if end-start<24: continue
        u = x[start:end]
        v = y[start+offset:end+offset]
        sim = np.einsum('ij,ij->i',u,v)
        good = np.flatnonzero(sim>.76)
        if len(good)<18: continue
        for run in np.split(good,np.flatnonzero(np.diff(good)>6)+1):
            if len(run)<18: continue
            lo,hi = int(run[0]),int(run[-1])+1
            if hi-lo<24 or len(run)<.57*(hi-lo): continue
            # A shared title card or stationary background is weak evidence.
            change = u[run]-u[run].mean(0)
            other = v[run]-v[run].mean(0)
            energy = np.linalg.norm(change)*np.linalg.norm(other)
            if energy<.055*len(run) or (change*other).sum()<.60*energy: continue
            found.append((start+lo,start+lo+offset,hi-lo,len(run)))
    best = []
    for t,s,n,hits in sorted(found,key=lambda r:-r[3]):
        if any(abs((t-s)-(a-b))<=3 and min(t+n,a+d)>max(t,a) for a,b,d,_ in best):
            continue
        best.append((t,s,n,hits))
    return best

def search(folder,progress=print):
    paths,errors = [],[]
    for root,dirs,names in os.walk(folder,onerror=lambda e:errors.append(str(e))):
        for name in names:
            if Path(name).suffix.lower() in ('.mpg','.mpeg'):
                paths.append(Path(root)/name)
    data = []
    results = []
    for i,path in enumerate(sorted(paths),1):
        progress(f'Visual fingerprints   {i}/{len(paths)}   {path.name}')
        try:
            frames = signature(path)
            if len(frames)<24: raise ValueError('Under 24 seconds')
            entry = index(frames)
        except (ValueError,OSError,subprocess.SubprocessError) as e:
            errors.append(f'{path}   {e}')
            continue
        for prev,old in data:
            for t,s,n,hits in matches(old,entry):
                results.append((str(prev),str(path),t,s,n,hits))
        data.append((path,entry))
    return sorted(results,key=lambda r:-r[4]),errors

def edge_errors(t,s,n,length,cuts):
    """Return proposed minus reference time, only for matched clip edges."""
    def delta(target):
        if not cuts: return ''
        return round(min(cuts,key=lambda c:abs(c-target))-target,2)
    return (delta(t-s) if s<=3 else '',
            delta(t-s+length) if length-s-n<=3 else '')

def benchmark(folder,manual,progress=print):
    import csv
    from engine import scan,suggest,CACHE
    references=[]
    errors=[]
    def files(root,suffixes):
        return sorted(p for p in Path(root).rglob('*') if p.suffix.lower() in suffixes and p.is_file())
    clips=files(manual,('.mp4',))
    tapes=files(folder,('.mpg','.mpeg'))
    if not clips or not tapes: raise ValueError('Choose a capture folder containing MPG files and a reference folder containing MP4 clips.')
    for i,path in enumerate(clips,1):
        progress(f'Reference clips   {i}/{len(clips)}   {path.name}')
        try:
            frames=signature(path)
            if len(frames)<24: raise ValueError('Under 24 seconds')
            references.append((path,index(frames)))
        except (OSError,ValueError) as e: errors.append(f'{path}   {e}')
    if not references: raise ValueError('No usable references. '+errors[0])
    rows=[]
    scores=[]
    for i,tape in enumerate(tapes,1):
        progress(f'Comparing tape   {i}/{len(tapes)}   {tape.name}')
        try:
            entry=index(signature(tape))
            cuts=None
            for clip,ref in references:
                for t,s,n,hits in matches(entry,ref):
                    if cuts is None:
                        scan(tape,progress)
                        with np.load(base(tape).with_suffix('.npz')) as z:
                            cuts=[r['t'] for r in suggest(z['f'],z['db']) if r['mode']!='Ignore']
                    a,b=edge_errors(t,s,n,len(ref[0]),cuts)
                    rows.append((str(tape),str(clip),t,s,n,hits))
                    scores.append((a,b))
        except (OSError,ValueError) as e: errors.append(f'{tape}   {e}')
    out=CACHE/'manual-comparison.csv'
    with out.open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f)
        writer.writerow(['capture','reference','capture_start_s','reference_start_s','span_s','similar_samples','start_delta_s','end_delta_s'])
        for row,score in zip(rows,scores): writer.writerow(row+score)
        for clip in clips:
            if not any(row[1]==str(clip) for row in rows): writer.writerow(['',clip])
    return (rows,errors),out
