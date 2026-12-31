"""face_finder logic with made-up face vectors, so the tests need no models or video."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import tkinter as tk
import unittest



import face_finder as ff
from engine import np


def person(seed, count, noise=0.15):
    """`count` unit vectors scattered around one random direction: one person's faces."""
    rng = np.random.default_rng(seed)
    centre = rng.normal(size=128)
    faces = centre + noise * np.linalg.norm(centre) * rng.normal(size=(count, 128)) / np.sqrt(128)
    return (faces / np.linalg.norm(faces, axis=1, keepdims=True)).astype(np.float32)


def tape_faces(people, times):
    """A faces dict like face_finder.scan returns, from per-person vectors and times."""
    vec = np.concatenate(people)
    t = np.concatenate(times).astype(np.float32)
    return dict(t=t, vec=vec, group=ff.group_faces(vec, t), crop=np.zeros((len(t), 72, 72, 3), np.uint8),
                box=np.zeros((len(t), 4), np.int16))


class FaceBoxTests(unittest.TestCase):
    def test_boxes_are_fractions_at_the_time_of_the_frame(self):
        faces = dict(t=np.array([10, 12, 12, 40], np.float32), group=np.array([0, 0, 1, 0]),
                     box=np.array([[72, 54, 144, 108], [360, 270, 72, 54], [0, 0, 9, 9], [0, 0, 9, 9]], np.int16))
        found = ff.boxes_near(faces, 0, 5, 20)
        self.assertEqual([t for t, _ in found], [10 + ff.FRAME_DELAY, 12 + ff.FRAME_DELAY])
        for got, want in zip(found[0][1], (.1, .1, .2, .2)):
            self.assertAlmostEqual(got, want, places=5)

    def test_player_shows_the_nearest_box_only_while_the_person_is_in_view(self):
        from player import box_at
        boxes = [(11.0, 'first'), (13.0, 'second')]
        self.assertEqual(box_at(boxes, 11.2), 'first')
        self.assertEqual(box_at(boxes, 12.8), 'second')
        self.assertIsNone(box_at(boxes, 12.0))
        self.assertIsNone(box_at([], 11.0))


class FaceFinderTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patcher = patch.object(ff, 'PEOPLE', self.root / 'people.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.files = {}
        cache = patch.object(ff, 'cache_file', lambda path: self.root / f'{Path(path).stem}.faces.npz')
        cache.start()
        self.addCleanup(cache.stop)

    def save(self, path, faces):
        np.savez(ff.cache_file(path), **faces)

    def test_groups_rank_by_events_then_time(self):
        a, b = person(1, 30), person(2, 10)
        # a is on screen longer but only in the first event; b appears in both.
        faces = tape_faces([a, b], [np.arange(0, 60, 2), np.r_[np.arange(0, 10, 2), np.arange(100, 110, 2)]])
        self.assertEqual(len(set(faces['group'])), 2)
        events = [dict(start=0, end=90), dict(start=90, end=200)]
        ranked = ff.ranked_groups(faces, events)
        group_of_b = faces['group'][-1]
        self.assertEqual(ranked[0][:2], (group_of_b, 2))
        self.assertEqual(ranked[1][1], 1)

    def test_faces_in_the_same_frame_are_different_people(self):
        # Two look-alikes (relatives): similar enough to be grouped together...
        father, son = person(15, 6, noise=.1), person(15, 6, noise=.1)
        vectors = np.concatenate([father, son])
        self.assertEqual(len(set(ff.group_faces(vectors))), 1)
        # ...but they are on screen together, so they must be two groups.
        times = np.r_[np.arange(0, 12, 2), np.arange(0, 12, 2)].astype(np.float32)
        groups = ff.group_faces(vectors, times)
        self.assertEqual(len(set(groups[:6])), 1)
        self.assertEqual(len(set(groups[6:])), 1)
        self.assertNotEqual(groups[0], groups[6])

    def test_names_carry_to_the_next_tape(self):
        david, martin, stranger = person(3, 20), person(4, 20), person(5, 15)
        first = tape_faces([david, martin], [np.arange(0, 40, 2)] * 2)
        self.save('Tape 3', first)
        david_group, martin_group = first['group'][0], first['group'][-1]
        ff.save_names('Tape 3', {david_group: 'David', martin_group: '  Martin ', 99: ''})
        self.assertEqual(ff.names_for('Tape 3'), {david_group: 'David', martin_group: 'Martin'})

        # The next tape: new pictures of the same two people plus a stranger.
        second = tape_faces([person(3, 15, noise=.2), stranger, person(4, 15, noise=.2)], [np.arange(0, 30, 2)] * 3)
        suggestions = ff.suggest_names('Tape 6', second)
        by_name = {name: g for g, (name, _) in suggestions.items()}
        self.assertEqual(set(by_name), {'David', 'Martin'})
        self.assertEqual(by_name['David'], second['group'][0])
        self.assertNotIn(second['group'][20], suggestions)   # the stranger gets no name

        # A tape never suggests names from itself.
        self.assertEqual(ff.suggest_names('Tape 3', first), {})

    def test_event_people_needs_two_frames(self):
        faces = tape_faces([person(6, 3), person(7, 1)], [np.array([10, 12, 14]), np.array([12])])
        names = {faces['group'][0]: 'Hannah', faces['group'][-1]: 'Oliver'}
        self.assertEqual(ff.event_people(faces, names, dict(start=0, end=20)), ['Hannah'])
        self.assertEqual(ff.event_people(faces, names, dict(start=20, end=40)), [])

    def test_same_tape_groups_offered_the_name(self):
        # One person split into two groups too far apart to merge, plus a stranger.
        rng = np.random.default_rng(11)
        centre = rng.normal(size=128)
        split = rng.normal(size=128)
        def faces_near(direction, count):
            v = direction + 0.12 * np.linalg.norm(direction) * rng.normal(size=(count, 128)) / np.sqrt(128)
            return (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)
        a, b = faces_near(centre, 10), faces_near(centre + 1.1 * split, 10)   # about 0.62: above SAME_TAPE
        faces = tape_faces([a, b, person(12, 10)], [np.arange(0, 20, 2)] * 3)
        # Real splits come from lighting and angle; here the groups are set by hand.
        faces['group'] = np.repeat([0, 1, 2], 10)
        self.assertEqual(ff.matching_groups(faces, {0: 'Oliver'}, [1, 2]), {1: 'Oliver'})

    def test_marked_faces_from_one_group_stay_together(self):
        faces = tape_faces([person(13, 10), person(14, 10)], [np.arange(0, 20, 2)] * 2)
        first, second = faces['group'][0], faces['group'][10]
        moved = ff.remove_faces('Tape 13', faces, [2, 3, 12])
        top = faces['group'].max()
        self.assertEqual(moved['group'][2], moved['group'][3])        # same new group
        self.assertNotEqual(moved['group'][2], moved['group'][12])    # other row, other new group
        self.assertTrue(moved['group'][2] > top and moved['group'][12] > top)
        self.assertEqual(faces['group'][2], first)                    # caller's dict unchanged
        self.assertEqual(np.count_nonzero(moved['group'] == second), 9)

    def test_people_window_saves_names(self):
        import people_ui
        faces = tape_faces([person(8, 10), person(9, 6)], [np.arange(0, 20, 2), np.arange(0, 12, 2)])
        self.save('Tape 9', faces)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        win = people_ui.PeopleWindow(root, 'Tape 9', [dict(start=0, end=30)], faces)
        self.assertEqual(len(win.names), 2)
        first = faces['group'][0]
        win.names[first].set('Peter')
        # Look at one face of the first group in the video, then mark it "not this person".
        all_faces = win.show_all(first)
        stray = int(np.where(faces['group'] == first)[0][3])
        with patch.object(win.player, 'load') as load:
            win.show_face(stray)
        # The frame a face was found in is FRAME_DELAY after its saved time.
        shown = float(faces['t'][stray]) + ff.FRAME_DELAY
        self.assertEqual(load.call_args.kwargs['position'], shown)
        self.assertFalse(load.call_args.kwargs['autoplay'])
        with patch.object(win.player, 'load') as load:
            win.show_face(stray, play=True)
        self.assertEqual(load.call_args.kwargs['position'], max(0, shown - 2))
        # The video outlines this person in every nearby frame the scan saw them in.
        times = [t for t, _ in win.player.boxes]
        self.assertIn(shown, times)
        self.assertEqual(times, sorted(times))
        win.not_this.invoke()
        self.assertIn(stray, win.removed)
        self.assertIn('1 face marked', win.status.cget('text'))
        all_faces.destroy()
        win.save()
        self.assertEqual(ff.names_for('Tape 9'), {first: 'Peter'})
        saved = ff.load('Tape 9')
        self.assertGreater(saved['group'][stray], faces['group'].max())   # moved to a new group
        self.assertEqual(np.count_nonzero(saved['group'] == first), np.count_nonzero(faces['group'] == first) - 1)

    def test_people_window_fits_the_screen_and_counts_everyone(self):
        import people_ui
        self.assertEqual(people_ui.window_size(1920, 1080), '1460x800+230+120')
        self.assertTrue(people_ui.window_size(1280, 720).startswith('1240x640'))
        self.assertEqual(people_ui.found_text(1, 1), '1 person found in events on this tape.')
        self.assertEqual(people_ui.found_text(208, 60),
                         '208 people found in events on this tape. The 60 seen most are listed.')

    def test_all_faces_button_is_visible_on_a_laptop_screen(self):
        """Laptop test 2026-12-25: the button was hidden under the scroll bar at its screen size."""
        import people_ui
        faces = tape_faces([person(8, 10), person(9, 6)], [np.arange(0, 20, 2), np.arange(0, 12, 2)])
        self.save('Tape 9', faces)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch.object(tk.Toplevel, 'winfo_screenwidth', return_value=1280), \
                patch.object(tk.Toplevel, 'winfo_screenheight', return_value=720):
            win = people_ui.PeopleWindow(root, 'Tape 9', [dict(start=0, end=30)], faces)
        self.addCleanup(win.close)
        # A window of a hidden parent is not drawn; show this one for the measurement.
        win.wm_transient('')
        win.deiconify()
        win.update()
        canvas = win.scroll_target
        buttons = [w for w in canvas.winfo_children()[0].winfo_children()
                   if isinstance(w, people_ui.ttk.Button)]
        self.assertEqual(len(buttons), 2)
        for button in buttons:
            right = button.winfo_rootx() + button.winfo_width()
            self.assertLessEqual(right, canvas.winfo_rootx() + canvas.winfo_width())


if __name__ == '__main__':
    unittest.main()
