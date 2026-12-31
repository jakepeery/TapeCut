"""Train and compare event groupers with entire physical tapes held out."""
import argparse
import csv
import json
from pathlib import Path
from collections import defaultdict
from engine import CACHE, base, np, scan
from batch import identity
from manual_events import include_examples
import grouping

def sample(info):
    path=info['path']
    if identity(path)!=info['source']:
        raise ValueError(f'Capture changed since the review: {path}')
    scan(path,lambda msg:None)
    s=grouping.sample(path,info['edges'],info['start'],info['end'])
    # Never treat the inside of an omitted section as a negative example.
    mask=np.ones(len(s['rows']),bool)
    times=np.array([row['t'] for row in s['rows']])
    for edge in info['edges']:
        mask &= (times<=min(edge)+3)|(times>=max(edge)-3)
    s['keep'][s['keep']]=mask
    s['rows']=[r for r,k in zip(s['rows'],mask) if k]
    s['x'],s['y']=s['x'][mask],s['y'][mask]
    return s

def visual_features(info,s,net):
    import mobileclip as mc
    path=info['path']
    key=base(path)
    result=key.with_suffix('.expanded.npz')
    if not result.exists() and key.with_suffix('.s0.npz').exists():
        result=key.with_suffix('.s0.npz')
    with np.load(key.with_suffix('.npz')) as z:
        length=min(int(len(z['f'])/8)-1,int(info['end']))
    if result.exists():
        with np.load(result) as z:
            times,vectors=z['times'],z['vectors']
        requested=np.floor(np.array([r['t'] for r in s['all_rows']])[:,None]+mc.OFFSETS)
        if np.isin(requested.clip(times[0],times[-1]),times).all() and times[-1]>=min(length-1,requested.max()):
            return times,vectors
    if not net:net.append(mc.session())
    mc.extract(path,s['all_rows'],length)
    file=key.with_suffix('.clip-frames.npy')
    with np.load(file.with_suffix('.npz')) as z:times=z['times']
    vectors=mc.encode(net[0],np.load(file,mmap_mode='r'))
    np.savez(key.with_suffix('.expanded.npz'),times=times,vectors=vectors)
    file.unlink()
    return times,vectors

def write_report(name,header,rows):
    with (CACHE/(name+'.csv')).open('w',newline='',encoding='utf-8-sig') as file:
        writer=csv.writer(file)
        writer.writerow(header)
        writer.writerows(rows)

def train(manifest,vision):
    # Look adds the owner's own rules: a place that comes back and the same clothes
    # mean the same event (look.py). Measured 2026-12-25, each tape held out: 55% of
    # the owner's cuts found with 190 extra, against 50% with 217 for Standard.
    sets={'Standard':{},'Look':{}}
    if vision:
        import mobileclip as mc
        labels,text=mc.label_vectors()
        sets['MobileCLIP']={}
    suggestions=[]
    net=[]
    for name,info in manifest.items():
        print('Loading',name,flush=True)
        s=sample(info)
        sets['Standard'][name]=s
        sets['Look'][name]=grouping.with_look(s,info['path'])
        if vision and len(s['all_rows']):
            times,vectors=visual_features(info,s,net)
            sets['MobileCLIP'][name]=mc.augment(s,times,vectors)
            spans=info.get('spans')
            if not spans:
                edges=[info['start'],*[e[0] for e in info['edges']],info['end']]
                spans=list(zip(edges,edges[1:]))
            for a,b in spans:
                frames=vectors[(times+.5>=a)&(times+.5<b)]
                best=np.argsort(-(frames.mean(0)@text.T))[:3] if len(frames) else []
                suggestions.append([name,a,b,len(frames),*[labels[i] for i in best]])
        elif vision:
            raise ValueError(f'No candidate frames on {name}')
    if vision:
        write_report('expanded-categories',['Capture','Start','End','Samples','First','Second','Third'],suggestions)
    totals=[]
    details=[]
    for method,samples in sets.items():
        grouped=defaultdict(list)
        for name,info in manifest.items():grouped[info['group']].append(name)
        shared=grouping.fit(list(samples.values()))
        pilot=[samples[n] for n,i in manifest.items() if i['group'] in ('Tape 13','Tape 16')]
        (CACHE/f'expanded-{method}.json').write_text(json.dumps(shared,indent=2))
        for group,names in grouped.items():
            other=grouping.fit([s for k,s in samples.items() if k not in names])
            tests=[('Held out',other),('Held out + event checks',other),('Training fit',shared),
                   ('Training fit + event checks',shared)]
            if len(pilot)==2 and group not in ('Tape 13','Tape 16') and any(e['y'].any() for e in pilot):
                tests.append(('Pilot only',grouping.fit(pilot)))
            for mode,model in tests:
                counts=np.zeros(6,int)
                for name in names:
                    s=samples[name]
                    rows=grouping.classify(s['all_rows'],s['all_x'],model)
                    if mode.endswith('+ event checks'):
                        flags=grouping.possible_events(s['all_rows'],s['all_x'],model)
                        rows=[dict(r,mode='Event') if r['t'] in flags else r for r in rows]
                    hits,extras=grouping.evaluate(s,rows)
                    wider,_=grouping.evaluate(s,rows,5)
                    candidates,_=grouping.evaluate(s,[dict(r,mode='Event') for r in rows],5)
                    counts+=[len(hits),int(s['y'].sum()),len(hits)-hits.count(None),len(extras),
                             len(wider)-wider.count(None),len(candidates)-candidates.count(None)]
                    for edge,t in zip(s['edges'],hits):
                        available=any(abs(r['t']-a)<=3 for r in s['rows'] for a in edge)
                        status='Hit' if t is not None else ('Miss' if available else 'No candidate')
                        details.append([method,mode,name,status,' / '.join(map(str,edge)),t])
                    for t in extras:details.append([method,mode,name,'Extra','',t])
                totals.append([method,mode,group,*counts])
        print(method,'manual, available, matches, extras, 5s matches, 5s available',
              np.sum([r[3:] for r in totals if r[:2]==[method,'Held out']],axis=0))
    write_report('expanded-results',['Method','Test','Tape','Manual','Candidates near edits','Matches','Extra','Matches 5s','Candidates 5s'],totals)
    write_report('expanded-boundaries',['Method','Test','Capture','Outcome','Manual seconds','Suggested seconds'],details)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vision',action='store_true')
    args=parser.parse_args()
    manual=CACHE/'manual-events.json'
    sources=include_examples(json.loads(manual.read_text()) if manual.exists() else {},CACHE/'examples')
    for name in [n for n,i in sources.items() if not Path(i['path']).exists()]:
        print('Skipping missing capture',name)
        del sources[name]
    if len({i['group'] for i in sources.values()})<2:
        parser.error('Need confirmed examples from at least two different tapes')
    train(sources,args.vision)
