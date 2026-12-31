"""Evaluate a saved review with frozen models. Never fit or update a grouping model."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))  # the program's modules
import csv
import json
import argparse
from pathlib import Path
from engine import CACHE,base,np,review,suggest
import grouping,trim,sensitive,mobileclip
from transitions import merge,recover
from learn_events import visual_features

def pair(reference, proposals, tolerance=3):
    candidates=sorted((abs(a['t']-b['t']),i,j) for i,a in enumerate(reference)
                      for j,b in enumerate(proposals) if abs(a['t']-b['t'])<=tolerance)
    matches={}
    used=set()
    for _,i,j in candidates:
        if i not in matches and j not in used:
            matches[i]=j
            used.add(j)
    return matches,[r for j,r in enumerate(proposals) if j not in used]

def stamp(t):
    ms=round(t*1000)
    return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02}.{ms%1000:03}'

def compare(path):
    key=base(path)
    if not key.with_suffix('.json').exists():raise ValueError('Save your regular review first.')
    length,rows=review(path)
    bounds=trim.load(path,length)[0]
    reference=trim.cuts(rows,False,bounds)
    with np.load(key.with_suffix('.npz')) as z:
        f,db=z['f'],z['db']
    candidates=suggest(f,db)
    motion=recover(path,f)
    current=merge(candidates,motion)
    checks=sensitive.additions(f,db,current)
    x=grouping.features(f,db,candidates)
    times,vectors=visual_features(dict(path=path,end=length),dict(all_rows=candidates),[])
    enhanced=np.column_stack([x,mobileclip.distances(candidates,times,vectors)])
    def predict(name,features):
        model=json.loads((CACHE/name).read_text())
        return merge(grouping.classify(candidates,features,model),motion)
    methods={'Default':current,'Pilot':predict('events.json',x),
             'Expanded standard':predict('expanded-Standard.json',x),
             'Expanded MobileCLIP':predict('expanded-MobileCLIP.json',enhanced)}
    model=json.loads((CACHE/'expanded-MobileCLIP.json').read_text())
    flags=grouping.possible_events(candidates,enhanced,model)
    methods['MobileCLIP + event checks']=[dict(r,mode='Event') if r['t'] in flags else r
                                        for r in methods['Expanded MobileCLIP']]
    active=lambda rs: [r for r in rs if trim.included(r,bounds)]
    summary=[]
    details=[]
    for method,rs in methods.items():
        for mode in ('Event','Shot','Both'):
            ref=[r for r in reference if mode in ('Both',r['mode'])]
            picks=[r for r in trim.cuts(rs,False,bounds) if mode in ('Both',r['mode'])]
            hits,extras=pair(ref,picks)
            summary.append([method,mode,len(ref),len(hits),len(ref)-len(hits),len(extras)])
        proposals=active(rs+checks)
        hits,extras=pair(reference,proposals)
        for i,r in enumerate(reference):
            b=proposals[hits[i]] if i in hits else None
            label=('Check' if sensitive.pending(b) else b['mode']) if b else 'Miss'
            details.append([method,stamp(r['t']),r['mode'],stamp(b['t']) if b else '',label,
                            round(b['t']-r['t'],3) if b else '',b['why'] if b else ''])
        for b in extras:
            if b['mode']!='Ignore':details.append([method,'','',stamp(b['t']),b['mode'],'',b['why']])
    for method,rs in [('Original candidates',candidates),('With motion',current),('With checks',current+checks)]:
        hits,extras=pair(reference,active(rs))
        summary.append([method,'Any suggestion',len(reference),len(hits),len(reference)-len(hits),len(extras)])
    for name,header,records in [('summary',['Method','Target','Saved','Matched','Missed','Additional'],summary),
            ('cuts',['Method','Saved time','Saved action','Suggested time','Suggested action','Difference seconds','Reason'],details)]:
        with (CACHE/(key.name+'-comparison-'+name+'.csv')).open('w',newline='',encoding='utf-8-sig') as f:
            out=csv.writer(f)
            out.writerow(header)
            out.writerows(records)
    return summary,details

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path)
    for row in compare(parser.parse_args().capture)[0]:print(*row)
