"""Additional possible cuts from the existing 8 Hz analysis."""
from engine import np, FPS, base

THRESHOLD=17
PRIORITY=19.5

def ranked(f,db):
    d=f[:,0]
    peaks=np.flatnonzero((d>=19)&(d>=np.roll(d,1))&(d>np.roll(d,-1)))
    peaks=peaks[(peaks>=12)&(peaks<len(d)-12)]
    if not len(peaks):return []
    data=np.column_stack([f,db])
    left=data[peaks[:,None]-np.arange(2,12)]
    right=data[peaks[:,None]+np.arange(2,12)]
    a,b=[np.median(x,axis=1) for x in (left,right)]
    noise=np.median(abs(left-a[:,None,:]),axis=1)+np.median(abs(right-b[:,None,:]),axis=1)
    contrast=np.abs(a-b)/(noise+[6,10,6,3,10,6])
    strong=np.minimum(contrast,4).sum(axis=1)
    high=np.maximum(a[:,0],b[:,0])
    low=np.minimum(a[:,0],b[:,0])
    peak=d[peaks]
    rel=peak/(5+high)
    standout=peak/(5+low)
    sound=np.min(db[peaks[:,None]+np.arange(-3,4)],axis=1)
    score=strong+peak/15+np.minimum(rel,5)+np.minimum(standout,6)*.5+np.clip((-sound-40)/10,0,2)
    # A real stop often lands on the last frame of a pan. Measure the
    # immediate change against its neighbours, independently of pan speed.
    cut=peaks[:,None]+np.arange(-1,2)
    picture=f[:,1:]
    step=np.abs(picture[cut]-picture[cut-1])/[12,7,3,9]
    jump=np.max(step.sum(2),axis=1)
    score+=np.minimum(jump,6)*.85
    score+=np.minimum(2,abs(a[:,5]-b[:,5])/8)
    score+=np.where((a[:,0]>17)&(b[:,0]<12)&(peak>35),2,0)
    # Letterboxed dropouts need not reach pitch black. A sustained drop
    # in detail after a stable image also merits inspection.
    low_detail=np.max(f[peaks[:,None]+np.arange(4),2],axis=1)<12
    score+=5*(low_detail & (a[:,2]>20) & (a[:,0]<10))
    # A change in texture together with a colour shift can survive motion
    # on both sides even if absolute brightness is nearly unchanged.
    delta=abs(a-b)
    score+=5*((low>15)&(delta[:,3]>6)&(delta[:,4]>16))
    score+=2*((delta[:,5]>12)&(peak>30))
    return [(float(score[i]),float(peaks[i]/FPS)) for i in np.argsort(-score)]

def select(points,rows,threshold):
    occupied=set()
    def claim(t):
        occupied.update(range(int(np.floor(t*FPS))-15,int(np.ceil(t*FPS))+16))
    for row in rows:
        claim(row['t'])
        if 'detected_at' in row:claim(row['detected_at'])
    result=[]
    for score,t in points:
        if score<threshold:break
        if round(t*FPS) in occupied:continue
        claim(t)
        result.append((score,t))
    return result

def pending(row):
    return 'extra_score' in row and row['mode']=='Ignore' and not row.get('reviewed')

def overlooked(f):
    """Lower-confidence review points. Never change an existing decision."""
    d,light,contrast,_,blue=f.T
    blank=(contrast<5)&((light<32)|(blue>85)|(light>230))
    for a,b in np.flatnonzero(np.diff(np.r_[False,blank,False])).reshape(-1,2):
        if 2*FPS<=b-a<=4*FPS and b+FPS<len(f) and np.median(contrast[b:b+FPS])>10:
            yield 'Picture returns',float(b/FPS)
    peaks=np.flatnonzero((d>20)&(d>=np.roll(d,1))&(d>np.roll(d,-1)))
    peaks=peaks[(peaks>=12)&(peaks<len(f)-12)]
    if not len(peaks):return
    before=d[peaks[:,None]-np.arange(2,12)]
    after=d[peaks[:,None]+np.arange(2,12)]
    quiet=np.maximum(np.median(before,1),np.median(after,1))
    isolated=(d[peaks]>6*np.maximum(quiet,2))&(quiet<4)&(np.maximum(d[peaks-2],d[peaks+1])<7)
    for i in peaks[isolated]:yield 'Quiet change',float(i/FPS)
    # First strong peak in a sustained burst, even if the following pan
    # makes the usual peak-to-background ratio too small.
    burst=(d[peaks]>=50)&(np.percentile(before,75,axis=1)<25)&(np.median(after,axis=1)>20)
    for i in peaks[burst]:
        if np.count_nonzero(d[i-2:i+3]>=35)>=3:yield 'Motion burst',float(i/FPS)

def additions(f,db,rows):
    result=[dict(t=t,why='Priority' if score>=PRIORITY else 'Extra cut',
                 mode='Ignore',detected_at=t,extra_score=score)
            for score,t in select(ranked(f,db),rows,THRESHOLD)]
    reasons={t:why for why,t in overlooked(f)}
    for score,t in select([(THRESHOLD,t) for t in reasons],rows+result,THRESHOLD):
        result.append(dict(t=t,why=reasons[t],mode='Ignore',detected_at=t,extra_score=score))
    return result

def check(path,rows):
    with np.load(base(path).with_suffix('.npz')) as z:
        return additions(z['f'],z['db'],rows)
