"""Preview and edit both tape limits independently of the cut list."""
import tkinter as tk
from tkinter import ttk,messagebox
from player import Player,RATE
import trim

def stamp(t):
    s=round(t*1000)
    return f'{s//3600000:02}:{s//60000%60:02}:{s//1000%60:02}.{s%1000:03}'

def parse(value):
    pieces=value.strip().split(':')
    if not 1<=len(pieces)<=3:raise ValueError
    numbers=[float(p) for p in pieces]
    if any(n<0 for n in numbers) or any(n>=60 for n in numbers[1:]):raise ValueError
    return round(sum(n*60**i for i,n in enumerate(reversed(numbers))),3)

class TapeOverview(ttk.Frame):
    """The whole tape as one strip, for finding where the real recording starts and ends.

    Colours come from the cached scan: blue for the capture card's no-signal screen,
    near-black for black, teal for picture, and a white line for the sound level, so
    blank stretches stand out. Drag along the strip to see single frames anywhere in
    the tape; letting go calls on_look(t). The START and END markers can be dragged
    too; on_marker(index, t, done) reports each move.
    """
    WIDTH, HEIGHT, GRAB = 760, 70, 7
    COLOURS = {'blue': '#2d5bd2', 'black': '#202428', 'picture': '#2f9c86'}

    def __init__(self, parent, path, length, on_look, on_marker):
        super().__init__(parent)
        from concurrent.futures import ThreadPoolExecutor
        self.path, self.length = path, max(length, 1e-3)
        self.on_look, self.on_marker = on_look, on_marker
        self.markers = [0.0, length]
        self.position = None
        self.dragging = None  # None, 'look', 0 (START) or 1 (END)
        self.canvas = tk.Canvas(self, width=self.WIDTH, height=self.HEIGHT, bg='#132b40',
                                highlightthickness=0, cursor='sb_h_double_arrow')
        self.canvas.pack(side='left')
        self.thumb = ttk.Label(self, text='Drag along the strip\nto look anywhere', anchor='center',
                               justify='center', width=24)
        self.thumb.pack(side='left', padx=(8, 0), fill='y')
        self.time = ttk.Label(self, text='', width=13)
        self.time.pack(side='left', padx=6)
        self.pool = ThreadPoolExecutor(1)
        self.wanted = self.job = None
        self.photo = None
        self.draw_strip()
        self.canvas.bind('<ButtonPress-1>', self.press)
        self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<ButtonRelease-1>', self.release)

    def x(self, t):
        return round(t / self.length * (self.WIDTH - 1))

    def t(self, x):
        return min(self.length, max(0.0, x / (self.WIDTH - 1) * self.length))

    def draw_strip(self):
        """Colour each column by what most of its scan samples show."""
        from engine import base, np
        c = self.canvas
        try:
            with np.load(base(self.path).with_suffix('.npz')) as z:
                f, db = z['f'], z['db']
        except (OSError, KeyError, ValueError):
            c.create_text(self.WIDTH // 2, self.HEIGHT // 2, fill='white',
                          text='Scan this tape to see its picture and sound here.')
            return
        if not len(f):
            return
        _, light, contrast, texture, blue = f.T
        kind = np.where((blue > 80) & (contrast < 8) & (texture < 4), 0,
                        np.where((light < 25) & (contrast < 2), 1, 2))
        names = ('blue', 'black', 'picture')
        edges = np.linspace(0, len(f), self.WIDTH + 1).astype(int)
        level = np.clip((np.asarray(db, 'f') + 60) / 60, 0, 1) if len(db) else None
        points = []
        for col in range(self.WIDTH):
            lo, hi = edges[col], max(edges[col] + 1, edges[col + 1])
            colour = self.COLOURS[names[int(np.bincount(kind[lo:hi], minlength=3).argmax())]]
            c.create_line(col, 0, col, self.HEIGHT, fill=colour)
            if level is not None:
                a, b = min(lo, len(level) - 1), min(hi, len(level))
                loudness = float(level[a:b].max()) if b > a else 0.0
                points += [col, self.HEIGHT - 4 - loudness * (self.HEIGHT - 12)]
        if len(points) >= 4:
            c.create_line(*points, fill='#e8eef2', width=1)

    def set_markers(self, start, end):
        self.markers = [start, end]
        self.draw_marks()

    def set_position(self, t):
        self.position = t
        self.draw_marks()

    def draw_marks(self):
        c = self.canvas
        c.delete('mark')
        if self.position is not None:
            x = self.x(self.position)
            c.create_line(x, 0, x, self.HEIGHT, fill='#ffd54a', width=2, tags='mark')
        for i, (t, colour, name) in enumerate(zip(self.markers, ('#5ee07a', '#ff6b6b'), ('START', 'END'))):
            x = self.x(t)
            c.create_line(x, 0, x, self.HEIGHT, fill=colour, width=3, tags='mark')
            anchor = 'nw' if i == 0 else 'ne'
            c.create_text(x + (4 if i == 0 else -4), 3, text=name, fill=colour, anchor=anchor,
                          font=('Segoe UI', 8, 'bold'), tags='mark')

    def press(self, event):
        near = [i for i, t in enumerate(self.markers) if abs(self.x(t) - event.x) <= self.GRAB]
        self.dragging = min(near, key=lambda i: abs(self.x(self.markers[i]) - event.x)) if near else 'look'
        self.drag(event)

    def drag(self, event):
        t = self.t(event.x)
        if self.dragging in (0, 1):
            self.markers[self.dragging] = t
            self.on_marker(self.dragging, t, False)
        self.position = t
        self.draw_marks()
        self.time.configure(text=stamp(t))
        self.show_frame(t)

    def release(self, event):
        t = self.t(event.x)
        if self.dragging in (0, 1):
            self.on_marker(self.dragging, t, True)
        elif self.dragging == 'look':
            self.on_look(t)
        self.dragging = None

    def show_frame(self, t):
        """Show one frame at t. Only the newest request is decoded."""
        self.wanted = t
        if self.job is None:
            self.fetch()

    def fetch(self):
        from engine import preview
        t, self.wanted = self.wanted, None
        self.job = self.pool.submit(preview, self.path, t)
        self.after(40, self.collect)

    def collect(self):
        if not self.winfo_exists():
            return
        if not self.job.done():
            self.after(40, self.collect)
            return
        try:
            from PIL import ImageTk
            image = self.job.result().resize((176, 132))
            self.photo = ImageTk.PhotoImage(image)
            self.thumb.configure(image=self.photo, text='')
        except Exception:  # noqa: BLE001 - a frame that will not decode just keeps the last picture
            pass
        self.job = None
        if self.wanted is not None:
            self.fetch()

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


