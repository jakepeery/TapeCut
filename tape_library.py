"""Local capture catalog. A suggested continuation is never a confirmed join."""
import json
import hashlib
import queue
import re
import tempfile
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from engine import CACHE, base, scan, review, event_model
from batch import Batch, key, identity
from trim_ui import stamp
import metadata as md
import trim
from join_queue import JoinQueue, SAVED, FAILED, CANCELED
import tapes
import tape_progress
import library_scans

COLUMNS = ('Capture','Status','Duration','Events','Scenes','Edits','Scans','Plan / notes','Export','Continuation','Folder')
EXPORT_COLUMN = f'#{COLUMNS.index("Export")+1}'
NOTES_COLUMN = f'#{COLUMNS.index("Plan / notes")+1}'
EDIT_ORDER = {'2013 cuts':1,'Cuts edited':2}


def unique(paths):
    found = {}
    for path in paths:
        found.setdefault(key(path), str(path))
    return list(found.values())


def sort_value(column, value):
    if column in ('Events','Scenes'):
        return int(value)
    if column == 'Duration':
        return tuple(map(int,value.split(':')))
    if column == 'Edits':
        # Least done first: 2013 cuts, cuts edited, then titled by share, then looks done.
        match = re.match(r'Titled (\d+)/(\d+)', value)
        if match:
            return (3, int(match[1])/max(1,int(match[2])))
        return (EDIT_ORDER.get(value, 5), 0)
    if column == 'Plan / notes':
        plan = value.split('  ·  ')[0]
        return (tape_progress.PLANS.index(plan) if plan in tape_progress.PLANS else 0, value.casefold())
    if column == 'Capture':
        value = Path(value).stem
    return tuple(int(s) if s.isdecimal() else s for s in re.split(r'(\d+)',value.casefold()))


def exported_captures(items):
    """(file name, size) of every capture with a finished export, from the queue's records."""
    return {(Path(item['path']).name.casefold(), item['source'][0])
            for item in items if item.get('state') == 'Done' and item.get('source')}


def earlier_export(path, exported):
    """Export column text for a capture with no export of its own, or ''.

    A capture shows when an identical copy elsewhere (same name and size) was
    exported. A joined tape is a new recording and shows as not exported, by the
    owner's choice; the details line still names its parts' earlier exports.
    """
    if tapes.is_tape(path):
        return ''
    try:
        if (Path(path).name.casefold(), Path(path).stat().st_size) in exported:
            return '◐  Copy exported'
    except OSError:
        pass
    return ''


def earlier_exports(path, items):
    """'Tape 47.mpg to F:/Tape Exports/...' for each earlier export of a part or identical copy."""
    try:
        wanted = ([(p.path.name.casefold(), p.size) for p in tapes.load(path).pieces] if tapes.is_tape(path)
                  else [(Path(path).name.casefold(), Path(path).stat().st_size)])
    except OSError:
        return []
    return [f"{Path(item['path']).name} to {item['note']}" for item in items
            if item.get('state') == 'Done' and item.get('source')
            and (Path(item['path']).name.casefold(), item['source'][0]) in wanted]


def continuation(path, paths):
    """'Possible part 2' when exactly one capture in the list comes right before
    this one (Tape 2 before Tape 2.5, Tape 46.5 before Tape 46.6)."""
    from tape_join import part_of, previous_part
    p = Path(path)
    before = previous_part(p.stem)
    if not before:
        return ''
    folder = [q for q in map(Path, paths) if q.parent == p.parent]
    matches = [q for q in folder if part_of(q.stem) == before]
    if len(matches) == 1:
        return 'Possible part 2'
    # Tape 46.5 with no Tape 46 but a Tape 46.6 is the first part, not a lost second one.
    if not matches and any(previous_part(q.stem) == part_of(p.stem) for q in folder):
        return ''
    return 'Check part 2'


def revision(target):
    # The cache name already includes the source path, size and modification time.
    stamps = [target.name+'-events-v3']
    # .look.npz and the Look model change the suggestions for unedited tapes.
    for suffix in ('.npz','.json','.trim.json','.after-motion-v1.json','.look.npz'):
        try:
            stamps.append(identity(target.with_suffix(suffix)))
        except FileNotFoundError:
            stamps.append(None)
    try:
        stamps.append(identity(event_model('expanded-Look.json')))
    except FileNotFoundError:
        stamps.append(None)
    return stamps


def read_summary(target, version):
    try:
        saved, duration, events, scenes = json.loads(target.with_suffix('.summary.json').read_text())
        if (saved == version and isinstance(duration,str) and re.fullmatch(r'\d+:\d\d:\d\d',duration)
                and type(events) is int and type(scenes) is int and events>=1 and scenes>=0):
            return duration, events, scenes
    except (OSError, ValueError, TypeError):
        pass


def save_summary(target, version, values):
    with tempfile.NamedTemporaryFile(mode='w',dir=target.parent,delete=False) as f:
        json.dump([version,*values],f)
    tmp = Path(f.name)
    try:
        tmp.replace(target.with_suffix('.summary.json'))
    finally:
        tmp.unlink(missing_ok=True)


def scene_count(events):
    return sum(len(e['shots']) for e in events if len(e['shots'])>1)


def summarize(path, before):
    length, rows = review(path,events_only=True)
    bounds, _ = trim.load(path, length)
    if identity(path) != before:
        raise ValueError('Capture changed while scanning. Try again.')
    events = md.spans(rows, bounds)
    return before, stamp(length)[:8], len(events), scene_count(events)


def inspect(path, progress):
    before = identity(path)
    scan(path, progress)
    return summarize(path, before)


# Library filters by the owner's progress and plan (tape_progress).
FILTERS = ('To edit','Started','Looks done','Plan: Later','Plan: Upload whole','Plan: Finished')
SET_ASIDE = ('Later','Upload whole','Finished')


