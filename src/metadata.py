"""Event defaults and sparse per-shot overrides, anchored to the opening cut."""
import csv
import json
import re
import math
from datetime import date
from engine import base
import trim

FIELDS=('Title','Date','Place','People','Categories','Description','Favorite')
# Fields edited and saved with the tape but never exported as details: Skip
# leaves a clip out of the export instead of describing it.
EDIT_FIELDS=FIELDS+('Skip',)
YES_NO_FIELDS=('Favorite','Skip')
# The owner marked unwanted events with this title before Skip existed, so an
# event titled this way is skipped too.
SKIP_TITLES=('delete me',)


def skipped(values):
    """True when a clip's effective details say to leave it out of the export."""
    if values.get('Skip')=='Yes':
        return True
    return ' '.join(values.get('Title','').split()).casefold() in SKIP_TITLES

def format_date(text):
    text=text.strip()
    if not text:return ''
    match=re.fullmatch(r'([0-9]{1,2})/([0-9]{1,2})/([0-9]{2}|[0-9]{4})',text)
    if not match:raise ValueError('Use MM/DD/YY, for example 12/25/94, or leave Date blank.')
    month,day,year=map(int,match.groups())
    if len(match[3])==2:year+=2000
    try:date(year,month,day)
    except ValueError:raise ValueError('Choose a valid calendar date in MM/DD/YY format.') from None
    return f'{month:02}/{day:02}/{year%100:02}'

def category_list(text,known):
    names={}
    for part in text.split(','):
        name=' '.join(part.split())
        if name:names.setdefault(name.casefold(),known.get(name.casefold(),name))
    return list(names.values())

def category_history(file,data):
    try:names=json.loads(file.read_text(encoding='utf8'))
    except (OSError,ValueError):names=[]
    known={}
    if isinstance(names,list):
        for name in names:
            if isinstance(name,str) and name:known.setdefault(name.casefold(),name)
    for parts in data.values():
        if not isinstance(parts,dict):continue
        for values in parts.values():
            for name in category_list(values.get('Categories',''),known):
                known.setdefault(name.casefold(),name)
    return known

def category_matches(text,cursor,known):
    left=text.rfind(',',0,cursor)+1
    right=text.find(',',cursor)
    if right<0:right=len(text)
    prefix=' '.join(text[left:cursor].split()).casefold()
    used={s.casefold() for s in category_list(text[:left]+text[right:],known)}
    return left,right,sorted((name for k,name in known.items() if k.startswith(prefix) and k not in used),
                             key=str.casefold)

def key(t):
    return f'{t:.6f}'

def spans(rows,bounds):
    events=[]
    for r in [None,*trim.cuts(rows,False,bounds)]:
        t=r['t'] if r else bounds[0]
        anchor=key(t) if r else 'start'
        if events:events[-1]['shots'][-1]['end']=t
        if not r or r['mode']=='Event':
            if events:events[-1]['end']=t
            events.append(dict(key=anchor,start=t,end=bounds[1],shots=[]))
        events[-1]['shots'].append(dict(key=anchor,start=t,end=bounds[1]))
    return events

def effective(data,event,shot=None):
    values=data.get(event['key'],{}).get('event',{}).copy()
    if shot:values.update(data.get(shot['key'],{}).get('shot',{}))
    return values

HIGHLIGHT_TITLE_LIMIT = 120


def validate_highlights(parts):
    """Each highlight is [start, end] or [start, end, title]. Titles are unique per tape.

    The title is optional so reviews and .tapecut files saved before titles existed
    still load. Uniqueness ignores case and spacing because the title becomes a
    filename on export.
    """
    if not isinstance(parts, list):
        raise ValueError('Invalid highlight list.')
    seen = set()
    for item in parts:
        if not isinstance(item, list) or len(item) not in (2, 3):
            raise ValueError('Invalid highlight.')
        start, end = item[:2]
        if (not all(type(t) in (int, float) and math.isfinite(t) for t in (start, end))
                or start < 0 or end - start < .1):
            raise ValueError('Choose a highlight at least 0.1 seconds long.')
        title = item[2] if len(item) == 3 else ''
        if not isinstance(title, str) or len(title) > HIGHLIGHT_TITLE_LIMIT or '\x00' in title:
            raise ValueError(f'Keep highlight titles under {HIGHLIGHT_TITLE_LIMIT} characters.')
        name = title_key(title)
        if name:
            if name in seen:
                raise ValueError(f'Two highlights are titled "{title.strip()}". Give each highlight its own title.')
            seen.add(name)


def title_key(title):
    """Comparison key for highlight titles: case and repeated spaces do not count."""
    return ' '.join(title.split()).casefold()


def highlight_ranges(data):
    """(start, end, title) for each saved highlight. title is '' when none was given."""
    return [(item[0], item[1], item[2].strip() if len(item) == 3 else '')
            for item in (data or {}).get('highlights', [])]


def validate(data):
    if not isinstance(data,dict):raise ValueError('Invalid metadata.')
    for anchor,parts in data.items():
        if anchor=='highlights':
            validate_highlights(parts)
            continue
        if not re.fullmatch(r'start|[0-9]+\.[0-9]{6}',anchor) or not isinstance(parts,dict):
            raise ValueError('Invalid metadata anchor.')
        for kind,values in parts.items():
            if kind not in ('event','shot') or not isinstance(values,dict):
                raise ValueError('Invalid metadata section.')
            for field,v in values.items():
                if (field not in EDIT_FIELDS or not isinstance(v,str) or len(v)>10000 or '\x00' in v
                    or (field in YES_NO_FIELDS and v not in ('Yes','No'))):
                    raise ValueError('Invalid metadata field.')
    return data

