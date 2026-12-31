"""Private local MobileCLIP-S0 benchmark. No network or edits to reviews."""
from pathlib import Path
import time
import json
import csv
import sys
from engine import AI_DIR, CACHE, ROOT, base, np, ff, sp
import grouping

MODELS=AI_DIR/'mobileclip'
sys.path.insert(0,str(ROOT/'lib'/'inference'))
OFFSETS=np.array([-60,-30,-10,-3,3,10,30,60])

def extract(path,rows,length):
    # Integer n from the 1 fps filter represents the middle of second n.
    wanted=np.unique(np.clip(np.floor(np.array([r['t'] for r in rows])[:,None]+OFFSETS).astype(int),0,int(length)-1))
    file=base(path).with_suffix('.clip-frames.npy')
    out=np.lib.format.open_memmap(file,mode='w+',dtype='uint8',shape=(len(wanted),256,256,3))
    mask=np.zeros(int(length),bool)
    mask[wanted]=True
    cmd=ff('-v','error','-threads',4,'-lowres',1,'-i',path,'-an','-t',length,
           '-vf','fps=1,scale=342:256:flags=bilinear,crop=256:256','-pix_fmt','rgb24','-f','rawvideo','pipe:1')
    start=time.perf_counter()
    with sp.Popen(cmd,stdout=sp.PIPE) as proc:
        count=0
        try:
            for sec in range(int(length)):
                frame=proc.stdout.read(256*256*3)
                if not frame:break
                if mask[sec]:
                    out[count]=np.frombuffer(frame,np.uint8).reshape(256,256,3)
                    count+=1
                if sec%600==0:print('Sampling',sec,'/',length,flush=True)
            proc.stdout.read()
            if proc.wait() or count!=len(wanted):raise RuntimeError(f'Only {count} of {len(wanted)} frames')
        finally:
            if proc.poll() is None:proc.kill()
    out.flush()
    elapsed=time.perf_counter()-start
    np.savez(file.with_suffix('.npz'),times=wanted,elapsed=elapsed)
    print('Decoded',len(wanted),round(elapsed,2),flush=True)

def cases():
    for label,info in json.loads((CACHE/'event-training.json').read_text()).items():
        s=grouping.sample(info['path'],info['edges'],info['start'],info['end'])
        yield label,info,s

def available():
    """True when the picture model is downloaded and ONNX Runtime can load it."""
    if not (MODELS/'vision_model.onnx').is_file():return False
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def best_device(available):
    """DirectML (any DirectX 12 graphics chip on Windows) when present, otherwise the CPU."""
    return 'DmlExecutionProvider' if 'DmlExecutionProvider' in available else 'CPUExecutionProvider'


def session(device=None,batch=8,profile=False,kind='vision'):
    """A MobileCLIP model ready to run. With no device given it uses the graphics chip
    if it can and the CPU otherwise, so the AI features work on any Windows PC; a
    device asked for by name must be available."""
    import onnxruntime as ort
    available=ort.get_available_providers()
    if device is None:
        device=best_device(available)
        if device!='CPUExecutionProvider':
            try:return session(device,batch,profile,kind)
            except Exception:device='CPUExecutionProvider'
    if device not in available:
        raise RuntimeError(f'{device} unavailable: {available}')
    options=ort.SessionOptions()
    options.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
    options.enable_mem_pattern=False
    options.intra_op_num_threads=4
    options.enable_profiling=profile
    options.profile_file_prefix=str(CACHE/'ort')
    options.add_free_dimension_override_by_name('batch_size',batch)
    net=ort.InferenceSession(str(MODELS/f'{kind}_model.onnx'),options,providers=[device])
    if net.get_providers()[0]!=device:raise RuntimeError('Requested device did not initialize')
    return net

def normalize(x):
    return x/np.maximum(np.linalg.norm(x,axis=-1,keepdims=True),1e-9)

def encode(net,frames,batch=8):
    chunks=[]
    for i in range(0,len(frames),batch):
        x=frames[i:i+batch]
        size=len(x)
        if size<batch:x=np.concatenate([x,np.repeat(x[-1:],batch-size,axis=0)])
        data=np.ascontiguousarray(x.transpose(0,3,1,2),dtype=np.float32)/255
        chunks.append(net.run(['image_embeds'],{'pixel_values':data})[0][:size])
    out=np.concatenate(chunks)
    if not np.isfinite(out).all() or np.any(np.linalg.norm(out,axis=1)<1e-6):
        raise ValueError('Invalid embeddings')
    return normalize(out)

