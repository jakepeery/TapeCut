"""Recover event references, without changing the user's review or source files."""
from pathlib import Path
import xml.etree.ElementTree as ET
from collections import defaultdict
import json
import re
from engine import CACHE, base, np
from batch import identity
from trim import cuts
from visual import signature

def tape_id(path):
    match=re.match(r'Tape\s*0*(\d+)(?:\D|$)',Path(path).stem,re.I)
    return 'Tape '+str(int(match[1])) if match else Path(path).stem

def save_example(path,source,rows,bounds,folder=None):
    folder=folder or CACHE/'examples'
    folder.mkdir(parents=True,exist_ok=True)
    if identity(path)!=source:raise ValueError('Capture changed. Reopen the tape first.')
    edges=[[r['t']] for r in sorted(cuts(rows,True,bounds),key=lambda r:r['t'])]
    item=dict(path=str(Path(path).resolve()),source=source,group=tape_id(path),
              start=bounds[0],end=bounds[1],edges=edges)
    file=folder/(base(path).name+'.json')
    tmp=file.with_suffix('.tmp')
    tmp.write_text(json.dumps(item,indent=2))
    tmp.replace(file)
    return file

def project(path):
    doc=ET.parse(path)
    items={q.get('ObjectID'):q for q in doc.iter() if q.get('ObjectID')}
    segments=defaultdict(list)
    for item in doc.iter('VideoClipTrackItem'):
        if not item.get('ObjectID'):continue
        sub=items[item.find('.//SubClip').get('ObjectRef')]
        name=sub.findtext('Name')
        if not name.lower().endswith('.mpg'):continue
        clip=items[sub.find('Clip').get('ObjectRef')]
        start,end=[int(clip.findtext('.//'+key,'0'))/254016000000 for key in ('InPoint','OutPoint')]
        segments[name].append((round(start,3),round(end,3)))
    return {name:sorted(rows) for name,rows in segments.items()}

def align(frames,edits):
    """Score multiple offsets using up to 60 samples across the whole export."""
    valid=np.flatnonzero(np.any(edits,axis=1))
    if len(valid)<5:return []
    samples=valid[np.linspace(0,len(valid)-1,min(60,len(valid)),dtype=int)]
    candidates=[]
    for name,data in frames.items():
        if len(data)+4<len(edits):continue
        offsets=np.arange(-2,len(data)-len(edits)+3)
        scores=np.zeros(len(offsets))
        for i in samples:
            sims=np.einsum('ij,j->i',data,edits[i])
            scores+=sims[np.clip(offsets+i,0,len(data)-1)]
        scores/=len(samples)
        for _ in range(2):
            j=int(scores.argmax())
            if scores[j]<0:break
            candidates.append((round(float(scores[j]),4),name,int(offsets[j])))
            scores[np.abs(offsets-offsets[j])<=3]=-1
    return sorted(candidates,reverse=True)

def align_folder(folder,sources):
    frames={p.name:signature(p) for p in sources}
    results=[]
    for p in sorted(folder.glob('*.mp4')):
        edits=signature(p)
        options=align(frames,edits)
        if not options:
            results.append([p.name,'',0,len(edits),0,0])
            continue
        score,name,start=options[0]
        runner=options[1][0] if len(options)>1 else 0
        results.append([p.name,name,start,start+len(edits),score,round(score-runner,4)])
    return results

def reference(path,spans):
    spans=sorted(spans)
    if not spans or any(a<0 or a>=b for a,b in spans):raise ValueError(path)
    edges=[]
    for (_,a),(b,_) in zip(spans,spans[1:]):
        if b<a-2:raise ValueError(f'Overlapping edits on {path} at {b}')
        edges.append(sorted({a,b}))
    return dict(path=str(path),group=tape_id(path),start=spans[0][0],end=spans[-1][1],
                edges=edges,spans=spans,source=identity(path))

def matched_spans(records):
    # A short preview can be entirely contained in another full event.
    used=defaultdict(list)
    for record in sorted(records,key=lambda r:r[2]-r[3]):
        name,source,a,b,score,margin=record
        if (score<.82 and not (score>=.76 and margin>=.25)) or margin<.025 or a< -1:
            record.append('Check')
        elif any(a>=x-1 and b<=y+1 for x,y in used[source]):
            record.append('Contained')
        else:
            record.append('Matched')
            used[source].append((max(a,0),b))
    return used

