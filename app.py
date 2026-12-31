import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
from concurrent.futures import ThreadPoolExecutor
from engine import Path,scan,review,save,duplicates,export,ROOT,CACHE,base,np
from player import Player,RATE
import shutil
import os
import visual
import grouping
import motion
import sensitive
import sessions
import metadata as md
from metadata_ui import MetadataPanel
import trim
import tapes
from trim_ui import Limits,Gap,stamp
from batch import Batch, identity
from queue_ui import QueueWindow
from engine import preview, estimated_bytes, manual_scenes, source_size
from PIL import ImageTk
import json,queue,sys,re,time

def order(p):
    return [int(x) if x.isdigit() else x for x in re.split(r'(\d+)',Path(p).stem.lower())]

class App:
    initial_events_only=False
    def __init__(self,r,*,resume=True):
        self.r=r
        r.report_callback_exception=self.show_error
        r.title('TapeCut    /    Home movie review')
        r.geometry('1190x764')
        r.minsize(1080,710)
        r.configure(bg='#f3f5f7')
        style=ttk.Style()
        style.theme_use('clam')
        style.configure('.',font=('Segoe UI',10),background='#f3f5f7',foreground='#17314a')
        style.configure('Treeview',rowheight=28,fieldbackground='white',background='white')
        style.map('Treeview',background=[('selected','#145a66')],foreground=[('selected','white')])
        style.configure('TButton',padding=(9,6))
        self.pool=ThreadPoolExecutor(1)
        self.destination=CACHE/"destination.txt"
        self.messages=queue.Queue()
        self.rows=[]
        self.metadata={}
        self.bounds=None
        self.path=None
        self.job=None
        self.session_file=None
        self.fingerprint=None
        self.dirty=False

        self.paths=[]
        self.history=CACHE/'recent.json'
        top=tk.Frame(r,bg='#17314a')
        top.pack(fill='x')
        tk.Label(top,text='TapeCut',bg='#17314a',fg='white',font=('Segoe UI',18,'bold')).pack(side='left',padx=18,pady=10)
        self.open=ttk.Button(top,text='Open tapes…',command=self.choose)
        self.open.pack(side='left')
        self.check=ttk.Button(top,text='Find duplicates…',command=self.find_duplicates)
        self.check.pack(side='left',padx=(6,0))
        self.combo=ttk.Combobox(top,state='readonly',width=37)
        self.combo.pack(side='left',padx=12)
        self.combo.bind('<<ComboboxSelected>>',lambda e:self.load(self.paths[self.combo.current()]))
        self.exp=ttk.Button(top,text='Export tape…',command=self.write)
        self.exp.pack(side='right',padx=15)
        self.only=tk.BooleanVar()
        self.events_only=ttk.Checkbutton(top,text='Events only',variable=self.only,command=self.session_changed)
        self.events_only.pack(side='right')
        self.status=tk.StringVar(value='Open one or more MPG files to begin.')
        ttk.Label(r,textvariable=self.status,padding=12).pack(side='bottom',fill='x')
        left=ttk.Frame(r,padding=12)
        left.pack(side='left',fill='both',expand=True)
        self.summary=ttk.Label(left,text='Boundaries',font=('Segoe UI',11,'bold'))
        self.summary.pack(anchor='w',pady=5)
        self.range_btn=ttk.Button(left,text='Set START and END…',command=self.edit_range)
        self.range_btn.pack(fill='x',pady=3)
        self.range_btn.state(['disabled'])
        self.tuned=tk.BooleanVar()
        self.group_toggle=ttk.Checkbutton(left,text='Use tuned event grouping',variable=self.tuned,
                                          command=self.change_grouping)
        self.group_toggle.pack(anchor='w')
        self.group_toggle.state(['disabled'])
        self.motion_flags=None
        self.event_flags=set()
        tools=ttk.Frame(left)
        tools.pack(fill='x',pady=(4,0))
        ttk.Button(tools,text='Review gap…',command=self.review_gap).pack(side='right',fill='x',expand=True)
        self.motion_btn=ttk.Button(tools,text='Highlight motion',command=self.toggle_motion)
        self.motion_btn.pack(side='left',fill='x',expand=True)
        self.motion_btn.state(['disabled'])
        self.find_cuts_button=ttk.Button(tools,text='Find more cuts',command=self.find_more)
        self.find_cuts_button.pack(side='left',fill='x',expand=True)
        self.filter=ttk.Combobox(left,values=['All suggestions','Active only','Events only','Possible motion','After motion',
                    'Priority checks','All pending checks','All extra cuts','Possible events'],state='readonly')
        self.filter.current(0)
        self.filter.pack(fill='x',pady=5)
        self.filter.bind('<<ComboboxSelected>>',lambda e:self.refresh())
        training=ttk.Frame(left)
        training.pack(side='bottom',fill='x',pady=(6,0))
        self.bench=ttk.Button(training,text='Compare manual edits…',command=self.benchmark)
        self.bench.pack(side='left',expand=True,fill='x')
        ttk.Button(training,text='Save event example…',command=self.save_example).pack(side='right',expand=True,fill='x')
        self.visual=ttk.Button(left,text='Find visual overlaps…',command=self.visual_search)
        self.visual.pack(side='bottom',fill='x',pady=(8,0))
        self.batch=Batch()
        actions=ttk.Frame(left)
        actions.pack(side='bottom',fill='x',pady=(6,0))
        self.approve=ttk.Button(actions,text='Approve for queue',command=self.enqueue)
        self.approve.pack(side='left',expand=True,fill='x')
        self.queue_btn=ttk.Button(actions,command=self.show_queue)
        self.queue_btn.pack(side='right',expand=True,fill='x')
        self.queue_count()
        scroll=ttk.Scrollbar(left)
        scroll.pack(side='right',fill='y')
        self.tree=ttk.Treeview(left,columns=('Time','Action','Reason'),show='headings',selectmode='extended',yscrollcommand=scroll.set)
        scroll.configure(command=self.tree.yview)
        for name,w in zip(self.tree['columns'],(110,68,126)):
            self.tree.heading(name,text=name)
            self.tree.column(name,width=w,minwidth=37)
        self.tree.tag_configure('Event',foreground='#006e59',background='#dcf4ed')
        self.tree.tag_configure('Ignore',foreground='#768392')
        self.tree.tag_configure('Outside',foreground='#969da6')
        self.tree.tag_configure('Motion',foreground='#843c00',background='#fff1ce')
        self.tree.tag_configure('Check',foreground='#774500',background='#fff4d6')
        self.tree.pack(fill='both',expand=True)
        self.tree.bind('<<TreeviewSelect>>',self.show)
        self.tree.bind('<Control-a>',self.select_visible)
        self.tree.bind('<Control-A>',self.select_visible)
        right=ttk.Frame(r,padding=10)
        right.pack(side='right',fill='y')
        heading=ttk.Frame(right)
        heading.pack(fill='x')
        ttk.Button(heading,text='Metadata…',command=self.edit_metadata).pack(side='right')
        self.title=ttk.Label(heading,text='Select a boundary',font=('Segoe UI',16,'bold'))
        self.title.pack(anchor='w',pady=6)
        self.player=Player(right,self.move_cut)
        self.player.pack()
        r.bind('<Left>',lambda e:self.step(-1))
        r.bind('<Right>',lambda e:self.step(1))
        r.bind('<space>',self.shortcut)
        self.menus()
        bar=ttk.Frame(right)
        bar.pack(pady=14)
        for mode in ['Event','Shot','Ignore']:
            ttk.Button(bar,text=mode,command=lambda m=mode:self.edit(m)).pack(side='left',padx=3)
        self.nudges=[]
        for step in [-.125,.125]:
            button=ttk.Button(bar,text=f'{step:+} s',command=lambda d=step:self.edit(None,d))
            button.pack(side='left',padx=3)
            self.nudges.append(button)
        ttk.Button(bar,text='Add cut…',command=self.add).pack(side='left',padx=3)
        self.instructions='Event starts a new event. Shot splits a clip. Ignore keeps filming continuous.\nCtrl-click adds cuts. Shift-click selects a range. Ctrl+A selects visible cuts.'
        self.hint=ttk.Label(right,text=self.instructions+'   Changes save locally.',justify='left')
        self.hint.pack(anchor='w')
        self.cut_panel,self.preview_panel,self.cut_actions=left,right,bar
        r.protocol('WM_DELETE_WINDOW',self.close)
        self.poll()
        if self.history.exists():
            self.paths=json.loads(self.history.read_text())
            if resume and self.paths and Path(self.paths[0]).is_file(): self.load(self.paths[0])

    def menus(self):
        bar=tk.Menu(self.r)
        self.r.configure(menu=bar)
        def make(label,items):
            menu=tk.Menu(bar,tearoff=False)
            bar.add_cascade(label=label,menu=menu)
            for item in items:
                if item is None:
                    menu.add_separator()
                    continue
                name,action,*keys=item
                def run(fn=action):
                    if not self.job:fn()
                    return 'break'
                menu.add_command(label=name,command=run,accelerator=keys[0] if keys else '')
                if keys:self.r.bind(keys[1],lambda e,cb=run:cb())
            return menu
        make('File',[
            ('Open tapes…',self.choose,'Ctrl+O','<Control-o>'),
            ('Open tape edits…',self.open_session,'Ctrl+Shift+O','<Control-Shift-O>'),
            ('Save tape edits…',self.save_session,'Ctrl+S','<Control-s>'),
            ('Save tape edits as…',lambda:self.save_session(True),'Ctrl+Shift+S','<Control-Shift-S>'),
            ('Return to local review',self.local_review),None,
            ('Export tape…',self.write),('Approve for queue',self.enqueue),('Queue…',self.show_queue),
            None,('Exit',self.close)])
        make('Review',[('Set START and END…',self.edit_range),('Review gap…',self.review_gap),
             ('Metadata…',self.edit_metadata,'Ctrl+M','<Control-m>'),
             ('Find more cuts',self.find_more),('Find more events',self.find_events),
             ('Scan places and clothes',self.scan_look),
             ('Save event example…',self.save_example)])
        make('Help',[('Illustrated guide',lambda:os.startfile(ROOT/'TapeCut-guide.png'),'F1','<F1>'),
              ('Download AI models…',self.download_models),
              ('Sharing tape edits',lambda:messagebox.showinfo('Sharing tape edits',
               'Share the .tapecut file and the original recordings separately. '
               'Place them together or locate the same recording when prompted.\n\n'
               'Saved tape edits are separate from local reviews. Press Ctrl+S to save changes or Save tape edits as to make a new copy.'))])

    def session_changed(self):
        if self.session_file:
            self.dirty=True
            self.r.title('TapeCut    /    '+self.session_file.name+' *')
            self.status.set('Unsaved tape edits. Press Ctrl+S to save this file. Your local review is unchanged.')

    def show_error(self,kind,error,trace):
        """An error nobody caught, such as in a button's code. The installed app has no
        console, so without this it would vanish and the button would just do nothing."""
        import traceback
        text=''.join(traceback.format_exception(kind,error,trace))
        try:
            with (CACHE/'errors.log').open('a',encoding='utf8') as log:
                log.write(time.strftime('%Y-%m-%d %H:%M:%S ')+text+'\n')
        except OSError:
            pass
        messagebox.showerror('TapeCut',f'Something went wrong: {error}\n\nDetails were saved in {CACHE/"errors.log"}.',
                             parent=self.r)

    def scan_look(self):
        """Review > Scan places and clothes: the picture model's look scan for this tape.

        Event suggestions for a tape nobody has edited use it (engine.suggested_events,
        the Look model). It used to run only from local_ai_batch.py, so the installed
        app could not make it or time it. The time and device go in the status bar
        and in CACHE/ai-timings.log.
        """
        if self.job or not self.path:return
        import mobileclip
        if not mobileclip.available():
            messagebox.showinfo('Scan places and clothes','The picture model is not downloaded. See Help > Download AI models.',parent=self.r)
            return
        import look
        self.player.pause()
        name=Path(self.path).name
        def progress(done,total):
            self.messages.put(f'Scanning places and clothes in {name}   {done/max(total,1):.0%}')
        def done(result):
            minutes,seconds=divmod(round(result['seconds']),60)
            faces=' (including the face scan, which it needed first)' if result['faces_scanned'] else ''
            self.status.set(f'Places and clothes scanned in {minutes} min {seconds} s on {result["device"]}{faces}. '
                            'Event suggestions use it when the tape is scanned fresh.')
        self.run(lambda:look.scan_and_time(self.path,self.length,progress,CACHE/'ai-timings.log'),done,
                 f'Scanning places and clothes in {name}…')

    def download_models(self):
        """Help > Download AI models: optional models for dates, faces and titles."""
        from ai_setup import SetupWindow
        SetupWindow(self.r)

    def leave_session(self):
        if not self.dirty:return True
        answer=messagebox.askyesnocancel('Unsaved tape edits','Save changes to '+self.session_file.name+' before leaving?')
        if answer is None:return False
        if not answer:return True
        return self.save_session()

    def use_session(self,file,fingerprint):
        self.session_file=file
        self.fingerprint=fingerprint
        self.dirty=False
        self.group_toggle.state(['disabled' if file else '!disabled'])
        self.r.title('TapeCut    /    '+(file.name if file else 'Home movie review'))
        self.hint.configure(text=self.instructions+('   Ctrl+S saves this file.' if file else '   Changes save locally.'))

    def save_with_progress(self,file):
        args=(file,self.path,self.source,self.rows,self.bounds,self.only.get(),
              self.tuned.get(),self.fingerprint,self.metadata)
        if self.fingerprint:return sessions.save(*args)
        # Keep leave_session synchronous for callers but let Tk repaint while
        # the worker reads a potentially multi-gigabyte recording.
        dialog=tk.Toplevel(self.r)
        dialog.title('Saving tape edits')
        dialog.transient(self.r)
        dialog.protocol('WM_DELETE_WINDOW',lambda:None)
        status=ttk.Label(dialog,text='Checking the recording…',padding=14)
        status.pack(fill='x')
        bar=ttk.Progressbar(dialog,length=360,maximum=100)
        bar.pack(padx=14,pady=(0,14))
        progress=queue.SimpleQueue()
        future=self.pool.submit(sessions.save,*args,progress=progress.put)
        def poll_save():
            while not progress.empty():
                percent=progress.get()
                bar.configure(value=percent)
                status.configure(text=f'Checking recording   {percent}%' if percent<100 else 'Writing tape edits…')
            if future.done():dialog.destroy()
            else:dialog.after(80,poll_save)
        dialog.grab_set()
        dialog.focus_set()
        dialog.after(20,poll_save)
        self.r.wait_window(dialog)
        return future.result()

    def save_session(self,as_copy=False):
        if self.job or not self.path:
            self.status.set('Open a tape before saving edits.')
            return False
        self.player.pause()
        file=self.session_file
        if as_copy or not file:
            target=filedialog.asksaveasfilename(title='Save tape edits',
                initialfile=Path(self.path).stem+sessions.SUFFIX,defaultextension=sessions.SUFFIX,
                filetypes=[('TapeCut edits','*.tapecut')])
            if not target:return False
            file=Path(target)
        try:
            self.status.set('Verifying the recording and saving edits…')
            self.r.update_idletasks()
            digest=self.save_with_progress(file)
            self.use_session(file,digest)
            self.status.set(f'Saved {file}   •   Reopen with File → Open tape edits.')
            return True
        except (ValueError,OSError) as exc:
            self.status.set('Tape edits not saved. Your edits are still open.')
            messagebox.showerror('Tape edits not saved',str(exc))
            return False

    def local_review(self):
        if self.session_file:self.load(self.path)

    def open_session(self,chosen=None,*,recording=None,fallback=None,restored=None):
        if self.job or not self.leave_session():return
        self.player.pause()
        if not chosen:
            chosen=filedialog.askopenfilename(title='Open TapeCut edits',filetypes=[('TapeCut edits','*.tapecut')])
        if not chosen:return
        file=Path(chosen)
        try:data=sessions.read(file)
        except (OSError,ValueError,OverflowError,RecursionError) as exc:
            if fallback:return fallback(str(exc))
            return messagebox.showerror('Invalid tape edits',str(exc))
        nearby=file.parent/data['media']
        path=None
        for p in [Path(recording) if recording else nearby,nearby,*map(Path,self.paths)]:
            try:
                if (str(p)==recording or p.name==data['media']) and p.is_file() and source_size(p)==data['size']:
                    path=str(p)
                    break
            except OSError:continue
        def locate():
            return filedialog.askopenfilename(title='Locate an exact copy of '+data['media'],
                                               filetypes=[tapes.OPEN_TYPES])
        if not path and fallback:return fallback('Recording unavailable. Use File → Open tape edits to locate it.')
        if not path:path=locate()
        if not path:return
        def load_file():
            try:return verify_recording()
            except Exception as exc:
                if fallback:return exc
                raise
        def verify_recording():
            try:source=sessions.verify(data,path,lambda n:self.messages.put(f'Checking recording   {n}%'))
            except (OSError,ValueError):return None
            scan(path,self.messages.put)
            with np.load(base(path).with_suffix('.npz')) as z:length=float(z['length'])
            if data['bounds'][1]>length or any(r['t']>length for r in data['rows']):
                raise ValueError('Edit file refers to times outside the tape.')
            return source,length,trim.load(path,length)[1]
        def done(result):
            nonlocal path
            if isinstance(result,Exception):return fallback(str(result))
            if result is None:
                if fallback:return fallback('Recording changed. Use File → Open tape edits to locate an exact copy.')
                messagebox.showwarning('Different tape','The file did not match. Locate the original recording or cancel.')
                path=locate()
                if path:self.run(load_file,done,'Verifying recording…')
                return
            self.source,self.length,self.auto_bounds=result
            self.path=path
            self.paths=list(dict.fromkeys([path]+self.paths))
            self.combo.configure(values=self.paths)
            self.combo.current(0)
            self.only.set(data['only'])
            self.tuned.set(data['tuned'])
            self.rows=manual_scenes(data['rows']) if self.initial_events_only else data['rows']
            self.bounds=tuple(data['bounds'])
            self.metadata=data.get('metadata',{})
            self.use_session(file,data['sha256'])
            self.event_flags.clear()
            self.clear_motion()
            self.filter.current(0)
            self.range_btn.state(['!disabled'])
            self.refresh()
            if restored:restored()
            self.status.set('Tape edits opened. Ctrl+S saves this file. File → Return to local review switches back.')
        self.run(load_file,done,'Verifying recording and loading tape edits…')

    def close(self):
        if self.job:
            messagebox.showinfo('TapeCut','Wait for this scan or export to finish before closing.')
        elif self.leave_session():
            self.before_close()
            self.player.close()
            self.r.destroy()

    def before_close(self):
        pass

    def save_example(self):
        if self.job or not self.path:
            self.status.set('Open a tape and finish reviewing events first.')
            return
        from manual_events import save_example
        count=len(trim.cuts(self.rows,True,self.bounds))
        if not messagebox.askyesno('Save event example',
                f'{Path(self.path).name}   •   {count} event cuts\n'
                f'{stamp(self.bounds[0])} – {stamp(self.bounds[1])}\n\n'
                'Have you checked all events in this range? Unmarked sections will count as continuous events. '
                'Shot and Ignore choices do not need review.\n\n'
                'This replaces the training example for this capture. Export and the active model stay unchanged.'):
            return
        try:
            save_example(self.path,self.source,self.rows,self.bounds)
        except (OSError,ValueError) as exc:
            messagebox.showerror('Could not save example',str(exc))
            return
        self.status.set(f'Saved {count} event cuts locally for the next training run.')

    def benchmark(self):
        self.player.pause()
        folder=filedialog.askdirectory(title='Select the MPG capture folder or drive')
        if not folder:return
        manual=filedialog.askdirectory(title='Select the folder of manually edited MP4 clips',initialdir=folder)
        if not manual:return
        def done(result):
            matches,path=result
            self.show_matches(matches)
            self.status.set(f'Manual cut timing report saved to {path}')
        self.run(lambda:visual.benchmark(folder,manual,self.messages.put),done,'Comparing manual edits…')

    def visual_search(self):
        self.player.pause()
        folder=filedialog.askdirectory(title='Compare all MPG captures under this folder after copying finishes')
        if folder:
            self.run(lambda:visual.search(folder,self.messages.put),self.show_matches,'Finding visual overlaps…')

    def show_matches(self,result):
        rows,errors=result
        msg=f'{len(rows)} possible overlaps    /    {len(errors)} skipped'
        self.status.set(msg)
        win=tk.Toplevel(self.r)
        win.title('Visual overlap review')
        ttk.Label(win,text=msg+'    •    Check both captures before choosing which to keep.',padding=10).pack()
        if errors:
            ttk.Button(win,text='Show skipped files',command=lambda:messagebox.showinfo('Skipped','\n'.join(errors),parent=win)).pack()
        if not rows:return
        top=ttk.Frame(win)
        top.pack(fill='both',expand=True,padx=12)
        cols=['Capture A','Starts A','Capture B','Starts B','Span','Similar samples']
        table=ttk.Treeview(top,columns=cols,show='headings',height=8,selectmode='browse')
        scroll=ttk.Scrollbar(top,command=table.yview)
        scroll.pack(side='right',fill='y')
        table.configure(yscrollcommand=scroll.set)
        for name,w in zip(cols,[195,88,195,88,88,125]):
            table.heading(name,text=name)
            table.column(name,width=w)
        for i,(a,b,t,u,n,hits) in enumerate(rows):
            table.insert('','end',iid=str(i),values=(Path(a).name,stamp(t)[:8],Path(b).name,stamp(u)[:8],stamp(n)[:8],f'{hits} / {n}'))
        table.pack(fill='both',expand=True)
        label=ttk.Label(win,padding=6,wraplength=800)
        label.pack()
        canvas=tk.Canvas(win,width=712,height=264,bg='#132535',highlightthickness=0)
        canvas.pack()
        pool=ThreadPoolExecutor(1)
        def display(frac=.5):
            if not table.selection():return
            a,b,t,u,n,_=rows[int(table.selection()[0])]
            d=int((n-1)*frac)
            label.configure(text=f'A    {stamp(t+d)}    {a}\nB    {stamp(u+d)}    {b}')
            canvas.delete('all')
            if hasattr(canvas,'job'):canvas.job.cancel()
            job=pool.submit(lambda:[preview(a,t+d),preview(b,u+d)])
            canvas.job=job
            def paint():
                if job!=canvas.job:return
                if not job.done():win.after(50,paint);return
                try:
                    canvas.images=[ImageTk.PhotoImage(im) for im in job.result()]
                    for j,im in enumerate(canvas.images):canvas.create_image(180+352*j,132,image=im)
                except Exception:canvas.create_text(356,132,text='Preview unavailable',fill='white')
            paint()
        bar=ttk.Frame(win,padding=10)
        bar.pack()
        for name,fraction in [('Beginning',.05),('Middle',.5),('End',.95)]:
            ttk.Button(bar,text=name,command=lambda f=fraction:display(f)).pack(side='left',padx=4)
        table.bind('<<TreeviewSelect>>',lambda e:display())
        table.selection_set('0')
        table.focus('0')
        win.protocol('WM_DELETE_WINDOW',lambda:(pool.shutdown(wait=False,cancel_futures=True),win.destroy()))

    def find_duplicates(self):
        self.player.pause()
        folder=filedialog.askdirectory(title='Choose a folder or drive to check after copying finishes')
        if not folder: return
        def done(result):
            groups,skips=result
            total=sum(size*(len(paths)-1) for size,paths in groups)
            self.status.set(f'{len(groups)} exact duplicate groups   /   {total/1e9:.2f} GB repeated   /   {len(skips)} skipped')
            win=tk.Toplevel(self.r)
            win.title('Exact MPG duplicates • read only')
            ttk.Label(win,text=self.status.get(),padding=12).pack(anchor='w')
            text=tk.Text(win,width=96,height=24,wrap='word',padx=12,pady=8)
            scroll=ttk.Scrollbar(win,command=text.yview)
            scroll.pack(side='right',fill='y')
            text.configure(yscrollcommand=scroll.set)
            text.pack(expand=True,fill='both')
            text.insert('end','Only matching file sizes and SHA-256 hashes are grouped. No files changed.\n')
            for i,(size,paths) in enumerate(groups,1):
                text.insert('end',f'\nGroup {i}   •   {size/1e9:.3f} GB each\n'+'\n'.join(paths)+'\n')
            if skips: text.insert('end','\nChanged or inaccessible during check\n'+'\n'.join(skips))
            text.configure(state='disabled')
        self.run(lambda:duplicates(folder,self.messages.put),done,'Comparing MPG file sizes…')

    def choose(self):
        self.player.pause()
        paths=filedialog.askopenfilenames(filetypes=[tapes.OPEN_TYPES,('All','*.*')])
        if paths: self.load(*sorted(paths,key=order))

    def clear_motion(self):
        self.motion_flags=None
        self.motion_btn.configure(text='Highlight motion')
        self.motion_btn.state(['!disabled'])
        if self.filter.current()==3:self.filter.current(0)

    def display_rows(self):
        return motion.flagged(self.rows,self.motion_flags or set())

    def find_events(self):
        if self.job or not self.path:return
        self.player.pause()
        def done(result):
            if identity(self.path)!=self.source:raise ValueError('Recording changed. Reopen it first.')
            self.event_flags,label=result
            self.filter.current(8)
            self.refresh()
            n=len(self.tree.get_children())
            if not n:
                self.filter.current(0)
                self.refresh()
            self.status.set(f'{label} • {n} possible additional events. Choose Event to accept, Shot or Ignore to dismiss. Export decisions are unchanged.')
        self.run(lambda:grouping.event_hints(self.path),done,'Checking for additional events. The first visual scan can take a few minutes…')

    def find_more(self):
        if self.job or not self.path:return
        self.player.pause()
        def done(extra):
            if identity(self.path)!=self.source:raise ValueError('Capture changed. Reopen the tape.')
            extra=[r for r in extra if self.visible_cut(r)]
            if extra:
                updated=sorted(self.rows+extra,key=lambda r:r['t'])
                if self.session_file:self.session_changed()
                else:save(self.path,updated,tuned=self.tuned.get())
                self.rows=updated
            pending=[r for r in self.rows if self.visible_cut(r) and sensitive.pending(r) and trim.included(r,self.bounds)]
            count=sum(r['extra_score']>=sensitive.PRIORITY for r in pending)
            self.filter.current(6 if pending else 0)
            self.refresh()
            self.status.set(f'{len(pending)} pending checks, including {count} priority. Choose Event or Shot to export a cut, or Ignore to dismiss.')
        self.run(lambda:sensitive.check(self.path,self.rows),done,'Looking for extra cuts in the saved scan…')

    def toggle_motion(self):
        if not self.path or self.job:return
        self.player.pause()
        idx=int(self.tree.selection()[0]) if self.tree.selection() else 0
        if self.motion_flags is not None:
            self.clear_motion()
            self.refresh(idx)
            self.status.set('Motion highlights hidden. No edits or export choices changed.')
            return
        def done(result):
            self.motion_flags,errors=result
            self.motion_btn.configure(text='Hide highlights')
            self.refresh(idx)
            msg=f'{len(self.motion_flags)} possible camera movements highlighted. Filter by Possible motion. Choose Ignore to remove a cut.'
            if errors:msg+=f'   {len(errors)} unreadable previews left unchanged.'
            self.status.set(msg)
        self.run(lambda:motion.check(self.path,self.rows,self.messages.put),done,'Checking fast motion…')

    def change_grouping(self):
        if not self.path:return
        self.player.pause()
        try:
            data=md.load(self.path,self.tuned.get())
            self.rows=grouping.review_rows(self.path,self.tuned.get(),events_only=self.initial_events_only)
            self.metadata=data
        except (ValueError,OSError,KeyError) as exc:
            self.tuned.set(not self.tuned.get())
            messagebox.showerror('Grouping unavailable',str(exc))
            return
        self.event_flags.clear()
        self.clear_motion()
        self.filter.current(1 if self.tuned.get() else 0)
        self.refresh()
        self.status.set('Tuned review   •   Showing active shots and events. Export settings unchanged.'
                        if self.tuned.get() else 'Original review   •   Export settings unchanged.')

    def review_gap(self):
        if not self.path or self.job:return
        selected=[self.rows[int(k)]['t'] for k in self.tree.selection()]
        visible=[self.rows[int(k)]['t'] for k in self.tree.get_children()]
        lo,hi=self.bounds
        if selected:
            lo=max(lo,selected[0])
            hi=min(hi,selected[-1] if len(selected)>1 else next((x for x in visible if x>lo),hi))
        if hi-lo<2:
            return messagebox.showinfo('Review gap','Choose a longer interval inside START and END.')
        self.player.pause()
        Gap(self,lo,hi)

    def edit_range(self):
        if self.job or not self.path:return
        self.player.pause()
        Limits(self)

    def load(self,*paths):
        if not self.leave_session():
            self.combo.set(self.path)
            return
        self.player.pause()
        tuned=self.tuned.get() and not self.session_file
        def batch():
            errors=[]
            good=[]
            for p in paths:
                try:
                    source=identity(p)
                    scan(p,self.messages.put)
                    length,rows=review(p,events_only=self.initial_events_only)
                    if not good:
                        if tuned:rows=grouping.review_rows(p,True,events_only=self.initial_events_only)
                        first=(length,rows,source,*trim.load(p,length),md.load(p,tuned))
                    good.append(p)
                except Exception as e: errors.append(f'{p}  {e}')
            return good,errors,first if good else None
        def done(result):
            good,errors,first=result
            if good:
                self.event_flags.clear()
                if self.session_file:
                    self.use_session(None,None)
                    self.tuned.set(False)
                    self.only.set(False)
                self.paths=list(dict.fromkeys(good+self.paths))
                if self.initial_events_only and any(p not in self.catalog.paths for p in good):
                    self.catalog.add(good)
                self.history.write_text(json.dumps(self.paths))
                self.combo.configure(values=self.paths)
                self.combo.current(0)
                self.path=good[0]
                self.length,self.rows,self.source,self.bounds,self.auto_bounds,self.metadata=first
                self.range_btn.state(["!disabled"])
                self.clear_motion()
                self.group_toggle.state(["!disabled"])
                self.filter.current(1 if self.tuned.get() else 0)
                self.refresh()
                self.status.set(f'{Path(self.path).name}    /    {stamp(self.length)}    /    {len(good)} ready   •   Switch tapes in the top menu')
            else:
                self.combo.set(self.path or '')
                self.status.set(f'No new scan loaded. Still reviewing {Path(self.path).name}.' if self.path else 'Scan failed. Open a tape to retry.')
            if errors: messagebox.showerror('Some scans failed' if good else 'Scan failed','\n'.join(errors)[:1200])
        self.run(batch,done,'Reading tapes…')

    def run(self,fn,callback,msg):
        self.status.set(msg)
        for widget in (self.open,self.combo,self.exp,self.check,self.visual,self.bench,self.approve,self.queue_btn): widget.state(['disabled'])
        self.group_toggle.state(["disabled"])
        self.motion_btn.state(["disabled"])
        self.range_btn.state(["disabled"])
        self.callback=callback
        self.job=self.pool.submit(fn)

    def poll(self):
        while not self.messages.empty(): self.status.set(self.messages.get())
        if self.job and self.job.done():
            job,self.job=self.job,None
            for widget in (self.open,self.combo,self.exp,self.check,self.visual,self.bench,self.approve,self.queue_btn): widget.state(['!disabled'])
            if self.path:
                if not self.session_file:self.group_toggle.state(["!disabled"])
                self.motion_btn.state(["!disabled"])
                self.range_btn.state(["!disabled"])
            try: self.callback(job.result())
            except Exception as e:
                self.status.set('Operation failed')
                messagebox.showerror('TapeCut',str(e))
        self.r.after(100,self.poll)

    def select_visible(self,event=None):
        items=self.tree.get_children()
        if items:self.tree.selection_set(*items)
        return 'break'

    def visible_cut(self,row):
        return True

    def refresh(self,idx=0,selected=()):
        self.tree.delete(*self.tree.get_children())
        display=self.display_rows()
        if self.bounds:
            a,b=self.bounds
            self.range_btn.configure(text=f'START  {stamp(a)}    END  {stamp(b)}   ✎')
        modes=[r['mode'] for r in display if trim.included(r,self.bounds)]
        self.summary.configure(text=f"{modes.count('Event')} event cuts    /    {modes.count('Shot')} shot cuts")
        for i,row in enumerate(display):
            if not self.visible_cut(row):continue
            mode=row['mode']
            view=self.filter.current()
            outside=not trim.included(row,self.bounds)
            if outside and view!=0:continue
            if outside:mode='Outside'
            if view==1 and mode=='Ignore':continue
            if view==2 and mode!='Event':continue
            if view==3 and row['why']!='Possible motion':continue
            if view==4 and row['why']!='After motion':continue
            if view in (5,6) and not sensitive.pending(row):continue
            if view==5 and row['extra_score']<sensitive.PRIORITY:continue
            if view==7 and 'extra_score' not in row:continue
            if view==8:
                if row['t'] not in self.event_flags or row.get('reviewed') or mode=='Event':continue
                row=dict(row,why='Possible event')
            if not outside and sensitive.pending(row):mode='Check'
            self.tree.insert('','end',iid=str(i),values=(stamp(row['t']),mode,row['why']),tags=('Motion' if row['why']=='Possible motion' else mode,))
        items=self.tree.get_children()
        if items:
            key=next((k for k in items if int(k)>=idx),items[-1])
            retained=[k for k in selected if k in items]
            if retained and key not in retained:key=retained[0]
            self.tree.focus(key)
            self.tree.selection_set(*(retained or [key]))
            self.tree.see(key)
        else: self.show()

    def shortcut(self,e):
        if e.widget in (self.tree,self.r,self.player.screen,self.player.track):
            self.player.toggle()
            return 'break'

    def step(self,d):
        self.player.seek(self.player.pos+d/RATE)
        return 'break'

    def move_cut(self,t):
        if len(self.tree.selection())==1:
            self.player.pause()
            self.edit(None,round(t,3)-self.rows[int(self.tree.selection()[0])]['t'])

    def show(self,*args):
        selected=self.tree.selection()
        for widget in [*self.nudges,self.player.set_cut]:
            widget.state(['!disabled' if len(selected)==1 else 'disabled'])
        if not selected:
            self.title.configure(text='No boundaries in this view')
            self.player.clear('Select a boundary or add a cut')
            return
        self.tree.focus_set()
        focus=self.tree.focus()
        row=self.display_rows()[int(focus if focus in selected else selected[-1])]
        t=row['t']
        mode='Check' if sensitive.pending(row) else row['mode']
        label=f'{len(selected)} selected    /    Preview   {stamp(t)}' if len(selected)>1 else stamp(t)+'    /    '+mode
        self.title.configure(text=label)
        self.player.load(self.path,t,self.length)

    def edit(self,mode,step=0):
        if not self.tree.selection() or self.job: return
        selected=self.tree.selection()
        focus=self.tree.focus()
        i=int(focus if focus in selected else selected[0])
        row=self.rows[i]
        if mode:
            for key in selected:
                self.rows[int(key)].update(mode=mode,reviewed=True)
                if mode=='Shot':self.rows[int(key)]['manual_scene']=True
        else:
            if len(selected)!=1:return
            t=row['t']+step
            if not self.reposition(i,t):return
        self.persist()
        self.refresh(i,selected)
        if len(selected)>1:self.status.set(f'Saved {len(selected)} cuts as {mode}.')

    def reposition(self,i,t,*,event_view=False):
        row=self.rows[i]
        if event_view:
            shot=row['mode']=='Shot'
            # A shared edge can pass scene markers. The event spans determine
            # which parent owns each scene after the move.
            for other in self.rows:
                if other is row or other['mode']=='Ignore' or not trim.included(other,self.bounds):continue
                if not shot and other['mode']!='Event':continue
                if (abs(other['t']-t)<1 or
                        min(t,row['t'])<other['t']<max(t,row['t'])):
                    self.status.set(f"Keep one second clear of the {other['mode'].lower()} at {stamp(other['t'])}.")
                    return False
            if (('event' in self.metadata.get(md.key(t),{}) or (shot and md.key(t) in self.metadata))
                    and md.key(t)!=md.key(row['t'])):
                self.status.set('That time has saved metadata. Choose an adjacent frame to keep both edits.')
                return False
        elif not self.valid(t,i):return False
        elif (i and t<self.rows[i-1]['t']) or (i+1<len(self.rows) and t>self.rows[i+1]['t']):
            messagebox.showinfo('TapeCut','A cut cannot move past another boundary.')
            return False
        old=row['t']
        keep_shot=False
        if md.key(old) in self.metadata:
            updated=self.metadata.copy()
            moving=updated.pop(md.key(old)).copy()
            if event_view and not shot and 'shot' in moving and (
                    'shot' in updated.get(md.key(t),{}) or any(
                        r['mode']=='Shot' and min(old,t)<=r['t']<=max(old,t) for r in self.rows)):
                # Preserve an explicitly named first scene when its event moves across scenes.
                updated[md.key(old)]={'shot':moving.pop('shot')}
                keep_shot=not self.initial_events_only
            if moving:updated[md.key(t)]={**updated.get(md.key(t),{}),**moving}
            self.save_metadata(updated)
        row['t']=t
        if not sensitive.pending(row):row['reviewed']=True
        if event_view:
            # An event already starts a scene. Never create two cuts at the same time.
            self.rows[:]=[r for r in self.rows if r is row or r['t']!=t]
            if keep_shot:self.rows.append(dict(t=old,mode='Shot',why='Manual',reviewed=True,manual_scene=True))
            self.rows.sort(key=lambda r:r['t'])
        return True

    def valid(self,t,skip=-1):
        if 1<=t<=self.length-1 and all(abs(r['t']-t)>=1 for i,r in enumerate(self.rows) if i!=skip): return True
        messagebox.showinfo('TapeCut','Keep cuts at least one second apart and away from the ends.')

    def add(self):
        if not self.path or self.job: return
        s=simpledialog.askstring('New shot','Time in H:MM:SS or seconds')
        if not s:return
        try: t=sum(float(x)*60**i for i,x in enumerate(reversed(s.split(':'))))
        except ValueError:return messagebox.showerror('TapeCut','Invalid time')
        if self.valid(t):
            row=dict(t=t,mode='Shot',why='Manual',manual_scene=True,reviewed=True)
            self.rows.append(row)
            self.rows.sort(key=lambda r:r['t'])
            self.filter.current(0)
            self.persist()
            self.refresh(self.rows.index(row))

    def queue_count(self):
        self.queue_btn.configure(text=f'Queue ({len(self.batch.ready())} ready)')

    def show_queue(self):
        if self.job:return
        self.player.pause()
        QueueWindow(self)

    def export_events_only(self):
        return self.only.get()

    def enqueue(self):
        if self.job or not self.path:return
        self.player.pause()
        if self.batch.find(self.path) and not messagebox.askyesno('Update approval','Replace this queue entry with the current review and export settings? Existing outputs are untouched.'):
            return
        try:
            self.batch.approve(self.path,self.rows,self.export_events_only(),self.tuned.get(),self.source,self.bounds,self.metadata)
        except (OSError,ValueError) as e:
            return messagebox.showerror('Approval failed',str(e))
        self.queue_count()
        self.status.set(f'{Path(self.path).name} approved. Review another tape or open Queue to export.')

    def edit_metadata(self):
        if self.job or not self.path:return
        self.player.pause()
        focus=self.tree.focus()
        t=self.rows[int(focus)]['t'] if focus else self.bounds[0]
        MetadataPanel(self,t)

    def save_metadata(self,data):
        md.validate(data)
        self.batch.invalidate(self.path,self.tuned.get())
        self.queue_count()
        if self.session_file:self.session_changed()
        else:md.write(md.file_for(self.path,self.tuned.get()),data)
        self.metadata=data

    def persist(self):
        self.batch.invalidate(self.path,self.tuned.get())
        self.queue_count()
        if self.session_file:return self.session_changed()
        save(self.path,self.rows,tuned=self.tuned.get())

    def write(self):
        if not self.path:return
        self.player.pause()
        last=self.destination.read_text(encoding='utf8') if self.destination.exists() else ''
        dest=filedialog.askdirectory(title='Choose a destination for this tape',initialdir=last or None)
        if dest:
            free=shutil.disk_usage(dest).free/1e9
            size=estimated_bytes(source_size(self.path),self.metadata)/1e9
            a,b=self.bounds
            count=len(self.metadata.get('highlights',[]))
            previous=self.batch.find(self.path)
            notice='Already exported. Create another copy?\n' if previous and previous['state']=='Done' else ''
            if not messagebox.askokcancel('Export tape',f'{notice}{dest}\n{stamp(a)} → {stamp(b)}\nAdditional highlights   {count}\nEstimated output   {size:.2f} GB\nFree space   {free:.1f} GB'):
                return
            self.destination.write_text(dest,encoding='utf8')
            only=self.export_events_only()
            def finished(folder):
                try:
                    self.batch.approve(self.path,self.rows,only,self.tuned.get(),self.source,
                                       self.bounds,self.metadata,completed=folder)
                    self.queue_count()
                except (ValueError,OSError) as exc:
                    return messagebox.showwarning('Export complete',f'Exported to {folder}. Could not record completion. {exc}')
                self.status.set(f'Exported to {folder}')
            self.run(lambda:export(self.path,self.rows,dest,only,self.bounds,self.metadata),finished,'Exporting the full tape…')

if __name__=='__main__':
    if sys.argv[1:]==['--self-test']:
        import smoke_windows
        from event_first import Workspace
        smoke_windows.run(Workspace,startup=False)
    else:
        # Classic review is retired. Old shortcuts to app.py open the event-first workspace.
        from event_first import Workspace
        root=tk.Tk()
        Workspace(root)
        root.mainloop()
