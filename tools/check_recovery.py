"""Measure candidate coverage against the manual event archive, independent of grouping."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))  # the program's modules
import json
from engine import base, CACHE, np, suggest
from batch import identity
from transitions import merge,recover
from sensitive import additions
from learn_events import write_report

def measure():
    archive=json.loads((CACHE/'manual-events.json').read_text())
    details=[]
    counts=[]
    for name,info in archive.items():
        path=info['path']
        if identity(path)!=info['source']:raise ValueError('Changed capture '+name)
        with np.load(base(path).with_suffix('.npz')) as z:
            f,db=z['f'],z['db']
        original=suggest(f,db)
        current=merge(original,recover(path,f))
        extra=additions(f,db,current)
        def covered(t):
            return info['start']+3<t<info['end']-3 and not any(min(e)+3<t<max(e)-3 for e in info['edges'])
        rows=[r for r in current+extra if covered(r['t'])]
        remaining={r['t']:r for r in rows}
        levels=['Original','After motion','Priority','Extra cut']
        def tier(r):
            if 'extra_score' in r and r['why']!='Priority':return 'Extra cut'
            return r['why'] if r['why'] in levels else 'Original'
        matches=[]
        for edge in info['edges']:
            options=[(levels.index(tier(r)),abs(t-a),t) for t,r in remaining.items() for a in edge if abs(t-a)<=3]
            label='Missing'
            offset=t=''
            if options:
                _,offset,t=min(options)
                label=tier(remaining.pop(t))
            matches.append(label)
            details.append([name,' / '.join(map(str,edge)),label,t,round(offset,3) if options else ''])
        minutes=sum(b-a for a,b in info['spans'])/60
        counts.append([name,minutes,len(matches),*[matches.count(k) for k in levels],
                       sum(tier(r)=='Priority' for r in rows),sum('extra_score' in r for r in rows)])
    write_report('cut-recovery',['Capture','Manual seconds','First matched by','Seconds','Distance'],details)
    write_report('cut-volume',['Capture','Minutes','Manual','Original','After motion','Priority','Extra cut','Priority suggestions','Total new suggestions'],counts)
    print(np.sum([r[1:] for r in counts],axis=0))

if __name__=='__main__':measure()
