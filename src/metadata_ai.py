"""Local, opt-in ranking of short captions using MobileCLIP-S0."""
from engine import ff,sp,np,base
import tapes
import metadata as md
import mobileclip as mc

EXTRA={
    'a school choir singing on stage':('Choir Concert','School, Music'),
    'a school band concert':('Band Concert','School, Music'),
    'a dance recital':('Dance Recital','Dance, Performance'),
    'children performing on stage in costumes':('Children on Stage','Kids, Performance'),
    'a family meal at a restaurant':('Eating Out Together','Family, Meals'),
    'a baby being held':('Holding the Baby','Family, Baby'),
    'a family at home':('Family Time at Home','Family, Home'),
    'an empty stage':('Empty Stage','Stage'),
}
TITLES={
    **EXTRA,
    'a school play':('School Play','School, Theater'),
    'a musical performance':('Musical Performance','Music, Performance'),
    'a family meal':('Family Meal','Family, Meals'),
    'a family gathering indoors':('Family Gathering','Family, Indoors'),
    'a baby':('Baby Time','Family, Baby'),
    'a Christmas celebration':('Christmas Celebration','Holidays, Christmas'),
}

def frame(path,t):
    cmd=ff('-v','error','-threads',2,*tapes.seek_input(path,t),'-an','-frames:v',1,
           '-vf','scale=342:256:flags=bilinear,crop=256:256','-pix_fmt','rgb24','-f','rawvideo','pipe:1')
    try:raw=sp.run(cmd,capture_output=True,timeout=15).stdout
    except sp.TimeoutExpired:return None
    if len(raw)!=256*256*3:return None
    return np.frombuffer(raw,np.uint8).reshape(256,256,3)

def usable(image):
    return image is not None and image[16:-16,16:-16].mean(axis=2).std()>9

def describe(label):
    title=label.removeprefix('a ').removeprefix('an ').title()
    return TITLES.get(label,(title,title))

# Learning from the owner's own titles -------------------------------------------
#
# Each event's frames are turned into one MobileCLIP vector (a picture fingerprint)
# and kept in <review>.event-vectors.npz with the event's metadata anchor. When
# suggesting, events whose fingerprints look most like the new one and that the
# owner has titled offer their titles and categories first. The owner's saved
# metadata is read every time, so every title entered counts straight away;
# there is no training step to remember.

VECTORS='.event-vectors.npz'
LEARNED_MIN=.80   # cosine similarity a titled event needs to count as a look-alike
LEARNED_TOP=7     # look-alikes that vote
LEARNED_CHOICES=2 # learned titles offered before the built-in captions
# The owner films the same things on the same days every year: Christmas morning,
# Halloween, each child's birthday. A titled event from within DATE_DAYS of the
# same calendar day, in any year, counts as a look-alike at a lower picture bar
# and gets extra weight.
FRAME_WORKERS=4   # FFmpeg seeks run at once when sampling an event
DATE_DAYS=3
DATE_MIN=.70
DATE_BONUS=.10