def include_examples(manifest,folder):
    result=dict(manifest)
    for file in folder.glob('*.json'):
        item=json.loads(file.read_text())
        if not Path(item['path']).exists():
            # A deleted copy: skip it rather than stop training. Repoint the example to keep it.
            print(f'Skipping example for a missing capture: {item["path"]} ({file.name})')
            continue
        if item['source']!=identity(item['path']):raise ValueError(f'Stale example {file}')
        result[Path(item['path']).name]=item
    return result

def collect(root):
    import csv
    captures=root/'Easy VHS to DVD Capture'
    manifest={}
    matches=[]
    for folder in sorted((root/'ResourceSpace Edited Sections').glob('Tape *')):
        if not folder.is_dir():continue
        files=[p for p in folder.glob('*.prproj') if p.is_file()]
        if len(files)==1:
            spans=project(files[0])
            if sum(map(len,spans.values()))!=len(list(folder.glob('*.mp4'))):
                raise ValueError(f'Check export count in {folder}')
        elif not files:
            sources=[p for p in captures.glob('Tape*.mpg') if tape_id(p)==tape_id(folder)]
            if tape_id(folder)=='Tape 3':
                sources.extend(p for p in captures.glob('Tape*.mpg')
                               if tape_id(p) in {f'Tape {i}' for i in range(4,11)})
                sources.extend(p for p in captures.glob('*.mpg') if not p.name.startswith(('Tape','VHS')))
            records=align_folder(folder,sources)
            spans=matched_spans(records)
            matches.extend([folder.name,*r] for r in records)
        else:raise ValueError(f'Multiple projects in {folder}')
        for name,rows in spans.items():
            if Path(name).name!=name:raise ValueError(name)
            path=captures/name
            # Prefer the pilot scans only when the transfers are identical.
            pilot=root/'Videos to cut down'/name
            if name in ('Tape 13.mpg','Tape 16.mpg') and pilot.exists() and identity(path)==identity(pilot):
                path=pilot
            manifest[name]=reference(path,rows)
    with (CACHE/'manual-alignment.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['Folder','Edit','Capture','Start','End','Similarity','Margin','Status'])
        writer.writerows(matches)
    (CACHE/'manual-events.json').write_text(json.dumps(manifest,indent=2))

if __name__=='__main__':
    import sys
    collect(Path(sys.argv[1]))


# Hand-made sections closer together than this are one cut point.
SAME_CUT = 1.0


def section_rows(spans, suggested):
    """Cut list for a capture from its hand-made sections (the 2013 edits).

    Each section's start and end becomes an Event cut, marked Manual and reviewed.
    TapeCut's own suggestions are kept as scene cuts (Shot) inside them, and its
    Ignore markers stay Ignore, so the owner sees them without them splitting events.
    """
    edges = sorted({float(t) for span in spans for t in span})
    events = []
    for t in edges:
        if not events or t - events[-1] > SAME_CUT:
            events.append(t)
    rows = [dict(t=round(t, 3), mode='Event', why='Manual', reviewed=True) for t in events]
    for row in suggested:
        if all(abs(row['t'] - t) > SAME_CUT for t in events):
            rows.append(dict(row, mode='Shot' if row['mode'] == 'Event' else row['mode']))
    return sorted(rows, key=lambda r: r['t'])


def import_sections(manifest):
    """Write a cut list from the hand-made sections for each capture TapeCut has not edited.

    manifest: CACHE/manual-events.json, written by collect(). A capture is skipped
    when it is missing, changed since the manifest, not scanned yet, or already has
    a saved review. Returns {capture name: what happened}.
    """
    from engine import suggest
    report = {}
    for name, item in manifest.items():
        path = Path(item['path'])
        try:
            if identity(path) != item['source']:
                report[name] = 'skipped: the capture changed'
                continue
            key = base(path)
        except OSError:
            report[name] = 'skipped: capture not found'
            continue
        target = key.with_suffix('.json')
        if target.exists():
            report[name] = 'skipped: already edited in TapeCut'
            continue
        try:
            with np.load(key.with_suffix('.npz')) as z:
                suggested = suggest(z['f'], z['db'])
        except OSError:
            report[name] = 'skipped: not scanned yet'
            continue
        rows = section_rows(item['spans'], suggested)
        with target.open('x') as out:
            json.dump(rows, out, indent=2)
        report[name] = f"{sum(r['mode'] == 'Event' for r in rows)} events from {len(item['spans'])} sections"
    return report