def file_component(value,limit):
    value=re.sub(r'[<>:"/\\|?*\x00-\x1f]+',' ',value)
    return ' '.join(value.split())[:limit].strip(' .')

def export_names(tape,cuts,data):
    """Plan flat filenames once for the media files and both CSVs."""
    from collections import Counter
    tape=file_component(tape,64) or 'Tape'
    if tape.startswith(('=','+','-','@')):tape='_'+tape
    anchors=['start']+[key(r['t']) for r in cuts if r['mode']=='Event']
    stems=[]
    used=set()
    for i,anchor in enumerate(anchors,1):
        title=(data or {}).get(anchor,{}).get('event',{}).get('Title','')
        title=file_component(title,80) or f'Event {i:03}'
        base=stem=f'{tape}_{title}'
        n=1
        while stem.casefold() in used:
            n+=1
            stem=f'{base} ({n})'
        stems.append(stem)
        used.add(stem.casefold())
    owners=[0]
    for row in cuts:owners.append(owners[-1]+int(row['mode']=='Event'))
    totals=Counter(owners)
    sequence=Counter()
    names=[]
    taken=set()
    for i in owners:
        sequence[i]+=1
        stem=stems[i]+(f'_Shot {sequence[i]:03}' if totals[i]>1 else '')
        name=stem+'.mkv'
        n=1
        while name.casefold() in taken:
            n+=1
            name=f'{stem} ({n}).mkv'
        taken.add(name.casefold())
        names.append(name)
    return stems,names

def highlight_files(rows,bounds,data,stems=None):
    """Keep absolute times through event edits. Never silently truncate a saved range."""
    if not data or not data.get('highlights'):return []
    validate(data)
    if not bounds:raise ValueError('Set the tape range before exporting highlights.')
    events=spans(rows,bounds)
    if stems is None:stems,_=export_names('Tape',trim.cuts(rows,True,bounds),data)
    files=[]
    counts={}
    taken=set()
    for start,end,title in sorted(highlight_ranges(data)):
        for i,event in enumerate(events,1):
            if event['start']<=start<end<=event['end']:
                counts[i]=counts.get(i,0)+1
                # A titled highlight is named after its title, otherwise it is numbered.
                label=file_component(title,80) or f'Highlight {counts[i]:03}'
                stem=f'{stems[i-1]}_{label}'
                name,n=stem+'.mp4',1
                while name.casefold() in taken:
                    n+=1
                    name=f'{stem} ({n}).mp4'
                taken.add(name.casefold())
                files.append((name,start,end,event,title))
                break
        else:
            raise ValueError(f'Highlight at {start:.3f} seconds crosses a boundary or trim. Adjust it in Highlights before exporting.')
    return files

def file_for(path,tuned):
    return base(path).with_suffix('.tuned-metadata.json' if tuned else '.metadata.json')

def load(path,tuned):
    file=file_for(path,tuned)
    return validate(json.loads(file.read_text(encoding='utf8'))) if file.exists() else {}

def write(file,data):
    tmp=file.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,indent=2),encoding='utf8')
    tmp.replace(file)

def span_id(event):
    return key(event['start'])+'-'+key(event['end'])

def suggestions(path):
    file=base(path).with_suffix('.suggestions.json')
    if file.exists():
        try:return json.loads(file.read_text(encoding='utf8'))
        except ValueError:pass
    return {}

def safe(v):
    return "'"+v if v.lstrip().startswith(('=','+','-','@')) else v

def _clips(rows,bounds,data,only,names):
    """Every clip the cuts make, skipped or not, with its planned file name."""
    for event in spans(rows,bounds):
        title=effective(data,event).get('Title','')
        for shot in [None] if only else event['shots']:
            clip=shot or event
            yield next(names),clip['start'],clip['end'],title,effective(data,event,shot)


def kept_clips(rows,bounds,data,only):
    """One True or False per clip, in export order: False when it is skipped."""
    if not bounds:
        return [True]*(len(trim.cuts(rows,only,bounds))+1)
    result=[]
    for event in spans(rows,bounds):
        for shot in [None] if only else event['shots']:
            result.append(not skipped(effective(data or {},event,shot)))
    return result


def exported_files(rows,bounds,data,only,plan=None):
    """(file name, start, end, event title, values) for every exported video, in export order.

    values are the effective metadata fields for that file. A highlight keeps
    its event's details, with its own title when it has one.
    """
    stems,names=plan or export_names('Tape',trim.cuts(rows,only,bounds),data)
    names=iter(names)
    for (name,start,end,title,values),keep in zip(_clips(rows,bounds,data,only,names),kept_clips(rows,bounds,data,only)):
        if keep:yield name,start,end,title,values
    for name,start,end,event,title in highlight_files(rows,bounds,data,stems):
        values=effective(data,event)
        event_title=values.get('Title','')
        if title:values=dict(values,Title=title)
        yield name,start,end,event_title,values


def export_csv(file,rows,bounds,data,only,plan=None):
    with file.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['File','Start seconds','End seconds','Event title',*FIELDS])
        for name,start,end,event_title,values in exported_files(rows,bounds,data,only,plan):
            writer.writerow([name,start,end,safe(event_title),*(safe(values.get(f,'')) for f in FIELDS)])
