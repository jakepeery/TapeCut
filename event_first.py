"""Opt-in event-first workspace using the classic review and export formats."""
import json
import math
import tkinter as tk
from tkinter import ttk, messagebox

from app import App, MetadataPanel
from tape_library import Catalog, scene_count
from trim_ui import Gap, Limits, stamp
from player import RATE, Player
from batch import identity
import grouping
import trim
import metadata as md
from tape_timeline import TapeTimeline
from tape_grid import TapeGrid
from highlight_editor import HighlightEditor


def event_at(events, t):
    return next((i for i,e in enumerate(events) if e['end'] > t), len(events)-1)


class Workspace(App):
    initial_events_only=True
    def __init__(self, root, *, startup=True):
        super().__init__(root, resume=False)
        self.catalog = Catalog(self)
        self.events = []
        self.highlight_start=None
        self.scope = None
        self.in_events = False
        self.edge = None
        self.end_preview = None
        self.event_hint = 'Drag to scrub or move a divider   •   Wheel to zoom   •   Fit for full tape'
        self.loaded = None
        self.only.set(True)
        self.open.configure(text='Tape library', command=self.catalog.show)
        self.r.title('TapeCut   /   '+self.catalog.name+'   /   Events')
        style=ttk.Style(root)
        style.map('View.TButton',background=[('selected','#65dcc4')],
                  foreground=[('selected','#102638')])
        self.check.configure(text='Events',command=self.switch_events,style='View.TButton',width=9)
        self.all_button=ttk.Button(self.check.master,text='Cut list',style='View.TButton',
                                   width=9,command=self.switch_cuts)
        self.all_button.pack(side='left',before=self.combo)
        self.events_only.configure(text='Export events only')
        self.return_edge=None
        self.combo.configure(width=20)
        self.combo.pack_forget()
        self.combo.pack(side='left',fill='x',expand=True,padx=12)
        self.combo.bind('<Configure>',lambda _:self.combo.xview_moveto(1))
        self.panel = ttk.Frame(root, padding=12,width=422)
        self.panel.pack_propagate(False)
        head = ttk.Frame(self.panel)
        head.pack(fill='x',pady=(0,10))
        self.total = ttk.Label(head, text='Events', font=('Segoe UI',14,'bold'))
        self.total.pack(side='left')
        ttk.Button(head,text='START / END',command=self.edit_range).pack(side='right',padx=5)
        ttk.Button(head,text='Edit event…',command=self.review_gap).pack(side='right')
        ttk.Button(head,text='Grid',command=self.picture_grid,width=5).pack(side='right',padx=(0,5))
        actions = ttk.Frame(self.panel)
        actions.pack(side='bottom',fill='x',pady=6)
        for text,fn in [('Find events',self.find_events),('Approve events',self.enqueue)]:
            ttk.Button(actions,text=text,command=fn).pack(side='left',expand=True,fill='x')
        self.event_queue=ttk.Button(actions,command=self.show_queue)
        self.event_queue.pack(side='left',expand=True,fill='x')
        self.queue_count()
        highlights=ttk.Frame(self.panel)
        highlights.pack(side='bottom',fill='x')
        self.highlight_label=ttk.Label(highlights,text='Highlights   /   Extra videos',foreground='#85531b')
        self.highlight_label.pack(anchor='w')
        for text,fn in [('Mark start',self.mark_highlight),('Save end',self.finish_highlight),
                        ('Highlights…',self.manage_highlights)]:
            ttk.Button(highlights,text=text,command=fn).pack(side='left',expand=True,fill='x')
        self.note = ttk.Label(self.panel,wraplength=370,foreground='#006e59')
        self.note.pack(side='bottom',anchor='w',pady=6)
        self.listing = ttk.Treeview(self.panel,columns=('Event','Start','End','Length'),
                                    show='headings',selectmode='browse')
        for col,width in zip(self.listing['columns'],(125,76,76,76)):
            self.listing.column(col,width=width,anchor='w')
            self.listing.heading(col,text=col,anchor='w')
        scroll=ttk.Scrollbar(self.panel,command=self.listing.yview)
        self.listing.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.listing.pack(fill='both',expand=True)
        self.listing.bind('<<TreeviewSelect>>',self.select)
        self.listing.bind('<Double-1>',lambda _:self.review_gap())
        self.listing.bind('<Return>',self.apply_playhead)
        self.listing.bind('<Left>',lambda _:self.step(-1))
        self.listing.bind('<Right>',lambda _:self.step(1))
        self.timeline_panel=ttk.Frame(root,padding=(12,0))
        self.timeline=TapeTimeline(self.timeline_panel,self,self.player,self.jump,self.drag_cut)
        self.timeline.pack(fill='x')
        self.timeline.add_scrollbar()
        self.preview_panel.pack_configure(fill='both',expand=True)
        self.player.enable_resize()
        self.player.pack_configure(fill='both',expand=True)
        if root.winfo_screenheight()>=900:root.geometry('1190x820')
        self.timeline.bind('<Left>',lambda _:self.step(-1))
        self.timeline.bind('<Right>',lambda _:self.step(1))
        self.tools=ttk.Frame(self.preview_panel)
        for label,fn in [('Preview start',lambda:self.boundary('start')),
                         ('Set start here',lambda:self.move_cut(self.player.pos,edge='start')),
                         ('Split event here',self.split),
                         ('Set end here',lambda:self.move_cut(self.player.pos,edge='end')),
                         ('Preview end',lambda:self.boundary('end')),
                         ('Merge with previous',self.merge)]:
            ttk.Button(self.tools,text=label,command=fn,padding=(5,6)).pack(side='left',padx=2)
        self.player.on_slow=self.slow_preview
        self.overview()
        if startup:
            root.after_idle(self.resume_latest)

    def slow_preview(self,path,seconds):
        """The player took a long time to load a window: offer a preview copy, once per capture."""
        import previews
        from tape_library import offer_preview
        if previews.has(path) or not previews.may_suggest(path) or self.job:return
        if (path,'preview') in self.catalog.tasks or (self.catalog.active,self.catalog.active_kind)==(path,'preview'):return
        try:
            if self.r.grab_current() is not None:return  # another window is open; ask next time
        except (KeyError,tk.TclError):return
        self.player.pause()
        answer=offer_preview(self.r,f'That took {seconds:.0f} seconds to load. This video is slow to play and scrub.',
                             'Make a preview copy')
        previews.remember_asked([path],never=answer=='never')
        if answer=='yes':
            self.catalog.queue_previews([path])
            self.status.set('Making a preview copy in the background. Playback speeds up when it is done; '
                            'the Tape library shows its progress.')

    def library_changed(self):
        self.player.clear('Choose a tape from the library')
        self.use_session(None,None)
        self.path=self.bounds=self.loaded=None
        self.events=[]
        self.rows=[]
        self.metadata={}
        self.tuned.set(False)
        self.only.set(True)
        self.clear_motion()
        self.event_flags.clear()
        self.listing.delete(*self.listing.get_children())
        self.tree.delete(*self.tree.get_children())
        self.combo.configure(values=self.paths)
        self.combo.set('')
        self.title.configure(text='Choose a tape')
        self.total.configure(text='Events')
        self.timeline.source=None
        self.timeline.paint()
        self.overview()
        self.status.set('Library   /   '+self.catalog.name)
        self.resume_latest()

    def remember_session(self,position=None):
        if not self.session_file:return
        target=self.history.with_name('last-session.json')
        state=dict(file=str(self.session_file.resolve()),recording=str(self.path),position=position)
        try:
            tmp=target.with_suffix('.tmp')
            tmp.write_text(json.dumps(state),encoding='utf8')
            tmp.replace(target)
        except OSError as exc:
            self.status.set(f'Could not remember the last edit file. {exc}')

    def resume_latest(self):
        def fallback(reason):
            self.catalog.show()
            self.catalog.status.set(f'Could not restore tape edits. {reason}')
        try:
            state=json.loads(self.history.with_name('last-session.json').read_text(encoding='utf8'))
            file,recording=state['file'],state['recording']
            if not all(isinstance(s,str) and s for s in (file,recording)):raise ValueError
            pos=state.get('position')
        except (OSError,ValueError,TypeError,KeyError):
            return self.catalog.show()
        def restored():
            if isinstance(pos,(int,float)) and math.isfinite(pos) and self.bounds[0]<=pos<self.bounds[1]:
                self.jump(pos)
                self.remember_session(pos)
        self.open_session(file,recording=recording,fallback=fallback,restored=restored)

    def mark_view(self):
        self.check.state(['selected' if self.in_events else '!selected'])
        self.all_button.state(['selected' if not self.in_events and not self.scope else '!selected'])
        self.exp.configure(text='Export events…' if self.in_events else 'Export tape…')
        self.find_cuts_button.configure(text='Scan event' if self.scope else 'Find more cuts')
        if self.in_events:
            self.events_only.pack_forget()
        elif not self.events_only.winfo_manager():
            self.events_only.pack(side='right',before=self.combo)

    def export_events_only(self):
        return self.in_events or super().export_events_only()

    def switch_cuts(self):
        if self.job:return
        e=self.current()
        self.return_edge=(self.path,e['end']) if e and self.edge=='end' else None
        pos=self.player.pos
        self.cuts()
        if self.path and self.tree.selection():
            t=self.rows[int(self.tree.focus())]['t']
            if abs(pos-t)<5:
                self.r.after_idle(lambda:self.player.load(self.path,t,self.length,position=pos)
                                  if not self.in_events else None)

    def switch_events(self):
        if self.job or self.in_events:return
        focus=self.tree.focus()
        if not focus or not self.tree.selection():
            return self.overview()
        t=self.rows[int(focus)]['t']
        pos=self.player.pos if abs(self.player.pos-t)<5 else t
        spans=md.spans(self.rows,self.bounds)
        previous=next((e for e in spans if e['end']==t),None)
        if previous and self.return_edge==(self.path,t):
            self.overview(previous['start'],edge='end')
            self.r.after_idle(lambda:self.boundary('end',pos))
        else:
            self.overview(t)
            self.r.after_idle(lambda:self.boundary('start',pos) if self.current() and self.current()['start']==t
                              else self.preview(t))

    def overview(self, t=None, *, edge='start'):
        if self.job:return
        self.highlight_start=None
        self.highlight_info()
        if not self.in_events:
            self.cut_panel.pack_forget()
            self.cut_actions.pack_forget()
            self.timeline_panel.pack(side='bottom',fill='x',before=self.preview_panel)
            self.panel.pack(side='left',fill='y',before=self.preview_panel)
            self.tools.pack(before=self.hint,pady=3)
            self.player.set_cut.pack_forget()
            self.hint.configure(text=self.event_hint)
        self.in_events=True
        self.scope=None
        self.mark_view()
        if not self.path:
            self.note.configure(text='Open a capture from Tape library to begin.')
            return
        if t is None:t=self.player.pos
        self.loaded=(self.path,self.session_file,self.tuned.get())
        self.combo.xview_moveto(1)
        self.events=md.spans(self.rows,self.bounds)
        self.total.configure(text=f'{len(self.events)} events')
        target=str(event_at(self.events,t))
        self.end_preview=self.events[int(target)] if edge=='end' else None
        self.listing.delete(*self.listing.get_children())
        self.update_events()
        self.listing.selection_set(target)
        self.listing.see(target)
        self.listing.focus(target)
        self.listing.focus_set()

    def update_events(self):
        for i,e in enumerate(self.events):
            name=md.effective(self.metadata,e).get('Title')
            values=(f'{i+1:02}   {name}' if name else f'Event {i+1:02}',
                    stamp(e['start'])[:8],stamp(e['end'])[:8],stamp(e['end']-e['start'])[:8])
            if self.listing.exists(str(i)):self.listing.item(str(i),values=values)
            else:self.listing.insert('', 'end',str(i),values=values)
        if not self.session_file and not self.tuned.get():
            self.catalog.remember(self.path,(self.source,stamp(self.length)[:8],len(self.events),
                                             scene_count(self.events)))

    def current(self):
        selection=self.listing.selection()
        if self.in_events and selection:
            return self.events[int(selection[0])]

    def select(self,*_):
        e=self.current()
        if not e:return
        self.event_details(e)
        if self.end_preview is not e:self.end_preview=None
        self.boundary('end' if self.end_preview is e else 'start')

    def event_details(self,e):
        self.title.configure(text=f"Event {int(self.listing.selection()[0])+1}    /    {stamp(e['start'])}  –  {stamp(e['end'])}")
        info=md.effective(self.metadata,e)
        self.note.configure(text='   •   '.join(info[k] for k in ('Date','Place','People','Categories') if info.get(k))
                            or 'Export events saves one video per event. Use Metadata to name this event.')
        self.timeline.paint()

    def highlight_info(self):
        n=len(self.metadata.get('highlights',[]))
        suffix='Extra videos' if self.highlight_start is None else 'Start '+stamp(self.highlight_start)
        self.highlight_label.configure(text=f'Highlights ({n})   /   {suffix}')

    def mark_highlight(self,player=None):
        player=player or self.player
        if self.job or not self.path or not player.frames:return
        player.pause()
        t=round(player.pos,3)
        if not self.bounds[0]<=t<self.bounds[1]:
            return self.status.set('Choose a start inside the retained tape.')
        self.highlight_start=t
        self.highlight_info()
        self.timeline.paint()
        self.status.set('Scrub to the end of the highlight in this event, then click Save end.')

    def finish_highlight(self,player=None):
        player=player or self.player
        if self.highlight_start is None:return self.status.set('Use Mark start first.')
        if self.job or not player.frames:return
        player.pause()
        self.change_highlight(None,[self.highlight_start,round(player.pos,3)])

    def change_highlight(self,index,pair):
        ranges=self.metadata.get('highlights',[]).copy()
        if index is not None:ranges.pop(index)
        if pair is not None:
            if not any(e['start']<=pair[0]<pair[1]<=e['end'] for e in self.events):
                return self.status.set('Choose an end after the start, within the same event.')
            if any(r[:2]==pair[:2] for r in ranges):return self.status.set('This highlight already exists.')
            title=md.title_key(pair[2]) if len(pair)==3 else ''
            if title and any(len(r)==3 and md.title_key(r[2])==title for r in ranges):
                return self.status.set(f'Another highlight on this tape is already titled "{pair[2].strip()}". Choose a different title.')
            ranges.append(pair)
        data=self.metadata.copy()
        if ranges:data['highlights']=sorted(ranges)
        else:data.pop('highlights',None)
        try:self.save_metadata(data)
        except (ValueError,OSError) as exc:return self.status.set(str(exc))
        self.highlight_start=None
        self.highlight_info()
        self.timeline.paint()
        self.status.set(('Highlight saved. Export events includes the extra MP4.' if pair else 'Highlight removed.')
                        + ('   Ctrl+S saves this file.' if self.session_file else ''))
        return True

    def manage_highlights(self):
        if self.job or not self.path:return
        self.player.pause()
        return HighlightEditor(self)

    def boundary(self,edge,position=None):
        e=self.current()
        if not e:return
        self.edge=edge
        self.end_preview=e if edge=='end' else None
        self.player.on_end=self.more if edge=='start' else None
        # A boundary needs both sides, even outside the retained tape range.
        self.player.load(self.path,e[edge],self.length,position=position)

    def move_cut(self,t,*,from_editor=False,edge=None):
        if not self.in_events:return super().move_cut(t)
        e=self.current()
        edge=edge or self.edge
        if not e or not edge or self.job or (not from_editor and not self.player.frames):return
        self.player.pause()
        old=e[edge]
        t=round(t,3)
        if t==round(old,3):return True
        if (edge=='start' and t>e['end']-1) or (edge=='end' and t<e['start']+1):
            return self.status.set('Keep at least one second in the selected event.')
        if old in self.bounds:
            limits=Limits(self)
            limits.active=0 if edge=='start' else 1
            limits.place(t)
            return True
        if not self.bounds[0]+1<=t<=self.bounds[1]-1:
            return self.status.set('Keep at least one second between a cut and the tape limits.')
        i=next(i for i,r in enumerate(self.rows) if r['t']==old and r['mode']=='Event')
        if not self.reposition(i,t,event_view=True):return
        self.persist()
        reload_preview=from_editor or self.edge!=edge
        self.edge=edge
        self.events=md.spans(self.rows,self.bounds)
        self.update_events()
        self.end_preview=self.current() if self.edge=='end' else None
        self.event_details(self.current())
        if reload_preview:
            self.boundary(edge,t)
        else:
            self.player.cut=t
            self.player.seek(t)
        self.listing.focus_set()
        if not self.session_file:
            right=int(self.listing.selection()[0])+(1 if edge=='start' else 2)
            self.status.set(f'Event {right-1} now ends and event {right} starts at {stamp(t)}.')
        return True

    def apply_playhead(self,event):
        if self.in_events and self.edge and self.player.frames:
            self.move_cut(self.player.pos)
        return 'break'

    def preview(self,t,play=False):
        e=self.current()
        if not e:return
        if not play:
            edge=min(('start','end'),key=lambda k:abs(t-e[k]))
            if abs(t-e[edge])<5:
                return self.boundary(edge,position=t)
        self.edge=None
        self.player.on_end=self.more
        self.player.load(self.path,t,e['end'],position=t,lower=e['start'],autoplay=play)

    def more(self):
        e=self.current()
        if e and self.player.end<e['end']-.15 and self.player.end>self.player.start+1:
            self.preview(self.player.end+1/RATE,True)

    def drag_cut(self,kind,old,t):
        if self.job or not self.in_events:return False
        if not self.bounds[0]+1<=t<=self.bounds[1]-1:
            self.status.set('Keep the cut inside the tape limits.')
            return False
        i=next((i for i,r in enumerate(self.rows) if r['t']==old and r['mode']==kind),None)
        if i is None:return False
        if old==t:return True
        if not self.reposition(i,t,event_view=True):return False
        self.persist()
        self.events=md.spans(self.rows,self.bounds)
        self.update_events()
        self.event_details(self.current())
        if not self.session_file:self.status.set(f'{kind} boundary moved to {stamp(t)}.')
        return True

    def jump(self,t):
        if not self.path or self.job:return
        if not self.bounds[0]<=t<self.bounds[1]:
            self.edge=None
            self.player.on_end=None
            self.player.load(self.path,t,self.length,position=t)
            return
        i=str(event_at(self.events,t))
        if self.listing.selection()!=(i,):
            self.listing.selection_set(i)
            self.listing.see(i)
        self.r.after_idle(lambda:self.preview(t))

    def cuts(self,scope=None):
        if self.job:return
        e=self.current()
        anchor=e[self.edge] if e and self.edge and not scope else self.player.pos
        self.scope=scope
        if self.in_events:
            self.in_events=False
            self.player.on_end=None
            self.panel.pack_forget()
            self.timeline_panel.pack_forget()
            self.tools.pack_forget()
            self.cut_panel.pack(side='left',fill='y',before=self.preview_panel)
            self.cut_actions.pack(before=self.hint,pady=14)
            self.player.set_cut.pack(side='left',padx=2,after=self.player.to_cut)
            self.hint.configure(text=self.instructions)
        self.mark_view()
        self.filter.current(0)
        if self.path:
            idx=min((i for i,r in enumerate(self.rows) if self.visible_cut(r)),
                    key=lambda i:abs(self.rows[i]['t']-anchor),default=0)
            self.refresh(idx)

    def scenes(self):
        e=self.current()
        if e:self.cuts((e['start'],e['end']))

    def visible_cut(self,row):
        return not self.scope or self.scope[0]<row['t']<self.scope[1]

    def refresh(self,idx=0,selected=()):
        changed=self.loaded!=(self.path,self.session_file,self.tuned.get())
        if self.path and (self.in_events or changed):
            t=self.bounds[0] if changed or not self.rows else self.rows[min(idx,len(self.rows)-1)]['t']
            self.overview(t)
            return
        if self.scope and not any((e['start'],e['end'])==self.scope
                                  for e in md.spans(self.rows,self.bounds)):
            self.scope=None
            self.mark_view()
        super().refresh(idx,selected)
        if self.scope:
            self.summary.configure(text='Scenes   /   '+stamp(self.scope[0])[:8]+' – '+stamp(self.scope[1])[:8])

    def valid(self,t,skip=-1):
        if self.scope and not self.scope[0]<t<self.scope[1]:
            messagebox.showinfo('Edit scenes','Choose a point inside this event or switch to all tape cuts.')
            return False
        return super().valid(t,skip)

    def shortcut(self,e):
        if e.widget in (self.listing,self.timeline):
            self.player.toggle()
            return 'break'
        return super().shortcut(e)

    def use_session(self,file,fingerprint):
        super().use_session(file,fingerprint)
        self.r.title('TapeCut   /   '+self.catalog.name+'   /   '+(file.name if file else 'Events'))
        if file:
            self.remember_session()
        if self.in_events:
            self.hint.configure(text=self.event_hint
                                + ('   Ctrl+S saves this file.' if file else ''))

    def show(self,*args):
        if not self.in_events:super().show(*args)

    def review_gap(self):
        if not self.in_events:return super().review_gap()
        e=self.current()
        if e and not self.job:
            self.player.pause()
            i=int(self.listing.selection()[0])
            lo=self.events[i-1]['start'] if i else 0
            hi=self.events[i+1]['end'] if i+1<len(self.events) else self.length
            pos=self.player.pos if self.player.frames and lo<=self.player.pos<hi else e['start']
            Gap(self,lo,hi,event_index=i,position=pos)

    def picture_grid(self):
        """The whole tape as pictures grouped by event, for seeing where events change."""
        if self.path and not self.job:
            self.player.pause()
            TapeGrid(self)

    def edit_metadata(self):
        if not self.in_events:return super().edit_metadata()
        e=self.current()
        if e and not self.job:
            self.player.pause()
            self.r.wait_window(MetadataPanel(self,e['start']))
            self.overview(e['start'])

    def find_events(self):
        if self.job or not self.path:return
        if not self.in_events:self.switch_events()
        self.player.pause()
        def done(result):
            if identity(self.path)!=self.source:raise ValueError('Recording changed. Reopen it first.')
            self.event_flags,label=result
            by_time={r['t']:r for r in self.rows}
            candidates=[]
            for t in sorted(self.event_flags):
                row=by_time.get(t,dict(t=t,mode='Ignore',why='Possible event'))
                if row.get('reviewed') or row['mode']=='Event' or not trim.included(row,self.bounds):continue
                if any(abs(t-e['start'])<1 or abs(t-e['end'])<1 for e in self.events):continue
                candidates.append(row)
            self.status.set(f'{label} found {len(candidates)} possible additional events.')
            if candidates:EventSuggestions(self,candidates)
        self.run(lambda:grouping.event_hints(self.path),done,'Checking for additional events…')

    def find_more(self):
        if self.in_events:self.cuts()
        super().find_more()

    def split(self):
        e=self.current()
        if not e or self.job or not self.player.frames:return
        self.player.pause()
        self.split_at(self.player.pos)

    def split_at(self,t):
        e=self.current()
        if not e or self.job:return False
        t=round(t,3)
        if min(t-e['start'],e['end']-t)<1:
            return self.status.set('Choose a point at least one second inside this event to split it.')
        existing=next((r for r in self.rows if r['t']==t),None)
        if existing:
            existing.update(mode='Event',reviewed=True)
        else:
            self.rows.append(dict(t=t,mode='Event',why='Manual',reviewed=True))
            self.rows.sort(key=lambda r:r['t'])
        self.persist()
        self.overview(t)
        return True

    def merge(self):
        e=self.current()
        if not e or self.job:return
        self.player.pause()
        if e is self.events[0]:
            return messagebox.showinfo('Merge events','Select the second event of the pair.')
        if not messagebox.askyesno('Merge events','Combine these two events under the previous event’s name and metadata?'):return
        row=next(r for r in self.rows if r['t']==e['start'])
        row.update(mode='Ignore',reviewed=True)
        self.persist()
        self.overview(e['start'])

    def close(self):
        if self.catalog.job or self.catalog.pending or self.catalog.tasks:
            return messagebox.showinfo('Tape library','Wait for the current scan to finish. You can clear the waiting list in Tape library, which also stops scans and preview copies.')
        joins=self.catalog.joins.pending()
        if joins and not self.job:
            names='\n'.join('   '+j.target.name+'   '+j.note for j in joins[:6])
            if not messagebox.askyesno('Joined videos are still saving',
                    f'{len(joins)} joined video(s) are still waiting or saving in the background:\n\n{names}\n\n'
                    'Closing TapeCut stops them. Unfinished videos are not kept, and the original tapes are unchanged.\n\n'
                    'Close anyway?',icon='warning',default='no'):
                return
            if not self.leave_session():return
            self.status.set('Stopping joined videos…')
            self.r.update_idletasks()
            self.catalog.joins.shutdown()
            self.before_close()
            self.player.close()
            return self.r.destroy()
        super().close()

    def before_close(self):
        self.remember_session(self.player.pos)

    def queue_count(self):
        super().queue_count()
        if hasattr(self,'event_queue'):
            self.event_queue.configure(text=f'Queue ({len(self.batch.ready())})')


