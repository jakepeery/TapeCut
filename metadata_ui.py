"""Review proposed labels separately from the descriptions saved with a tape."""
from copy import deepcopy
import sys
import tkinter as tk
from tkinter import ttk,messagebox
from engine import ROOT,Path
from player import Player,RATE
from trim_ui import stamp
import metadata as md
import date_reader
import face_finder


class ClipPlayer(Player):
    """Browse an entire event or shot using short, bounded preview windows."""
    def __init__(self,parent,path):
        super().__init__(parent,None)
        self.path=path
        self.lo=self.hi=0
        self.anchor_label='center'
        self.enable_resize()
        self.on_end=self.more
        self.on_position=self.follow
        controls=self.button.master
        for child in controls.winfo_children():child.pack_forget()
        self.button.pack(side='left',padx=2)
        ttk.Button(controls,text='Restart',command=lambda:self.jump(self.lo,True)).pack(side='left',padx=2)
        for seconds in (-30,-10,10,30):
            ttk.Button(controls,text=f'{seconds:+} s',width=6,command=lambda n=seconds:self.skip(n)).pack(side='left',padx=1)
        self.whole=tk.Canvas(self,height=38,bg='#132b40',width=1,highlightthickness=0)
        self.whole.pack(fill='x',before=controls)
        self.whole.bind('<Configure>',lambda _:self.follow(self.pos))
        self.whole.bind('<Button-1>',self.scrub_clip)
        self.whole.bind('<B1-Motion>',self.scrub_clip)

    def select_clip(self,clip):
        self.lo,self.hi=clip['start'],clip['end']
        self.jump(self.lo)

    def jump(self,t,play=False):
        if self.hi<=self.lo:return
        t=max(self.lo,min(t,self.hi))
        self.load(self.path,t,self.hi,position=t,lower=self.lo,autoplay=play)
        self.follow(t)

    def skip(self,seconds):
        self.jump(self.pos+seconds,self.playing)

    def more(self):
        if self.end<self.hi-.15 and self.end>self.start+1:
            self.jump(self.end+1/RATE,True)

    def follow(self,t):
        if self.hi<=self.lo:return
        c=self.whole
        c.delete('all')
        width=c.winfo_width()
        x=16+(width-32)*(t-self.lo)/(self.hi-self.lo)
        c.create_line(16,11,width-16,11,width=4,fill='#527082')
        c.create_line(16,11,x,11,width=4,fill='#67dbc2')
        c.create_oval(x-5,6,x+5,16,fill='white',outline='')
        c.create_text(16,27,text='Full clip',anchor='w',fill='white')
        c.create_text(width-16,27,text=stamp(t-self.lo)[:8]+' / '+stamp(self.hi-self.lo)[:8],
                      anchor='e',fill='white')

    def scrub_clip(self,event):
        fraction=(event.x-16)/max(1,self.whole.winfo_width()-32)
        self.jump(self.lo+fraction*(self.hi-self.lo))

