"""A window that shows the whole tape as small pictures, one group per event.

Going through the library by hand, the fastest way to see what a tape holds and
where the events change was a contact sheet: a picture every few seconds, with the
cuts marked. This window is that sheet inside TapeCut. Each event gets a heading
with its number, start time and title, then its pictures. Clicking a picture plays
the tape from there.

Pictures are taken at whole multiples of the step (plus one just after each event
starts), so moving a cut only needs a few new pictures. They are kept in
<review>.grid.npz, and the file is ignored if the capture changes.
"""
import io
import queue
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import ttk

from engine import base, ff, np, sp  # engine puts the bundled libraries on the path
from PIL import Image, ImageTk

import metadata as md
import tapes
from trim_ui import stamp

TILE_WIDTH = 120
TILE_HEIGHT = 90
GAP = 4
HEADING = 26
MIN_STEP = 5          # seconds between pictures on a short tape
MAX_TILES = 900       # longer tapes space the pictures out to stay near this many
AFTER_START = 0.5     # the first picture of an event, past any transition at the cut
WORKERS = 4
SAVE_EVERY = 60       # new pictures between saves, so closing early keeps the work


def step_for(length):
    """Seconds between pictures: every MIN_STEP s, spread out on long tapes."""
    return max(MIN_STEP, round(length / MAX_TILES))