class EventSuggestions(tk.Toplevel):
    """Review possible event breaks without editing the underlying scene choices."""
    def __init__(self,app,candidates):
        super().__init__(app.r)
        self.app=app
        self.candidates=candidates
        self.index=0
        self.accepted=[]
        self.title('TapeCut   /   Find events')
        self.transient(app.r)
        self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.bind('<Escape>',lambda _:self.close())
        self.heading=ttk.Label(self,font=('Segoe UI',13,'bold'),padding=10)
        self.heading.pack()
        self.player=Player(self,lambda _:None)
        self.player.set_cut.pack_forget()
        self.player.pack(padx=12)
        ttk.Label(self,text='Does a new event begin at the orange line? You can adjust its start afterward.',padding=8).pack()
        bar=ttk.Frame(self,padding=8)
        bar.pack()
        for text,fn in [('New event',lambda:self.decide(True)),('Same event',lambda:self.decide(False)),
                        ('Skip',lambda:self.decide(None)),('Done',self.close)]:
            ttk.Button(bar,text=text,command=fn).pack(side='left',padx=4)
        self.show_next()

    def show_next(self):
        if self.index==len(self.candidates):return self.close()
        t=self.candidates[self.index]['t']
        self.heading.configure(text=f'Possible event {self.index+1} of {len(self.candidates)}    /    {stamp(t)}')
        self.player.load(self.app.path,t,self.app.length)

    def decide(self,new_event):
        row=self.candidates[self.index]
        if new_event is not None:
            if new_event:
                row['mode']='Event'
                self.accepted.append(row['t'])
            row['reviewed']=True
            if row not in self.app.rows:
                self.app.rows.append(row)
                self.app.rows.sort(key=lambda r:r['t'])
            self.app.persist()
        self.index+=1
        self.show_next()

    def close(self):
        self.player.close()
        self.destroy()
        if self.accepted:self.app.overview(self.accepted[-1])
        self.app.status.set(f'Added {len(self.accepted)} events.'+
                            (' Ctrl+S saves your edits.' if self.app.session_file else ''))


def installed_message(arguments):
    """Text to show when the installer starts TapeCut ('--installed 0.2.3'), else ''.

    The installer has no pages of its own: its progress bar just disappears, and
    testers could not tell whether it had finished (2026-12-30). So the installer
    starts TapeCut when it is done, and TapeCut says so.
    """
    if arguments[:1]!=['--installed']:return ''
    version=' '+arguments[1] if len(arguments)>1 else ''
    return (f'TapeCut{version} is installed and ready to use.\n\n'
            'Next time, start it from the Start menu: press the Windows key and type TapeCut.')


if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--self-test']:
        import smoke_windows
        smoke_windows.run(Workspace,startup=False)
    else:
        root=tk.Tk()
        app=Workspace(root)
        message=installed_message(sys.argv[1:])
        if message:
            root.after(800,lambda:messagebox.showinfo('TapeCut is installed',message,
                                                      parent=app.catalog.window or root))
        root.mainloop()
