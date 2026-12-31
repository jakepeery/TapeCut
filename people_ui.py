"""People window: name the face groups found on a tape, most important first.

Experimental (branch experiment/local-ai). See face_finder.py for how faces are
found, grouped and matched. Rows are ordered by how many events a person
appears in, then by time on screen, so the user can stop naming when the rest
are strangers. A name suggested from another tape is filled in and marked;
saving keeps it unless the user clears or changes it. Giving two groups the
same name merges them.

Clicking a face shows its frame in the video panel with a yellow box round the
face, so the person can be found in a group (asked for by testers, 2026-12-30).
Play around it then plays a few seconds, because a small, blurry VHS face is
often only recognisable in context. "Not this
person" under the video marks the face being shown; on saving, the marked
faces of each group move together into a new group, which can be named if it
is someone else (face_finder.remove_faces).
"""
import tkinter as tk
from tkinter import ttk, messagebox

from PIL import Image, ImageDraw, ImageTk

import face_finder
from player import Player

SAMPLES = 6        # faces shown per group
MOST_ROWS = 60     # groups listed; the rest are rarely worth naming


def window_size(screen_width, screen_height):
    """Tk geometry for the People window: 1460x800, or smaller to fit the screen."""
    width = min(1460, screen_width - 40)
    height = min(800, screen_height - 80)
    return f'{width}x{height}+{max(0, (screen_width - width) // 2)}+{max(0, (screen_height - height - 40) // 2)}'


def found_text(in_events, shown):
    """Footer text. It used to give the number of rows shown (at most MOST_ROWS) as if
    it were the number of people."""
    people = f'{in_events} {"person" if in_events == 1 else "people"} found in events on this tape.'
    if shown < in_events:
        people += f' The {shown} seen most are listed.'
    return people


