"""Learn event boundaries from hand-edited transfers, without changing shot detection."""
import json
from pathlib import Path
from engine import CACHE, review, manual_scenes
from transitions import merge, recover
from engine import np, FPS, base, suggest

def features(f,db,rows):
    # Normalize to typical changes in motion, exposure, contrast, texture, color and dB.
    data=np.column_stack((f,db))/[6,35,20,6,35,10]
    vectors=[]
    times=[0]+[r['t'] for r in rows]+[len(f)/FPS]
    for j,row in enumerate(rows,1):
        i=round(row['t']*FPS)
        local=f[max(0,i-FPS):i+FPS+1]
        loud=db[max(0,i-FPS):i+FPS+1]
        peak=local[:,0].max()
        vector=[peak/75, max(0,-loud.min()-45)/25,
                float(local[:,2].min()<5),float(local[:,4].max()>100)]
        # Isolated changes carry more evidence than a burst of camera motion.
        gaps=np.minimum([times[j]-times[j-1],times[j+1]-times[j]],120)
        quiet=min(np.median(local[:7,0]),np.median(local[-7:,0]))
        vector.extend([np.log1p(gaps.min()/5),np.log1p(gaps.max()/10),
                       peak/(10+quiet)/3,peak/(10+local[:,0].mean())/2,
                       peak/75*np.log1p(gaps.min()/10)])
        for seconds in (5,25,60):
            left=data[max(0,i-seconds*FPS):i-3]
            right=data[i+3:i+seconds*FPS]
            if min(len(left),len(right))<3:
                vector.extend([0]*9)
                continue
            a,b=[np.percentile(side,[20,50,80],axis=0) for side in (left,right)]
            delta=np.abs(a-b).mean(0)
            # Downweight changes in signals that are already varying on each side.
            stable=delta/(.5+(a[2]-a[0]+b[2]-b[0])/2)
            vector.extend([*delta,stable.mean(),np.linalg.norm(delta)/2,
                           np.max(stable)/2])
        vectors.append(vector)
    return np.clip(np.array(vectors,dtype=float),0,3)

def prior(x):
    # Isolated abrupt edits and changes that persist across several windows
    # are plausible transitions even if absent from a small training sample.
    isolation=x[:,4]+x[:,5]
    abrupt=x[:,6]+x[:,7]+x[:,1]
    context=x[:,16]+x[:,25]+x[:,34]
    return .5*np.clip((isolation+abrupt+context-7)/6,0,1)

def fit(examples):
    x=np.vstack([e['x'] for e in examples])
    y=np.concatenate([e['y'] for e in examples])
    if not y.any() or y.all(): raise ValueError('Need examples of both events and ordinary shots')
    # Regularized linear regression with extra weight on scarce transitions.
    w=np.where(y,min(10,(~y).sum()/y.sum()),1)
    center=np.average(x,weights=w,axis=0)
    dx=x-center
    target=y-prior(x)
    # With only a handful of edits, shrink the correction toward the prior.
    penalty=8*max(1,10/y.sum())**2
    beta=np.linalg.solve((dx.T*w)@dx+np.eye(x.shape[1])*penalty,(dx.T*w)@target)
    bias=np.average(target,weights=w)-center@beta
    raw=prior(x)+x@beta+bias
    def f2(t):
        # Prefer finding true boundaries while accounting for duplicate triggers.
        start=hits=total=0
        for e in examples:
            n=len(e['rows'])
            picks=select_events(e['rows'],raw[start:start+n],t)
            hits+=e['y'][picks].sum()
            total+=len(picks)
            start+=n
        return 5*hits/(total+4*y.sum())
    thresholds=np.arange(.20,.91,.025)
    threshold=max(thresholds,key=lambda t:(f2(t),-abs(t-.5)))
    return dict(weights=beta.tolist(),bias=float(bias),threshold=float(threshold))

def with_look(s,path):
    """A sample with the look features (look.py: returning places, clothes) added to every row."""
    import look
    extra=look.features(s['all_rows'],look.load(path))
    all_x=np.column_stack([s['all_x'],extra])
    return dict(s,all_x=all_x,x=all_x[s['keep']])

def scores(x,model):
    return prior(x)+x@model['weights']+model['bias']

def sample(path,edges,lo,hi):
    with np.load(base(path).with_suffix('.npz')) as z:
        f,db=z['f'],z['db']
    all_rows=suggest(f,db)
    keep=np.array([lo+3<r['t']<hi-3 for r in all_rows],dtype=bool)
    x=features(f,db,all_rows)
    rows=[r for r,k in zip(all_rows,keep) if k]
    y=np.zeros(len(rows),bool)
    for edge in edges:
        options=[(min(abs(r['t']-t) for t in edge),j) for j,r in enumerate(rows) if not y[j]]
        if options:
            distance,j=min(options)
            if distance<=3:y[j]=True
    return dict(x=x[keep],y=y,rows=rows,edges=edges,all_rows=all_rows,all_x=x,keep=keep)