def event_vector(net,path,event):
    """(mean picture vector or None, frames sampled, usable frames, decoded frames)."""
    duration=event['end']-event['start']
    count=min(24,max(5,int(duration/30)))
    times=[event['start']+(i+.5)*duration/count for i in range(count)]
    # Each frame is a separate FFmpeg seek, mostly waiting on the disk, so a few at once is faster.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(FRAME_WORKERS) as pool:
        images=list(pool.map(lambda t:frame(path,t),times))
    decoded=sum(image is not None for image in images)
    frames=[image for image in images if usable(image)]
    if len(frames)<max(2,count//3):
        return None,count,len(frames),decoded
    vectors=mc.encode(net,np.stack(frames))
    vector=vectors.mean(axis=0)
    return vector/np.linalg.norm(vector),count,len(frames),decoded


def save_vectors(path,found):
    """Keep event vectors {anchor: vector} for a tape, merged with earlier ones."""
    file=base(path).with_suffix(VECTORS)
    known={}
    if file.exists():
        with np.load(file) as z:known=dict(zip(z['anchors'].tolist(),z['vectors']))
    known.update(found)
    if known:
        anchors=sorted(known)
        np.savez(file,anchors=np.array(anchors),vectors=np.stack([known[a] for a in anchors]))


def known_vectors(path):
    file=base(path).with_suffix(VECTORS)
    if not file.exists():return set()
    try:
        with np.load(file) as z:return set(z['anchors'].tolist())
    except (OSError,ValueError):return set()


def remember(path,events,data):
    """After Apply: fingerprint titled events that have none yet, so they teach later suggestions."""
    have=known_vectors(path)
    todo=[e for e in events if e['key'] not in have and data.get(e['key'],{}).get('event',{}).get('Title')]
    if not todo:return 0
    net=mc.session()
    found={}
    for event in todo:
        vector=event_vector(net,path,event)[0]
        if vector is not None:found[event['key']]=vector
    save_vectors(path,found)
    return len(found)


def day_of_year(date):
    """Day of the year (1-366) of an MM/DD/YY date, or None if it cannot be read."""
    import re
    import datetime
    found=re.match(r'\s*(\d{1,2})/(\d{1,2})/(\d{2,4})',date or '')
    if not found:return None
    month,day,_=(int(v) for v in found.groups())
    try:return datetime.date(2000,month,day).timetuple().tm_yday
    except ValueError:return None


def near_in_year(a,b):
    """True if two days of the year are within DATE_DAYS of each other, across New Year too."""
    if a is None or b is None:return False
    gap=abs(a-b)
    return min(gap,366-gap)<=DATE_DAYS


def learned_examples(cache=None,with_dates=False):
    """Every titled event with a saved vector: (vectors, titles, categories, tape keys),
    and with_dates adds each event's Date field as a fifth list."""
    from engine import CACHE
    folder=cache or CACHE
    vectors,titles,categories,keys,dates=[],[],[],[],[]
    for file in folder.glob('*'+VECTORS):
        key=file.name.split('.')[0]
        meta=folder/(key+'.metadata.json')
        if not meta.exists():continue
        try:
            data=md.validate(__import__('json').loads(meta.read_text(encoding='utf8')))
            with np.load(file) as z:pairs=list(zip(z['anchors'].tolist(),z['vectors']))
        except (OSError,ValueError):
            continue
        for anchor,vector in pairs:
            values=data.get(anchor,{}).get('event',{})
            if values.get('Title'):
                vectors.append(vector)
                titles.append(values['Title'])
                categories.append(values.get('Categories',''))
                keys.append(key)
                dates.append(values.get('Date',''))
    if not vectors:return None
    found=(np.stack(vectors),titles,categories,keys)
    return found+(dates,) if with_dates else found


def learned_choices(vector,examples,skip_key=None,date=None,dates=None):
    """Up to LEARNED_CHOICES (title, categories) from the owner's look-alike events.

    With the event's date and the examples' dates, events from about the same
    calendar day in other years count too (see DATE_DAYS).
    """
    if examples is None or vector is None:return []
    vectors,titles,categories,keys=examples[:4]
    sims=vectors@vector
    day=day_of_year(date)
    near=np.array([near_in_year(day,day_of_year(d)) for d in dates]) if dates and day else np.zeros(len(titles),bool)
    scores=sims+DATE_BONUS*near
    order=[i for i in np.argsort(-scores)
           if (sims[i]>=LEARNED_MIN or (near[i] and sims[i]>=DATE_MIN)) and keys[i]!=skip_key][:LEARNED_TOP]
    votes={}
    for i in order:
        name=md.title_key(titles[i])
        title,tags,score=votes.get(name,(titles[i],categories[i],0.))
        votes[name]=(title,tags or categories[i],score+float(scores[i]))
    best=sorted(votes.values(),key=lambda v:-v[2])[:LEARNED_CHOICES]
    return [(title,tags) for title,tags,_ in best]


def suggest(path,events):
    labels,text=mc.label_vectors(EXTRA)
    net=mc.session()
    results=md.suggestions(path)
    examples=learned_examples(with_dates=True)
    try:saved=md.load(path,False)
    except (OSError,ValueError):saved={}
    import date_reader
    stamped=date_reader.suggestions(path,events)
    found={}
    for event in events:
        vector,count,used,decoded=event_vector(net,path,event)
        item=dict(samples=count,usable=used,decoded=decoded,choices=[],learned=0)
        if vector is not None:
            found[event['key']]=vector
            date=saved.get(event['key'],{}).get('event',{}).get('Date') or stamped.get(md.span_id(event),{}).get('date','')
            learned=learned_choices(vector,examples,date=date,dates=examples[4] if examples else None)
            # Never offer an event its own title back as a "suggestion".
            here=md.title_key(saved.get(event['key'],{}).get('event',{}).get('Title',''))
            learned=[c for c in learned if md.title_key(c[0])!=here]
            scores=vector@text.T
            built_in=[describe(labels[i]) for i in scores.argsort()[::-1][:3]]
            item['choices']=learned+[c for c in built_in if md.title_key(c[0]) not in {md.title_key(t) for t,_ in learned}]
            item['learned']=len(learned)
        elif decoded and not used:
            # Every frame decoded but none shows a picture: a blank stretch the trim left in.
            item['choices']=[(md.SKIP_TITLES[0].title(),'')]
            item['blank']=True
        results[md.span_id(event)]=item
    save_vectors(path,found)
    md.write(base(path).with_suffix('.suggestions.json'),results)
    return results
