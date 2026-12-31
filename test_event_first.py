import gc
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from threading import Event
import tkinter as tk

from event_first import Workspace, event_at
from tape_timeline import filmstrip
from tape_library import Catalog, continuation, unique, inspect, base
from batch import identity


class LibraryTests(unittest.TestCase):
    def test_filmstrip_respects_events_and_zoom(self):
        events=[dict(start=0,end=20),dict(start=20,end=100)]
        overview=list(filmstrip(events,0,100,640,100))
        detail=list(filmstrip(events,0,20,640,100))
        self.assertEqual([t for x,end,t in overview if t<20],[5,15])
        self.assertEqual([t for x,end,t in detail],list(range(1,20,2)))
        self.assertTrue(all(end<=128 or x>=128 for x,end,t in overview))
        self.assertEqual(list(filmstrip(events,2,20,640,100))[0],(0,64,3))

    def test_paths_and_parts(self):
        paths = ['a/VHS 2.mpg','a/VHS 2.5.mpg','b/VHS 2.mpg']
        self.assertEqual(unique(paths+['a/./VHS 2.mpg']),paths)
        self.assertEqual(continuation(paths[1],paths),'Possible part 2')
        self.assertEqual(continuation(paths[1],paths[1:]),'Check part 2')
        self.assertEqual(continuation('a/VHS 2.50.mpg',paths),'')
        self.assertEqual(continuation(paths[1],paths+['a/VHS 2.mpeg']),'Check part 2')
        later=['a/Tape 46.5.mpg','a/Tape 46.6.mpg']
        self.assertEqual(continuation(later[1],later),'Possible part 2')
        self.assertEqual(continuation(later[0],later),'')
        self.assertEqual(continuation('a/Tape 28_1.mpg',['a/Tape 28.mpg','a/Tape 28_1.mpg']),'Possible part 2')

    def test_earlier_exports_of_parts_and_copies(self):
        from tape_library import exported_captures, earlier_export, earlier_exports
        import tapes
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder)
            (folder/'d').mkdir()
            first,second,copy=folder/'Tape 47.mpg',folder/'Tape 47.5.mpg',folder/'d'/'Tape 47.mpg'
            for f,size in ((first,3),(second,2),(copy,3)):f.write_bytes(b'x'*size)
            tape=tapes.save(folder/'Tape 47 joined.tapejoin',30,[(first,0,30,0.0),(second,0,30,0.0)])
            items=[dict(path=str(copy),state='Done',source=[3,1],note='F:/Tape Exports/Tape 47')]
            done=exported_captures(items)
            self.assertEqual(earlier_export(str(tape.file),done),'')
            self.assertEqual(earlier_export(str(first),done),'◐  Copy exported')
            self.assertEqual(earlier_export(str(second),done),'')
            self.assertEqual(earlier_exports(str(tape.file),items),['Tape 47.mpg to F:/Tape Exports/Tape 47'])
            items[0]['state']='Review'
            self.assertEqual(exported_captures(items),set())

    def test_changed_capture(self):
        with patch('tape_library.identity',side_effect=[[1,2],[3,4]]), \
             patch('tape_library.scan'), patch('tape_library.review',return_value=(10,[])), \
             patch('trim.load',return_value=((0,10),None)):
            with self.assertRaises(ValueError):
                inspect('test.mpg',print)

    def test_event_boundary(self):
        events=[dict(end=4),dict(end=15)]
        self.assertEqual(event_at(events,3.999),0)
        self.assertEqual(event_at(events,4),1)
        self.assertEqual(event_at(events,15),1)


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        gc.collect()

    def setUp(self):
        # Reclaim previous Tk roots on the main thread before starting workers.
        gc.collect()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder=Path(tmp.name)
        for module in ('app','tape_library','batch','engine'):
            self.enterContext(patch(module+'.CACHE',folder))
        self.enterContext(patch('app.save'))
        self.enterContext(patch('tkinter.messagebox.askyesno',return_value=True))
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        def cancel_timers():
            for token in root.tk.call('after','info'):
                root.after_cancel(token)
        self.addCleanup(cancel_timers)
        a=self.a=Workspace(root,startup=False)
        self.addCleanup(a.player.close)
        self.addCleanup(a.catalog.pool.shutdown)
        self.addCleanup(a.pool.shutdown)
        self.enterContext(patch.object(a.player,'load'))
        self.enterContext(patch.object(a.player,'seek'))
        p=folder/'Testing.mpg'
        p.touch()
        a.path=str(p)
        a.length=60
        a.bounds=(2,56)
        a.source=identity(p)
        a.rows=[dict(t=t,mode=m,why='Manual') for t,m in
                [(5,'Shot'),(13,'Ignore'),(20,'Event'),(31,'Shot')]]
        a.metadata={'20.000000':{'event':{'Title':'Second'}}}
        a.overview(2)
        root.update()

    def test_save_session_and_resave_joined_tape(self):
        import sessions
        a=self.a
        tape=Path(a.path).with_suffix('.mkv')
        tape.write_bytes(b'joined capture')
        a.path=str(tape)
        a.source=identity(tape)
        file=tape.with_suffix('.tapecut')
        with patch('app.filedialog.asksaveasfilename',return_value=str(file)):
            self.assertTrue(a.save_session())
        self.assertEqual(sessions.read(file)['rows'],a.rows)
        a.session_changed()
        with patch('sessions.digest',side_effect=AssertionError('Unexpected rescan')):
            self.assertTrue(a.save_session())
        self.assertFalse(a.dirty)

    def test_resume_saved_session_and_fallback(self):
        import sessions,engine
        a=self.a
        p=Path(a.path)
        p.write_bytes(b'test capture')
        a.source=identity(p)
        file=p.with_suffix('.tapecut')
        sessions.save(file,p,a.source,a.rows,a.bounds,True,False,metadata=a.metadata)
        engine.np.savez(engine.base(p).with_suffix('.npz'),length=60.)
        a.use_session(file,'test')
        a.remember_session(34)
        a.use_session(None,None)
        a.path=None
        a.rows=[]
        with patch.object(a.catalog,'show') as show,patch('app.scan'), \
             patch('trim.load',return_value=(a.bounds,a.bounds)), \
             patch.object(a,'run',side_effect=lambda fn,done,msg:done(fn())):
            a.resume_latest()
            a.r.update()
            show.assert_not_called()
            self.assertEqual(a.session_file,file)
            self.assertEqual(a.current()['start'],20)
            self.assertEqual(a.player.load.call_args.kwargs['position'],34)
            file.unlink()
            a.resume_latest()
            show.assert_called_once()

    def test_player_opens_at_cut_and_preserves_explicit_position(self):
        from player import Player, RATE, STRIDE
        from concurrent.futures import Future
        from unittest.mock import Mock
        p=self.a.player
        def later(ms,fn):
            callbacks.append(fn)
            return 'scheduled'
        frames=Mock()
        frames.__len__=Mock(return_value=10*RATE*STRIDE)
        decoded=Future()
        decoded.set_result((frames,b''))
        with patch.object(p,'after',side_effect=later),patch.object(p,'redraw'), \
             patch.object(p.worker,'submit',return_value=decoded):
            for cut,position,expected in [(20,None,20),(20,18.5,18.5),(2.137,None,2.137)]:
                callbacks=[]
                Player.load(p,'test.mpg',cut,60,position=position)
                callbacks.pop()()
                self.assertEqual(p.pos,expected)
                self.assertEqual(p.start,max(0,cut-5))
                self.assertIsNone(p.pending)

    def test_event_boundary_preview_and_adjustment(self):
        a=self.a
        a.session_file=Path('test.tapecut')
        a.overview(20)
        a.r.update()
        a.player.load.assert_called_with(a.path,20,60,position=None)
        a.preview(21)
        a.player.load.assert_called_with(a.path,20,60,position=21)
        a.player.frames=b'preview'
        a.move_cut(19.5)
        a.r.update()
        self.assertTrue(a.dirty)
        self.assertEqual(a.current()['start'],19.5)
        self.assertEqual(a.events[0]['end'],19.5)
        self.assertEqual(a.metadata['19.500000']['event']['Title'],'Second')
        a.overview(2)
        a.r.update()
        a.boundary('end')
        a.player.load.assert_called_with(a.path,19.5,60,position=None)
        a.move_cut(21)
        a.r.update()
        self.assertEqual(a.current()['end'],21)
        self.assertEqual(a.events[1]['start'],21)
        self.assertEqual(a.edge,'end')
        self.assertEqual(a.metadata['21.000000']['event']['Title'],'Second')
        a.preview(10)
        a.move_cut(10)
        self.assertEqual(a.events[1]['start'],21)

    def test_event_crosses_ignored_suggestion_without_reloading(self):
        a=self.a
        a.session_file=Path('example.tapecut')
        a.rows.insert(3,dict(t=22.291,mode='Ignore',why='Scene change'))
        a.overview(20)
        a.r.update()
        a.player.frames=b'preview'
        a.player.pos=22.208
        a.player.load.reset_mock()
        with patch('tkinter.messagebox.showinfo') as dialog:
            a.apply_playhead(None)
            self.assertEqual(a.current()['start'],22.208)
            a.player.seek.assert_called_with(22.208)
            a.move_cut(23)
            self.assertEqual([r['t'] for r in a.rows],[5,13,22.291,23,31])
            self.assertEqual(a.metadata['23.000000']['event']['Title'],'Second')
            a.move_cut(22.291)
            self.assertEqual([r['t'] for r in a.rows],[5,13,22.291,31])
            a.move_cut(30.5)
            self.assertEqual(a.current()['start'],30.5)
            a.move_cut(33)
            self.assertEqual(a.current()['start'],33)
            self.assertEqual(a.events[0]['shots'][-1]['start'],31)
            dialog.assert_not_called()
        a.r.update()
        a.player.load.assert_not_called()

    def test_extend_event_back_across_scenes(self):
        a=self.a
        a.session_file=Path('test.tapecut')
        a.metadata['5.000000']={'shot':{'Title':'Scene five'}}
        a.overview(20)
        a.r.update()
        with patch('event_first.Gap') as editor:
            a.review_gap()
            editor.assert_called_once_with(a,2,60,event_index=1,position=20)
        self.assertTrue(a.move_cut(4,from_editor=True))
        self.assertEqual(a.current()['start'],4)
        self.assertEqual(a.events[0]['end'],4)
        self.assertEqual([s['start'] for s in a.current()['shots']],[4,5,31])
        self.assertEqual(a.metadata['4.000000']['event']['Title'],'Second')
        self.assertTrue(a.move_cut(5,from_editor=True))
        self.assertEqual([s['start'] for s in a.current()['shots']],[5,31])
        self.assertEqual(a.metadata['5.000000'],{'event':{'Title':'Second'},'shot':{'Title':'Scene five'}})
        self.assertEqual([r['t'] for r in a.rows],[5,13,31])

    def test_timeline_zoom_and_shared_cut(self):
        from types import SimpleNamespace
        a=self.a
        a.session_file=Path('test.tapecut')
        a.overview(20)
        a.r.update()
        c=a.timeline
        with patch.object(c,'winfo_width',return_value=716):
            c.view(0,60)
            x=c.x(20)
            c.zoom(.5,20)
            self.assertAlmostEqual(c.at(x),20)
            self.assertEqual(c.hit(x,30)[:2],('Event',20))
            self.assertIsNone(c.hit(x,58))
            c.press(SimpleNamespace(x=x,y=30))
            c.release(SimpleNamespace(x=c.x(18.9996),y=30))
            a.r.update()
            self.assertEqual(a.current()['start'],19)
            self.assertEqual(a.events[0]['end'],19)
            c.view(0,60)
            c.press(SimpleNamespace(x=c.x(31),y=115))
            c.cancel(None)
            self.assertEqual(a.events[1]['shots'][1]['start'],31)

    def test_scrub_at_edges_scrolls_and_cancels(self):
        from types import SimpleNamespace
        a=self.a
        a.overview(20)
        a.r.update()
        c=a.timeline
        with patch.object(c,'winfo_width',return_value=716):
            c.view(10,20)
            c.press(SimpleNamespace(x=c.x(20),y=69))
            for x,direction in [(713,1),(62,-1)]:
                c.motion(SimpleNamespace(x=x))
                self.assertIsNotNone(c.scroll_timer)
                c.after_cancel(c.scroll_timer)
                old=c.left
                c.scroll_edge(x)
                self.assertGreater((c.left-old)*direction,0)
                c.motion(SimpleNamespace(x=350))
                self.assertIsNone(c.scroll_timer)
            c.cancel(None)
            self.assertEqual(c.left,10)
            self.assertEqual(a.events[1]['start'],20)

    def test_metadata_date_and_category_entry(self):
        from metadata_ui import MetadataPanel
        from types import SimpleNamespace
        a=self.a
        a.history=Path(a.path).with_name('recent.json')
        with patch('metadata_ui.ClipPlayer.load'),patch.object(a,'save_metadata') as save:
            panel=MetadataPanel(a,2)
            a.r.update()
            date=panel.inputs['Date'][0]
            date.set('2/29/23')
            panel.tree.selection_set('2')
            a.r.update()
            self.assertEqual(panel.current,'1')
            self.assertTrue(panel.inputs['Date'][2].instate(['invalid']))
            date.set('7/4/1994')
            panel.inputs['Categories'][0].set('Family, Christmas, family')
            panel.tree.selection_set('2')
            a.r.update()
            self.assertEqual(panel.data['start']['event']['Date'],'07/04/94')
            panel.categories.insert(0,'family, chr')
            panel.categories.icursor('end')
            with patch.object(panel,'focus_get',return_value=panel.categories):
                panel.suggest_categories()
            self.assertEqual(panel.matches.get(0,'end'),('Christmas',))
            panel.choose_category(SimpleNamespace(widget=panel.categories))
            panel.apply()
            self.assertEqual(save.call_args.args[0]['20.000000']['event']['Categories'],'Family, Christmas')
            self.assertTrue(panel.history.exists())

    def test_metadata_player_follows_selection_and_preserves_edits(self):
        from metadata_ui import MetadataPanel
        from types import SimpleNamespace
        a=self.a
        with patch('metadata_ui.ClipPlayer.load') as load:
            panel=MetadataPanel(a,20)
            try:
                a.r.update()
                p=panel.player
                load.assert_called_with(a.path,20,56,position=20,lower=20,autoplay=False)
                p.pos=25
                p.skip(-30)
                self.assertEqual(load.call_args.kwargs['position'],20)
                p.skip(10)
                self.assertEqual(load.call_args.kwargs['position'],35)
                with patch.object(p.whole,'winfo_width',return_value=432):
                    p.scrub_clip(SimpleNamespace(x=216))
                    self.assertEqual(load.call_args.kwargs['position'],38)
                panel.inputs['Title'][0].set('Test title')
                panel.tree.selection_set('1.2')
                a.r.update()
                self.assertEqual((p.lo,p.hi),(5,20))
                panel.tree.selection_set('2')
                a.r.update()
                self.assertEqual(panel.inputs['Title'][0].get(),'Test title')
                self.assertEqual(a.metadata['20.000000']['event']['Title'],'Second')
            finally:panel.destroy()

    def test_metadata_date_on_screen_box(self):
        from metadata_ui import MetadataPanel
        import metadata as md
        a=self.a
        with patch('metadata_ui.ClipPlayer.load'):
            panel=MetadataPanel(a,20)
            try:
                first,second=panel.events[0],panel.events[1]
                panel.date_results={md.span_id(first):dict(date='06/21/92',votes=5,samples=8,first=first['start']+.5)}
                panel.tree.selection_set('2')
                a.r.update()
                self.assertIn('before 06/21/92',panel.date_info.cget('text'))
                self.assertTrue(panel.use_date.instate(['disabled']))
                panel.tree.selection_set('1')
                a.r.update()
                self.assertIn('Camcorder date 06/21/92',panel.date_info.cget('text'))
                panel.accept_date()
                self.assertEqual(panel.inputs['Date'][0].get(),'06/21/92')
            finally:panel.destroy()

    def test_metadata_fill_all_only_fills_empty_fields(self):
        from metadata_ui import MetadataPanel
        import metadata as md
        a=self.a
        with patch('metadata_ui.ClipPlayer.load'):
            panel=MetadataPanel(a,20)
            try:
                first,second=panel.events[0],panel.events[1]
                existing=md.effective(panel.data,second).get('Title')
                panel.data.setdefault(first['key'],{}).setdefault('event',{})['People']='Martin'
                panel.results={md.span_id(e):dict(choices=[('Birthday party','Birthday, Family')],usable=9)
                               for e in (first,second)}
                panel.date_results={md.span_id(first):dict(date='06/21/92',votes=5,samples=8,first=1)}
                panel.faces={'t':[]}
                with patch('metadata_ui.face_finder.event_people',side_effect=lambda f,n,e:['Peter','Martin']):
                    panel.fill_all('people')
                panel.fill_all('dates')
                panel.fill_all('titles')
                values=[md.effective(panel.data,e) for e in (first,second)]
                self.assertIn('Added titles and categories to 2 events',panel.help.cget('text'))
                self.assertEqual(values[0]['Title'],'Birthday party')
                self.assertEqual(values[1]['Title'],existing or 'Birthday party')
                self.assertTrue(all(v['Categories']=='Birthday, Family' for v in values))
                self.assertEqual(values[0]['Date'],'06/21/92')
                self.assertNotIn('Date',values[1])
                self.assertEqual([v['People'] for v in values],['Martin, Peter','Peter, Martin'])
            finally:panel.destroy()

    def test_metadata_apply_button_fits_in_window(self):
        from metadata_ui import MetadataPanel
        with patch('metadata_ui.ClipPlayer.load'):
            panel=MetadataPanel(self.a,20)
            try:
                # Packed first on the window itself, the footer gets its room before
                # the tall form, so Apply cannot be pushed off the bottom.
                footer=panel.apply_button.master
                self.assertIs(footer.master,panel)
                self.assertIs(panel.pack_slaves()[0],footer)
            finally:panel.destroy()

    def test_event_scrollbar_and_highlight_preview(self):
        a=self.a
        c=a.timeline
        c.view(15,30)
        self.assertEqual(c.scrollbar.get(),(.25,.75))
        c.scroll('moveto','.99')
        self.assertEqual(c.left,30)
        c.fit()
        self.assertEqual(c.scrollbar.get(),(0.,1.))
        a.session_file=Path('example.tapecut')
        a.overview(20)
        a.r.update()
        with patch('highlight_editor.Player.load') as load:
            win=a.manage_highlights()
            try:
                self.assertEqual(win.timeline.limits(),(20,56))
                self.assertFalse(win.timeline.handles)
                win.timeline.view(22,10)
                win.timeline.scroll('moveto','1')
                self.assertEqual(win.timeline.left,46)
                win.timeline.fit()
                self.assertEqual(win.timeline.left,20)
                win.jump(35)
                load.assert_called_with(a.path,35,56,lower=20,position=35,autoplay=False)
                win.title_value.set('  First   steps ')
                win.fields[0].set('25')
                win.fields[1].set('35')
                win.save()
                self.assertEqual(a.metadata['highlights'],[[25,35,'First steps']])
                self.assertEqual(win.table.item('0','values')[1],'First steps')
                self.assertEqual(len(a.events),2)
                # A second highlight cannot reuse the title, ignoring case.
                win.new()
                win.title_value.set('FIRST STEPS')
                win.fields[0].set('40')
                win.fields[1].set('45')
                win.save()
                self.assertEqual(a.metadata['highlights'],[[25,35,'First steps']])
                self.assertIn('already titled',a.status.get())
            finally:
                win.player.close()
                win.destroy()

    def test_shot_drag_respects_events_and_metadata(self):
        a=self.a
        a.session_file=Path('test.tapecut')
        a.metadata['31.000000']={'shot':{'Title':'Scene'}}
        a.overview(20)
        a.r.update()
        self.assertFalse(a.drag_cut('Shot',31,18))
        self.assertTrue(a.drag_cut('Shot',31,32))
        self.assertEqual(a.metadata['32.000000']['shot']['Title'],'Scene')
        self.assertTrue(a.drag_cut('Event',20,34))
        self.assertEqual(a.events[0]['shots'][-1]['start'],32)
        self.assertEqual(a.events[1]['start'],34)

    def test_keep_annotated_scene_and_protect_other_events(self):
        a=self.a
        a.session_file=Path('test.tapecut')
        a.metadata['20.000000']['shot']={'Title':'Old opening shot'}
        a.rows.insert(0,dict(t=3,mode='Event',why='Manual'))
        a.overview(20)
        a.r.update()
        self.assertFalse(a.move_cut(2.5,from_editor=True))
        self.assertEqual(a.current()['start'],20)
        self.assertTrue(a.move_cut(4,from_editor=True))
        self.assertEqual([s['start'] for s in a.current()['shots']],[4,5,31])
        self.assertEqual(a.metadata['20.000000'],{'shot':{'Title':'Old opening shot'}})
        self.assertEqual(a.metadata['4.000000'],{'event':{'Title':'Second'}})

    def test_outer_boundary_uses_range_editor(self):
        a=self.a
        a.player.frames=b'preview'
        with patch('event_first.Limits') as dialog:
            a.move_cut(1)
            dialog.return_value.place.assert_called_with(1)
            self.assertEqual(dialog.return_value.active,0)
            a.overview(20)
            a.r.update()
            a.boundary('end')
            a.move_cut(58)
            dialog.return_value.place.assert_called_with(58)
            self.assertEqual(dialog.return_value.active,1)
            self.assertEqual(a.bounds,(2,56))

    def test_adjacent_view_buttons_keep_shared_boundary_and_export_setting(self):
        a=self.a
        a.overview(2)
        a.r.update()
        a.boundary('end')
        a.player.pos=18.5
        a.only.set(False)
        a.all_button.invoke()
        a.r.update()
        self.assertEqual(a.tree.selection(),('2',))
        self.assertTrue(a.all_button.instate(['selected']))
        a.player.load.assert_called_with(a.path,20,60,position=18.5)
        a.check.invoke()
        a.r.update()
        self.assertTrue(a.check.instate(['selected']))
        self.assertEqual(a.current()['start'],2)
        self.assertEqual(a.edge,'end')
        a.player.load.assert_called_with(a.path,20,60,position=18.5)
        self.assertFalse(a.only.get())

    def test_scene_scope_and_return(self):
        a=self.a
        a.scenes()
        a.r.update()
        self.assertEqual(a.tree.get_children(),('0','1'))
        a.cuts()
        self.assertEqual(len(a.tree.get_children()),4)
        a.overview(20)
        a.r.update()
        self.assertEqual(a.current()['start'],20)
        a.scenes()
        self.assertEqual(a.tree.get_children(),('3',))

    def test_events_take_precedence_over_scene_settings(self):
        a=self.a
        a.only.set(False)
        self.assertTrue(a.export_events_only())
        a.enqueue()
        self.assertTrue(a.batch.ready()[0]['only'])
        with patch('tkinter.messagebox.askyesno') as ask:
            self.assertTrue(a.split_at(4.8))
            ask.assert_not_called()
        self.assertEqual(a.current()['start'],4.8)
        self.assertEqual(a.current()['shots'][1]['start'],5)
        a.cuts()
        self.assertFalse(a.export_events_only())

    def test_event_review_does_not_open_scene_list(self):
        from event_first import EventSuggestions
        a=self.a
        a.session_file=Path('example.tapecut')
        with patch('event_first.grouping.event_hints',return_value=({5,13,20},'test')), \
             patch.object(a,'run',side_effect=lambda fn,done,msg:done(fn())), \
             patch('event_first.Player'):
            a.find_events()
            dialog=next(w for w in a.r.winfo_children() if isinstance(w,EventSuggestions))
            dialog.decide(False)
            self.assertEqual(a.rows[0]['mode'],'Shot')
            dialog.decide(True)
        self.assertTrue(a.in_events)
        self.assertEqual([e['start'] for e in a.events],[2,13,20])

    def test_highlights_are_separate_from_cuts(self):
        a=self.a
        a.session_file=Path('example.tapecut')
        a.player.frames=b'preview'
        a.player.pos=6
        a.mark_highlight()
        a.player.pos=22
        a.finish_highlight()
        self.assertNotIn('highlights',a.metadata)
        a.player.pos=11
        a.finish_highlight()
        self.assertTrue(a.dirty)
        self.assertEqual(a.metadata['highlights'],[[6,11]])
        self.assertEqual([r['t'] for r in a.rows],[5,13,20,31])
        self.assertTrue(a.change_highlight(0,[6,12]))
        self.assertTrue(a.change_highlight(0,None))
        self.assertNotIn('highlights',a.metadata)

    def test_explicit_find_events_after_event_only_scan(self):
        from event_first import EventSuggestions
        a=self.a
        a.rows=[]
        a.overview(2)
        a.r.update()
        with patch('event_first.grouping.event_hints',return_value=({5,13,20},'test')), \
             patch.object(a,'run',side_effect=lambda fn,done,msg:done(fn())),patch('event_first.Player'):
            a.find_events()
            dialog=next(w for w in a.r.winfo_children() if isinstance(w,EventSuggestions))
            dialog.decide(False)
            dialog.decide(True)
            dialog.decide(None)
        self.assertEqual([(r['t'],r['mode']) for r in a.rows],[(5,'Ignore'),(13,'Event')])

    def test_optional_event_scan_stays_in_scope(self):
        a=self.a
        a.scenes()
        extra=[dict(t=t,mode='Ignore',why='Priority',extra_score=22) for t in (8,34)]
        with patch('app.sensitive.check',return_value=extra), \
             patch.object(a,'run',side_effect=lambda fn,done,msg:done(fn())):
            a.find_more()
        self.assertEqual(a.scope,(2,20))
        self.assertEqual([r['t'] for r in a.rows],[5,8,13,20,31])

    def test_merge_split_preserves_metadata_and_session(self):
        a=self.a
        a.session_file=Path('example.tapecut')
        a.overview(20)
        a.r.update()
        a.merge()
        self.assertTrue(a.dirty)
        self.assertEqual(len(a.events),1)
        self.assertEqual(a.rows[2]['mode'],'Ignore')
        a.player.frames=b'abc'
        a.player.pos=20
        a.split()
        self.assertEqual(len(a.events),2)
        self.assertIn('Second',a.listing.item('1','values')[0])
        self.assertEqual(len(a.rows),4)

    def test_restart_restores_counts_without_scanning(self):
        a=self.a
        target=base(a.path)
        target.with_suffix('.npz').touch()
        a.catalog.add([a.path])
        a.overview()
        fresh=Catalog(a)
        self.addCleanup(fresh.pool.shutdown)
        with patch('tape_library.scan') as scan, patch('tape_library.review') as review:
            fresh.show()
            self.assertEqual(fresh.tree.item('0','values')[2:5],('00:01:00','2','4'))
            self.assertIsNone(fresh.rebuild)
            scan.assert_not_called()
            review.assert_not_called()
            Path(a.path).write_bytes(b'replaced')
            fresh.draw()
            self.assertEqual(fresh.tree.item('0','values')[2:5],('—','—','—'))
            fresh.dismiss()

    def test_rebuild_counts_for_old_scan_and_changed_review(self):
        a=self.a
        c=a.catalog
        c.add([a.path])
        target=base(a.path)
        target.with_suffix('.npz').touch()
        target.with_suffix('.summary.json').write_text('broken')
        with patch('tape_library.scan') as scan, patch('trim.load',return_value=(a.bounds,None)), \
             patch('tape_library.review',return_value=(60,a.rows)) as review:
            c.show()
            c.rebuild[2].result(timeout=5)
            c.poll()
            self.assertEqual(c.tree.item('0','values')[2:5],('00:01:00','2','4'))
            target.with_suffix('.json').write_text('[]')
            review.return_value=(60,[])
            c.draw()
            c.rebuild[2].result(timeout=5)
            c.poll()
            self.assertEqual(c.tree.item('0','values')[2:5],('00:01:00','1','0'))
            scan.assert_not_called()
            c.dismiss()

    def test_background_join_row_then_open_when_batch_is_scanned(self):
        from join_queue import JoinQueue
        from types import SimpleNamespace
        a=self.a
        c=a.catalog
        gate=Event()
        def renderer(join,target,progress,started):
            progress('Saving 40%')
            gate.wait(5)
            Path(target).write_bytes(b'joined')
        c.joins.shutdown()
        c.joins=JoinQueue(renderer)
        self.addCleanup(c.joins.shutdown)
        self.addCleanup(gate.set)
        cap=SimpleNamespace(rate=30,frames=900)
        target=Path(a.path).with_name('Testing joined.mkv')
        c.add([a.path])
        c.show()
        c.joins.add(SimpleNamespace(left=cap,right=cap,out_frame=600,in_frame=300),target)
        c.joins_changed('queued')
        for _ in range(100):
            c.poll_joins()
            if c.tree.exists('join1') and c.tree.set('join1','Status')=='Saving 40%':break
            gate.wait(.02)
        self.assertEqual(c.tree.get_children()[0],'join1')
        self.assertEqual(c.tree.set('join1','Duration'),'00:00:40')
        c.tree.selection_set('join1')
        c.tree.focus('join1')
        self.assertEqual(c.selected(),[])
        self.assertEqual(c.toggle_focused(None),'break')
        c.sort_by('Capture')
        self.assertEqual(c.tree.get_children()[0],'join1')
        # Closing the app asks first and keeps working when declined.
        with patch('event_first.messagebox.askyesno',return_value=False) as ask:
            a.close()
        ask.assert_called_once()
        self.assertTrue(c.joins.busy())
        with patch.object(a,'load') as load:
            gate.set()
            for _ in range(250):
                c.poll_joins()
                if str(target) in c.paths:break
                time.sleep(.02)
            self.assertIn(str(target),c.paths)
            self.assertFalse(c.tree.exists('join1'))
            self.assertEqual(c.pending[0],str(target))
            load.assert_not_called()  # Waits for the background scan.
            c.pending.clear()
            c.open_saved_joins()
            # The library stays open. The new tape is selected instead.
            load.assert_not_called()
            self.assertIsNotNone(c.window)
            self.assertEqual(c.selected(), [str(target)])
            self.assertIn('ready', c.status.get())
            # Closing the library opens the joined tape.
            c.dismiss()
            c.open_saved_joins()
            load.assert_called_once_with(str(target))

    def test_joined_tape_nests_its_parts(self):
        import tapes
        a = self.a
        c = a.catalog
        part1 = Path(a.path)
        part2 = part1.with_name('Testing.5.mpg')
        other = part1.with_name('Other.mpg')
        for file in (part2, other):
            file.touch()
        tape = tapes.save(part1.with_name('Testing joined.tapejoin'), 30, [(part1, 0, 900, 0), (part2, 120, 900, 0)])
        c.add([str(part1), str(part2), str(other), str(tape.file)])
        c.show()
        top = c.tree.get_children()
        names = {c.tree.set(item, 'Capture'): item for item in top}
        self.assertEqual(sorted(names), ['Other.mpg', 'Testing joined.tapejoin'])
        tape_row = names['Testing joined.tapejoin']
        parts = c.tree.get_children(tape_row)
        self.assertEqual(sorted(c.tree.set(item, 'Capture').split()[-1] for item in parts), ['Testing.5.mpg', 'Testing.mpg'])
        self.assertFalse(c.tree.item(tape_row, 'open'))
        self.assertEqual(c.tree.set(tape_row, 'Continuation'), 'Joined tape')
        # Opening the tape survives a redraw and a sort.
        c.tree.focus(tape_row)
        c.tree.item(tape_row, open=True)
        c.remember_open(True)
        c.sort_by('Capture')
        c.draw()
        self.assertTrue(c.tree.item(tape_row, 'open'))
        self.assertEqual(len(c.tree.get_children(tape_row)), 2)
        # A part can still be selected and opened from inside the tape.
        c.tree.selection_set(parts[0])
        self.assertEqual(len(c.selected()), 1)
        # Hiding the joined tape shows its parts as normal rows again.
        c.tree.selection_set(tape_row)
        c.remove_selected()
        self.assertEqual(len(c.tree.get_children()), 3)
        c.dismiss()

    def test_library_approval_and_export_history(self):
        from batch import Batch
        a=self.a
        c=a.catalog
        base(a.path).with_suffix('.npz').touch()
        a.overview()
        c.add([a.path])
        c.show()
        c.tree.focus('0')
        with patch.object(a,'run',side_effect=lambda fn,done,msg:done(fn())):
            c.toggle_focused(None)
            self.assertIn('Queued',c.tree.set('0','Export'))
            self.assertTrue(a.batch.ready()[0]['only'])
            c.check([a.path],toggle=True)
            self.assertFalse(a.batch.ready())
            c.check([a.path])
            with patch('batch.export',return_value='Output folder'):
                self.assertEqual(a.batch.process(a.batch.ready()[0],'.'),'Done')
            a.batch=Batch(a.batch.file)
            c.draw()
            self.assertIn('Exported',c.tree.set('0','Export'))
            c.check([a.path])
            self.assertFalse(a.batch.ready())
            c.check([a.path],toggle=True)
            c.check([a.path],toggle=True)
            self.assertIn('Exported',c.tree.set('0','Export'))
            a.persist()
            c.draw()
            self.assertIn('Review',c.tree.set('0','Export'))
            self.assertFalse(a.batch.ready())
        c.dismiss()

    def test_named_library_switch_and_restart(self):
        a=self.a
        c=a.catalog
        dad=a.path
        friend=str(Path(dad).with_name('Friend.mpg'))
        Path(friend).touch()
        c.add([dad,friend])
        a.enqueue()
        c.show()
        c.tree.selection_set('0')
        file=Path(dad).with_name('Dad.tapelibrary')
        with patch('tape_library.filedialog.asksaveasfilename',return_value=str(file)):
            c.switch_library('selected')
        a.r.update()
        self.assertEqual(c.paths,[dad])
        self.assertFalse(a.batch.ready())
        self.assertFalse(a.path)
        self.assertFalse(a.listing.get_children())
        self.assertEqual(c.name,'Dad')
        self.assertNotIn(friend,file.read_text())
        a.paths=[friend]
        fresh=Catalog(a)
        self.addCleanup(fresh.pool.shutdown)
        self.assertEqual(fresh.paths,[dad])
        self.assertNotIn(friend,a.paths)
        c.switch_library('default')
        self.assertEqual(c.paths,[dad,friend])
        self.assertEqual(len(a.batch.ready()),1)
        c.dismiss()

    def test_restart_retains_sort_column_and_direction(self):
        a=self.a
        c=a.catalog
        c.add(['Tape 2.mpg','Tape 11.mpg'])
        c.show()
        c.sort_by('Capture')
        c.sort_by('Capture')
        c.dismiss()
        fresh=Catalog(a)
        self.addCleanup(fresh.pool.shutdown)
        fresh.show()
        self.assertEqual(fresh.tree.get_children(),('1','0'))
        self.assertEqual(fresh.tree.heading('Capture','text'),'Capture ▼')
        fresh.dismiss()
        c.sort_file.write_text('["Not a column",true]')
        fallback=Catalog(a)
        self.addCleanup(fallback.pool.shutdown)
        self.assertIsNone(fallback.sort_column)

    def test_library_sort_and_select_visible(self):
        c=self.a.catalog
        paths=[]
        for name,count in [('Tape 10',12),('Tape 2.5',None),('Tape 2',3)]:
            path=Path(self.a.path).with_name(name+'.mpg')
            path.touch()
            paths.append(str(path))
            if count:
                c.results[str(path)]=(identity(path),f'00:{count:02}:00',count,20-count)
        c.add(paths)
        c.show()
        c.tree.selection_set('2')
        for col in c.tree['columns']:
            c.sort_by(col)
            self.assertEqual(c.selected(),[paths[2]])
        c.sort_by('Capture')
        self.assertEqual(c.tree.get_children(),('2','1','0'))
        c.sort_by('Capture')
        self.assertEqual(c.tree.get_children(),('0','1','2'))
        for col in ('Duration','Events'):
            c.sort_by(col)
            self.assertEqual(c.tree.get_children(),('2','0','1'))
            c.sort_by(col)
            c.draw()
            self.assertEqual(c.tree.get_children(),('0','2','1'))
        c.search.set('Tape 2')
        self.assertEqual(c.select_all(),'break')
        self.assertEqual(set(c.selected()),set(paths[1:]))
        c.remove_selected()
        c.search.set('')
        c.select_all()
        self.assertEqual(c.selected(),paths[:1])
        c.dismiss()

    def test_session_removal_survives_reopening_but_preserves_catalog(self):
        a=self.a
        c=a.catalog
        other=str(Path(a.path).with_name('Other.mpg'))
        a.paths=[a.path]
        c.add([a.path,other])
        saved=c.file.read_bytes()
        c.show()
        c.enqueue([a.path,other])
        c.tree.selection_set('0','1')
        c.remove_selected()
        self.assertFalse(c.tree.get_children())
        self.assertFalse(c.pending)
        self.assertEqual(c.file.read_bytes(),saved)
        self.assertTrue(Path(a.path).is_file())
        c.dismiss()
        c.show()
        self.assertFalse(c.tree.get_children())
        c.add([a.path])
        self.assertEqual(c.tree.get_children(),('0',))
        c.search.set('other')
        c.restore()
        self.assertEqual(c.tree.get_children(),('0','1'))
        self.assertFalse(c.pending)
        c.dismiss()

    def test_ai_scans_queue_for_every_selected_tape_and_can_be_cleared(self):
        import library_scans
        a=self.a
        c=a.catalog
        other=str(Path(a.path).with_name('Other.mpg'))
        Path(other).touch()
        a.paths=[a.path]
        c.add([a.path,other])
        c.show()
        c.tree.selection_set('0','1')
        with patch('library_scans.unavailable',return_value=''):
            c.scan_with_ai([library_scans.FACES,library_scans.DATES])
        # Each tape gets each scan, and its event scan first because it has none.
        self.assertEqual(len(c.tasks),4)
        self.assertEqual(len(c.pending),2)
        self.assertIn('waiting',c.tree.set('0','Scans'))
        self.assertIn('4 job(s) added',c.status.get())
        with patch('library_scans.unavailable',return_value=''):
            c.scan_with_ai([library_scans.FACES])
        self.assertEqual(len(c.tasks),4)
        # A running AI scan shows its progress in its own column and is told to stop.
        c.active,c.active_kind=c.tasks.pop(0)
        c.progress_text='Finding faces in Testing.mpg   40%'
        c.show_progress()
        self.assertEqual(c.tree.set(str(c.paths.index(c.active)),'Scans'),'Faces 40%')
        c.clear()
        self.assertTrue(c.stop_scan)
        self.assertFalse(c.tasks or c.pending)
        c.active=c.active_kind=None
        with patch('library_scans.unavailable',return_value='The face models are not downloaded.'), \
             patch('tkinter.messagebox.showinfo') as told:
            c.scan_with_ai([library_scans.FACES])
        self.assertFalse(c.tasks)
        self.assertIn('not downloaded',told.call_args.args[1])
        c.dismiss()

    def test_preview_copy_is_offered_once_when_scanning_or_when_playback_was_slow(self):
        import previews
        a=self.a
        c=a.catalog
        a.paths=[a.path]
        c.add([a.path])
        task=(a.path,'preview')
        # Scanning a capture that will play slowly asks once, and Yes queues the copy.
        with patch('previews.likely_slow',return_value=True), \
             patch('tape_library.offer_preview',return_value='yes') as offer:
            c.enqueue([a.path])
            c.enqueue([a.path])
        self.assertEqual(offer.call_count,1)
        self.assertEqual(c.tasks,[task])
        self.assertFalse(previews.may_suggest(a.path))
        c.tasks.clear()
        c.pending.clear()
        # A slow window in the player asks too, but not for a capture already asked about.
        with patch('tape_library.offer_preview',return_value='yes') as offer:
            a.slow_preview(a.path,4.2)
            self.assertFalse(offer.called)
            (Path(a.path).parent/'preview-suggested.json').unlink()
            a.slow_preview(a.path,4.2)
        self.assertIn('4 seconds',offer.call_args.args[1])
        self.assertEqual(c.tasks,[task])
        c.tasks.clear()
        # "Don't suggest this again" stops every later suggestion.
        (Path(a.path).parent/'preview-suggested.json').unlink()
        with patch('tape_library.offer_preview',return_value='never'):
            a.slow_preview(a.path,4.2)
        self.assertFalse(c.tasks)
        self.assertFalse(previews.may_suggest(a.path))

    def test_installer_start_says_tapecut_is_installed(self):
        from event_first import installed_message
        self.assertEqual(installed_message([]),'')
        self.assertIn('TapeCut 0.2.4 is installed',installed_message(['--installed','0.2.4']))

    def test_removed_tapes_stay_removed_after_restart(self):
        from tape_library import Catalog
        a=self.a
        c=a.catalog
        other=str(Path(a.path).with_name('Other.mpg'))
        c.add([a.path,other])
        c.show()
        self.assertEqual(c.remove_button.cget('text'),'Remove from library')
        row=next(i for i in c.tree.get_children() if c.tree.item(i,'values')[0]=='Other.mpg')
        c.tree.selection_set(row)
        c.remove_selected()
        c.dismiss()
        later=Catalog(a)  # A new catalog reads the saved state, as after a restart.
        self.addCleanup(later.pool.shutdown)
        self.assertTrue(later.hidden)
        self.assertEqual(later.hidden,c.hidden)
        c.show()
        c.restore()
        c.dismiss()
        again=Catalog(a)
        self.addCleanup(again.pool.shutdown)
        self.assertFalse(again.hidden)

    def test_catalog_queue_during_review(self):
        a=self.a
        c=a.catalog
        c.show()
        c.add([a.path])
        c.tree.selection_set('0')
        self.assertEqual(c.selected(),[a.path])
        c.dismiss()
        gate=Event()
        def worker(path,progress):
            gate.wait(3)
            return a.source,'00:01:00',2,4
        with patch('tape_library.inspect',side_effect=worker):
            c.enqueue([a.path,a.path])
            c.poll()
            try:
                self.assertFalse(c.pending)
                a.overview(30)
                self.assertEqual(a.current()['start'],20)
            finally:
                gate.set()
            c.job.result(timeout=5)
            c.poll()
            self.assertEqual(c.results[a.path][2:],(2,4))