def tile_times(events, step):
    """The picture times of each event: just after its start, then every step seconds."""
    groups = []
    for event in events:
        start, end = event['start'], event['end']
        times = [round(start + AFTER_START, 3)] if end - start > AFTER_START else []
        k = int(start // step) + 1
        while k * step < end:
            if k * step - start > step / 2:
                times.append(float(k * step))
            k += 1
        groups.append(times)
    return groups


def layout(groups, columns):
    """Where each heading and picture goes, for `columns` pictures per row.

    Returns (headings, tiles, height): headings is [(event index, y)], tiles is
    [(event index, t, x, y)].
    """
    headings = []
    tiles = []
    y = GAP
    for index, times in enumerate(groups):
        headings.append((index, y))
        y += HEADING
        for n, t in enumerate(times):
            row, column = divmod(n, columns)
            tiles.append((index, t, GAP + column * (TILE_WIDTH + GAP), y + row * (TILE_HEIGHT + GAP)))
        rows = -(-len(times) // columns) if times else 0
        y += rows * (TILE_HEIGHT + GAP) + GAP * 2
    return headings, tiles, y


def cache_file(path):
    return base(path).with_suffix('.grid.npz')


def load(path, source):
    """Saved pictures {t: JPEG bytes}, or {} if none or the capture has changed."""
    file = cache_file(path)
    if not file.exists():
        return {}
    try:
        with np.load(file) as saved:
            if str(saved['source']) != str(source):
                return {}
            blob = saved['blob'].tobytes()
            offsets = saved['offsets']
            return {round(float(t), 3): blob[a:b]
                    for t, a, b in zip(saved['times'], offsets[:-1], offsets[1:])}
    except (OSError, KeyError, ValueError):
        return {}


def save(path, source, pictures):
    """Write the pictures to the cache. A temporary file keeps a crash from leaving half a file."""
    times = sorted(pictures)
    sizes = [len(pictures[t]) for t in times]
    offsets = np.concatenate([[0], np.cumsum(sizes)]).astype(np.int64)
    blob = np.frombuffer(b''.join(pictures[t] for t in times), dtype=np.uint8)
    file = cache_file(path)
    temporary = file.with_name(file.name + '.tmp')
    with open(temporary, 'wb') as handle:
        np.savez(handle, source=str(source), times=np.array(times, dtype=np.float64),
                 offsets=offsets, blob=blob)
    temporary.replace(file)


def grab(path, t):
    """One picture as JPEG bytes. FFmpeg writes to a pipe; it cannot create files here."""
    import previews  # small pictures come from the preview copy when a capture has one
    command = ff('-v', 'error', '-threads', 1, *previews.seek_input(path, t), '-an', '-frames:v', 1,
                 '-vf', f'scale={TILE_WIDTH}:{TILE_HEIGHT}', '-pix_fmt', 'rgb24',
                 '-f', 'rawvideo', 'pipe:1')
    raw = sp.run(command, capture_output=True, timeout=60).stdout
    if len(raw) != TILE_WIDTH * TILE_HEIGHT * 3:
        picture = Image.new('RGB', (TILE_WIDTH, TILE_HEIGHT), (40, 40, 40))
    else:
        picture = Image.frombuffer('RGB', (TILE_WIDTH, TILE_HEIGHT), raw)
    out = io.BytesIO()
    picture.save(out, 'JPEG', quality=80)
    return out.getvalue()


class TapeGrid(tk.Toplevel):
    """The picture grid for the tape open in `app`. Clicking a picture calls app.jump(t)."""

    def __init__(self, app):
        super().__init__(app.r)
        self.app = app
        self.path = app.path
        self.source = app.source
        self.title('TapeCut   /   Picture grid   /   ' + self.path.name)
        self.geometry('1100x760')
        self.minsize(520, 360)
        self.protocol('WM_DELETE_WINDOW', self.close)
        events = md.spans(app.rows, app.bounds)
        self.groups = tile_times(events, step_for(app.length))
        self.labels = []
        for number, event in enumerate(events, 1):
            values = md.effective(app.metadata, event)
            title = values.get('Title') or 'Untitled'
            skip = '   (skipped on export)' if md.skipped(values) else ''
            self.labels.append(f'{number:02}   {stamp(event["start"])[:8]}   {title}{skip}')
        self.pictures = load(self.path, self.source)
        self.photos = {}
        self.unsaved = 0
        self.columns = 0
        self.items = {}

        top = ttk.Frame(self, padding=(12, 8))
        top.pack(fill='x')
        count = sum(map(len, self.groups))
        self.status = ttk.Label(top)
        self.status.pack(side='left')
        ttk.Label(top, text=f'{len(events)} events   •   {count} pictures   •   '
                            'Click a picture to play from there').pack(side='right')
        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(body, background='#102638', highlightthickness=0, yscrollincrement=40)
        scroll = ttk.Scrollbar(body, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda _: self.after_idle(self.arrange))
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.canvas.tag_bind('tile', '<Button-1>', self.click)

        missing = [t for times in self.groups for t in times if t not in self.pictures]
        self.done = queue.Queue()
        self.pool = ThreadPoolExecutor(WORKERS)
        self.left = len(missing)
        for t in missing:
            future = self.pool.submit(grab, self.path, t)
            future.add_done_callback(lambda f, t=t: self.done.put((t, f)))
        self.show_status()
        self.timer = self.after(50, self.collect)

    def show_status(self):
        self.status.configure(text=f'Reading pictures, {self.left} to go' if self.left else '')

    def arrange(self):
        """Lay the grid out again when the window width changes the number of columns."""
        columns = max(1, (self.canvas.winfo_width() - GAP) // (TILE_WIDTH + GAP))
        if columns == self.columns:
            return
        self.columns = columns
        self.canvas.delete('all')
        self.items = {}
        headings, tiles, height = layout(self.groups, columns)
        width = GAP + columns * (TILE_WIDTH + GAP)
        for index, y in headings:
            self.canvas.create_line(GAP, y + 2, width - GAP, y + 2, fill='#f0a64b', width=2)
            self.canvas.create_text(GAP, y + 6, anchor='nw', text=self.labels[index],
                                    fill='#ffffff', font=('Segoe UI', 10, 'bold'))
        for index, t, x, y in tiles:
            self.items[t] = (x, y)
            self.canvas.create_rectangle(x, y, x + TILE_WIDTH, y + TILE_HEIGHT,
                                         fill='#233e52', outline='', tags=('tile', f't{t}'))
            self.draw(t)
        self.canvas.configure(scrollregion=(0, 0, width, height))

    def draw(self, t):
        if t not in self.pictures or t not in self.items:
            return
        if t not in self.photos:
            picture = Image.open(io.BytesIO(self.pictures[t]))
            self.photos[t] = ImageTk.PhotoImage(picture, master=self)
        x, y = self.items[t]
        self.canvas.create_image(x, y, anchor='nw', image=self.photos[t], tags=('tile', f't{t}'))
        self.canvas.create_text(x + 3, y + TILE_HEIGHT - 2, anchor='sw', text=stamp(t)[:8],
                                fill='#ffe066', font=('Segoe UI', 8), tags=('tile', f't{t}'))

    def collect(self):
        """Show pictures as the workers finish them; save now and then."""
        while True:
            try:
                t, future = self.done.get_nowait()
            except queue.Empty:
                break
            self.left -= 1
            try:
                self.pictures[t] = future.result()
            except Exception:
                continue
            self.unsaved += 1
            self.draw(t)
        if self.unsaved >= SAVE_EVERY or (self.unsaved and not self.left):
            self.keep()
        self.show_status()
        self.timer = self.after(50, self.collect) if self.left else None

    def keep(self):
        try:
            save(self.path, self.source, self.pictures)
            self.unsaved = 0
        except OSError:
            pass

    def click(self, event):
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        for t, (left, top) in self.items.items():
            if left <= x < left + TILE_WIDTH and top <= y < top + TILE_HEIGHT:
                self.app.jump(t)
                return

    def wheel(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')

    def close(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self.unsaved:
            self.keep()
        self.destroy()