class Limits(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app.r)
        self.app=app
        self.title('TapeCut    /    Set export range')
        self.transient(app.r)
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.grab_set()
        self.active=0
        self.values=[tk.StringVar(),tk.StringVar()]
        self.header=ttk.Label(self,font=('Segoe UI',13,'bold'),padding=8)
        self.header.pack()
        self.overview=TapeOverview(self,app.path,app.length,self.look,self.drag_marker)
        self.overview.pack(padx=12,pady=(0,8))
        self.player=Player(self,self.place)
        self.player.on_position=self.overview.set_position
        self.player.pack(padx=12)
        self.player.set_cut.configure(text='Set marker here')
        marks=ttk.Frame(self)
        marks.pack(pady=(4,0))
        for i,name in enumerate(('START','END')):
            ttk.Button(marks,text=f'Set {name} here',command=lambda i=i:self.mark(i)).pack(side='left',padx=4)
        ttk.Label(self,text='Drag along the strip to look anywhere in the tape, or drag START and END on it. '
                  'Blue is no signal, dark is black, the white line is sound.',padding=6).pack()
        grid=ttk.Frame(self)
        grid.pack()
        for i,name in enumerate(('START','END')):
            ttk.Label(grid,text=name,font=('Segoe UI',10,'bold')).grid(row=i,column=0,padx=8)
            ttk.Entry(grid,width=16,textvariable=self.values[i]).grid(row=i,column=1,padx=6,pady=4)
            for j,(label,cmd) in enumerate([('Preview',lambda i=i:self.preview(i)),
                    ('−0.125 s',lambda i=i:self.preview(i,-.125)),
                    ('+0.125 s',lambda i=i:self.preview(i,.125))]):
                ttk.Button(grid,text=label,command=cmd).grid(row=i,column=j+2,padx=3,pady=2)
        bar=ttk.Frame(self,padding=10)
        bar.pack(fill='x')
        for name,values in [('Auto trim',app.auto_bounds),('Full tape',(0,app.length))]:
            ttk.Button(bar,text=name,command=lambda v=values:self.reset(v)).pack(side='left',padx=3)
        ttk.Button(bar,text='Save range',command=self.apply).pack(side='right',padx=3)
        ttk.Button(bar,text='Cancel',command=self.close).pack(side='right',padx=3)
        self.bind('<Escape>',lambda e:self.close())
        self.bind('<Left>',lambda e:self.step(e,-1))
        self.bind('<Right>',lambda e:self.step(e,1))
        self.reset(app.bounds)

    def step(self,event,d):
        if not isinstance(event.widget,ttk.Entry):
            self.player.seek(self.player.pos+d/RATE)

    def reset(self,values):
        for var,t in zip(self.values,values):var.set(stamp(t))
        self.preview(self.active)

    def read(self,i):
        try:t=parse(self.values[i].get())
        except (ValueError,OverflowError):raise ValueError('Enter H:MM:SS.sss or seconds.')
        if not 0<=t<=round(self.app.length,3):raise ValueError('Choose a time within the tape.')
        return min(t,self.app.length)

    def preview(self,i,delta=0):
        try:t=self.read(i)
        except ValueError as e:return messagebox.showerror('Marker',str(e),parent=self)
        t=min(self.app.length,max(0,t+delta))
        self.active=i
        self.values[i].set(stamp(t))
        self.header.configure(text=('START' if i==0 else 'END')+'    /    '+stamp(t))
        self.show_markers()
        self.player.load(self.app.path,t,self.app.length)

    def show_markers(self):
        """Draw both typed times on the whole-tape strip, skipping one that does not parse yet."""
        times=[]
        for i in range(2):
            try:times.append(self.read(i))
            except ValueError:times.append(self.overview.markers[i])
        self.overview.set_markers(*times)

    def look(self,t):
        """Load the player wherever the user let go on the strip, without moving a marker."""
        self.header.configure(text='Looking at    '+stamp(t))
        self.player.load(self.app.path,t,self.app.length)

    def drag_marker(self,i,t,done):
        """START or END dragged on the strip; when let go, preview it in the player."""
        self.values[i].set(stamp(t))
        if done:self.preview(i)

    def mark(self,i):
        """Set START or END to the player's current frame."""
        t=round(self.player.pos,3)
        self.active=i
        self.values[i].set(stamp(t))
        self.header.configure(text=('START' if i==0 else 'END')+'    /    '+stamp(t))
        self.show_markers()

    def place(self,t):
        self.values[self.active].set(stamp(t))
        self.preview(self.active)

    def apply(self):
        try:
            bounds=trim.validate((self.read(0),self.read(1)))
            if bounds!=self.app.bounds:
                self.app.batch.invalidate(self.app.path,None)
                if not self.app.session_file:trim.save(self.app.path,bounds)
                self.app.bounds=bounds
                self.app.queue_count()
                self.app.refresh()
                if self.app.session_file:self.app.session_changed()
                else:self.app.status.set('Export range saved for both grouping modes. Reapprove any pending queue entry.')
        except (OSError,ValueError) as e:return messagebox.showerror('Export range',str(e),parent=self)
        self.close()

    def close(self):
        self.overview.close()
        self.player.close()
        self.destroy()

