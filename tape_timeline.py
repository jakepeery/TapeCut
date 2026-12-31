"""A shared two-track timeline. Drag previews never mutate the review."""
import math
import tkinter as tk
from tkinter import ttk
from functools import lru_cache
from PIL import ImageTk, ImageOps
from engine import preview
from trim_ui import stamp
import metadata as md


def clock(t):
    n=round(t)
    return f'{n//3600}:{n//60%60:02}:{n%60:02}'


def filmstrip(events,left,span,width,length):
    """Anchor tiles to event edges so panning reuses the same source frames."""
    scale=width/span
    edges=[0,*(e['start'] for e in events),events[-1]['end'],length] if events else [0,length]
    for a,b in zip(edges,edges[1:]):
        if b<=left or a>=left+span or b<=a:continue
        count=max(1,round((b-a)*scale/64))
        step=(b-a)/count
        first=max(0,math.floor((left-a)/step))
        last=min(count,math.ceil((left+span-a)/step))
        for i in range(first,last):
            x=round((a+i*step-left)*scale)
            end=round((a+(i+1)*step-left)*scale)
            if min(width,end)-max(0,x)<10:continue
            yield x,end,round(a+(i+.5)*step,3)


@lru_cache(maxsize=384)
def thumbnail(path,source,t):
    # Source size and modification time invalidate cached frames on replacement.
    return preview(path,t).resize((128,96))


