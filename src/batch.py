"""Persistent approvals and sequential lossless exports."""
import json
import shutil
import time
from pathlib import Path
from engine import CACHE, export, estimated_bytes
import tapes

def identity(path):
    """[size, modification time]. A virtual tape also changes when a source changes."""
    if tapes.is_tape(path):
        return tapes.load(path).identity()
    stat=Path(path).stat()
    return [stat.st_size,stat.st_mtime_ns]

def key(path):
    return str(Path(path).resolve()).casefold()

class Batch:
    def __init__(self,file=None):
        self.file=file or CACHE/'queue.json'
        self.items=json.loads(self.file.read_text(encoding='utf8')) if self.file.exists() else []
        for item in self.items:
            if item['state']=='Running':
                item.update(state='Interrupted',note='Check the destination for partial output before retrying.')

    def save(self):
        self.file.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.file.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.items,indent=2),encoding='utf8')
        tmp.replace(self.file)

    def find(self,path):
        return next((item for item in self.items if key(item['path'])==key(path)),None)

    def approve(self,path,rows,only,tuned,source,bounds=None,metadata=None,*,completed=None):
        if identity(path)!=source:
            raise ValueError('Capture changed. Reopen the tape and review the new scan.')
        from trim import cuts as select_cuts
        from metadata import highlight_files
        highlight_files(rows,bounds,metadata)
        cuts=select_cuts(rows,only,bounds)
        if not cuts and not bounds:raise ValueError('No cuts selected. Check the Events only setting.')
        item=dict(path=str(Path(path).resolve()),cuts=cuts,only=only,tuned=tuned,bounds=bounds,
                  source=source,state='Ready',note='Approved '+time.strftime('%Y-%m-%d %H:%M'))
        if metadata:item['metadata']=json.loads(json.dumps(metadata))
        old=self.find(path)
        if old and old['source']==source:
            previous=old.get('last_export') or (old['note'] if old['state']=='Done' else None)
            if previous:item['last_export']=previous
            if old['state']=='Done' and completed is None:item['previous_done']=old
        if completed is not None:self.completed(item,completed)
        if old:self.items[self.items.index(old)]=item
        else:self.items.append(item)
        self.save()

    def completed(self,item,folder):
        item.pop('previous_done',None)
        item.update(state='Done',note=str(folder),last_export=str(folder),
                    exported_at=time.strftime('%Y-%m-%d %H:%M'))

    def uncheck(self,item):
        if item['state'] in ('Running','Done'):return
        if 'previous_done' in item:
            self.items[self.items.index(item)]=item['previous_done']
        elif item.get('last_export') and item['state']!='Review':
            item.update(state='Review',note='Not queued. Previous export: '+item['last_export'])
        else:self.items.remove(item)
        self.save()

    def invalidate(self,path,tuned):
        item=self.find(path)
        if item and (tuned is None or item['tuned']==tuned):
            item.pop('previous_done',None)
            if item['state']=='Done':item['last_export']=item['note']
            item.update(state='Review',note='Edited since approval. Approve again to include these changes.')
            self.save()

    def ready(self):
        return [i for i in self.items if i['state']=='Ready']

    def preflight(self,dest):
        jobs=self.ready()
        if not jobs:raise ValueError('No tapes are ready to export.')
        required=sum(estimated_bytes(i['source'][0],i.get('metadata')) for i in jobs)
        free=shutil.disk_usage(dest).free
        if free<required*1.05:
            raise ValueError(f'Allow {required*1.05/1e9:.2f} GB including headroom. Only {free/1e9:.2f} GB free.')
        return required,free

    def process(self,item,dest):
        if item['state']!='Ready':raise ValueError('Tape needs approval.')
        item.update(state='Running',note=str(dest))
        self.save()
        try:
            if identity(item['path'])!=item['source']:
                raise ValueError('Source changed. Reopen and approve again.')
            output=export(item['path'],item['cuts'],dest,item['only'],item.get('bounds'),item.get('metadata'))
            self.completed(item,output)
        except Exception as exc:
            item.update(state='Failed',note=str(exc))
        self.save()
        return item['state']