def wanted(choice, progress, plan):
    """Whether a tape belongs in one of FILTERS. progress is None for a missing capture."""
    if choice.startswith('Plan: '):
        return plan == choice.removeprefix('Plan: ')
    if progress is None:
        return False
    name = progress[0]
    if choice == 'Looks done':
        return name == tape_progress.DONE
    if choice == 'Started':
        return name in (tape_progress.CUTS, tape_progress.TITLED)
    # To edit: anything not done and not set aside by the owner's plan.
    return name != tape_progress.DONE and plan not in SET_ASIDE


def offer_preview(parent, reason, yes_text):
    """Ask whether to make a preview copy, explaining the trade-off. Returns 'yes', 'no' or 'never'.

    Its own window instead of a message box so the three answers can say what
    they do. Closing the window means no.
    """
    import previews
    window = tk.Toplevel(parent)
    window.title('TapeCut   /   Faster playback')
    window.transient(parent)
    window.resizable(False, False)
    answer = ['no']
    frame = ttk.Frame(window, padding=18)
    frame.pack()
    ttk.Label(frame, text=reason, wraplength=470, justify='left', font=('Segoe UI', 10, 'bold')).pack(anchor='w')
    ttk.Label(frame, text=previews.TRADE_OFF, wraplength=470, justify='left').pack(anchor='w', pady=(10, 16))
    buttons = ttk.Frame(frame)
    buttons.pack(fill='x')

    def choose(value):
        answer[0] = value
        window.destroy()
    ttk.Button(buttons, text=yes_text, command=lambda: choose('yes')).pack(side='right')
    ttk.Button(buttons, text='Not now', command=lambda: choose('no')).pack(side='right', padx=6)
    ttk.Button(buttons, text="Don't suggest this again", command=lambda: choose('never')).pack(side='left')
    window.bind('<Escape>', lambda _: choose('no'))
    window.grab_set()
    parent.wait_window(window)
    try:
        # Give the keyboard back to the library, which holds its own grab.
        if parent.winfo_exists() and isinstance(parent, tk.Toplevel):
            parent.grab_set()
    except tk.TclError:
        pass
    return answer[0]


class NotesDialog:
    """Plan and note for one or more tapes. A note is changed only if edited."""

    def __init__(self, parent, paths, notes, on_save):
        self.paths, self.notes, self.on_save = paths, notes, on_save
        current = [tape_progress.note_for(notes, p) for p in paths]
        plans = {c['plan'] for c in current}
        texts = {c['note'] for c in current}
        w = self.window = tk.Toplevel(parent)
        w.title('Tape notes')
        w.transient(parent)
        w.grab_set()
        frame = ttk.Frame(w, padding=16)
        frame.pack(fill='both', expand=True)
        names = ', '.join(Path(p).name for p in paths[:3]) + (f' and {len(paths)-3} more' if len(paths) > 3 else '')
        ttk.Label(frame, text=names, font=('Segoe UI', 11, 'bold'), wraplength=460).pack(anchor='w')
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=(12, 6))
        ttk.Label(row, text='Plan').pack(side='left')
        self.plan = ttk.Combobox(row, state='readonly', width=18,
                                 values=('(none)', *tape_progress.PLANS[1:]))
        self.plan.set((plans.pop() or '(none)') if len(plans) == 1 else '(none)')
        self.plan_changed = False
        self.plan.bind('<<ComboboxSelected>>', lambda e: setattr(self, 'plan_changed', True))
        self.plan.pack(side='left', padx=8)
        ttk.Label(row, text='Later: come back to it.  Upload whole: no cutting needed.',
                  foreground='#5b6f80').pack(side='left')
        ttk.Label(frame, text='Note (shown in the library)' + ('' if len(texts) == 1 else
                  '. These tapes have different notes; typing here replaces them all.')).pack(anchor='w')
        self.text = tk.Text(frame, width=64, height=6, wrap='word', font=('Segoe UI', 10))
        self.text.pack(fill='both', expand=True, pady=(4, 10))
        self.original = texts.pop() if len(texts) == 1 else ''
        self.text.insert('1.0', self.original)
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x')
        ttk.Button(buttons, text='Cancel', command=w.destroy).pack(side='right')
        ttk.Button(buttons, text='Save', command=self.save).pack(side='right', padx=8)
        w.bind('<Escape>', lambda e: w.destroy())
        self.text.focus_set()

    def save(self):
        note = self.text.get('1.0', 'end').strip()
        plan = self.plan.get().replace('(none)', '')
        for path in self.paths:
            tape_progress.set_note(self.notes, path,
                                   plan=plan if self.plan_changed or len(self.paths) == 1 else None,
                                   note=note if note != self.original or len(self.paths) == 1 else None)
        self.on_save()
        self.window.destroy()


