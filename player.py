"""Short local previews. Only the active window is kept in memory."""
import time
import tkinter as tk
from tkinter import ttk
import tempfile
import subprocess
import wave
import winsound
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from engine import ff,np,CACHE
import tapes
from PIL import Image, ImageTk

RATE = 24
SIZE = (400, 300)
STRIDE = 3 * SIZE[0] * SIZE[1]
SAMPLE = 24000
SLOW_SECONDS = 2.5  # same as previews.SLOW_SECONDS; a window slower than this is reported

def preview_audio(samples,level):
    if level>=100:return samples
    if level<=0:return b''
    return np.rint(np.frombuffer(samples,'<i2')*(level/100)).astype('<i2').tobytes()

def box_at(boxes,t,reach=.3):
    """The box whose time is nearest t, or None when none is within `reach` seconds.

    A box is only right for the frame it was found in. Tried with a reach of a
    second (2026-12-30): when the camera moved, the box sat on the wrong person.
    """
    near=[(abs(when-t),box) for when,box in boxes if abs(when-t)<=reach]
    return min(near,key=lambda item:item[0])[1] if near else None

def saved_volume():
    try:return max(0,min(100,int((CACHE/'preview-volume.txt').read_text())))
    except (OSError,ValueError):return 100

def decode(path, start, end):
    """Raw 24 fps RGB frames and 24 kHz mono samples for [start, end).

    A virtual tape is decoded piece by piece. Each piece is trimmed or padded to
    its exact frame and sample count so sound stays with the picture after a seam.
    """
    if not tapes.is_tape(path):
        return decode_file(path, start, end)
    frames, audio = [], []
    for source, begin, seconds, _ in tapes.spans(path, start, end):
        picture, sound = decode_file(source, begin, begin + seconds)
        frame_bytes = max(1, round(seconds * RATE)) * STRIDE
        sample_bytes = round(seconds * SAMPLE) * 2
        if len(picture) < frame_bytes:
            # Repeat the last decoded frame to fill a short read.
            missing = (frame_bytes - len(picture)) // STRIDE
            picture = picture[:len(picture) // STRIDE * STRIDE] + picture[-STRIDE:] * missing
        frames.append(picture[:frame_bytes])
        audio.append(sound[:sample_bytes].ljust(sample_bytes, b'\0'))
    return b''.join(frames), b''.join(audio)


def decode_file(path, start, end):
    # A capture with a preview copy plays from the copy (see previews.py).
    import previews
    path = previews.playable(path)
    # One input seek for both tracks. Normalize timestamps to the requested window.
    seconds = end - start
    # The preview is 400x300, so the decoder may skip its smoothing pass and take
    # shortcuts: about a fifth faster on a 1080p H.264 MP4 (0.81 s to 0.66 s for this
    # window, measured 2026-12-30) with no visible difference at this size.
    cmd = ff('-v','error','-skip_loop_filter','all','-flags2','+fast','-ss',start,'-i',path,
             '-map','0:v:0','-t',seconds,'-vf',
             'fps=24:start_time=0,scale=400:300:flags=bilinear',
             '-pix_fmt','rgb24','-f','rawvideo','pipe:1')
    video = cmd.copy()
    cmd += ['-map','0:a:0','-t',str(seconds),'-af',
            'aresample=24000:async=1:first_pts=0','-ac','1','-f','s16le','pipe:2']
    def run(args):
        return subprocess.run(args,capture_output=True,timeout=20,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    cmd[cmd.index('error')]='quiet'
    result = run(cmd)
    if result.returncode:
        result = run(video)
        audio = b''
    else:
        audio = result.stderr
    if result.returncode:
        raise ValueError(result.stderr.decode(errors='replace')[-160:] or 'No readable frames')
    if len(result.stdout)<STRIDE:raise ValueError('No readable frames')
    return result.stdout, audio

class Player(ttk.Frame):
    def __init__(self, parent, move):
        super().__init__(parent)
        self.worker = ThreadPoolExecutor(1)
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = Path(self.tmp.name)/'play.wav'
        self.future = self.timer = self.pending = None
        self.frames = self.audio = b''
        self.pos = self.cut = self.start = 0
        self.playing = False
        # [(tape time, (x, y, w, h) as fractions of the picture)] to outline while
        # the playhead is near each time. The People window marks a face with it.
        self.boxes = []
        # Called with (path, seconds) when a window took previews.SLOW_SECONDS or
        # longer to load, so the app can suggest a preview copy.
        self.on_slow = None
        root=self._root()
        if not hasattr(root,'preview_level'):
            root.preview_level=tk.DoubleVar(root,value=saved_volume())
            root.preview_mute=tk.BooleanVar(root)
        self.volume=root.preview_level
        self.muted=root.preview_mute
        self.volume_job=None
        self.loop = tk.BooleanVar()
        self.compare = tk.BooleanVar()
        self.screen = tk.Canvas(self,width=716,height=330,bg='#101e2b',highlightthickness=0)
        self.screen.pack()
        self.track = tk.Canvas(self,width=716,height=54,bg='#17314a',highlightthickness=0)
        self.track.pack()
        self.track.bind('<Button-1>',self.scrub)
        self.track.bind('<B1-Motion>',self.scrub)
        controls = ttk.Frame(self)
        controls.pack(pady=(8,0))
        self.button = ttk.Button(controls,text='Play',width=6,command=self.toggle)
        self.button.pack(side='left')
        for text, action in [('Replay',self.replay),('To cut',lambda:self.seek(self.cut)),
                             ('Set cut here',lambda:move(self.pos) if self.frames else None)]:
            button=ttk.Button(controls,text=text,command=action)
            button.pack(side='left',padx=2)
            if text=='To cut':self.to_cut=button
            if text=='Set cut here':self.set_cut=button
        for label,var,cmd in [('Loop',self.loop,None),
                              ('Compare',self.compare,self.redraw)]:
            check=ttk.Checkbutton(controls,text=label,variable=var,command=cmd)
            check.pack(side='left',padx=3)
            if label=='Compare':self.compare_button=check
        soundbar=ttk.Frame(self)
        soundbar.pack(pady=(5,0))
        ttk.Label(soundbar,text='Preview volume').pack(side='left')
        self.slider=ttk.Scale(soundbar,from_=0,to=100,variable=self.volume,length=180)
        self.slider.pack(side='left',padx=8)
        self.percent=ttk.Label(soundbar,width=5,text=f'{self.volume.get():.0f}%')
        self.percent.pack(side='left')
        ttk.Checkbutton(soundbar,text='Mute',variable=self.muted,command=self.sound).pack(side='left')
        self.volume_trace=self.volume.trace_add('write',self.adjust_volume)
        self.clear('Select a boundary')

    def adjust_volume(self,*args):
        self.percent.configure(text=f'{self.volume.get():.0f}%')
        if self.volume_job:self.after_cancel(self.volume_job)
        self.volume_job=self.after(80,self.apply_volume)

    def apply_volume(self):
        self.volume_job=None
        if self.playing:self.sound()
        try:(CACHE/'preview-volume.txt').write_text(str(round(self.volume.get())))
        except OSError:pass

    def pause(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        self.playing = False
        self.button.configure(text='Play')
        winsound.PlaySound(None,0)

    def clear(self, text):
        self.pause()
        if self.pending is not None:
            self.after_cancel(self.pending)
            self.pending = None
        if self.future:
            self.future.cancel()
            self.future = None
        self.frames = self.audio = b''
        self.screen.delete('all')
        self.track.delete('all')
        w,h=self.viewport()
        self.screen.create_text(w/2,h/2,text=text,fill='white',width=640,tags='notice')

    def enable_resize(self):
        self.screen.configure(width=1,height=1)
        self.screen.pack_configure(fill='both',expand=True)
        self.track.configure(width=1)
        self.track.pack_configure(fill='x')
        self.screen.bind('<Configure>',self.resize)

    def viewport(self):
        w,h=self.screen.winfo_width(),self.screen.winfo_height()
        return (w,h) if min(w,h)>1 else (716,330)

    def resize(self,event):
        if self.frames:self.redraw()
        elif self.screen.find_withtag('notice'):
            self.screen.coords('notice',event.width/2,event.height/2)

    def load(self,path,cut,length,*,position=None,autoplay=False,lower=0):
        self.clear('Preparing preview…')
        self.cut = cut
        self.start = max(lower,cut-5)
        # Keep the lead-in available to scrub or replay, but show the cut first.
        self.pos = cut if position is None else position
        self.compare.set(False)
        def timed():
            began = time.monotonic()
            found = decode(path,self.start,min(length,cut+5))
            return found,time.monotonic()-began
        def begin():
            self.future = self.worker.submit(timed)
            wait()
        def wait():
            if not self.future.done():
                self.pending = self.after(30,wait)
                return
            self.pending = None
            try:
                (self.frames,self.audio),took = self.future.result()
                self.end = self.start + (len(self.frames)//STRIDE-1)/RATE
                if position is None:
                    self.pos = max(self.start,min(self.end,cut))
                    self.redraw()
                else:self.seek(position)
                if autoplay:self.toggle()
                if self.on_slow and took>=SLOW_SECONDS:self.on_slow(path,took)
            except Exception as e:
                self.clear('Preview unavailable  '+str(e))
        self.pending = self.after(100,begin)

    def image(self,t,size):
        n = min(len(self.frames)//STRIDE-1,max(0,round((t-self.start)*RATE)))
        im = Image.frombytes('RGB',SIZE,self.frames[n*STRIDE:(n+1)*STRIDE])
        return ImageTk.PhotoImage(im.resize(size,Image.Resampling.BILINEAR))

    def picture_size(self):
        w,h=self.viewport()
        h=max(1,min(h,int(w*.75)))
        return round(h*4/3),h

    def redraw(self):
        if not self.frames: return
        if getattr(self,'on_position',None):self.on_position(self.pos)
        self.screen.delete('all')
        w,h=self.viewport()
        size=self.picture_size()
        if self.compare.get():
            self.pause()
            side=max(1,min((w-12)//2,size[0]))
            self.photos = [self.image(self.cut+d,(side,max(1,round(side*.75)))) for d in (-1,1)]
            for i,label in enumerate(('BEFORE  −1 s','AFTER  +1 s')):
                self.screen.create_image(w*(.25+i*.5),h/2,image=self.photos[i])
                self.screen.create_text(w*(.25+i*.5),16,text=label,fill='white')
        else:
            self.photos = [self.image(self.pos,size)]
            self.screen.create_image(w/2,h/2,image=self.photos[0])
            box = box_at(self.boxes,self.pos)
            if box:
                left,top = w/2-size[0]/2,h/2-size[1]/2
                x,y,bw,bh = box
                # Dark under light, so the outline shows on any picture.
                for colour,width in (('#101e2b',5),('#ffd84a',3)):
                    self.screen.create_rectangle(left+x*size[0],top+y*size[1],left+(x+bw)*size[0],
                                                 top+(y+bh)*size[1],outline=colour,width=width)
        c = self.track
        c.delete('all')
        def x(t): return 16+(w-32)*(t-self.start)/max(1/RATE,self.end-self.start)
        c.create_line(16,18,w-16,18,width=5,fill='#527082')
        c.create_line(16,18,x(self.pos),18,width=5,fill='#67dbc2')
        k = x(self.cut)
        c.create_line(k,4,k,30,width=3,fill='#ffba66')
        p = x(self.pos)
        c.create_oval(p-6,12,p+6,24,fill='white',outline='')
        t = round(self.pos*1000)
        clock = f'{t//3600000:02}:{t//60000%60:02}:{t//1000%60:02}.{t%1000:03}'
        c.create_text(16,40,text=clock,anchor='w',fill='white')
        c.create_text(w/2,40,text=f'{self.pos-self.cut:+.2f} s from {getattr(self,"anchor_label","cut")}',fill='#ffba66')
        c.create_text(w-16,40,text='24 fps' if self.audio else 'Silent preview',anchor='e',fill='white')

    def scrub(self,e):
        if self.frames:
            self.seek(self.start+(e.x-16)/max(1,self.viewport()[0]-32)*(self.end-self.start))

    def seek(self,t):
        if not self.frames: return
        self.pause()
        self.compare.set(False)
        self.pos = max(self.start,min(self.end,self.start+round((t-self.start)*RATE)/RATE))
        self.redraw()

    def sound(self):
        winsound.PlaySound(None,0)
        level=round(self.volume.get())
        if self.playing and self.audio and not self.muted.get() and level:
            try:
                with wave.open(str(self.wav),'wb') as w:
                    w.setparams((1,2,SAMPLE,0,'NONE','NONE'))
                    w.writeframes(preview_audio(self.audio[2*round((self.pos-self.start)*SAMPLE):],level))
                winsound.PlaySound(str(self.wav),winsound.SND_FILENAME|winsound.SND_ASYNC|winsound.SND_NODEFAULT)
            except (OSError,RuntimeError):
                self.audio = b''

    def toggle(self):
        if not self.frames: return
        if self.playing: return self.pause()
        self.compare.set(False)
        if self.pos>=self.end: self.pos=self.start
        self.playing=True
        self.button.configure(text='Pause')
        self.sound()
        self.origin=time.monotonic()-self.pos
        self.tick()

    def tick(self):
        self.timer=None
        self.pos=min(self.end,time.monotonic()-self.origin)
        self.redraw()
        if self.pos>=self.end:
            self.pause()
            if self.loop.get(): self.replay()
            elif getattr(self,"on_end",None): self.on_end()
        else:
            self.timer=self.after(max(1,round(1000*(self.origin+self.pos+1/RATE-time.monotonic()))),self.tick)

    def replay(self):
        self.seek(self.start)
        self.toggle()

    def close(self):
        self.volume.trace_remove('write',self.volume_trace)
        if self.volume_job:self.after_cancel(self.volume_job)
        self.clear('')
        self.worker.shutdown(wait=False,cancel_futures=True)
        self.tmp.cleanup()
