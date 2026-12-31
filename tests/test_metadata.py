from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch
import csv
import app,batch,engine,metadata as md,metadata_ai,sessions

class MetadataTests(TestCase):
    def test_optional_dates(self):
        self.assertEqual(md.format_date('  '),'')
        self.assertEqual(md.format_date('7/4/1994'),'07/04/94')
        self.assertEqual(md.format_date('2/29/00'),'02/29/00')
        for value in ('2/29/1900','2/29/23','12/32/95','1994','04/01/1'):
            with self.assertRaises(ValueError):md.format_date(value)

    def test_category_suggestions(self):
        file=self.root/'categories.json'
        md.write(file,['Family','Family Reunion'])
        known=md.category_history(file,{'start':{'event':{'Categories':'family, Travel'}},'highlights':[]})
        self.assertEqual(md.category_matches('Family, fa, Travel',10,known),(7,10,['Family Reunion']))
        self.assertEqual(md.category_matches('Trip',4,known)[2],[])
        self.assertEqual(md.category_list('family, family, Road   Trip, road trip',known),['Family','Road Trip'])

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/'source.mpg'
        self.path.write_bytes(b'capture')
        self.rows=[dict(t=t,mode=m,why='Manual') for t,m in
                   [(1,'Event'),(3,'Shot'),(4,'Ignore'),(6,'Event'),(9,'Shot')]]
        self.bounds=(2,9)
        self.data={'start':{'event':{'Title':'Show','People':'Alex','Favorite':'Yes'},
                            'shot':{'Title':'Intro'}},
                   md.key(3):{'shot':{'People':'','Favorite':'No'}},
                   md.key(6):{'event':{'Title':'=Example'}}}

    def test_inherit_and_override(self):
        first,second=md.spans(self.rows,self.bounds)
        self.assertEqual([s['end'] for s in first['shots']],[3,6])
        self.assertEqual(second['end'],9)
        self.data['start']['event']['People']='Pat'
        self.assertEqual(md.effective(self.data,first,first['shots'][0])['People'],'Pat')
        self.assertEqual(md.effective(self.data,first,first['shots'][1]),
                         {'Title':'Show','Favorite':'No','People':''})
        self.assertNotIn('People',md.effective(self.data,second))

    def test_session_and_review(self):
        file=self.root/'share.tapecut'
        sessions.save(file,self.path,batch.identity(self.path),self.rows,self.bounds,False,False,metadata=self.data)
        self.assertEqual(sessions.read(file)['metadata'],self.data)
        with patch.object(engine,'CACHE',self.root):
            md.write(md.file_for(self.path,False),self.data)
            self.assertEqual(md.load(self.path,False),self.data)
            self.assertEqual(md.load(self.path,True),{})
        with self.assertRaises(ValueError):md.validate({'start':{'shot':{'People':[]}}})

    def test_nudge(self):
        a=Mock(job=None,metadata=self.data,rows=self.rows)
        a.reposition=app.App.reposition.__get__(a)
        a.tree.selection.return_value=('1',)
        a.tree.focus.return_value='1'
        app.App.edit(a,None,.125)
        moved=a.save_metadata.call_args.args[0]
        self.assertEqual(moved[md.key(3.125)],self.data[md.key(3)])
        self.assertNotIn(md.key(3),moved)

    def test_csv(self):
        for only in (True,False):
            file=self.root/'metadata.csv'
            md.export_csv(file,self.rows,self.bounds,self.data,only)
            with file.open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),2 if only else 3)
            self.assertEqual(rows[0]['Title'],'Show' if only else 'Intro')
            self.assertEqual(rows[-1]['Title'],"'=Example")
            self.assertEqual(rows[-1]['File'],'Tape_=Example.mkv')

    def test_duplicate_flat_names(self):
        data={'start':{'event':{'Title':'Christmas: Morning?'}},
              md.key(6):{'event':{'Title':'CHRISTMAS / Morning.'}},
              'highlights':[[6,7],[3,4],[4,5]]}
        stems,names=md.export_names('Tape 1',[self.rows[3]],data)
        self.assertEqual(names,['Tape 1_Christmas Morning.mkv','Tape 1_CHRISTMAS Morning (2).mkv'])
        clips=md.highlight_files(self.rows,self.bounds,data,stems)
        self.assertEqual([c[0] for c in clips],['Tape 1_Christmas Morning_Highlight 001.mp4',
                         'Tape 1_Christmas Morning_Highlight 002.mp4','Tape 1_CHRISTMAS Morning (2)_Highlight 001.mp4'])

    def test_highlight_titles_name_files_and_stay_unique(self):
        import csv
        data = {'start': {'event': {'Title': 'Christmas'}},
                'highlights': [[3, 4, "Grandpa's reaction"], [4, 5], [2, 2.5, 'Opening: presents?']]}
        md.validate(data)
        stems, _ = md.export_names('Tape 1', [self.rows[3]], data)
        clips = md.highlight_files(self.rows, self.bounds, data, stems)
        self.assertEqual([c[0] for c in clips], ['Tape 1_Christmas_Opening presents.mp4',
                                                 "Tape 1_Christmas_Grandpa's reaction.mp4",
                                                 'Tape 1_Christmas_Highlight 003.mp4'])
        self.assertEqual([c[4] for c in clips], ['Opening: presents?', "Grandpa's reaction", ''])
        # Titles must be unique on a tape, ignoring case and extra spaces.
        data['highlights'].append([4.5, 5, "GRANDPA'S   reaction"])
        with self.assertRaisesRegex(ValueError, 'Two highlights are titled'):
            md.validate(data)
        data['highlights'].pop()
        # Older highlights without a title still load.
        md.validate({'highlights': [[1, 2]]})
        with self.assertRaises(ValueError):
            md.validate({'highlights': [[1, 2, 7]]})
        # The metadata CSV gives a titled highlight its own Title and keeps the event title.
        file = self.root / 'metadata.csv'
        md.export_csv(file, self.rows, self.bounds, data, True)
        with file.open(encoding='utf-8-sig') as stream:
            rows = {row['File']: row for row in csv.DictReader(stream)}
        row = rows["Tape_Christmas_Grandpa's reaction.mp4"]
        self.assertEqual((row['Event title'], row['Title']), ('Christmas', "Grandpa's reaction"))
        self.assertEqual(rows['Tape_Christmas_Highlight 003.mp4']['Title'], 'Christmas')

    def test_batch_snapshot(self):
        q=batch.Batch(self.root/'q.json')
        q.approve(self.path,self.rows,False,False,batch.identity(self.path),self.bounds,self.data)
        self.data.clear()
        with patch('batch.export') as export:
            q.process(q.ready()[0],self.root)
            self.assertEqual(export.call_args.args[-1]['start']['event']['Title'],'Show')

    def test_highlight_queue_and_joined_session(self):
        path=self.path.rename(self.root/'Tape joined.mkv')
        self.data['highlights']=[[3,5]]
        file=self.root/'highlights.tapecut'
        sessions.save(file,path,batch.identity(path),self.rows,self.bounds,True,False,metadata=self.data)
        self.assertEqual(sessions.read(file)['metadata']['highlights'],[[3,5]])
        q=batch.Batch(self.root/'q.json')
        q.approve(path,self.rows,True,False,batch.identity(path),self.bounds,self.data)
        self.data['highlights'][0][1]=7
        self.assertEqual(q.ready()[0]['metadata']['highlights'],[[3,5]])
        with self.assertRaisesRegex(ValueError,'crosses'):
            q.approve(path,self.rows,True,False,batch.identity(path),self.bounds,self.data)

    def test_blue_screen_and_cache(self):
        image=engine.np.zeros((256,256,3),dtype='uint8')
        image[:,:,2]=255
        self.assertFalse(metadata_ai.usable(image))
        image[:128,:,0]=255
        self.assertTrue(metadata_ai.usable(image))
        first=md.spans(self.rows,self.bounds)[0]
        self.rows[3]['t']+=.125
        self.assertNotEqual(md.span_id(first),md.span_id(md.spans(self.rows,self.bounds)[0]))


class SkipTests(TestCase):
    def test_skip_field_and_delete_me_title(self):
        self.assertTrue(md.skipped({'Skip': 'Yes'}))
        self.assertTrue(md.skipped({'Title': '  delete   ME '}))
        self.assertFalse(md.skipped({'Title': 'Delete Me Not'}))
        self.assertFalse(md.skipped({'Skip': 'No', 'Title': 'Party'}))
        md.validate({'start': {'event': {'Skip': 'Yes'}}})
        with self.assertRaises(ValueError):
            md.validate({'start': {'event': {'Skip': 'maybe'}}})

    def test_a_shot_can_be_skipped_inside_a_kept_event(self):
        rows = [dict(t=3, mode='Shot', why='x'), dict(t=6, mode='Event', why='x')]
        data = {md.key(3): {'shot': {'Skip': 'Yes'}}, md.key(6): {'event': {'Skip': 'Yes'}}}
        self.assertEqual(md.kept_clips(rows, (0, 9), data, False), [True, False, False])
        self.assertEqual(md.kept_clips(rows, (0, 9), data, True), [True, False])
        names = [n for n, *_ in md.exported_files(rows, (0, 9), data, False)]
        self.assertEqual(names, ['Tape_Event 001_Shot 001.mkv'])
