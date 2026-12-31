import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from trim_ui import stamp
from engine import estimated_bytes

class QueueWindow(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app.r)
        self.app=app
        self.batch=app.batch
        self.running=False
        self.pause=False
        self.title('TapeCut   /   Export queue')
        self.transient(app.r)
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.grab_set()
        self.summary=ttk.Label(self,padding=12,font=('Segoe UI',12,'bold'))
        self.summary.pack(anchor='w')
        frame=ttk.Frame(self,padding=10)
        frame.pack(fill='both',expand=True)
        columns=['Capture','Grouping','Export','Clips','GB','State']
        self.table=ttk.Treeview(frame,columns=columns,show='headings',selectmode='browse',height=11)
        scroll=ttk.Scrollbar(frame,command=self.table.yview)
        scroll.pack(side='right',fill='y')
        self.table.configure(yscrollcommand=scroll.set)
        for name,width in zip(columns,[235,105,145,65,80,105]):
            self.table.heading(name,text=name)
            self.table.column(name,width=width)
        self.table.pack(fill='both',expand=True)
        self.table.bind('<<TreeviewSelect>>',self.detail)
        self.info=ttk.Label(self,padding=10,wraplength=760)
        self.info.pack(anchor='w')
        controls=ttk.Frame(self,padding=10)
        controls.pack(fill='x')
        self.remove=ttk.Button(controls,text='Remove from queue',command=self.drop)
        self.remove.pack(side='left')
        self.start=ttk.Button(controls,text='Export checked tapes…',command=self.begin)
        self.start.pack(side='right')
        self.stop=ttk.Button(controls,text='Pause after tape',command=self.request_pause)
        self.stop.pack(side='right',padx=8)
        self.paint()

    def close(self):
        if self.running:self.request_pause()
        else:self.destroy()

    def request_pause(self):
        self.pause=True
        self.stop.state(['disabled'])
        self.summary.configure(text='Finishing this tape before pausing. Other tapes will stay ready.')

    def paint(self,idx=0):
        self.table.delete(*self.table.get_children())
        for i,item in enumerate(self.batch.items):
            self.table.insert('','end',iid=str(i),values=(Path(item['path']).name,
                'Tuned' if item['tuned'] else 'Original','Events' if item['only'] else 'All active cuts',
                len(item['cuts'])+1+len(item.get('metadata',{}).get('highlights',[])),
                f"{estimated_bytes(item['source'][0],item.get('metadata'))/1e9:.2f}",item['state']))
        if self.batch.items:
            k=str(min(idx,len(self.batch.items)-1))
            self.table.selection_set(k)
            self.table.see(k)
        else:self.info.configure(text='Review a tape and choose Approve for queue to add it here.')
        ready=self.batch.ready()
        size=sum(estimated_bytes(i['source'][0],i.get('metadata')) for i in ready)
        self.summary.configure(text=f"{len(ready)} ready    /    {size/1e9:.2f} GB estimated")
        self.start.state(['disabled' if self.running or not ready else '!disabled'])
        self.remove.state(['disabled' if self.running or not self.batch.items else '!disabled'])
        self.stop.state(['!disabled' if self.running else 'disabled'])
        self.app.queue_count()

    def detail(self,*args):
        if self.table.selection():
            item=self.batch.items[int(self.table.selection()[0])]
            self.remove.state(['disabled' if self.running or item['state']=='Done' else '!disabled'])
            bounds=item.get('bounds')
            span='    /    '+stamp(bounds[0])+' → '+stamp(bounds[1]) if bounds else '    /    Full tape'
            self.info.configure(text=item['path']+span+'\n'+item['note'])

    def drop(self):
        if self.running or not self.table.selection():return
        idx=int(self.table.selection()[0])
        self.batch.uncheck(self.batch.items[idx])
        self.paint(idx)

    def begin(self):
        last=self.app.destination
        dest=filedialog.askdirectory(parent=self,title='Choose a destination for all ready tapes',
             initialdir=last.read_text(encoding='utf8') if last.exists() else None)
        if not dest:return
        try:size,free=self.batch.preflight(dest)
        except (ValueError,OSError) as e:return messagebox.showerror('Queue',str(e),parent=self)
        self.jobs=self.batch.ready()
        if not messagebox.askokcancel('Start batch export',
                f'{len(self.jobs)} tapes to {dest}\nEstimated output {size/1e9:.2f} GB   /   Free {free/1e9:.2f} GB\n\nFailures will be logged and the next tape will run.',
                parent=self):return
        last.write_text(dest,encoding='utf8')
        self.dest=dest
        self.pause=False
        self.running=True
        self.advance()

    def advance(self,*args):
        pending=[i for i in self.jobs if i['state']=='Ready']
        if self.pause or not pending:
            self.running=False
            self.paint()
            counts=[sum(i['state']==state for i in self.jobs) for state in ('Done','Failed','Ready')]
            msg='Batch finished' if not pending else 'Batch paused'
            msg+=f'   /   {counts[0]} done   /   {counts[1]} failed   /   {counts[2]} ready'
            self.summary.configure(text=msg)
            self.app.status.set(msg)
            return
        item=pending[0]
        self.paint(self.batch.items.index(item))
        msg=f"Exporting {len(self.jobs)-len(pending)+1} of {len(self.jobs)}    /    {Path(item['path']).name}"
        self.summary.configure(text=msg)
        def do_one():
            try:return self.batch.process(item,self.dest)
            except OSError as exc:
                self.pause=True
                item.update(state='Failed',note='Could not save queue state. Check output. '+str(exc))
                return 'Failed'
        self.app.run(do_one,self.advance,msg)