def select_events(rows,raw,threshold,spacing=20):
    """Keep the strongest suggestion in a short burst, including gap/return pairs."""
    chosen=[]
    for i in np.argsort(-raw):
        if raw[i]<threshold: break
        if all(abs(rows[i]['t']-rows[j]['t'])>=spacing for j in chosen):
            chosen.append(int(i))
    return sorted(chosen)

def classify(rows,x,model):
    if not rows:return []
    chosen=set(select_events(rows,scores(x,model),model['threshold']))
    result=[]
    for i,r in enumerate(rows):
        mode=r['mode']
        if i in chosen:
            mode='Event'
        elif mode=='Event':
            mode='Shot'
        result.append(dict(r,mode=mode))
    return result

def possible_events(rows,x,model):
    """Keep the primary choices and also show closer, weaker event candidates."""
    if not rows:return set()
    raw=scores(x,model)
    choices=set(select_events(rows,raw,model['threshold']))
    choices.update(select_events(rows,raw,min(.25,model['threshold']),spacing=5))
    return {rows[i]['t'] for i in choices}

def event_hints(path):
    with np.load(base(path).with_suffix('.npz')) as z:
        f,db=z['f'],z['db']
    rows=suggest(f,db)
    if not rows:return set(),'Standard'
    x=features(f,db,rows)
    model=CACHE/'expanded-MobileCLIP.json'
    if model.is_file():
        import mobileclip as mc
        from learn_events import visual_features
        times,vectors=visual_features(dict(path=path,end=len(f)/FPS),dict(all_rows=rows),[])
        x=np.column_stack([x,mc.distances(rows,times,vectors)])
        label='MobileCLIP'
    else:
        from engine import event_model
        model=event_model('expanded-Standard.json')
        if not model.exists():model=CACHE/'events.json'
        if not model.exists():raise ValueError('No trained grouping model found. Use Find more cuts for the standard scan.')
        label='Standard'
    return possible_events(rows,x,json.loads(model.read_text())),label

def grouped(path,model):
    with np.load(base(path).with_suffix('.npz')) as z:
        f,db=z['f'],z['db']
    rows=suggest(f,db)
    return merge(classify(rows,features(f,db,rows),model),recover(path,f))

def review_rows(path,tuned,*,events_only=False):
    if not tuned:
        return review(path,events_only=events_only)[1]
    saved=base(path).with_suffix('.tuned.json')
    if saved.exists():
        rows=json.loads(saved.read_text())
        if events_only:rows=manual_scenes(rows)
        scan=base(path).with_suffix('.npz')
        if not scan.exists():return rows
        with np.load(scan) as z:
            return merge(rows,recover(path,z['f']))
    from engine import event_model
    model=event_model('expanded-Standard.json')
    if not model.is_file():model=CACHE/'events.json'
    if not model.is_file():
        raise ValueError('Train a local grouping model first. See Event grouping in README.md.')
    rows=grouped(path,json.loads(model.read_text()))
    return [r for r in rows if r['mode']=='Event'] if events_only else rows

def evaluate(s,rows,tolerance=3):
    """One hit per adjacent pair of edits, within tolerance of either endpoint."""
    events=[r['t'] for r,keep in zip(rows,s['keep']) if keep and r['mode']=='Event']
    remaining=set(events)
    hits=[]
    for ends in s['edges']:
        options=[(abs(t-target),t) for t in remaining for target in ends if abs(t-target)<=tolerance]
        if options:
            _,t=min(options)
            hits.append(t)
            remaining.remove(t)
        else:hits.append(None)
    return hits,sorted(remaining)

def train(manifest,folder):
    import csv
    samples=[]
    for label,info in manifest.items():
        s=sample(info['path'],info['edges'],info['start'],info['end'])
        with np.load(base(info['path']).with_suffix('.npz')) as z:
            s['recovered']=recover(info['path'],z['f'])
        samples.append(s)
    shared=fit(samples)
    with (folder/'event-comparison.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['Source','Model','Manual edge(s) in seconds','Event seconds','Result'])
        for i,(label,s) in enumerate(zip(manifest,samples)):
            others=samples[:i]+samples[i+1:]
            models=[('Original',None),('Tuned',shared)]
            if others: models.append(('Other tapes only',fit(others)))
            for tag,m in models:
                rows=classify(s['all_rows'],s['all_x'],m) if m else s['all_rows']
                rows=merge(rows,s['recovered'])
                keep=[
                    manifest[label]['start']+3<r['t']<manifest[label]['end']-3 for r in rows]
                hits,extra=evaluate(dict(s,keep=keep),rows)
                print(label,tag,'matched',len(hits)-hits.count(None),'of',len(hits),'extra',len(extra),'full tape',sum(r['mode']=='Event' for r in rows))
                for edge,t in zip(s['edges'],hits):
                    writer.writerow([label,tag,' / '.join(map(str,edge)),t,'Hit' if t is not None else 'Miss'])
                for t in extra:writer.writerow([label,tag,'',t,'Extra'])
    (folder/'events.json').write_text(json.dumps(shared,indent=2))

if __name__=='__main__':
    import sys
    train(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig')),CACHE)