class PeopleWindow(tk.Toplevel):
    def __init__(self, parent, path, events, faces, on_save=None):
        super().__init__(parent)
        self.path = path
        self.faces = faces
        self.on_save = on_save
        self.title('TapeCut   /   People')
        self.geometry(window_size(self.winfo_screenwidth(), self.winfo_screenheight()))
        self.length = max([e['end'] for e in events] + [float(faces['t'].max()) + 10 if len(faces['t']) else 0])
        self.showing = None     # face index playing in the video panel
        self.transient(parent)
        self.grab_set()
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.bind('<Escape>', lambda _: self.close())
        self.images = []        # keep PhotoImages alive
        self.names = {}         # group -> StringVar
        self.suggested = {}     # group -> name filled in as a suggestion
        self.marks = {}         # group -> the 'suggested' label
        self.removed = set()    # face indices marked "not this person"
        self.face_labels = {}   # face index -> labels showing it, to redraw when marked
        self.pictures = {}      # (face index, marked) -> PhotoImage

        saved = face_finder.names_for(path)
        suggestions = face_finder.suggest_names(path, faces)
        in_events = [r for r in face_finder.ranked_groups(faces, events) if r[1] > 0]
        ranked = in_events[:MOST_ROWS]

        ttk.Label(self, text='Who is this?', font=('Segoe UI', 13, 'bold'), padding=(14, 12, 14, 0)).pack(anchor='w')
        ttk.Label(self, padding=(14, 2, 14, 8), wraplength=940, text=(
            'People who appear in the most events are first. Type a name, or leave it blank to skip. '
            'Use the same name twice to merge groups. Names marked "suggested" come from matching faces; check them. '
            'Click a face to see it in the video, where a yellow box marks the person. Faces marked "not this person" move out of the row; '
            'faces moved out of one row become a new row you can name.')).pack(anchor='w')

        body = ttk.Frame(self)
        body.pack(fill='both', expand=True, padx=14)
        self.build_preview(body)
        frame = ttk.Frame(body)
        frame.pack(side='left', fill='both', expand=True)
        canvas = tk.Canvas(frame, highlightthickness=0)
        scroll = ttk.Scrollbar(frame, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        rows = ttk.Frame(canvas)
        canvas.create_window(0, 0, window=rows, anchor='nw')
        rows.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        self.scroll_target = canvas
        canvas.bind_all('<MouseWheel>', lambda e: self.scroll_target.yview_scroll(-e.delta // 120, 'units'))

        for row, (group, events_seen, seconds) in enumerate(ranked):
            self.add_row(rows, row, group, events_seen, seconds, saved.get(group), suggestions.get(group))
        if not ranked:
            ttk.Label(rows, text='No faces were found in any event.', padding=20).grid()

        footer = ttk.Frame(self, padding=12)
        footer.pack(fill='x')
        ttk.Button(footer, text='Save names', command=self.save).pack(side='right')
        ttk.Button(footer, text='Cancel', command=self.close).pack(side='right', padx=6)
        self.status = ttk.Label(footer, text=found_text(len(in_events), len(ranked)))
        self.status.pack(side='left')

    def add_row(self, parent, row, group, events_seen, seconds, saved, suggestion):
        """One person: name, suggestion mark, All faces, counts, then sample faces.

        The faces come last so that on a small screen (the laptop test, 2026-12-25)
        it is pictures that run off the edge, not the name box or the button.
        """
        var = tk.StringVar(self, saved or (suggestion[0] if suggestion else ''))
        self.names[group] = var
        entry = ttk.Entry(parent, textvariable=var, width=18)
        entry.grid(row=row, column=0, padx=(0, 4), pady=3)
        # Naming a row offers the name to other rows of the same person.
        entry.bind('<FocusOut>', lambda _: self.offer_names())
        entry.bind('<Return>', lambda _: self.offer_names())
        mark = ttk.Label(parent, text='', foreground='#9a6b00', width=10)
        mark.grid(row=row, column=1, sticky='w')
        self.marks[group] = mark
        ttk.Button(parent, text='All faces…', command=lambda: self.show_all(group)).grid(row=row, column=2, padx=4)
        minutes = f'{seconds / 60:.0f} min' if seconds >= 60 else f'{seconds:.0f} s'
        ttk.Label(parent, text=f'in {events_seen} event{"s" * (events_seen != 1)}\n{minutes} on screen',
                  width=15).grid(row=row, column=3, padx=6)
        index = [i for i, g in enumerate(self.faces['group']) if g == group]
        picks = index[::max(1, len(index) // SAMPLES)][:SAMPLES]
        strip = ttk.Frame(parent)
        strip.grid(row=row, column=4, sticky='w')
        for k in picks:
            self.face_button(strip, k).pack(side='left', padx=1)
        if suggestion and not saved:
            self.suggest(group, suggestion[0])

    # Marking faces "not this person" ------------------------------------------------

    def picture(self, k):
        """The face's thumbnail, crossed out in red when it is marked."""
        marked = k in self.removed
        if (k, marked) not in self.pictures:
            image = Image.fromarray(self.faces['crop'][k])
            if marked:
                image = image.convert('L').convert('RGB')
                draw = ImageDraw.Draw(image)
                draw.line((6, 6, 66, 66), fill='#d22', width=5)
                draw.line((66, 6, 6, 66), fill='#d22', width=5)
            self.pictures[(k, marked)] = ImageTk.PhotoImage(image)
        return self.pictures[(k, marked)]

    def face_button(self, parent, k):
        # A coloured border shows the face playing in the video panel.
        label = tk.Label(parent, image=self.picture(k), borderwidth=0, cursor='hand2',
                         highlightthickness=3, highlightbackground=parent.winfo_toplevel().cget('bg'))
        label.bind('<Button-1>', lambda _: self.show_face(k))
        self.face_labels.setdefault(k, []).append(label)
        return label

    def toggle_face(self, k):
        self.removed.symmetric_difference_update({k})
        self.redraw_face(k)
        self.not_this.configure(text='Put back in this group' if k in self.removed else 'Not this person')
        count = len(self.removed)
        self.status.configure(text=f'{count} face{"s" * (count != 1)} marked "not this person". Save to take them out.'
                              if count else 'Click a face to see it in the video.')

    def redraw_face(self, k):
        for label in self.face_labels.get(k, []):
            if label.winfo_exists():
                label.configure(image=self.picture(k),
                                highlightbackground='#1f6fd1' if k == self.showing else label.winfo_toplevel().cget('bg'))

    # Video panel ----------------------------------------------------------------------

    def build_preview(self, parent):
        """Right-hand panel: the moment around the chosen face, and a button to mark it."""
        panel = ttk.Frame(parent)
        panel.pack(side='right', fill='y', padx=(12, 0))
        self.player = Player(panel, lambda _: None)
        self.player.anchor_label = 'this face'   # under the video: "+1.50 s from this face", not "from cut"
        for button in (self.player.set_cut, self.player.to_cut, self.player.compare_button):
            button.pack_forget()
        # A smaller video on small screens leaves room for the rows.
        width = 560 if self.winfo_screenwidth() >= 1500 else 400
        self.player.screen.configure(width=width, height=width * 300 // 560)
        self.player.track.configure(width=width)
        self.player.pack()
        # The chosen face, enlarged, so it can be found in a group scene.
        about = ttk.Frame(panel, padding=(0, 8))
        about.pack(anchor='w')
        self.face_large = ttk.Label(about)
        self.face_large.pack(side='left', padx=(0, 10))
        self.preview_note = ttk.Label(about, text='Click a face to see it in the video.', wraplength=380)
        self.preview_note.pack(side='left')
        buttons = ttk.Frame(panel)
        buttons.pack(anchor='w')
        self.not_this = ttk.Button(buttons, text='Not this person', command=lambda: self.showing is not None and self.toggle_face(self.showing))
        self.not_this.pack(side='left')
        ttk.Button(buttons, text='Play around it', command=lambda: self.showing is not None and self.show_face(self.showing, play=True)).pack(side='left', padx=6)
        self.not_this.state(['disabled'])

    def show_face(self, k, play=False):
        """Show the frame face k was found in, with a box round the face.

        It opens paused on that frame, because the box is only right there and
        finding the person is the point. play=True (Play around it) starts 2
        seconds earlier instead, to see them in context; the box shows again
        as the video passes each frame the scan found them in.
        """
        previous, self.showing = self.showing, k
        if previous is not None:
            self.redraw_face(previous)
        self.redraw_face(k)
        # The frame the face was found in (see face_finder.FRAME_DELAY).
        t = float(self.faces['t'][k]) + face_finder.FRAME_DELAY
        group = int(self.faces['group'][k])
        # Outline this person wherever the scan saw them in the clip being played.
        self.player.boxes = face_finder.boxes_near(self.faces, group, t - 6, t + 6)
        self.player.load(self.path, t, self.length, position=max(0, t - 2) if play else t, autoplay=play)
        name = self.names.get(group)
        who = name.get().strip() if name is not None and name.get().strip() else 'this row'
        self.preview_note.configure(text=f'{int(t // 3600)}:{int(t % 3600 // 60):02}:{int(t % 60):02}   ·   a face from {who}.\n'
                                         'The yellow box in the video marks this person. '
                                         'Play around it starts 2 seconds earlier.')
        self.large_picture = ImageTk.PhotoImage(Image.fromarray(self.faces['crop'][k]).resize((112, 112)))
        self.face_large.configure(image=self.large_picture)
        self.not_this.state(['!disabled'])
        self.not_this.configure(text='Put back in this group' if k in self.removed else 'Not this person')

    def show_all(self, group):
        """Every face in the group, to find and mark the ones that do not belong."""
        window = tk.Toplevel(self)
        window.title('TapeCut   /   People   /   All faces in this group')
        window.geometry('840x620')
        window.transient(self)
        # No grab here: the video panel and its buttons in the People window stay usable.
        ttk.Label(window, padding=10, text='Click a face to see it in the video panel of the People window, then use '
                  'Not this person there. Save names in the People window keeps the changes.').pack(anchor='w')
        frame = ttk.Frame(window)
        frame.pack(fill='both', expand=True, padx=10, pady=(0, 10))
        canvas = tk.Canvas(frame, highlightthickness=0)
        scroll = ttk.Scrollbar(frame, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        grid = ttk.Frame(canvas)
        canvas.create_window(0, 0, window=grid, anchor='nw')
        grid.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        index = [i for i, g in enumerate(self.faces['group']) if g == group]
        for n, k in enumerate(index):
            self.face_button(grid, k).grid(row=n // 10, column=n % 10, padx=1, pady=1)
        main = self.scroll_target
        self.scroll_target = canvas

        def close():
            self.scroll_target = main
            window.destroy()
        window.protocol('WM_DELETE_WINDOW', close)
        window.bind('<Escape>', lambda _: close())
        return window

    def suggest(self, group, name):
        self.names[group].set(name)
        self.suggested[group] = name
        self.marks[group].configure(text='suggested')

    def offer_names(self):
        """Fill empty rows that clearly match a row the user has named on this tape."""
        for group, var in self.names.items():
            if group in self.suggested and var.get() != self.suggested[group]:
                # The user changed a suggestion, so it is now their name.
                del self.suggested[group]
                self.marks[group].configure(text='')
        named = {g: v.get().strip() for g, v in self.names.items() if v.get().strip() and g not in self.suggested}
        empty = [g for g, v in self.names.items() if not v.get().strip()]
        for group, name in face_finder.matching_groups(self.faces, named, empty).items():
            self.suggest(group, name)

    def save(self):
        names = {g: v.get() for g, v in self.names.items()}
        try:
            if self.removed:
                self.faces = face_finder.remove_faces(self.path, self.faces, self.removed)
            face_finder.save_names(self.path, names)
        except OSError as exc:
            return messagebox.showerror('People', f'Could not save names. {exc}', parent=self)
        if self.on_save:
            self.on_save()
        self.close()

    def close(self):
        self.unbind_all('<MouseWheel>')
        self.player.close()
        self.destroy()