class MetadataPanel(tk.Toplevel):
    def __init__(self,app,t):
        super().__init__(app.r)
        self.app=app
        self.data=deepcopy(app.metadata)
        self.history=app.history.with_name('category-history.json')
        self.known=md.category_history(self.history,self.data)
        self.events=md.spans(app.rows,app.bounds)
        self.results=md.suggestions(app.path)
        self.title('TapeCut   /   Metadata   /   '+Path(app.path).name)
        self.geometry('1130x720')
        self.minsize(1020,620)
        self.transient(app.r)
        self.protocol('WM_DELETE_WINDOW',self.cancel)
        self.grab_set()
        self.current=None
        self.nodes={}
        self.inputs={}
        self.job=None
        self.date_job=None
        self.date_progress=''
        self.dates_available=date_reader.available()
        self.date_results=date_reader.suggestions(app.path,self.events) if self.dates_available else {}
        self.face_job=None
        self.face_progress=''
        self.faces_available=face_finder.available()
        self.faces=face_finder.load(app.path) if self.faces_available else None
        self.people_names=face_finder.names_for(app.path) if self.faces is not None else {}
        # The footer is packed first, on the window itself, so Apply stays visible
        # however tall the right-hand column grows.
        footer=ttk.Frame(self,padding=(16,0,16,12))
        footer.pack(side='bottom',fill='x')
        body=ttk.Frame(self,padding=(16,16,16,8))
        body.pack(fill='both',expand=True)
        left=ttk.Frame(body)
        left.pack(side='left',fill='both',expand=True,padx=(0,20))
        title='Events and shots' if any(len(e['shots'])>1 for e in self.events) else 'Events'
        ttk.Label(left,text=title,font=('Segoe UI',13,'bold')).pack(anchor='w')
        self.player=ClipPlayer(left,app.path)
        self.player.pack(fill='both',expand=True)
        nav=ttk.Frame(left)
        nav.pack(fill='x',pady=(10,0))
        self.tree=ttk.Treeview(nav,show='tree',selectmode='browse',height=5)
        self.tree.column('#0',width=271)
        scroll=ttk.Scrollbar(nav,command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.tree.pack(fill='both',expand=True)
        self.tree.tag_configure('event',background='#dcf4ed',foreground='#006e59')
        initial='1'
        for i,event in enumerate(self.events,1):
            parent=str(i)
            self.nodes[parent]=(event,None)
            self.tree.insert('','end',parent,tags=('event',))
            if event['start']<=t:initial=parent
            if len(event['shots'])==1:continue
            for j,shot in enumerate(event['shots'],1):
                child=f'{i}.{j}'
                self.nodes[child]=(event,shot)
                self.tree.insert(parent,'end',child)
                if j>1 and shot['start']<=t:initial=child
        self.labels()
        right=ttk.Frame(body)
        right.pack(side='left',fill='y')
        self.heading=ttk.Label(right,font=('Segoe UI',13,'bold'))
        self.heading.pack(anchor='w')
        self.note=ttk.Label(right,foreground='#006e59')
        self.note.pack(anchor='w',pady=(2,9))
        form=ttk.Frame(right)
        form.pack(fill='x')
        form.columnconfigure(1,weight=1)
        for i,f in enumerate(md.EDIT_FIELDS):
            var=tk.StringVar(self)
            inherit=tk.BooleanVar(self)
            label='Skip on export' if f=='Skip' else f
            ttk.Label(form,text=label).grid(row=i,column=0,sticky='w',padx=(0,12))
            entry=(ttk.Combobox(form,textvariable=var,values=['No','Yes'],state='readonly')
                   if f in md.YES_NO_FIELDS else ttk.Entry(form,textvariable=var,width=40))
            entry.grid(row=i,column=1,sticky='ew',pady=4)
            check=ttk.Checkbutton(form,text='Use event',variable=inherit,command=lambda field=f:self.toggle(field))
            check.grid(row=i,column=2,padx=(8,0))
            self.inputs[f]=(var,inherit,entry,check)
        self.tip='Date MM/DD/YY   •   Separate categories with commas.'
        self.help=ttk.Label(right,text=self.tip)
        self.help.pack(anchor='w',pady=5)
        self.inputs['Date'][2].bind('<FocusOut>',lambda _:self.check_date())
        self.categories=self.inputs['Categories'][2]
        self.matches=tk.Listbox(self,exportselection=False,takefocus=False,font=('Segoe UI',10),
                                selectbackground='#145a66',selectforeground='white')
        self.categories.bind('<KeyRelease>',self.suggest_categories)
        self.categories.bind('<ButtonRelease-1>',self.suggest_categories)
        self.categories.bind('<<Paste>>',lambda _:self.after_idle(self.suggest_categories))
        self.categories.bind('<FocusOut>',lambda _:self.matches.place_forget())
        self.categories.bind('<Escape>',lambda _:self.matches.place_forget())
        self.categories.bind('<Down>',lambda _:self.navigate(1))
        self.categories.bind('<Up>',lambda _:self.navigate(-1))
        self.categories.bind('<Return>',self.choose_category)
        self.matches.bind('<Button-1>',self.choose_category)
        box=ttk.LabelFrame(right,text='  MobileCLIP   /   Event suggestions  ',padding=10)
        box.pack(fill='x',pady=8)
        self.info=ttk.Label(box)
        self.info.pack(anchor='w')
        self.choice=ttk.Combobox(box,state='readonly',width=52)
        self.choice.pack(fill='x',pady=6)
        self.actions=[]
        for field in ('Title','Categories'):
            b=ttk.Button(box,text='Use '+field.lower(),command=lambda f=field:self.accept(f))
            b.pack(side='left',padx=(0,4))
            self.actions.append(b)
        self.suggest=ttk.Button(box,text='Suggest for tape',command=self.analyze)
        self.suggest.pack(side='right')
        ttk.Button(box,text='Titles for all',command=lambda:self.fill_all('titles')).pack(side='right',padx=4)
        import mobileclip
        self.available=mobileclip.available()
        if not self.available:self.suggest.state(['disabled'])
        self.build_date_box(right)
        self.build_people_box(right)
        self.apply_button=ttk.Button(footer,text='Apply changes',command=self.apply)
        self.apply_button.pack(side='right')
        ttk.Button(footer,text='Cancel',command=self.cancel).pack(side='right',padx=6)
        ttk.Label(footer,text='Then Ctrl+S to save edits' if app.session_file else 'Saves to local review').pack(side='left')
        self.tree.bind('<<TreeviewSelect>>',self.select)
        self.tree.bind('<space>',lambda _:(self.player.toggle(),'break')[1])
        self.tree.selection_set(initial)
        self.tree.focus(initial)
        self.tree.see(initial)
        self.tree.focus_set()
        self.fit_to_contents()

    def labels(self):
        for node,(event,shot) in self.nodes.items():
            clip=shot or event
            name=('Shot ' if shot else 'Event ')+node.split('.')[-1]
            values=md.effective(self.data,event,shot)
            title=values.get('Title','')
            skip='   (skipped on export)' if md.skipped(values) else ''
            self.tree.item(node,text=f"{name}   {stamp(clip['start'])[:8]}   {title}{skip}")

    def suggest_categories(self,event=None):
        if event and event.keysym in ('Down','Up','Escape','Return','Tab'):return
        entry=self.categories
        self.matches.place_forget()
        if self.focus_get()!=entry or entry.instate(['disabled']):return
        _,_,names=md.category_matches(entry.get(),entry.index('insert'),self.known)
        if not names:return
        self.matches.delete(0,'end')
        self.matches.insert('end',*names)
        self.matches.configure(height=min(6,len(names)))
        self.matches.selection_set(0)
        self.matches.place(in_=entry,x=0,rely=1,relwidth=1)
        self.matches.lift()

    def navigate(self,step):
        if not self.matches.winfo_manager():self.suggest_categories()
        else:
            i=(self.matches.curselection()[0]+step)%self.matches.size()
            self.matches.selection_clear(0,'end')
            self.matches.selection_set(i)
            self.matches.see(i)
        return 'break'

    def choose_category(self,event):
        if not self.matches.winfo_manager():return
        i=self.matches.nearest(event.y) if event.widget==self.matches else self.matches.curselection()[0]
        name=self.matches.get(i)
        text=self.categories.get()
        left,right,_=md.category_matches(text,self.categories.index('insert'),self.known)
        before=text[:left]+(' ' if left else '')+name
        self.inputs['Categories'][0].set(before+text[right:])
        self.categories.icursor(len(before))
        if right==len(text):self.categories.xview_moveto(1)
        self.matches.place_forget()
        return 'break'

    def check_date(self):
        var,inherit,entry,_=self.inputs['Date']
        try:
            if self.current and not inherit.get() and var.get()!=self.original_date:
                var.set(md.format_date(var.get()))
        except ValueError as exc:
            self.help.configure(text=str(exc),foreground='#a52626')
            entry.state(['invalid'])
            return False
        self.help.configure(text=self.tip,foreground='#17314a')
        entry.state(['!invalid'])
        return True

    def collect(self,validate=True):
        if not self.current:return True
        if validate and not self.check_date():
            self.inputs['Date'][2].focus_set()
            return False
        event,shot=self.nodes[self.current]
        anchor=(shot or event)['key']
        kind='shot' if shot else 'event'
        values={}
        for field,(var,inherit,_,_) in self.inputs.items():
            value=var.get().strip()
            if field=='Categories' and value!=self.original_categories and not inherit.get():
                names=md.category_list(value,self.known)
                self.known.update({n.casefold():n for n in names})
                value=', '.join(names)
            if shot and not inherit.get():values[field]=value
            if not shot and value and not (field in md.YES_NO_FIELDS and value=='No'):values[field]=value
        parts=self.data.setdefault(anchor,{})
        if values:parts[kind]=values
        else:parts.pop(kind,None)
        if not parts:self.data.pop(anchor,None)
        self.labels()
        return True

    def toggle(self,field):
        var,inherit,entry,_=self.inputs[field]
        if inherit.get():
            event,_=self.nodes[self.current]
            var.set(md.effective(self.data,event).get(field,'No' if field in md.YES_NO_FIELDS else ''))
        entry.state(['disabled' if inherit.get() else '!disabled'])

    def select(self,*args):
        if not self.tree.selection():return
        if self.current==self.tree.selection()[0]:return
        if not self.collect():
            self.tree.selection_set(self.current)
            self.tree.focus(self.current)
            return
        self.matches.place_forget()
        self.help.configure(text=self.tip,foreground='#17314a')
        self.current=self.tree.selection()[0]
        event,shot=self.nodes[self.current]
        clip=shot or event
        name=('Shot ' if shot else 'Event ')+self.current
        self.heading.configure(text=f"{name}     {stamp(clip['start'])}  –  {stamp(clip['end'])}")
        self.note.configure(text='Uncheck Use event to edit a field for this shot.' if shot else
                            'Highlights and shots inherit these event details.')
        values=md.effective(self.data,event,shot)
        self.original_date=values.get('Date','')
        self.original_categories=values.get('Categories','')
        for f,(var,inherit,entry,check) in self.inputs.items():
            if shot:check.grid()
            else:check.grid_remove()
            inherit.set(bool(shot) and f not in self.data.get(clip['key'],{}).get('shot',{}))
            var.set(values.get(f,'No' if f in md.YES_NO_FIELDS else ''))
            self.toggle(f)
        self.show_choices()
        self.show_date()
        self.show_people()
        self.player.select_clip(clip)

    def fit_to_contents(self):
        """Grow the window to fit everything it holds, but never past the screen."""
        self.update_idletasks()
        width=max(1130,self.winfo_reqwidth())
        height=max(720,self.winfo_reqheight())
        width=min(width,self.winfo_screenwidth()-40)
        height=min(height,self.winfo_screenheight()-80)
        self.geometry(f'{width}x{height}')

    def destroy(self):
        self.closed=True
        self.player.close()
        super().destroy()

    # Date stamps (experimental, see date_reader.py) ---------------------------------

    def build_date_box(self,parent):
        """'Date on screen' box: read the camcorder date stamp and offer it for the Date field."""
        self.closed=False
        box=ttk.LabelFrame(parent,text='  Date on screen  ',padding=10)
        box.pack(fill='x',pady=(0,8))
        self.date_info=ttk.Label(box,wraplength=440)
        self.date_info.pack(anchor='w')
        buttons=ttk.Frame(box)
        buttons.pack(fill='x',pady=(6,0))
        self.use_date=ttk.Button(buttons,text='Use date',command=self.accept_date)
        self.use_date.pack(side='left',padx=(0,4))
        self.show_stamp=ttk.Button(buttons,text='Show stamp',command=self.jump_to_stamp)
        self.show_stamp.pack(side='left')
        ttk.Button(buttons,text='Dates for all',command=lambda:self.fill_all('dates')).pack(side='left',padx=4)
        self.read_dates=ttk.Button(buttons,text='Read dates for tape',command=self.start_date_reading)
        self.read_dates.pack(side='right')
        if not self.dates_available:self.read_dates.state(['disabled'])

    # People (experimental, see face_finder.py) --------------------------------------

    def build_people_box(self,parent):
        """'People seen' box: find faces on the tape, name them, and offer names for the People field."""
        box=ttk.LabelFrame(parent,text='  People seen  ',padding=10)
        box.pack(fill='x',pady=(0,8))
        self.people_info=ttk.Label(box,wraplength=440)
        self.people_info.pack(anchor='w')
        buttons=ttk.Frame(box)
        buttons.pack(fill='x',pady=(6,0))
        self.use_people=ttk.Button(buttons,text='Use people',command=self.accept_people)
        self.use_people.pack(side='left',padx=(0,4))
        self.name_people=ttk.Button(buttons,text='Name people…',command=self.open_people)
        self.name_people.pack(side='left')
        ttk.Button(buttons,text='Add names to all',command=lambda:self.fill_all('people')).pack(side='left',padx=4)
        self.find_faces=ttk.Button(buttons,text='Find faces for tape',command=self.start_face_scan)
        self.find_faces.pack(side='right')
        if not self.faces_available:self.find_faces.state(['disabled'])

    def fill_all(self,kind):
        """Fill one kind of suggestion into every event at once: 'people', 'dates' or 'titles'.

        Only empty fields are filled, so nothing the user typed is replaced; names
        are added to the People already listed. Nothing is saved until Apply changes.
        """
        if not self.collect():return
        changed=0
        for index,event in enumerate(self.events):
            values=self.data.setdefault(event['key'],{}).setdefault('event',{})
            before=dict(values)
            if kind=='people' and self.faces is not None:
                names=[n.strip() for n in values.get('People','').split(',') if n.strip()]
                known={n.casefold() for n in names}
                seen=[n for n in face_finder.event_people(self.faces,self.people_names,event) if n.casefold() not in known]
                if seen:values['People']=', '.join(names+seen)
            elif kind=='dates' and not values.get('Date'):
                found=self.date_results.get(md.span_id(event),{}).get('date')
                if not found:
                    before_date,after_date=date_reader.nearby_dates(self.events,self.date_results,index)
                    found=before_date if before_date and before_date==after_date else ''
                if found:values['Date']=found
            elif kind=='titles':
                choices=self.results.get(md.span_id(event),{}).get('choices',[])
                if choices:
                    title,tags=choices[0]
                    if not values.get('Title') and title:values['Title']=title
                    if not values.get('Categories') and tags:values['Categories']=tags
            if values!=before:changed+=1
            if not values:self.data[event['key']].pop('event',None)
            if not self.data[event['key']]:self.data.pop(event['key'])
        what={'people':'names','dates':'dates','titles':'titles and categories'}[kind]
        hint={'people':' Find faces and name people first.','dates':' Read dates for tape first.',
              'titles':' Choose Suggest for tape first.'}[kind]
        self.labels()
        # Show the filled values for the selected clip by selecting it again.
        current,self.current=self.current,None
        if current:
            self.tree.selection_set(current)
            self.select()
        self.help.configure(text=(f'Added {what} to {changed} events. Check them, then Apply changes.' if changed
                                  else f'No {what} to add.'+hint),foreground='#006e59' if changed else '#a33')

    def people_in_event(self):
        if not self.current or self.faces is None:return []
        event,shot=self.nodes[self.current]
        return face_finder.event_people(self.faces,self.people_names,shot or event)

    def show_people(self):
        if not self.current:return
        seen=self.people_in_event()
        if self.face_job:msg=f'Finding faces…  {self.face_progress}'
        elif not self.faces_available:msg='Face finding needs OpenCV in lib/inference and the models in lib/faces.'
        elif self.faces is None:msg='Find the faces on this tape, then name the people who appear most.'
        elif not self.people_names:msg=f"Found {len(self.faces['t'])} faces. Choose Name people to say who they are."
        elif seen:msg='Seen here: '+', '.join(seen)
        else:msg='No named people seen in this clip.'
        self.people_info.configure(text=msg)
        self.use_people.state(['!disabled' if seen else 'disabled'])
        self.name_people.state(['!disabled' if self.faces is not None and not self.face_job else 'disabled'])

    def accept_people(self):
        """Add the people seen to the People field, keeping names already there."""
        var=self.inputs['People'][0]
        current=[n.strip() for n in var.get().split(',') if n.strip()]
        known={n.casefold() for n in current}
        var.set(', '.join(current+[n for n in self.people_in_event() if n.casefold() not in known]))

    def open_people(self):
        from people_ui import PeopleWindow
        def saved():
            self.people_names=face_finder.names_for(self.app.path)
            self.show_people()
        PeopleWindow(self,self.app.path,self.events,self.faces,on_save=saved)

    def start_face_scan(self):
        if self.face_job:return
        def progress(done,total):
            self.face_progress=f'{done/max(total,1):.0%}'
        self.face_job=self.app.pool.submit(face_finder.scan,self.app.path,self.app.length,progress,lambda:self.closed)
        self.find_faces.state(['disabled'])
        def poll():
            if self.closed:return
            if not self.face_job.done():
                self.show_people()
                return self.after(500,poll)
            try:
                found=self.face_job.result()
                if found is not None:
                    self.faces=found
                    self.people_names=face_finder.names_for(self.app.path)
            except Exception as exc:messagebox.showerror('Faces',str(exc),parent=self)
            self.face_job=None
            self.find_faces.state(['!disabled'])
            self.show_people()
        poll()

    def date_suggestion(self):
        if not self.current:return {}
        event,shot=self.nodes[self.current]
        return {} if shot else self.date_results.get(md.span_id(event),{})

    def nearby_guess(self):
        """(before, after) dates of the nearest stamped events, for an event without its own stamp."""
        if not self.current:return '',''
        event,shot=self.nodes[self.current]
        if shot or self.date_suggestion().get('date'):return '',''
        return date_reader.nearby_dates(self.events,self.date_results,self.events.index(event))

    def show_date(self):
        found=self.date_suggestion()
        _,shot=self.nodes[self.current] if self.current else (None,None)
        before,after=self.nearby_guess()
        if self.date_job:msg=f'Reading date stamps…  {self.date_progress}'
        elif shot:msg='Select the parent event to use its date stamp.'
        elif found.get('date'):msg=f"Camcorder date {found['date']}, read in {found['votes']} of {found['samples']} frames. Check it before using."
        elif before and before==after:msg=f'No stamp here, but the stamped events before and after are both {before}. Use date takes that guess.'
        elif before or after:msg='No stamp here. Nearest stamped events: '+'  ·  '.join(
            part for part in (f'before {before}' if before else '',f'after {after}' if after else '') if part)
        elif found.get('samples'):msg=f"No date stamp found in {found['samples']} frames."
        elif not self.dates_available:msg='Date reading needs the local text models in lib/inference.'
        else:msg='Read the date stamps that camcorders show on screen.'
        self.date_info.configure(text=msg)
        own=found.get('date') and not shot
        self.use_date.state(['!disabled' if own or (before and before==after) else 'disabled'])
        self.show_stamp.state(['!disabled' if own else 'disabled'])

    def accept_date(self):
        found=self.date_suggestion()
        before,after=self.nearby_guess()
        date=found.get('date') or (before if before==after else '')
        if date:
            self.inputs['Date'][0].set(date)
            self.check_date()

    def jump_to_stamp(self):
        found=self.date_suggestion()
        if found.get('first') is not None:self.player.jump(found['first'])

    def start_date_reading(self):
        if self.date_job:return
        def progress(done,total):
            self.date_progress=f'{done} of {total} frames'
        self.date_job=self.app.pool.submit(date_reader.suggest,self.app.path,self.events,progress,lambda:self.closed)
        self.read_dates.state(['disabled'])
        def poll():
            if self.closed:return
            if not self.date_job.done():
                self.show_date()
                return self.after(500,poll)
            try:self.date_results=self.date_job.result()
            except Exception as exc:messagebox.showerror('Date stamps',str(exc),parent=self)
            self.date_job=None
            self.read_dates.state(['!disabled'])
            self.show_date()
        poll()

    def show_choices(self):
        event,shot=self.nodes[self.current]
        result=self.results.get(md.span_id(event),{})
        self.options=result.get('choices',[])
        self.choice.set('')
        self.choice.configure(values=[f'{title}   /   {tags}' for title,tags in self.options])
        if self.options:self.choice.current(0)
        for b in self.actions:b.state(['!disabled' if self.options and not shot else 'disabled'])
        if self.job:msg='Sampling events locally…'
        elif shot:msg='Select the parent event to apply suggestions.'
        elif result.get('blank'):msg='No picture in this event. Delete Me skips it on export.'
        elif self.options and result.get('learned'):
            msg=f"First {result['learned']} from your own titles of similar-looking events. Review before applying."
        elif self.options:msg=f"Ranked from {result['usable']} frames. Review before applying."
        elif result:msg='Too few usable frames. Check for a signal gap or decoding issue.'
        elif not self.available:msg='Picture model not downloaded. See Help > Download AI models.'
        else:msg='Run locally to rank titles and categories for all events.'
        self.info.configure(text=msg)

    def accept(self,field):
        self.inputs[field][0].set(self.options[self.choice.current()][int(field=='Categories')])

    def analyze(self):
        from metadata_ai import suggest
        self.job=self.app.pool.submit(suggest,self.app.path,self.events)
        self.suggest.state(['disabled'])
        self.show_choices()
        def poll():
            if not self.job.done():return self.after(150,poll)
            try:self.results=self.job.result()
            except Exception as exc:messagebox.showerror('MobileCLIP',str(exc),parent=self)
            self.job=None
            self.suggest.state(['!disabled'])
            self.show_choices()
        poll()

    def apply(self):
        if not self.collect():return
        if self.data!=self.app.metadata:
            try:self.app.save_metadata(self.data)
            except (ValueError,OSError) as exc:return messagebox.showerror('Metadata',str(exc),parent=self)
        try:
            known=md.category_history(self.history,self.data)
            if known:md.write(self.history,sorted(known.values(),key=str.casefold))
        except OSError as exc:
            messagebox.showwarning('Categories',f'Could not save category suggestions. {exc}',parent=self)
        if self.available:
            # Quietly fingerprint newly titled events so later suggestions learn from them.
            # Its own thread: app.pool also runs exports, which should not wait on this.
            import copy,threading
            from metadata_ai import remember
            args=(self.app.path,list(self.events),copy.deepcopy(self.data))
            def run():
                try:remember(*args)
                except Exception:pass  # Learning is a bonus; Apply has already saved.
            threading.Thread(target=run,daemon=True).start()
        self.destroy()

    def cancel(self):
        self.collect(validate=False)
        if self.data!=self.app.metadata and not messagebox.askyesno('Metadata','Discard your metadata changes?',parent=self):return
        self.destroy()