def speed_test(frames,batch):
    from collections import Counter
    report={}
    for provider in ('DmlExecutionProvider','CPUExecutionProvider'):
        t=time.perf_counter()
        net=session(provider,batch)
        print(provider,[(i.name,i.shape) for i in net.get_inputs()],[(o.name,o.shape) for o in net.get_outputs()],flush=True)
        encode(net,frames[:batch],batch)
        ready=time.perf_counter()-t
        rates=[]
        for _ in range(3):
            t=time.perf_counter()
            result=encode(net,frames,batch)
            rates.append(len(frames)/(time.perf_counter()-t))
        report[provider]=dict(ready=ready,fps=rates)
        print(provider,report[provider],flush=True)
        if provider.startswith('Dml'):gpu=result
        del net
    report['cosine_min']=float(np.min((result*gpu).sum(1)))
    net=session(batch=batch,profile=True)
    encode(net,frames[:batch],batch)
    path=Path(net.end_profiling())
    ops=Counter((j['args']['provider'],j['args'].get('op_name','')) for j in json.loads(path.read_text()) if j.get('args',{}).get('provider'))
    report['ops']={str(k):v for k,v in ops.items()}
    print(report['cosine_min'],ops.most_common(8),flush=True)
    path.unlink()
    return report

def distances(rows,times,vectors):
    # Compare immediate and wider visual context, discounting variation on each side.
    positions=np.array([r['t'] for r in rows])[:,None]+OFFSETS
    ids=np.searchsorted(times,np.floor(positions)).clip(0,len(times)-1)
    x=vectors[ids]
    before=x[:,:4][:,::-1]
    after=x[:,4:]
    feats=[]
    for n in (1,2,4):
        a,b=before[:,:n],after[:,:n]
        sim=a@b.transpose(0,2,1)
        feats.append(1-sim.mean((1,2)))
        if n>1:
            aa=a@a.transpose(0,2,1)
            bb=b@b.transpose(0,2,1)
            baseline=((aa+bb).sum((1,2))/2-n)/(n*(n-1))
            feats.extend([1-sim.max((1,2)),baseline-sim.mean((1,2))])
    return np.stack(feats,axis=1)*4

def augment(s,times,vectors):
    x=np.column_stack([s['all_x'],distances(s['all_rows'],times,vectors)])
    return dict(s,x=x[s['keep']],all_x=x)

def generate(batch=8):
    net=None
    for label,info,s in cases():
        src=base(info['path']).with_suffix('.clip-frames.npy')
        result=base(info['path']).with_suffix('.s0.npz')
        required=np.unique(np.clip(np.floor(np.array([r['t'] for r in s['all_rows']])[:,None]+OFFSETS).astype(int),0,int(info['end'])-1))
        if result.exists():
            with np.load(result) as z:
                if np.array_equal(required,z['times']):continue
        if net is None:net=session(batch=batch)
        if not src.exists() or not src.with_suffix('.npz').exists() or not np.array_equal(required,np.load(src.with_suffix('.npz'))['times']):
            extract(info['path'],s['all_rows'],info['end'])
        frames=np.load(src,mmap_mode='r')
        meta=np.load(src.with_suffix('.npz'))
        start=time.perf_counter()
        vectors=encode(net,frames,batch)
        elapsed=time.perf_counter()-start
        print(label,vectors.shape,elapsed,len(frames)/elapsed,flush=True)
        np.savez(result,times=meta['times'],
                 vectors=vectors,seconds=elapsed,decode=float(meta['elapsed']))
        del frames
        src.unlink()