class Gap(tk.Toplevel):
    """The event editor keeps the selected event pinned while browsing nearby footage."""
    def __init__(self,app,lo,hi,*,event_index=None,position=None):
        super().__init__(app.r)
        self.app,self.lo,self.hi=app,lo,hi
        self.event_index=event_index
        self.transient(app.r)
        self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.player=Player(self,lambda t:self.insert('Event'))
        self.player.on_end=self.more
        self.player.set_cut.configure(text='Add event here')
        if event_index is None:
            self.title('TapeCut    /    Review gap')
            ttk.Label(self,text=f'{stamp(lo)}    —    {stamp(hi)}    /    Drag here to jump through the entire gap',padding=10).pack()
            self.scale=ttk.Scale(self,from_=lo,to=hi,command=lambda value:self.jump(float(value)))
            self.scale.pack(fill='x',padx=12)
        else:
            from tape_timeline import TapeTimeline
            self.title('TapeCut    /    Edit event')
            self.geometry('920x720')
            self.minsize(760,610)
            self.player.enable_resize()
            self.header=ttk.Label(self,font=('Segoe UI',13,'bold'),padding=6)
            self.header.pack()
            self.player.set_cut.pack_forget()
            self.player.to_cut.configure(text='Go to start',command=lambda:self.jump(self.event()['start']))
            self.timeline=TapeTimeline(self,app,self.player,self.jump,self.drag_cut)
            self.timeline.pack(padx=12,fill='x')
            self.timeline.add_scrollbar(padx=12)
            strip=ttk.Frame(self)
            strip.pack(fill='x',padx=12)
            for label,fn in [('Mark start',app.mark_highlight),('Save end',app.finish_highlight)]:
                ttk.Button(strip,text=label,command=lambda fn=fn:self.highlight(fn)).pack(side='left')
            self.feedback=ttk.Label(strip,text='Highlights   /   Mark a range to export an extra MP4.',padding=4,wraplength=480)
            self.feedback.pack(side='left')
            self.update_title()
        self.player.pack(padx=12,pady=4,expand=True,fill='both')
        bar=ttk.Frame(self,padding=6)
        bar.pack()
        actions=[('Back 30 s',lambda:self.jump(self.player.pos-30)),
                 ('Back 10 s',lambda:self.jump(self.player.pos-10)),
                 ('Back 5 s',lambda:self.jump(self.player.pos-5)),
                 ('Ahead 5 s',lambda:self.jump(self.player.pos+5))]
        if event_index is None:
            actions.append(('Add shot here',lambda:self.insert('Shot')))
        else:
            actions.extend([('Go to end',lambda:self.jump(self.event()['end'])),
                            ('Set start here',lambda:self.commit('start')),
                            ('Split event here',lambda:self.commit('split')),
                            ('Set end here',lambda:self.commit('end'))])
        for name,action in [*actions,('Close',self.close)]:
            ttk.Button(bar,text=name,command=action,padding=(4,6),width=-1).pack(side='left',padx=2)
        self.bind('<Left>',lambda e:self.player.seek(self.player.pos-1/RATE))
        self.bind('<Right>',lambda e:self.player.seek(self.player.pos+1/RATE))
        self.bind('<Escape>',lambda e:self.close())
        self.jump(lo if position is None else position)

    def event(self):
        return self.app.events[self.event_index]

    def highlight(self,fn):
        fn(self.player)
        self.feedback.configure(text=self.app.status.get())
        self.timeline.paint()

    def update_title(self):
        e=self.event()
        self.header.configure(text=f"Editing event {self.event_index+1}     /     {stamp(e['start'])}  –  {stamp(e['end'])}")

    def drag_cut(self,kind,old,t):
        ok=self.app.drag_cut(kind,old,t)
        self.feedback.configure(text=self.app.status.get())
        if ok:
            self.update_title()
            self.app.boundary('start')
        return ok

    def commit(self,action):
        if not self.player.frames:return
        self.player.pause()
        t=round(self.player.pos,3)
        if action=='split':
            ok=self.app.split_at(t)
        else:
            ok=self.app.move_cut(t,from_editor=True,edge=action)
        if ok:self.close()
        else:self.feedback.configure(text=self.app.status.get())

    def jump(self,t,play=False):
        if self.event_index is None:
            lo,hi=self.lo,self.hi
        else:
            lo,hi=0,self.app.length
        t=max(lo,min(hi-.1,t))
        center=min(hi,max(lo+5,t))
        if self.event_index is None:self.scale.configure(value=t)
        self.player.load(self.app.path,center,hi,position=t,autoplay=play,lower=lo)
        if self.event_index is not None:
            e=self.event()
            marker=min((e['start'],e['end']),key=lambda point:abs(point-t))
            self.player.cut=marker
            self.player.pos=t
            self.player.compare_button.state(['!disabled' if abs(center-marker)<=4 else 'disabled'])

    def more(self):
        limit=self.hi if self.event_index is None else self.app.length
        if self.player.end<limit-.15 and self.player.end>self.player.start+1:
            self.jump(self.player.end+1/RATE,True)

    def insert(self,mode):
        if not self.player.frames:return
        self.player.pause()
        t=round(self.player.pos,3)
        a=self.app
        if not self.lo<t<self.hi or not a.valid(t):return
        row=dict(t=t,mode=mode,why='Manual',reviewed=True)
        if mode=='Shot':row['manual_scene']=True
        a.rows.append(row)
        a.rows.sort(key=lambda r:r['t'])
        a.filter.current(0)
        a.persist()
        a.refresh(a.rows.index(row))
        self.close()

    def close(self):
        self.player.close()
        self.destroy()
