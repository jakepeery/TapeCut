"""Manual join review. A successful check applies only to the exact previewed settings."""
import tempfile
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import ttk, messagebox, filedialog

from player import Player
from PIL import ImageTk
from trim_ui import stamp, parse
from tape_join import prepare, render, verify, boundary_picture
import carry_edits
import tapes


class SaveButtons:
    """Enable or disable both save buttons with one call."""

    def __init__(self, *buttons):
        self.buttons = buttons

    def state(self, spec):
        for button in self.buttons:
            button.state(spec)


class JoinWindow(tk.Toplevel):
    def __init__(self,catalog,paths):
        super().__init__(catalog.window)
        self.catalog=catalog
        self.paths=paths
        self.tmp=tempfile.TemporaryDirectory()
        self.join=self.original=self.pending=None
        self.revision=0
        self.controls=[]
        self.title('TapeCut   /   Join tapes')
        self.transient(catalog.window)
        self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.bind('<Escape>',lambda _:self.close())
        head=tk.Frame(self,bg='#17314a',padx=15,pady=10)
        head.pack(fill='x')
        tk.Label(head,text=f'{paths[0].name}    →    {paths[1].name}',fg='white',
                 bg='#17314a',font=('Segoe UI',14,'bold')).pack(side='left')
        self.step=tk.Label(head,text='1   Find overlap',fg='#9be8d8',bg='#17314a',font=('Segoe UI',11,'bold'))
        self.step.pack(side='right')
        body=ttk.Frame(self,padding=12)
        body.pack(fill='both')
        self.player=Player(body,lambda _:None)
        self.player.set_cut.pack_forget()
        self.player.loop.set(True)
        self.player.pack(side='left')
        panel=ttk.Frame(body,padding=(16,0,0,0))
        panel.pack(side='right',fill='y')
        self.values=[tk.StringVar(self) for _ in range(3)]
        for i,label in enumerate(('Part 1   /   Stop before','Part 2   /   Start at','Part 2   /   Audio delay (ms)')):
            ttk.Label(panel,text=label,font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(6,2))
            line=ttk.Frame(panel)
            line.pack(fill='x')
            entry=ttk.Entry(line,textvariable=self.values[i],width=16)
            entry.pack(side='left',fill='x',expand=True)
            self.controls.append(entry)
            for d in (-1,1):
                btn=ttk.Button(line,text=f'{d:+d}',width=3,command=lambda n=i,s=d:self.nudge(n,s))
                btn.pack(side='left',padx=(3,0))
                self.controls.append(btn)
            self.values[i].trace_add('write',self.changed)
        ttk.Label(panel,text='Step by one frame or 1 ms.\nPositive delay plays sound later.').pack(anchor='w',pady=5)
        self.link=tk.BooleanVar(self,True)
        link=ttk.Checkbutton(panel,text='Move both frame points together',variable=self.link)
        link.pack(anchor='w')
        self.controls.append(link)
        self.info=ttk.Label(panel,wraplength=256,foreground='#145a66')
        self.info.pack(anchor='w',pady=6)
        for text,action in [('Preview and check sync',self.preview),('Reset to initial points',self.reset),
                            ('Try another spot  (30 s earlier)',self.another_spot)]:
            btn=ttk.Button(panel,text=text,command=action)
            btn.pack(side='bottom',fill='x',pady=2)
            self.controls.append(btn)
        self.status=ttk.Label(self,foreground='#006e59',padding=(12,4),wraplength=970)
        self.status.pack(anchor='w')
        bar=ttk.Frame(self,padding=(10,8,10,12))
        bar.pack(fill='x')
        # Both save buttons need a passing sync check, so they enable and disable together.
        tape_button = ttk.Button(bar, text='Save joined tape…', command=self.save_tape)
        tape_button.pack(side='right')
        file_button = ttk.Button(bar, text='Save as one video file…', command=self.export)
        file_button.pack(side='right', padx=6)
        self.save = SaveButtons(tape_button, file_button)
        self.cancel=ttk.Button(bar,text='Close',command=self.close)
        self.cancel.pack(side='left')
        ttk.Label(bar, text='The orange line marks the join. Saving the tape is instant and keeps both originals.').pack(side='left', padx=10)
        self.player.clear('Finding the overlap between these recordings…')
        self.run(lambda:prepare(*paths),self.ready,
                 'Finding the overlap. A long tape seen for the first time can take a few minutes…')

    def message(self,text,error=False):
        self.status.configure(text=text,foreground='#993614' if error else '#006e59')

    def run(self,func,done,status):
        self.message(status)
        for widget in [*self.controls,self.save,self.cancel]:
            widget.state(['disabled'])
        self.job=self.catalog.app.pool.submit(func)
        def poll():
            if not self.job.done():
                self.after(100,poll)
                return
            job,self.job=self.job,None
            self.cancel.state(['!disabled'])
            if self.original:self.enable()
            try:
                done(job.result())
            except Exception as exc:
                if not self.join:
                    self.player.clear('Preview unavailable. See the message below.')
                self.message(str(exc)[-450:],True)
                if self.join:self.save.state(['!disabled'])
        self.after(100,poll)

    def enable(self):
        for widget in self.controls:widget.state(['!disabled'])

    def ready(self,result):
        self.original,self.reason=result
        self.enable()
        self.reset()
        self.step.configure(text='2   Review the join')
        j=self.original
        if self.reason:
            self.message(self.reason+' Set both points manually to test a join.',True)
        elif abs(j.mismatch)*float(j.left.rate)>1:
            self.message('The suggested delay exceeds one frame. Review it and choose Preview and check sync.',True)
        else:
            self.preview(autoplay=False)

    def reset(self):
        j=self.original
        self.values[0].set(stamp(float(j.out_frame/j.left.rate)))
        self.values[1].set(stamp(float(j.in_frame/j.right.rate)))
        self.values[2].set(f'{j.sound_delay:+.3f}')
        self.link.set(not self.reason)
        self.info.configure(text='No reliable automatic match.' if self.reason else
                            f'Matched overlap   {stamp(j.overlap)}\nSuggested delay   {j.sound_delay:+.3f} ms')

    def another_spot(self):
        """Move the join 30 seconds earlier, keeping both parts lined up, and preview it.

        A dropout or a quiet, still moment can make one join point fail where another
        passes. At the start of the overlap it wraps round to the latest point.
        """
        try:
            out_frame,in_frame=self.positions()
        except (ValueError,OverflowError):
            return self.message('Enter valid times first.',True)
        j=self.original
        fps=float(j.left.rate)  # PyAV's rational type cannot be passed to round()
        step=round(30*fps)
        if in_frame-step<round(fps):
            # Wrap to the latest point both captures still cover.
            room=min(j.left.frames-1-out_frame,j.right.frames-1-in_frame)-round(2*fps)
            step=-max(0,room)
        if not step:
            return self.message('There is no other spot to try in this overlap.',True)
        self.values[0].set(stamp((out_frame-step)/fps))
        self.values[1].set(stamp((in_frame-step)/fps))
        self.preview()

    def positions(self):
        j=self.original
        return [round(parse(v.get())*j.left.rate) for v in self.values[:2]]

    def settings(self):
        return self.original.adjusted(*self.positions(),float(self.values[2].get()))

    def nudge(self,index,delta):
        try:
            if index==2:
                new=float(self.values[2].get())+delta
                if -250<=new<=250:self.values[2].set(f'{new:+.3f}')
                return
            frames=self.positions()
            j=self.original
            for i in range(2):
                if index==i or self.link.get():frames[i]+=delta
            if not (0<frames[0]<=j.left.frames and 0<=frames[1]<j.right.frames):return
            for i,f in enumerate(frames):
                self.values[i].set(stamp(float(f/j.left.rate)))
        except (ValueError,OverflowError):
            self.message('Enter a valid time or delay first.',True)

    def changed(self,*_):
        self.join=None
        self.step.configure(text='2   Review the join')
        self.save.state(['disabled'])
        self.player.clear('Loading boundary frames…')
        self.message('Choose Preview and check sync to test these settings.')
        self.invalidate()
        self.pending=self.after(200,self.stills)

    def invalidate(self):
        self.revision+=1
        if self.pending:
            self.after_cancel(self.pending)
            self.pending=None

    def stills(self):
        self.pending=None
        revision=self.revision
        try:j=self.settings()
        except (ValueError,OverflowError):
            self.player.clear('Check both times and the audio delay.')
            return
        def load():
            return boundary_picture(j.left,j.out_frame-1),boundary_picture(j.right,j.in_frame)
        future=self.catalog.app.pool.submit(load)
        def poll():
            if revision!=self.revision:return
            if not future.done():
                self.after(40,poll)
                return
            try:
                self.images=[ImageTk.PhotoImage(img) for img in future.result()]
            except Exception as exc:
                self.player.clear(str(exc))
                return
            c=self.player.screen
            c.delete('all')
            for x,img,label in zip((179,537),self.images,('Last retained frame','First retained frame')):
                c.create_text(x,16,text=label,fill='white')
                c.create_image(x,165,image=img)
        poll()

    def preview(self,autoplay=True):
        try:j=self.settings()
        except (ValueError,OverflowError) as exc:
            return self.message(str(exc) or 'Check both times and the audio delay.',True)
        self.invalidate()
        self.join=None
        self.player.clear('Preparing preview…')
        clip=Path(self.tmp.name)/f'preview-{self.revision}.mkv'
        def check():
            for previous in clip.parent.glob('preview-*.mkv'):
                try:previous.unlink()
                except PermissionError:pass  # The previous decoder may still hold it.
            seam=render(j,clip,5)
            try:return seam,verify(j,clip,seam),None
            except ValueError as exc:return seam,None,str(exc)
        def show(result):
            seam,errors,reason=result
            self.player.load(clip,seam,seam+5,position=max(0,seam-5),autoplay=autoplay)
            if reason:
                # Still allow saving once the user has watched it: two captures of the
                # same tape differ slightly in speed, so the strict check cannot pass.
                self.join=replace(j,accepted_by_eye=True)
                self.message(reason+' Adjust the points or delay and try again. If the join looks and sounds right '
                             'when you play it (for example two separate captures of the same tape), you can still save it.',True)
                self.save.state(['!disabled'])
                return
            self.join=j
            self.step.configure(text='2   Review the join')
            self.message(f'Sync passed   •   Audio difference before / after   {abs(errors[0]):.2f} / {abs(errors[1]):.2f} ms\n'
                         'Press Play to review the transition, then Save joined video to combine the full recordings.')
            self.save.state(['!disabled'])
        self.run(check,show,'Rendering and comparing the preview against the original overlap…')

    def save_tape(self):
        """Save the checked join as a virtual tape: a small file that points at both captures.

        Nothing is re-encoded. Exports copy events straight from the originals and
        only re-encode an event that crosses the join.
        """
        if self.job or not self.join or not self.confirm_unchecked():
            return
        self.player.pause()
        folder = getattr(self.catalog.joins, 'last_folder', None) or self.paths[0].parent
        name = filedialog.asksaveasfilename(
            parent=self, title='Save joined tape', defaultextension=tapes.SUFFIX,
            initialdir=folder, initialfile=self.paths[0].stem + ' joined' + tapes.SUFFIX,
            filetypes=[('TapeCut joined tape', '*' + tapes.SUFFIX)])
        if not name:
            return
        try:
            tape = tapes.from_join(self.join, name)
        except FileExistsError:
            return messagebox.showerror('Review join', 'Choose a new filename. Existing files are preserved.', parent=self)
        except (OSError, ValueError) as exc:
            return messagebox.showerror('Review join', str(exc), parent=self)
        self.catalog.joins.last_folder = str(Path(name).parent)
        note = carry_edits.carry_safely(tape.file, lambda: carry_edits.with_twins(carry_edits.for_tape(tape), self.catalog.paths))
        self.close()
        self.catalog.joined_tape(str(tape.file), note)

    def confirm_unchecked(self):
        """Ask before saving a join that only the user's eye has approved."""
        return not self.join.accepted_by_eye or messagebox.askyesno(
            'Review join', 'The sync check could not confirm this join. Save it anyway, as it looked and sounded '
            'when you played it? Both original captures stay unchanged.', parent=self)

    def export(self):
        if self.job or not self.join or not self.confirm_unchecked():return
        self.player.pause()
        joins=self.catalog.joins
        folder=getattr(joins,'last_folder',None) or self.paths[0].parent
        dst=filedialog.asksaveasfilename(parent=self,title='New joined capture',defaultextension='.mkv',
                initialdir=folder,initialfile=self.paths[0].stem+' joined.mkv',
                filetypes=[('Matroska video','*.mkv')])
        if not dst:return
        if Path(dst).exists():
            return messagebox.showerror('Review join','Choose a new filename. Existing files are preserved.',parent=self)
        if not messagebox.askokcancel('Save joined tape',
                'Create a full-length MKV with re-encoded H.264 video and lossless FLAC audio? '
                'Only the overlap is removed. Cuts, trims and metadata from both tapes are copied to it.\n\n'
                'The video saves in the background. You can join other tapes or keep reviewing '
                'while it works. The tape library shows its progress, and the new tape opens when the batch is done.',
                parent=self):return
        try:
            joins.add(self.join,dst)
        except ValueError as exc:
            return messagebox.showerror('Review join',str(exc),parent=self)
        joins.last_folder=str(Path(dst).parent)
        self.close()
        self.catalog.joins_changed(f'{Path(dst).name} queued. Select another pair to join, or keep working.')

    def close(self):
        if self.job:return
        self.invalidate()
        self.player.close()
        self.tmp.cleanup()
        self.destroy()
        self.catalog.window.grab_set()
