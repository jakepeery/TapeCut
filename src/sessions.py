"""Portable single-capture snapshots. Never store local paths or video bytes."""
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
import hashlib
import json
import math
import re
from batch import identity
import trim
import metadata as md
import tapes

SUFFIX='.tapecut'

def digest(path,progress=None):
    if tapes.is_tape(path):
        # A virtual tape is identified by its pieces and the digest of each source.
        return tapes.digest(path,lambda source:digest(source,progress))
    with Path(path).open('rb') as file:
        if progress is None:return hashlib.file_digest(file,'sha256').hexdigest()
        size=max(1,Path(path).stat().st_size)
        checksum=hashlib.sha256()
        last=-1
        while chunk:=file.read(4*1024*1024):
            checksum.update(chunk)
            percent=min(100,100*file.tell()//size)
            if percent!=last:
                progress(percent)
                last=percent
        return checksum.hexdigest()

def validate(data):
    if not isinstance(data,dict) or data.get('format')!='TapeCut/1':
        raise ValueError('Unsupported TapeCut session.')
    def number(x):
        return type(x) in (int,float) and math.isfinite(x)
    name=data.get('media')
    if (not isinstance(name,str) or PureWindowsPath(name).name!=name or ':' in name
        or PureWindowsPath(name).suffix.lower() not in (*tapes.CAPTURE_SUFFIXES,tapes.SUFFIX) or PureWindowsPath(name).is_reserved()):
        raise ValueError('Invalid source name.')
    if not re.fullmatch('[0-9a-f]{64}',str(data.get('sha256',''))):
        raise ValueError('Missing source fingerprint.')
    if type(data.get('size'))!=int or data['size']<=0:raise ValueError('Invalid file size.')
    bounds=data.get('bounds')
    if not isinstance(bounds,list) or len(bounds)!=2 or not all(map(number,bounds)):
        raise ValueError('Invalid session range.')
    trim.validate(bounds)
    if not isinstance(data.get('rows'),list) or not all(type(data.get(k))==bool for k in ('only','tuned')):
        raise ValueError('Invalid review settings.')
    last=-1
    for r in data['rows']:
        if (not isinstance(r,dict) or not number(r.get('t')) or r['t']<0 or r['t']<=last
            or r.get('mode') not in ('Event','Shot','Ignore') or not isinstance(r.get('why'),str)
            or len(r['why'])>120 or r['why'].lstrip().startswith(('=','+','-','@'))
            or any(k in r and not number(r[k]) for k in ('detected_at','extra_score'))
            or type(r.get('reviewed',False))!=bool or type(r.get('manual_scene',False))!=bool):
            raise ValueError('Invalid or unordered cut in session.')
        last=r['t']
    md.validate(data.get('metadata',{}))
    return data

def read(file):
    file=Path(file)
    if file.stat().st_size>16*1024**2:raise ValueError('Session exceeds 16 MB.')
    return validate(json.loads(file.read_text(encoding='utf-8-sig')))

def save(file,path,source,rows,bounds,only,tuned,fingerprint=None,metadata=None,progress=None):
    file=Path(file)
    if file.suffix.lower()!=SUFFIX:raise ValueError('Choose a .tapecut filename.')
    if identity(path)!=source:raise ValueError('Tape changed. Reopen the source.')
    # Reject invalid edits and unsupported sources before reading the entire tape.
    data=validate(dict(format='TapeCut/1',media=Path(path).name,size=source[0],
                       sha256=fingerprint or '0'*64,bounds=list(bounds),only=only,tuned=tuned,
                       rows=[{k:r[k] for k in ('t','mode','why','reviewed','extra_score','detected_at','manual_scene') if k in r} for r in rows]))
    if metadata:data['metadata']=md.validate(metadata)
    if not fingerprint:data['sha256']=digest(path,progress)
    if identity(path)!=source:raise ValueError('Tape changed while saving.')
    with NamedTemporaryFile(dir=file.parent,delete=False) as f:
        tmp=Path(f.name)
        f.write(json.dumps(data,indent=2,allow_nan=False).encode())
    try:tmp.replace(file)
    finally:tmp.unlink(missing_ok=True)
    return data['sha256']

def verify(data,path,progress=None):
    source=identity(path)
    if source[0]!=data['size'] or digest(path,progress)!=data['sha256'] or identity(path)!=source:
        raise ValueError('This recording differs from the original. Choose an exact copy of '+data['media'])
    return source