class Catalog:
    def __init__(self, app):
        self.app = app
        self.file = CACHE / 'library.json'
        self.last_library=CACHE/'last-library.json'
        existing = json.loads(self.file.read_text(encoding='utf8')) if self.file.exists() else []
        self.paths = unique([*app.paths, *existing])
        self.expanded = set()  # Joined tapes whose parts are showing. Session only.
        # Hidden tapes stay hidden across restarts, saved per library. Hiding never
        # touches the saved catalog, the recent files, or the captures themselves.
        self.hidden_file = CACHE / 'library-hidden.json'
        self.hidden = self.load_hidden()
        # The owner's plan and note per tape (tape_progress), shared by every library.
        self.notes_file = CACHE / 'tape-notes.json'
        self.tape_notes = tape_progress.load_notes(self.notes_file)
        self.sections = tape_progress.imported_sections(CACHE / 'manual-events.json')
        self.sort_column = None
        self.descending = False
        self.sort_file = CACHE / 'library-sort.json'
        try:
            column, descending = json.loads(self.sort_file.read_text(encoding='utf8'))
            if column in COLUMNS and isinstance(descending,bool):
                self.sort_column, self.descending = column, descending
        except (OSError, ValueError, TypeError):
            pass
        self.pool = ThreadPoolExecutor(1)
        self.joins = JoinQueue()
        self.autoload = []  # Saved joins to open in the workspace once the batch is scanned.
        self.announced = False  # Whether the library already pointed out the ready joins.
        self.pending = []
        # AI scans waiting to run, as (path, kind) from library_scans. They run one
        # at a time on the same worker as the event scans, after those.
        self.tasks = []
        self.active_kind = None   # None while the active job is an event scan
        self.stop_scan = False    # asks the running AI scan to stop
        self.progress_text = ''
        self.active = self.job = self.window = None
        self.notes = queue.SimpleQueue()
        self.results = {}
        self.versions = {}
        self.rebuild = None
        self.failed_versions = {}
        self.errors = {}
        self.status = tk.StringVar(value='Select captures to scan, or open a tape for review.')
        try:
            last=json.loads(self.last_library.read_text(encoding='utf8'))
            if isinstance(last,str) and last:self.activate(Path(last))
        except (ValueError,OSError,TypeError) as exc:
            if self.last_library.exists():self.status.set(f'Last library unavailable. Showing Default. {exc}')
        self.poll()

    @property
    def name(self):
        return 'Default' if self.file==CACHE/'library.json' else self.file.stem

    def activate(self,file):
        default=file==CACHE/'library.json'
        if not default and file.suffix.lower()!='.tapelibrary':
            raise ValueError('Choose a .tapelibrary file.')
        paths=[] if default and not file.exists() else json.loads(file.read_text(encoding='utf8'))
        if not isinstance(paths,list) or not all(isinstance(p,str) and p and '\0' not in p for p in paths):
            raise ValueError('Invalid tape library.')
        folder=CACHE if default else CACHE/'libraries'/hashlib.sha256(key(file).encode()).hexdigest()[:20]
        folder.mkdir(parents=True,exist_ok=True)
        history=folder/'recent.json'
        recent=json.loads(history.read_text(encoding='utf8')) if history.exists() else []
        if not default:
            members=set(map(key,paths))
            recent=[p for p in recent if key(p) in members]
        batch=Batch(folder/'queue.json')
        sort_file=folder/'library-sort.json'
        try:
            column,descending=json.loads(sort_file.read_text(encoding='utf8'))
            if column not in COLUMNS or type(descending)!=bool:raise ValueError
        except (ValueError,TypeError,OSError):column,descending=None,False
        paths=unique([*recent,*paths])
        tmp=self.last_library.with_suffix('.tmp')
        tmp.write_text(json.dumps(str(file.resolve()) if not default else None),encoding='utf8')
        tmp.replace(self.last_library)
        self.file,self.paths=file,paths
        self.sort_file,self.sort_column,self.descending=sort_file,column,descending
        self.hidden_file=folder/'library-hidden.json'
        self.hidden=self.load_hidden()
        self.errors.clear()
        self.results.clear()
        self.versions.clear()
        self.failed_versions.clear()
        self.rebuild=None
        self.app.paths,self.app.history=recent,history
        self.app.batch=batch
        self.app.destination=folder/'destination.txt'
        self.app.queue_count()
        self.status.set(f'{self.name}   •   Add captures or open selected tapes.')

    def switch_library(self,action):
        if self.job or self.pending or self.tasks or self.app.job:
            return self.status.set('Finish active scans or clear the waiting list before switching libraries.')
        if self.joins.busy():
            return self.status.set('Wait for joined videos to finish saving before switching libraries.')
        options=dict(parent=self.window,filetypes=[('TapeCut library','*.tapelibrary')])
        if action=='default':
            file=CACHE/'library.json'
        else:
            if action=='open':
                name=filedialog.askopenfilename(title='Open library',**options)
            else:
                paths={'new':[], 'copy':self.paths, 'selected':self.selected()}[action]
                if action=='selected' and not paths:return self.status.set('Select one or more tapes first.')
                name=filedialog.asksaveasfilename(title='Save library as',defaultextension='.tapelibrary',**options)
            if not name:return
            file=Path(name)
            if file.suffix.lower()!='.tapelibrary':return self.status.set('Use a .tapelibrary filename.')
        if not self.app.leave_session():return
        self.app.before_close()
        try:
            if action in ('new','copy','selected'):
                # Never overwrite another collection or its associated queue.
                with file.open('x',encoding='utf8') as out:json.dump(paths,out,indent=2)
            self.activate(file)
        except FileExistsError:
            return self.status.set('That library already exists. Choose a new name or use Open library.')
        except (ValueError,OSError,TypeError) as exc:
            return messagebox.showerror('Library unavailable',str(exc),parent=self.window)
        self.dismiss()
        self.app.library_changed()

    def remember(self, path, result):
        try:
            if identity(path) != result[0]:
                return
            target = base(path)
            version = revision(target)
            self.results[path] = result
            if self.versions.get(path) != (version,result[1:]):
                save_summary(target,version,result[1:])
                self.versions[path] = (version,result[1:])
        except OSError as exc:
            self.status.set(f'Could not save library counts. {exc}')

    def counts(self, path, target):
        version = revision(target)
        result = self.results.get(path)
        if result and result[0] == identity(path) and self.versions.get(path,(version,))[0] == version:
            return result[1:]
        if version[1] is not None:
            saved = read_summary(target,version)
            if saved:
                self.results[path] = (identity(path),*saved)
                self.versions[path] = (version,saved)
                return saved
            # Recover older scans one at a time. Never start a scan on library open.
            if (not self.rebuild and not self.job and not self.pending
                    and self.failed_versions.get(path) != version):
                self.rebuild = (path,version,self.pool.submit(summarize,path,identity(path)))
        return ('—','—','—')

    def load_hidden(self):
        """The tapes this library hides, as `key()` values. A missing or bad file hides none."""
        try:
            saved = json.loads(self.hidden_file.read_text(encoding='utf8'))
        except (OSError, ValueError):
            return set()
        return {k for k in saved if isinstance(k, str)} if isinstance(saved, list) else set()

    def save_hidden(self):
        """Save the hidden tapes for this library, replacing the file in one step."""
        self.hidden_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.hidden_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(sorted(self.hidden), indent=2), encoding='utf8')
        tmp.replace(self.hidden_file)

    def add(self, paths):
        paths = unique(paths)
        if self.hidden & set(map(key, paths)):
            self.hidden.difference_update(map(key, paths))
            self.save_hidden()
        self.paths = unique([*paths, *self.paths])
        self.file.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',dir=self.file.parent,delete=False,encoding='utf8') as out:
            json.dump(self.paths,out,indent=2)
        tmp=Path(out.name)
        try:tmp.replace(self.file)
        finally:tmp.unlink(missing_ok=True)
        self.draw()

    def enqueue(self, paths):
        for path in paths:
            if path != self.active and path not in self.pending:
                self.pending.append(path)
                self.errors.pop(path, None)
        self.draw()
        self.suggest_previews(paths)

    def tell(self, text):
        """Library status when it is open, otherwise the main window's status bar."""
        (self.status if self.window else self.app.status).set(text)

    def joins_changed(self, text=None):
        if text:
            self.tell(text)
        self.draw()

    def poll_joins(self):
        changed = False
        for job in self.joins.finished():
            changed = True
            name = job.target.name
            if job.state == SAVED:
                self.joins.dismiss(job)
                import carry_edits
                note = carry_edits.carry_safely(job.target, lambda: carry_edits.with_twins(carry_edits.for_join(job.join), self.paths))
                self.joined_tape(str(job.target), note)
            elif job.state == CANCELED:
                self.joins.dismiss(job)
                self.tell(f'{name} canceled. No file was written.')
            elif job.state == FAILED:
                self.tell(f'{name} could not be saved. Select it in the tape library for details.')
        if changed:
            self.draw()
        elif self.window and self.joins.jobs:
            for job in self.joins.jobs:
                row = f'join{job.number}'
                if self.tree.exists(row) and self.tree.set(row, 'Status') != job.note:
                    self.tree.set(row, 'Status', job.note)
                    if row in self.tree.selection():
                        self.details()
        self.open_saved_joins()

    def joined_tape(self, path, note=''):
        """Add a newly joined tape, scan it in the background and open it when ready.

        note says whether the separate tapes' edits were carried over.
        """
        self.add([path])
        self.errors.pop(path, None)
        if path != self.active and path not in self.pending:
            self.pending.insert(0, path)
        self.autoload.append(path)
        left = len(self.joins.pending())
        self.tell(f'{Path(path).name} saved. Scanning it now.' + (f' {note}' if note else '')
                  + (f'   {left} more join(s) waiting.' if left else ''))
        self.draw()

    def free_to_open(self):
        """True when opening a tape would not interrupt anything.

        The tape library is never closed for the user: while it is open, joined
        tapes wait and open once it is closed. Any other dialog or a running job
        in the main window also means the user is busy.
        """
        app = self.app
        if app.job or self.window is not None:
            return False
        try:
            return app.r.grab_current() is None
        except (KeyError, tk.TclError):
            return False

    def open_saved_joins(self):
        if not self.autoload or self.joins.busy():
            return
        if any(p == self.active or p in self.pending for p in self.autoload):
            return
        if self.window is not None:
            self.announce_ready_joins()
            return
        if not self.free_to_open():
            return
        paths = [p for p in self.autoload if p not in self.errors and Path(p).is_file()]
        self.autoload = []
        self.announced = False
        if not paths:
            return
        if self.app.dirty:
            return self.tell('Joined tapes are ready. Save your tape edits, then open them from the tape library.')
        self.app.load(*paths)

    def announce_ready_joins(self):
        """Select the ready joined tapes once, without closing the library."""
        if self.announced:
            return
        self.announced = True
        rows = [str(i) for i, path in enumerate(self.paths) if path in self.autoload]
        rows = [row for row in rows if self.tree.exists(row)]
        if rows:
            self.tree.selection_set(rows)
            self.tree.see(rows[0])
        names = ', '.join(Path(p).name for p in self.autoload)
        self.status.set(f'{names} ready. Double-click to open now, or close the library to open it.')

    def join_rows(self):
        return [job for job in self.joins.jobs
                if self.search.get().casefold() in str(job.target).casefold()]

    def selected_joins(self):
        rows = set(self.tree.selection())
        return [job for job in self.joins.jobs if f'join{job.number}' in rows]

    def poll(self):
        while not self.notes.empty():
            self.progress_text = self.notes.get()
            self.status.set(self.progress_text)
        self.show_progress()
        self.poll_joins()
        if self.rebuild and self.rebuild[2].done():
            path,version,future = self.rebuild
            self.rebuild = None
            try:
                result = future.result()
                if revision(base(path)) == version:
                    self.remember(path,result)
            except Exception as exc:
                self.failed_versions[path] = version
                self.status.set(f'Could not restore counts for {Path(path).name}. {exc}')
            self.draw()
        if self.job and self.job.done():
            name = Path(self.active).name
            try:
                result = self.job.result()
                if self.active_kind:
                    left = len(self.tasks)
                    self.tell(f'{name}: {result}.' + (f'   {left} more waiting.' if left else
                                                     '   Nothing else is waiting.'))
                else:
                    self.status.set(f'{name} ready')
                    self.remember(self.active,result)
            except Exception as exc:
                self.errors[self.active] = str(exc)
                self.tell(f'{name} failed. Select it in the tape library for details.')
            self.active = self.job = self.active_kind = None
            self.stop_scan = False
            self.draw()
        if not self.job and self.pending:
            self.active = self.pending.pop(0)
            self.status.set('Checking ' + Path(self.active).name)
            self.job = self.pool.submit(inspect, self.active, self.notes.put)
            self.draw()
        elif not self.job and self.tasks:
            self.active, self.active_kind = self.tasks.pop(0)
            self.progress_text = ''
            self.status.set(f'{library_scans.TITLES[self.active_kind]}: {Path(self.active).name}')
            self.job = self.pool.submit(library_scans.run, self.active, self.active_kind,
                                        self.notes.put, lambda: self.stop_scan)
            self.draw()
        self.app.r.after(200, self.poll)

    def show_progress(self):
        """Put the running AI scan's percentage in its row, without redrawing the list."""
        if not (self.window and self.active_kind and self.active in self.paths):
            return
        row = str(self.paths.index(self.active))
        text = self.scan_progress()
        if self.tree.exists(row) and self.tree.set(row, 'Scans') != text:
            self.tree.set(row, 'Scans', text)

    def scan_progress(self):
        """'Faces 40%' for the AI scan that is running."""
        percent = self.progress_text.rsplit(' ', 1)[-1] if self.progress_text.endswith('%') else '…'
        return f'{library_scans.NAMES[self.active_kind]} {percent}'

    def scan_with_ai(self, kinds):
        """Queue AI scans (faces, dates, places and clothes) for every selected tape.

        A tape that has not been scanned for events is scanned for them first,
        because the AI scans need its length and events.
        """
        paths = self.selected()
        if not paths:
            return self.status.set('Select one or more tapes first.')
        for kind in kinds:
            problem = library_scans.unavailable(kind)
            if problem:
                return messagebox.showinfo('AI scans', problem, parent=self.window)
        added = 0
        for path in paths:
            if not Path(path).is_file():
                continue
            self.errors.pop(path, None)
            needs_events = any(kind != library_scans.PREVIEW for kind in kinds)
            if (needs_events and not base(path).with_suffix('.npz').exists() and path != self.active
                    and path not in self.pending):
                self.pending.append(path)
            for kind in kinds:
                if (path, kind) not in self.tasks and (path, kind) != (self.active, self.active_kind):
                    self.tasks.append((path, kind))
                    added += 1
        self.draw()
        self.status.set(f'{added} job(s) added for {len(paths)} tape(s). They run one at a time, and you can '
                        'close the library and keep working. Clear waiting list stops them.')

    def remove_previews(self):
        """Delete the preview copies of the selected tapes. The captures are never touched."""
        import previews
        paths = [p for p in self.selected() if any(previews.ready(s) for s in self.sources_of(p))]
        if not paths:
            return self.status.set('None of the selected tapes has a preview copy.')
        if not messagebox.askyesno('Remove preview copy',
                f'Delete the preview copy of {len(paths)} tape(s)? Only TapeCut\'s small copy is deleted. '
                'The original videos and your edits are not touched, and playback goes back to the original.',
                parent=self.window):
            return
        try:
            removed = sum(previews.remove(path) for path in paths)
        except OSError as exc:
            return messagebox.showerror('Remove preview copy', str(exc), parent=self.window)
        self.draw()
        self.status.set(f'{removed} preview copy file(s) removed.')

    @staticmethod
    def sources_of(path):
        import previews
        try:
            return previews.sources(path)
        except (OSError, ValueError):
            return []

    def suggest_previews(self, paths):
        """Offer preview copies for captures that will play slowly, once per capture.

        Asked when tapes are sent for scanning: that is when the user is waiting
        anyway. Returns after queueing the copies the user agreed to.
        """
        import previews
        slow = [p for p in paths if previews.may_suggest(p) and previews.likely_slow(p)]
        if not slow:
            return
        names = ', '.join(Path(p).name for p in slow[:3]) + (f' and {len(slow) - 3} more' if len(slow) > 3 else '')
        answer = offer_preview(self.window or self.app.r,
                               f'{names}: high-definition video, which plays and scrubs slowly in TapeCut.',
                               'Make preview copies after the scan')
        previews.remember_asked(slow, never=answer == 'never')
        if answer == 'yes':
            self.queue_previews(slow)

    def queue_previews(self, paths):
        for path in paths:
            task = (path, library_scans.PREVIEW)
            if task not in self.tasks and task != (self.active, self.active_kind):
                self.tasks.append(task)
        self.draw()

    def show(self):
        if self.app.job:
            return
        self.app.player.pause()
        self.paths = unique([*self.app.paths, *self.paths])
        w = self.window = tk.Toplevel(self.app.r)
        w.title('TapeCut   /   Tape library   /   '+self.name)
        w.geometry('1400x640')
        w.minsize(1020, 440)
        w.transient(self.app.r)
        w.grab_set()
        w.protocol('WM_DELETE_WINDOW', self.dismiss)
        w.bind('<Escape>', lambda e: self.dismiss())
        head = tk.Frame(w, bg='#17314a', padx=18, pady=14)
        head.pack(fill='x')
        tk.Label(head, text='Tape library', bg='#17314a', fg='white',
                 font=('Segoe UI', 18, 'bold')).pack(side='left')
        button=ttk.Menubutton(head,text='Library')
        button.pack(side='left',padx=12)
        menu=tk.Menu(button,tearoff=False)
        button.configure(menu=menu)
        for label,action in [('New library…','new'),('Open library…','open'),
                             ('Save library as…','copy'),('Save selected as library…','selected'),
                             ('Return to Default','default')]:
            menu.add_command(label=label,command=lambda a=action:self.switch_library(a))
        tk.Label(head,text=self.name,bg='#17314a',fg='#86e4d3',font=('Segoe UI',12)).pack(side='left')
        ttk.Button(head, text='Add captures…', command=self.choose).pack(side='right')
        ttk.Button(head, text='Find duplicates…', command=self.duplicates).pack(side='right',padx=8)
        body = ttk.Frame(w, padding=16)
        body.pack(fill='both', expand=True)
        controls = ttk.Frame(body)
        controls.pack(fill='x', pady=(0,12))
        ttk.Label(controls, text='Search').pack(side='left')
        self.search = tk.StringVar()
        entry = ttk.Entry(controls, textvariable=self.search, width=38)
        entry.pack(side='left', padx=8)
        self.search.trace_add('write', lambda *_: self.draw())
        self.filter = ttk.Combobox(controls, state='readonly', width=18,
                                   values=('All captures','Scanned','Unscanned','Missing','Possible parts','Failed',
                                           'Queued','Exported','Not exported',*FILTERS))
        self.filter.current(0)
        self.filter.pack(side='left')
        self.filter.bind('<<ComboboxSelected>>', lambda e:self.draw())
        self.count = ttk.Label(controls)
        self.count.pack(side='right')
        self.restore_button = ttk.Button(controls, text='Restore removed', command=self.restore)
        self.restore_button.pack(side='left', padx=8)
        footer = ttk.Frame(body)
        footer.pack(side='bottom', fill='x', pady=(10,0))
        # Actions on the selected tapes first, then the list-wide ones.
        for text, fn in [('Scan selected', lambda:self.enqueue(self.selected())),
                         ('Check selected', lambda:self.check(self.selected())),
                         ('Join tapes…', self.join),
                         ('Notes…', self.edit_notes)]:
            ttk.Button(footer, text=text, command=fn).pack(side='left', padx=3)
        # Remove only takes the tape off this library's list (Delete does the same).
        # Restore removed brings it back; files and edits are never touched.
        scans = ttk.Menubutton(footer, text='Scans and preview')
        scans.pack(side='left', padx=3)
        menu = tk.Menu(scans, tearoff=False)
        scans.configure(menu=menu)
        for kind, text in library_scans.KINDS.items():
            menu.add_command(label=text, command=lambda k=kind: self.scan_with_ai([k]))
        menu.add_separator()
        menu.add_command(label='All of these', command=lambda: self.scan_with_ai(list(library_scans.KINDS)))
        # Not an AI scan: a small copy so a large capture plays quickly (previews.py).
        menu.add_separator()
        menu.add_command(label='Make preview copy (faster playback)',
                         command=lambda: self.scan_with_ai([library_scans.PREVIEW]))
        menu.add_command(label='Remove preview copy', command=self.remove_previews)
        self.remove_button = ttk.Button(footer, text='Remove from library', command=self.remove_selected)
        self.remove_button.pack(side='left', padx=3)
        for text, fn in [('Clear waiting list', self.clear), ('Close', self.dismiss)]:
            ttk.Button(footer, text=text, command=fn).pack(side='left', padx=3)
        self.export_button=ttk.Button(footer,command=self.queue_window)
        self.export_button.pack(side='right',padx=4)
        ttk.Button(footer, text='Open selected  →', command=self.open).pack(side='right')
        ttk.Label(body, textvariable=self.status, foreground='#006e59').pack(side='bottom',anchor='w')
        self.detail = ttk.Label(body, wraplength=800)
        self.detail.pack(side='bottom',anchor='w',pady=8)
        cols = COLUMNS
        # The narrow tree column (#0) holds the arrow that opens a joined tape's parts.
        self.tree = ttk.Treeview(body, show='tree headings', columns=cols)
        self.tree.column('#0', width=26, minwidth=26, stretch=False)
        self.tree.bind('<<TreeviewOpen>>', lambda _: self.remember_open(True))
        self.tree.bind('<<TreeviewClose>>', lambda _: self.remember_open(False))
        for name, width in zip(cols,(175,85,75,55,55,110,130,180,115,110,130)):
            self.tree.heading(name, text=name, anchor='w',command=lambda col=name:self.sort_by(col))
            self.tree.column(name, width=width, minwidth=45)
        scroll = ttk.Scrollbar(body, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.tree.tag_configure('Queued', foreground='#006e59',background='#e5f6f1')
        self.tree.tag_configure('Done', foreground='#49637a',background='#e6edf4')
        self.tree.tag_configure('Failed', foreground='#993614')
        self.tree.tag_configure('Part', foreground='#5b6f80')
        self.tree.tag_configure('Joining', foreground='#85531b',background='#fbf1dc')
        self.tree.bind('<<TreeviewSelect>>', self.details)
        self.tree.bind('<Button-1>', self.click_export)
        self.tree.bind('<Double-1>', self.double_click)
        self.tree.bind('<space>',self.toggle_focused)
        self.tree.bind('<Return>', lambda e:self.open())
        self.tree.bind('<Delete>', self.remove_selected)
        for shortcut in ('<Control-a>','<Control-A>'):
            self.tree.bind(shortcut,self.select_all)
        self.draw()
        self.tree.focus_set()

    def select_all(self,event=None):
        self.tree.selection_set(self.tree.get_children())
        return 'break'

    def sort_by(self,column):
        self.descending = column == self.sort_column and not self.descending
        self.sort_column = column
        self.apply_sort()
        self.tree.focus_set()
        try:
            self.sort_file.parent.mkdir(parents=True,exist_ok=True)
            tmp=self.sort_file.with_suffix('.tmp')
            tmp.write_text(json.dumps([column,self.descending]),encoding='utf8')
            tmp.replace(self.sort_file)
        except OSError as exc:
            self.status.set(f'Could not save the library sort order. {exc}')

    def apply_sort(self):
        col = self.sort_column
        if not col:
            return
        arrow = ' ▼' if self.descending else ' ▲'
        for name in self.tree['columns']:
            self.tree.heading(name,text=name+arrow if name==col else name)
        known,missing,joins = [],[],[]
        for item in self.tree.get_children():
            if item.startswith('join'):
                joins.append(item)
                continue
            value = self.tree.set(item,col)
            if value in ('','—'):
                missing.append(item)
            else:
                known.append((sort_value(col,value),item))
        known.sort(key=lambda row:row[0],reverse=self.descending)
        self.tree.set_children('',*joins,*[item for _,item in known],*missing)

    def clear(self):
        """Empty the waiting list and stop the AI scan that is running.

        A stopped face or places scan saves nothing; a stopped date scan keeps the
        frames it has read. An event scan that is running finishes.
        """
        self.pending.clear()
        self.tasks.clear()
        if self.active_kind:
            self.stop_scan = True
            self.status.set('Stopping the AI scan…')
        self.draw()

    def remove_selected(self, event=None):
        jobs = self.selected_joins()
        if jobs:
            saving = [j for j in jobs if j.open]
            if saving and not messagebox.askyesno('Joined videos',
                    f'Stop {len(saving)} joined video(s) that are waiting or saving? '
                    'No partial file is kept. The original tapes are unchanged.',parent=self.window):
                return 'break'
            for job in jobs:
                if job.open:self.joins.cancel(job)
                else:self.joins.dismiss(job)
            self.draw()
        paths = self.selected()
        if not paths:
            return 'break' if jobs else None
        self.hidden.update(map(key, paths))
        self.save_hidden()
        self.pending[:] = [p for p in self.pending if key(p) not in self.hidden]
        self.tasks[:] = [task for task in self.tasks if key(task[0]) not in self.hidden]
        note = ' The current scan will finish.' if self.active in paths else ''
        self.status.set(f'{len(paths)} removed from this library. Restore removed brings them back. Files and edits are unchanged.' + note)
        self.draw()
        return 'break'

    def restore(self):
        self.hidden.clear()
        self.save_hidden()
        self.search.set('')
        self.filter.current(0)
        self.draw()
        self.status.set('All removed captures restored. Use Scan selected to requeue any canceled scans.')

    def duplicates(self):
        self.dismiss()
        self.app.find_duplicates()

    def selected(self):
        return [self.paths[int(i)] for i in self.tree.selection() if i.isdecimal()]

    def queue_window(self):
        if self.app.job:return
        from queue_ui import QueueWindow
        dialog=QueueWindow(self.app)
        self.window.wait_window(dialog)
        self.window.grab_set()
        self.draw()

    def double_click(self,event):
        if self.tree.identify_column(event.x)==EXPORT_COLUMN:return 'break'
        if self.tree.identify_column(event.x)==NOTES_COLUMN and self.tree.identify_row(event.y).isdecimal():
            self.tree.selection_set(self.tree.identify_row(event.y))
            self.edit_notes()
            return 'break'
        if self.tree.identify_row(event.y).startswith('join'):return 'break'
        if self.tree.identify_row(event.y):self.open()

    def click_export(self,event):
        row=self.tree.identify_row(event.y)
        if row and self.tree.identify_column(event.x)==EXPORT_COLUMN:
            self.tree.selection_set(row)
            self.tree.focus(row)
            self.tree.focus_set()
            return self.toggle_focused(event)

    def toggle_focused(self,event):
        if self.tree.focus().isdecimal() and not self.app.job:
            self.check([self.paths[int(self.tree.focus())]],toggle=True)
        return 'break'

    def check(self,paths,toggle=False):
        app=self.app
        if app.job:return
        selected=[]
        for path in paths:
            item=app.batch.find(path)
            if item and item['state']=='Ready':
                if toggle:
                    app.batch.uncheck(item)
                    app.queue_count()
                    self.draw()
                    self.status.set('Unchecked. This tape will not be in the next batch.')
                    return
                continue
            if item and item['state']=='Done':
                if not toggle or not messagebox.askyesno('Already exported',
                    f'{Path(path).name} was exported to {item["note"]}. Queue another copy?',parent=self.window):continue
            if not self.tree.exists(str(self.paths.index(path))):continue
            if self.tree.set(str(self.paths.index(path)),'Status')!='Scanned':continue
            selected.append(path)
        if not selected:
            self.status.set('Check scanned tapes to queue them. Already exported tapes are skipped.')
            return
        current=key(app.path) if app.path else None
        active=(app.rows,True,app.tuned.get(),app.source,app.bounds,app.metadata) if current else None
        def prepare():
            results=[]
            errors=[]
            for path in selected:
                try:
                    if key(path)==current:
                        results.append((path,*active))
                    else:
                        source=identity(path)
                        length,rows=review(path,events_only=True)
                        results.append((path,rows,True,False,source,trim.load(path,length)[0],md.load(path,False)))
                except Exception as exc:errors.append(f'{Path(path).name}  {exc}')
            return results,errors
        def done(result):
            results,errors=result
            count=0
            for args in results:
                try:
                    app.batch.approve(*args)
                    count+=1
                except (OSError,ValueError) as exc:errors.append(str(exc))
            app.queue_count()
            self.draw()
            self.status.set(f'{count} checked for event and highlight export. {len(paths)-count} skipped.')
            if errors:messagebox.showwarning('Queue', '\n'.join(errors)[:800],parent=self.window or app.r)
        self.status.set('Preparing export approvals…')
        app.run(prepare,done,'Checking tape edits for export…')

    def details(self, *_):
        paths = self.selected()
        jobs = self.selected_joins()
        self.remove_button.state(['!disabled' if paths or jobs else 'disabled'])
        if jobs and not paths:
            job = jobs[0]
            text = f'{job.target}   •   {job.error or job.note}'
            text += ('   •   Press Delete to stop it.' if job.open else '   •   Press Delete to clear this row.')
            self.detail.configure(text=text[:400])
            return
        if len(paths)==1:
            text=self.errors.get(paths[0], paths[0])[:200]
            if paths[0] not in self.errors:
                try:
                    text+='   •   '+tape_progress.explain(tape_progress.progress(paths[0],self.sections))
                except OSError:
                    pass
                saved=tape_progress.note_for(self.tape_notes,paths[0])
                if saved['note']:
                    text+='   •   Note: '+saved['note'][:300]
            item=self.app.batch.find(paths[0])
            if item:
                text+= '   •   '+item.get('exported_at','')+'   '+item['note']
            else:
                earlier=earlier_exports(paths[0],self.app.batch.items)
                text+=('   •   Exported before: '+';   '.join(earlier)+'.   Check Export to export this tape.' if earlier
                       else '   •   Check Export to approve events and highlights.')
        elif len(paths)==2:
            text='Open selected to review both tapes. Join tapes previews the transition.'
        else:
            text=f'{len(paths)} selected   •   Use Library → Save selected as library to keep a separate list.'
        self.detail.configure(text=text)

    def edit_notes(self):
        paths = self.selected()
        if not paths:
            return self.status.set('Select one or more tapes to add a plan or note.')

        def saved():
            try:
                tape_progress.save_notes(self.tape_notes, self.notes_file)
            except OSError as exc:
                messagebox.showerror('Tape notes', f'Could not save notes. {exc}', parent=self.window)
            self.draw()
        return NotesDialog(self.window, paths, self.tape_notes, saved)

    def join(self):
        from tape_join import pair
        from join_ui import JoinWindow
        try:
            paths=pair(self.selected())
        except (OSError,ValueError) as exc:
            return messagebox.showinfo('Review join',str(exc),parent=self.window)
        JoinWindow(self,paths)

    def draw(self):
        if not self.window:
            return
        selected = self.tree.selection()
        jobs={key(item['path']):item for item in self.app.batch.items}
        exported=exported_captures(self.app.batch.items)
        self.tree.delete(*self.tree.get_children())
        visible = [(i,p) for i,p in enumerate(self.paths) if not self.hidden or key(p) not in self.hidden]
        available = [p for _,p in visible]
        for job in self.join_rows():
            self.tree.insert('', 'end', f'join{job.number}', values=(job.target.name, job.note,
                             stamp(job.length)[:8], '—', '—', '—', '', '', '—', 'Joined tape', job.target.parent),
                             tags=('Failed' if job.state==FAILED else 'Joining',))
        rows = []  # (iid, path, values, tag) for every row that passes search and filter
        for i, path in visible:
            if self.search.get().casefold() not in path.casefold():
                continue
            p = Path(path)
            part = continuation(path,available)
            values = ('—','—','—')
            try:
                target = base(path)
                status = 'Scanned' if target.with_suffix('.npz').exists() else 'Unscanned'
                values = self.counts(path,target)
                if path in self.errors: status = 'Failed'
                if path in self.pending: status = 'Waiting'
                if path == self.active and not self.active_kind: status = 'Scanning'
            except OSError:
                status = 'Missing'
            item=jobs.get(key(path))
            state=item['state'] if item else ''
            if state in ('Done','Ready') and status!='Missing':
                try:
                    if identity(path)!=item['source']:state='Review'
                except OSError:status='Missing'
            export={'Ready':'☑  Queued','Done':'✓  Exported','Review':'☐  Review',
                    'Failed':'☐  Failed','Interrupted':'☐  Retry','Running':'Exporting'}.get(
                        state,'☐  Check' if status=='Scanned' else '—')
            if not state and status!='Missing':
                export=earlier_export(path,exported) or export
            progress = tape_progress.progress(path, self.sections) if status!='Missing' else None
            plan = tape_progress.note_for(self.tape_notes, path)
            if self.filter.get() in FILTERS:
                if not wanted(self.filter.get(), progress, plan['plan']):
                    continue
            elif self.filter.get() not in ('All captures',status,'Queued' if state=='Ready' else '',
                    'Exported' if state=='Done' else 'Not exported') and not (part and self.filter.current()==4):
                continue
            edits = tape_progress.label(progress) if progress else '—'
            ai_scans = library_scans.label(path) if status != 'Missing' else ''
            # A waiting or running AI scan shows here, so Status keeps meaning the
            # event scan and the tape can still be opened or checked for export.
            if path == self.active and self.active_kind:
                ai_scans = self.scan_progress()
            elif any(task[0] == path for task in self.tasks):
                ai_scans = ' · '.join(x for x in (ai_scans, 'waiting') if x)
            notes = '  ·  '.join(x for x in (plan['plan'], ' '.join(plan['note'].split())) if x)
            tag='Queued' if state=='Ready' else state or status
            if tapes.is_tape(path):
                part = 'Joined tape'
            rows.append((str(i), path, (p.name,status,*values,edits,ai_scans,notes,export,part,p.parent), tag))
        self.insert_nested(rows)
        self.apply_sort()
        joining = len(self.joins.pending())
        self.count.configure(text=f'{len(self.tree.get_children())-len(self.join_rows())} captures    •    '
                             f'{len(self.pending)+len(self.tasks)} waiting' + (f'    •    {joining} joining' if joining else ''))
        self.export_button.configure(text=f'Export checked ({len(self.app.batch.ready())})…')
        self.restore_button.configure(text=f'Restore removed ({len(self.hidden)})')
        self.restore_button.state(['!disabled' if self.hidden else 'disabled'])
        self.tree.selection_set([i for i in selected if self.tree.exists(i)])
        self.details()

    def insert_nested(self, rows):
        """Insert rows, putting each part capture under the joined tape that uses it.

        Parts stay collapsed behind the arrow unless the user opened that tape.
        A part whose joined tape is hidden or filtered out appears as a normal row.
        """
        shown = {key(path): iid for iid, path, _, _ in rows}
        parent_of = {}
        for iid, path, _, _ in rows:
            if not tapes.is_tape(path):
                continue
            try:
                pieces = tapes.load(path).pieces
            except OSError:
                continue  # Missing or changed sources: nothing to nest.
            for piece in pieces:
                child = shown.get(key(piece.path))
                if child and child not in parent_of:
                    parent_of[child] = iid
        for iid, path, values, tag in rows:
            if iid not in parent_of:
                self.tree.insert('', 'end', iid, values=values, tags=(tag,),
                                 open=key(path) in self.expanded)
        for iid, path, values, tag in rows:
            if iid in parent_of:
                # Only the arrow column indents, so mark the name to show it belongs to the tape.
                name, *rest = values
                self.tree.insert(parent_of[iid], 'end', iid, values=('   ↳  ' + name, *rest), tags=(tag, 'Part'))

    def remember_open(self, opened):
        """Keep a joined tape open or closed across redraws."""
        item = self.tree.focus()
        if item.isdecimal():
            (self.expanded.add if opened else self.expanded.discard)(key(self.paths[int(item)]))

    def choose(self):
        paths = filedialog.askopenfilenames(parent=self.window,filetypes=[tapes.OPEN_TYPES])
        if paths:
            self.search.set('')
            self.filter.current(0)
            self.tree.selection_remove(*self.tree.selection())
            self.add(paths)
            self.tree.selection_set([str(i) for i in range(len(unique(paths)))])

    def dismiss(self):
        self.window.destroy()
        self.window = None

    def open(self):
        if self.app.job:return
        paths = self.selected()
        if not paths or not all(Path(p).is_file() for p in paths):
            return messagebox.showinfo('Tape library','Select one or more available captures.',parent=self.window)
        if self.active in paths and not self.active_kind:
            return messagebox.showinfo('Tape library','This capture is still scanning.',parent=self.window)
        if any((self.app.batch.find(p) or {}).get('state')=='Done' for p in paths):
            if not messagebox.askyesno('Already exported','Your selection includes exported tapes. Open them again for review?',parent=self.window):return
        self.pending[:]=[p for p in self.pending if p not in paths]
        # AI scans for these tapes stay queued: they do not change the review.
        # The user chose what to open, so drop any joined tapes waiting to open by themselves.
        self.autoload=[]
        self.announced=False
        self.dismiss()
        self.app.load(*paths)