class TapeTimeline(tk.Canvas):
    gutter=62
    def __init__(self,parent,app,player,seek,move):
        super().__init__(parent,width=710,height=124,highlightthickness=0,bg='#132b40')
        self.app,self.player,self.seek,self.commit_move=app,player,seek,move
        self.source=None
        self.scope=None
        self.draft=[]
        self.scrollbar=None
        self.left=self.pos=0
        self.span=1
        self.handles=[]
        self.drag=None
        self.scroll_timer=None
        self.serial=0
        self.timer=None
        self.waiting=None
        self.strip_timer=self.pending_tile=None
        self.tiles={}
        self.bind('<Configure>',lambda _:self.paint())
        self.bind('<MouseWheel>',self.wheel)
        self.bind('<Motion>',self.hover)
        self.bind('<Button-1>',self.press)
        self.bind('<B1-Motion>',self.motion)
        self.bind('<ButtonRelease-1>',self.release)
        self.bind('<Escape>',self.cancel)
        self.bind('<Button-3>',lambda e:setattr(self,'pan',(e.x,self.left)))
        self.bind('<B3-Motion>',self.pan_move)
        self.bind('<Unmap>',self.hide)
        self.bind('<Map>',lambda _:self.paint())
        player.on_position=self.follow

    def add_scrollbar(self,padx=0):
        self.scrollbar=ttk.Scrollbar(self.master,orient='horizontal',command=self.scroll)
        self.scrollbar.pack(fill='x',padx=(padx+self.gutter,padx+3))
        self.scrollbar.set(0,1)

    def limits(self):
        return self.scope or (0,self.app.length)

    def scroll(self,action,value,units=None):
        if not self.app.path or self.drag:return
        lo,hi=self.limits()
        if action=='moveto':left=lo+float(value)*(hi-lo)
        else:left=self.left+int(value)*self.span*(.9 if units=='pages' else .08)
        self.view(left,self.span)

    def fit(self):
        lo,hi=self.limits()
        self.view(lo,hi-lo)

    def width(self):
        return max(1,self.winfo_width()-self.gutter-3)

    def x(self,t):
        return self.gutter+(t-self.left)*self.width()/self.span

    def at(self,x):
        return self.left+max(0,min(1,(x-self.gutter)/self.width()))*self.span

    def view(self,left,span):
        if not self.app.path:return
        lo,hi=self.limits()
        self.span=min(hi-lo,max(2.,span))
        self.left=max(lo,min(hi-self.span,left))
        self.paint()

    def zoom(self,factor,anchor):
        lo,hi=self.limits()
        span=min(hi-lo,max(2.,self.span*factor))
        self.view(anchor-(anchor-self.left)*span/self.span,span)

    def wheel(self,event):
        if not self.app.path or self.drag:return
        if event.state & 1:
            self.view(self.left-math.copysign(self.span/5,event.delta),self.span)
        else:
            self.zoom(.5 if event.delta>0 else 2,self.at(event.x))
        return 'break'

    def pan_move(self,event):
        if hasattr(self,'pan') and not self.drag:
            x,left=self.pan
            self.view(left+(x-event.x)*self.span/self.width(),self.span)

    def paint(self):
        self.delete('all')
        self.photos=[]
        self.handles=[]
        if not self.app.path:
            self.stop_strip()
            return
        lo,hi=self.limits()
        if self.source!=self.app.path:
            self.source=self.app.path
            self.left,self.span=lo,hi-lo
        end=self.left+self.span
        if self.scrollbar is not None:
            self.scrollbar.set((self.left-lo)/(hi-lo),(end-lo)/(hi-lo))
        w=self.gutter+self.width()
        def label(x,y,text,color='white',anchor='center'):
            self.create_text(x,y,text=text,fill=color,font=('Segoe UI',9),anchor=anchor)
        def box(a,b,y,h,color):
            l=max(self.gutter,self.x(a))
            r=min(w,self.x(b))
            if l<r:self.create_rectangle(l,y,r,y+h,fill=color,outline='#132b40')
            return l,r
        label(29,10,'−  Fit  +','#8aecd5')
        label(6,32,'Events','#c1f5ed','w')
        label(6,69,'Video','#cedce7','w')
        label(3,106,'Highlights','#ffdbac','w')
        for i in range(6):
            t=self.left+i*self.span/5
            text=clock(t) if self.span>=10 else f'{t:.2f}s'
            label(self.x(t),10,text,'#cedce7','w' if i==0 else 'e' if i==5 else 'center')
        active=self.app.current()
        for i,e in enumerate(self.app.events):
            if e['end']<self.left or e['start']>end:continue
            selected=self.scope==(e['start'],e['end']) if self.scope else e is active
            l,r=box(e['start'],e['end'],20,25,'#65dcc4' if selected else '#36627c')
            if r-l>21:label((l+r)/2,32,str(i+1),'#112c41' if selected else 'white')
            if self.scope:continue
            if i:self.handle('Event',e['start'],20,45,'#bbfff1')
            for j,s in enumerate(e['shots'] if len(e['shots'])>1 else []):
                if s['end']<self.left or s['start']>end:continue
                box(s['start'],s['end'],111,8,('#45637d','#354859')[j%2])
                if j:self.handle('Shot',s['start'],111,119,'#98c6e6')
        for i,(a,b,title) in enumerate(md.highlight_ranges(self.app.metadata),1):
            l,r=box(a,b,95,16,'#f2b559')
            # Show the title when the bar is wide enough, otherwise the number.
            text=title if title and r-l>8*len(title)+12 else str(i)
            if r-l>24:label((l+r)/2,103,text,'#142c40')
            elif r>=l:self.create_line(l,95,l,110,width=2,fill='#ffc770')
        for mark in self.draft if self.scope else [self.app.highlight_start]:
            if mark is not None and self.left<=mark<=end:
                self.create_line(self.x(mark),94,self.x(mark),121,width=3,fill='#ffda75')
        if self.winfo_ismapped():self.draw_strip()
        self.cursor(self.pos)

    def hide(self,event):
        self.stop_drag()
        self.stop_strip()
        self.tiles.clear()

    def stop_strip(self):
        if self.strip_timer is not None:
            self.after_cancel(self.strip_timer)
            self.strip_timer=None
        if self.pending_tile is not None:
            self.pending_tile.cancel()
            self.pending_tile=None

    def draw_strip(self):
        old,self.tiles=self.tiles,{}
        self.missing={}
        width=self.width()
        for x,end,t in filmstrip(self.app.events,self.left,self.span,width,self.app.length):
            key=(self.source,tuple(self.app.source),t)
            box=(max(0,x),min(width,end))
            if key in old:
                self.show_tile(key,x,end,old[key])
            else:
                self.create_rectangle(self.gutter+box[0],46,self.gutter+box[1]-1,93,
                                      fill='#233e52',outline='')
                self.missing[key]=(x,end)
        if self.missing and self.strip_timer is None:
            self.strip_timer=self.after(80,self.fill_strip)

    def fill_strip(self):
        self.strip_timer=None
        if self.pending_tile is not None:
            if not self.pending_tile.done():
                self.strip_timer=self.after(25,self.fill_strip)
                return
            key=self.pending_key
            try:frame=self.pending_tile.result()
            except Exception:frame=None
            self.pending_tile=None
            location=self.missing.pop(key,None)
            if location and frame is not None:self.show_tile(key,*location,frame)
        if self.missing:
            key=self.pending_key=next(iter(self.missing))
            self.pending_tile=self.app.pool.submit(thumbnail,*key)
            self.strip_timer=self.after(10,self.fill_strip)

    def show_tile(self,key,x,end,frame):
        self.tiles[key]=frame
        im=ImageOps.fit(frame,(end-x-1,48))
        im=im.crop((max(0,-x),0,min(im.width,self.width()-x),48))
        photo=ImageTk.PhotoImage(im,master=self)
        self.photos.append(photo)
        self.create_image(self.gutter+max(0,x),46,anchor='nw',image=photo,tags='thumbnail')
        self.tag_raise('playhead')

    def handle(self,kind,t,y,bottom,color):
        x=self.x(t)
        if self.gutter<=x<=self.gutter+self.width():
            self.handles.append((kind,t,x,y,bottom))
            self.create_line(x,y,x,bottom,fill=color,width=2)
            self.create_polygon(x-4,y,x+4,y,x,y+5,fill=color)

    def cursor(self,t):
        self.delete('playhead')
        if self.left<=t<=self.left+self.span:
            x=self.x(t)
            self.create_line(x,18,x,122,width=2,fill='#fff',tags='playhead')
            self.create_polygon(x-5,123,x+5,123,x,116,fill='white',tags='playhead')

    def follow(self,t):
        if self.drag or not self.winfo_ismapped():return
        self.pos=t
        if not self.left<=t<=self.left+self.span:self.view(t-self.span/2,self.span)
        else:self.cursor(t)

    def hit(self,x,y):
        return min((h for h in self.handles if h[3]<=y<=h[4] and abs(x-h[2])<=4),
                   default=None,key=lambda h:abs(x-h[2]))

    def hover(self,e):
        self.configure(cursor='sb_h_double_arrow' if self.hit(e.x,e.y) else
                       'hand2' if e.x<self.gutter and e.y<20 else 'crosshair')

    def press(self,e):
        if not self.app.path or self.app.job:return
        if e.x<self.gutter:
            if e.y<20:
                if 16<=e.x<=44:self.fit()
                else:self.zoom(2 if e.x<16 else .5,self.pos if self.left<=self.pos<=self.left+self.span else self.at(self.winfo_width()/2))
            return
        self.focus_set()
        self.player.pause()
        self.player.clear('Scrubbing…')
        self.drag=(e.x,self.hit(e.x,e.y),self.pos,self.left)
        self.motion(e)

    def motion(self,e):
        if not self.drag:return
        if self.scroll_timer is not None:
            self.after_cancel(self.scroll_timer)
            self.scroll_timer=None
        self.scrub(e.x)
        start,handle,_,left=self.drag
        moving=not handle or abs(e.x-start)>=3 or left!=self.left
        lo,hi=self.limits()
        if moving and self.span<hi-lo and self.edge_speed(e.x):
            self.scroll_timer=self.after(240,lambda:self.scroll_edge(e.x))

    def edge_speed(self,x):
        offset=x-self.gutter
        if offset<24:return max(-1,(offset-24)/24)
        if offset>self.width()-24:return min(1,(offset-self.width()+24)/24)
        return 0

    def scroll_edge(self,x):
        self.scroll_timer=None
        if not self.drag:return
        old=self.left
        self.view(old+self.span*.025*self.edge_speed(x),self.span)
        self.scrub(x)
        if self.left!=old:
            self.scroll_timer=self.after(50,lambda:self.scroll_edge(x))

    def scrub(self,pointer):
        x,handle,_,left=self.drag
        t=self.at(pointer)
        if handle and abs(x-pointer)<3 and self.left==left:t=handle[1]
        self.pos=t
        self.cursor(t)
        self.delete('guide')
        text=('Move '+handle[0].lower() if handle else 'Seek')+'   '+stamp(t)
        x=max(145,min(self.x(t),self.winfo_width()-90))
        self.create_rectangle(x-85,0,x+85,18,fill='#132b40',outline='',tags='guide')
        self.create_text(x,9,text=text,fill='white',tags='guide')
        self.waiting=t
        if not getattr(self,'rendering',False):
            self.rendering=True
            serial=self.serial
            self.timer=self.after(35,lambda:self.render_frame() if serial==self.serial else None)

    def render_frame(self):
        if self.waiting is None or not self.drag:return
        t,self.waiting=self.waiting,None
        self.rendering=True
        serial=self.serial
        future=self.player.worker.submit(preview,self.app.path,min(t,max(0,self.app.length-.1)))
        def done():
            if serial!=self.serial:return
            if not future.done():
                self.timer=self.after(25,done)
                return
            self.rendering=False
            try:im=future.result()
            except Exception:im=None
            if im is not None:
                self.photo=ImageTk.PhotoImage(im.resize(self.player.picture_size()))
                screen=self.player.screen
                screen.delete('all')
                w,h=self.player.viewport()
                screen.create_image(w/2,h/2,image=self.photo)
            self.render_frame()
        self.timer=self.after(25,done)

    def stop_drag(self):
        if self.scroll_timer is not None:
            self.after_cancel(self.scroll_timer)
            self.scroll_timer=None
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer=None
        self.serial+=1
        self.rendering=False
        self.drag=self.waiting=None
        self.delete('guide')

    def cancel(self,event):
        if self.drag:
            t=self.drag[2]
            self.left=self.drag[3]
            self.stop_drag()
            self.pos=t
            self.paint()
            self.seek(t)
            return 'break'

    def release(self,e):
        if not self.drag:return
        x,handle,old,left=self.drag
        self.stop_drag()
        t=self.at(e.x)
        if handle and (abs(e.x-x)>=3 or self.left!=left):
            kind,start=handle[:2]
            t=round(t,3)
            if not self.commit_move(kind,start,t):t=old
            self.pos=t
            self.paint()
        elif handle:t=handle[1]
        self.seek(t)
