import tempfile
import unittest
from pathlib import Path
from batch import identity
import sessions
from compare_review import pair

class SessionTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        self.tape=self.folder/'Example.mpg'
        self.tape.write_bytes(b'placeholder recording')
        self.file=self.folder/'demo.tapecut'
        self.rows=[dict(t=5,mode='Event',why='Manual',reviewed=True),
                   dict(t=9,mode='Ignore',why='Priority',extra_score=20,detected_at=9)]
        sessions.save(self.file,self.tape,identity(self.tape),self.rows,(2,12),True,False)

    def test_only_explicit_new_scenes_return_in_preview(self):
        from engine import manual_scenes
        rows=[dict(t=3,mode='Shot',why='Manual',reviewed=True),*self.rows,
              dict(t=10,mode='Shot',why='Manual',manual_scene=True)]
        sessions.save(self.file,self.tape,identity(self.tape),rows,(2,12),True,False)
        saved=sessions.read(self.file)['rows']
        self.assertEqual([r['mode'] for r in manual_scenes(saved)],['Ignore','Event','Ignore','Shot'])
        self.assertEqual(saved,rows)

    def test_portable(self):
        self.assertNotIn(str(self.folder),self.file.read_text())
        self.assertNotIn('placeholder recording',self.file.read_text())
        data=sessions.read(self.file)
        self.assertEqual(data['rows'],self.rows)
        self.assertEqual(data['bounds'],[2,12])
        self.assertTrue(data['only'])
        new=self.tape.rename(self.folder/'Renamed.mpg')
        self.assertEqual(sessions.verify(data,new),identity(new))
        new.write_bytes(b'x'*data['size'])
        with self.assertRaises(ValueError):sessions.verify(data,new)

    def test_joined_media_progress_matches_original_digest(self):
        tape=self.tape.rename(self.folder/'Tape 1 joined.mkv')
        progress=[]
        sessions.save(self.file,tape,identity(tape),self.rows,(2,12),True,False,progress=progress.append)
        self.assertEqual(progress[-1],100)
        data=sessions.read(self.file)
        self.assertEqual(data['sha256'],sessions.digest(tape))
        self.assertEqual(sessions.verify(data,tape,progress.append),identity(tape))
        self.assertEqual(data['rows'],self.rows)

    def test_every_capture_type_the_app_opens_can_be_saved(self):
        # 0.2.0 let the app open MP4, MOV, M4V, AVI and TS captures, but saving
        # their tape edits failed with "Invalid source name" until 0.2.3.
        import tapes
        for suffix in tapes.CAPTURE_SUFFIXES:
            tape=self.folder/('Camera'+suffix)
            tape.write_bytes(b'placeholder recording')
            sessions.save(self.file,tape,identity(tape),self.rows,(2,12),True,False)
            self.assertEqual(sessions.read(self.file)['media'],'Camera'+suffix)

    def test_invalid_media_fails_before_checking_and_preserves_session(self):
        tape=self.tape.rename(self.folder/'unsupported.xyz')
        before=self.file.read_bytes()
        progress=[]
        with self.assertRaises(ValueError):
            sessions.save(self.file,tape,identity(tape),self.rows,(2,12),True,False,progress=progress.append)
        self.assertEqual(progress,[])
        self.assertEqual(self.file.read_bytes(),before)

    def test_bad_file(self):
        for bad in [dict(media='../unsafe.mpg'),dict(bounds=[2,float('nan')]),
                    dict(rows=self.rows[::-1]),dict(media='C:/example.mpg'),dict(format='Newer')]:
            with self.assertRaises(ValueError):sessions.validate(sessions.read(self.file)|bad)
        with self.assertRaises(ValueError):
            sessions.save(self.tape,self.tape,identity(self.tape),[],(0,20),False,False)

    def test_match_once(self):
        matched,extra=pair([dict(t=4),dict(t=6)],[dict(t=5.9),dict(t=10)])
        self.assertEqual(matched,{1:0})
        self.assertEqual(extra,[dict(t=10)])
