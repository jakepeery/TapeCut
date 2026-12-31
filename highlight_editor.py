"""Edit extra video ranges without moving event cuts."""
import tkinter as tk
from tkinter import ttk, messagebox
from player import Player, RATE
from trim_ui import stamp, parse
from tape_timeline import TapeTimeline
import metadata as md


class HighlightEditor(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app.r)
        self.app=app
        self.title('TapeCut   /   Highlights')
        self.transient(app.r)
        self.geometry('1110x720')
        self.minsize(960,630)
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.grab_set()
        self.index=None
        self.original=('','','')
        bottom=ttk.Frame(self,padding=(12,0,12,10))
        bottom.pack(side='bottom',fill='x')
        self.feedback=ttk.Label(bottom,padding=(0,5))
        self.feedback.pack(anchor='w')
        left=ttk.Frame(self,padding=12,width=360)
        left.pack(side='left',fill='y')
        left.pack_propagate(False)
        right=ttk.Frame(self,padding=(0,10,12,4))
        right.pack(fill='both',expand=True)
        self.heading=ttk.Label(right,font=('Segoe UI',13,'bold'),padding=(0,4))
        self.heading.pack(anchor='w')
        self.player=Player(right,lambda _:None)
        self.player.enable_resize()
        self.player.pack(fill='both',expand=True)
        self.player.set_cut.pack_forget()
        self.player.compare_button.pack_forget()
        self.player.to_cut.configure(text='To center')
        self.player.anchor_label='center'
        self.player.on_end=self.more
        self.timeline=TapeTimeline(bottom,app,self.player,self.jump,None)
        self.timeline.pack(fill='x')
        self.timeline.add_scrollbar()
        ttk.Label(left,text='Highlights',font=('Segoe UI',15,'bold')).pack(anchor='w')
        names=[f"{i:02}   "+(md.effective(app.metadata,e).get('Title') or stamp(e['start'])[:8])
               for i,e in enumerate(app.events,1)]
        self.combo=ttk.Combobox(left,state='readonly',values=names)
        self.combo.pack(fill='x',pady=6)
        self.combo.bind('<<ComboboxSelected>>',self.switch)
        self.actions=ttk.Frame(left)
        self.actions.pack(side='bottom',fill='x',pady=(8,0))
        # Optional title. It names the highlight's video file, so it must be unique on this tape.
        title_row=ttk.Frame(self.actions)
        title_row.pack(fill='x',pady=2)
        ttk.Label(title_row,text='Title',width=8).pack(side='left')
        self.title_value=tk.StringVar()
        ttk.Entry(title_row,textvariable=self.title_value).pack(side='left',fill='x',expand=True,padx=4)
        self.fields=[]
        for i,label in enumerate(('Start','End')):
            row=ttk.Frame(self.actions)
            row.pack(fill='x',pady=2)
            ttk.Button(row,text='Set '+label.lower()+' here',command=lambda n=i:self.mark(n)).pack(side='left')
            value=tk.StringVar()
            self.fields.append(value)
            ttk.Entry(row,textvariable=value,width=14).pack(side='left',fill='x',expand=True,padx=4)
            ttk.Button(row,text='Go',width=4,command=lambda n=i:self.go(n)).pack(side='left')
            value.trace_add('write',self.draft)
        buttons=ttk.Frame(self.actions)
        buttons.pack(fill='x',pady=(6,0))
        self.save_button=ttk.Button(buttons,text='Save highlight',command=self.save)
        self.save_button.pack(side='left',expand=True,fill='x')
        self.remove_button=ttk.Button(buttons,text='Remove',command=self.remove)
        self.remove_button.pack(side='left')
        ttk.Button(buttons,text='Close',command=self.close).pack(side='right')
        bar=ttk.Frame(left)
        bar.pack(fill='x',pady=4)
        ttk.Label(bar,text='Saved on this tape').pack(side='left')
        ttk.Button(bar,text='New highlight',command=self.new).pack(side='right')
        self.table=ttk.Treeview(left,columns=('Event','Title','Start','End'),show='headings',selectmode='browse')
        for col,width in zip(self.table['columns'],(44,108,66,66)):
            self.table.heading(col,text=col)
            self.table.column(col,width=width,anchor='center')
        scroll=ttk.Scrollbar(left,command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.table.pack(fill='both',expand=True)
        self.table.bind('<<TreeviewSelect>>',self.select)
        self.bind('<Escape>',lambda _:self.close())
        for key,step in [('Left',-1),('Right',1)]:
            self.bind('<'+key+'>',lambda e,n=step:self.step(e,n))
        self.draw()
        event=app.current() or app.events[0]
        self.load_event(app.events.index(event),app.player.pos)
        self.reset()
        if app.highlight_start is not None and self.lo<=app.highlight_start<self.hi:
            self.fields[0].set(stamp(app.highlight_start))

    def draw(self):
        self.table.delete(*self.table.get_children())
        for i,(a,b,title) in enumerate(md.highlight_ranges(self.app.metadata)):
            owner=next((j for j,e in enumerate(self.app.events,1) if e['start']<=a<b<=e['end']),'Check')
            self.table.insert('','end',str(i),values=(owner,title or '—',stamp(a)[:8],stamp(b)[:8]))

    def load_event(self,index,t=None):
        self.event_index=index
        self.combo.current(index)
        event=self.app.events[index]
        self.lo,self.hi=event['start'],event['end']
        self.heading.configure(text=f'Event {index+1}    /    {stamp(self.lo)}  –  {stamp(self.hi)}')
        self.timeline.scope=(self.lo,self.hi)
        self.timeline.fit()
        self.jump(t if t is not None and self.lo<=t<self.hi else self.lo)

    def jump(self,t,play=False):
        t=max(self.lo,min(t,self.hi))
        self.timeline.pos=t
        self.timeline.cursor(t)
        self.player.load(self.app.path,t,self.hi,lower=self.lo,position=t,autoplay=play)

    def more(self):
        if self.player.end<self.hi-.15 and self.player.end>self.player.start+1:
            self.jump(self.player.end+1/RATE,True)

    def step(self,event,n):
        if event.widget.winfo_class() not in ('TEntry','TCombobox'):
            self.player.seek(self.player.pos+n/RATE)
            return 'break'

    def values(self):
        return (self.title_value.get(),*(v.get() for v in self.fields))

    def discard(self):
        return self.values()==self.original or messagebox.askyesno(
            'Highlights','Discard unsaved highlight changes?',parent=self)

    def reset(self,index=None):
        self.index=index
        if index is None:
            self.original=('','','')
        else:
            a,b,title=md.highlight_ranges(self.app.metadata)[index]
            self.original=(title,stamp(a),stamp(b))
        self.title_value.set(self.original[0])
        for field,value in zip(self.fields,self.original[1:]):field.set(value)
        self.save_button.configure(text='Save highlight' if index is None else 'Update highlight')
        self.remove_button.state(['disabled' if index is None else '!disabled'])
        self.feedback.configure(text='Scrub the event below. Fine-tune up to 5 seconds either way under the video, then set the start and end.')

    def new(self):
        if not self.discard():return
        self.app.highlight_start=None
        self.app.highlight_info()
        self.app.timeline.paint()
        self.table.selection_remove(*self.table.selection())
        self.reset()

    def switch(self,_):
        if not self.discard():
            self.combo.current(self.event_index)
            return
        self.table.selection_remove(*self.table.selection())
        self.load_event(self.combo.current())
        self.reset()

    def select(self,_):
        selected=self.table.selection()
        if not selected or int(selected[0])==self.index:return
        if not self.discard():
            if self.index is None:self.table.selection_remove(*selected)
            else:self.table.selection_set(str(self.index))
            return
        i=int(selected[0])
        a,b,_=md.highlight_ranges(self.app.metadata)[i]
        event=next((j for j,e in enumerate(self.app.events) if e['start']<=a<e['end']),self.event_index)
        self.load_event(event,a)
        self.reset(i)
        if not self.lo<=a<b<=self.hi:self.feedback.configure(text='This highlight crosses an event or trim boundary. Adjust its range or remove it.')

    def draft(self,*_):
        points=[]
        for field in self.fields:
            try:points.append(parse(field.get()))
            except (ValueError,OverflowError):points.append(None)
        self.timeline.draft=points
        self.timeline.paint()

    def go(self,i):
        try:t=parse(self.fields[i].get())
        except ValueError:return self.feedback.configure(text='Enter a time as HH:MM:SS.sss.')
        self.jump(t)

    def mark(self,i):
        if not self.player.frames:return
        self.player.pause()
        self.fields[i].set(stamp(self.player.pos))
        self.feedback.configure(text='Choose Save highlight or Update highlight to keep this range.')

    def save(self):
        title,*times=self.values()
        try:pair=[parse(v) for v in times]
        except ValueError:return self.feedback.configure(text='Set both endpoints or enter times as HH:MM:SS.sss.')
        title=' '.join(title.split())
        if len(title)>md.HIGHLIGHT_TITLE_LIMIT:
            return self.feedback.configure(text=f'Keep the title under {md.HIGHLIGHT_TITLE_LIMIT} characters.')
        if title:pair.append(title)
        if not self.lo<=pair[0]<pair[1]<=self.hi:
            return self.feedback.configure(text='Choose a start and a later end inside this event.')
        if not self.app.change_highlight(self.index,pair):
            return self.feedback.configure(text=self.app.status.get())
        self.draw()
        i=self.app.metadata['highlights'].index(pair)
        self.reset(i)
        self.table.selection_set(str(i))
        self.table.see(str(i))
        self.feedback.configure(text=self.app.status.get())

    def remove(self):
        if self.index is None or not messagebox.askyesno('Remove highlight','Remove this highlight from future exports?',parent=self):return
        if self.app.change_highlight(self.index,None):
            self.draw()
            self.reset()
        self.feedback.configure(text=self.app.status.get())

    def close(self):
        if not self.discard():return
        self.player.close()
        self.destroy()