def compare():
    entries=list(cases())
    sets=[s for _,_,s in entries]
    enhanced=[]
    for _,info,s in entries:
        with np.load(base(info['path']).with_suffix('.s0.npz')) as z:
            enhanced.append(augment(s,z['times'],z['vectors']))
    metrics=[]
    details=[]
    clips=[]
    for method,samples in [('Baseline',sets),('MobileCLIP + baseline',enhanced)]:
        for i,s in enumerate(samples):
            label,info,_=entries[i]
            for mode,examples in [('Other tape',samples[:i]+samples[i+1:]),('Both tapes',samples)]:
                model=grouping.fit(examples)
                rows=grouping.classify(s['all_rows'],s['all_x'],model)
                hits,extras=grouping.evaluate(s,rows)
                for edge,hit in zip(s['edges'],hits):
                    details.append([label,method,mode,'Match' if hit else 'Miss',str(edge),hit])
                for t in extras:details.append([label,method,mode,'Extra','',t])
                for export in ['Events','Shots and events']:
                    cuts=[r['t'] for r,keep in zip(rows,s['keep']) if keep and (r['mode']=='Event' or
                          (export!='Events' and r['mode']=='Shot'))]
                    lengths=np.diff([info['start'],*cuts,info['end']])
                    if method.startswith('MobileCLIP') and mode=='Both tapes' and export!='Events':
                        event_times=[r['t'] for r,k in zip(rows,s['keep']) if k and r['mode']=='Event']
                        for a,duration in zip([info['start'],*cuts],lengths):
                            event=1+sum(t<=a for t in event_times)
                            clips.append([label,event,a,a+duration,duration])
                    result=[label,method,mode,len(hits)-hits.count(None),len(hits),len(extras),export,
                            len(lengths),int((lengths<15).sum()),int((lengths<30).sum()),round(float(np.median(lengths)),1)]
                    print(result)
                    metrics.append(result)
    for name,header,values in [
        ('mobileclip-shots',['Tape','Event','Start seconds','End seconds','Duration seconds'],clips),
        ('mobileclip-summary',['Tape','Grouping','Training','Event hits','Manual transitions','Extra events','Export mode','Clips','Under 15s','Under 30s','Median seconds'],metrics),
        ('mobileclip-boundaries',['Tape','Grouping','Training','Result','Manual seconds','Proposed seconds'],details)]:
        with (CACHE/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as file:
            writer=csv.writer(file)
            writer.writerow(header)
            writer.writerows(values)

def label_vectors(extra=()):
    from tokenizers import Tokenizer
    config=CACHE/'categories.json'
    if not config.exists():
        config.write_text(json.dumps([
            'a Christmas celebration','a birthday party','a baby','children playing indoors',
            'a family meal','a wedding','a school play','a musical performance','a graduation',
            'a sports game','children playing outside','a snowy winter day','a swimming pool',
            'a beach vacation','camping','a pet','a parade','a family gathering indoors',
            'a backyard','a car ride','scenery on vacation','a classroom','a theme park'
        ],indent=2),encoding='utf-8')
    labels=json.loads(config.read_text(encoding='utf-8-sig'))
    labels=list(dict.fromkeys([*labels,*extra]))
    tokenizer=Tokenizer.from_file(str(MODELS/'tokenizer.json')).compile()
    tokens=np.zeros((len(labels),77),dtype=np.int64)
    for i,label in enumerate(labels):
        ids=tokenizer.encode('a photo of '+label).ids
        if len(ids)>77:raise ValueError('Shorten category '+label)
        tokens[i,:len(ids)]=ids
    net=session('CPUExecutionProvider',len(labels),kind='text')
    return labels,normalize(net.run(['text_embeds'],{'input_ids':tokens})[0])

def suggest():
    """Rank editable categories for each manual segment using cached frames."""
    labels,text=label_vectors()
    with (CACHE/'mobileclip-categories.csv').open('w',newline='',encoding='utf-8-sig') as file:
        writer=csv.writer(file)
        writer.writerow(['Tape','Segment','Start seconds','End seconds','Samples','Suggestion 1','Suggestion 2','Suggestion 3'])
        for name,info,_ in cases():
            with np.load(base(info['path']).with_suffix('.s0.npz')) as z:
                times=z['times']+.5
                scores=z['vectors']@text.T
            starts=[info['start']]+[max(e) for e in info['edges']]
            ends=[min(e) for e in info['edges']]+[info['end']]
            for i,(a,b) in enumerate(zip(starts,ends),1):
                region=scores[(times>=a)&(times<b)]
                best=np.argsort(-region.mean(axis=0))[:3] if len(region) else []
                writer.writerow([name,i,a,b,len(region),*[labels[j] for j in best]])

if __name__=='__main__':
    generate()
    compare()
    suggest()
