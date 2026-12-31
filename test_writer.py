import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from engine import export, ff, np, sp, duration
from player import preview_audio

class WriterTests(unittest.TestCase):
    def test_highlight_is_an_extra_file(self):
        import av,csv
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'sample.mpg'
            p.write_bytes(sp.run(ff('-v','error','-f','lavfi','-i','testsrc2=size=320x240:rate=25:d=5',
                                    '-c:v','mpeg2video','-g',1,'-f','mpeg','pipe:1'),
                                 capture_output=True,check=True).stdout)
            rows=[dict(t=2,mode='Shot',why='manual')]
            data={'start':{'event':{'Title':'Test'}},'highlights':[[1.56,2.76]]}
            folder=export(p,rows,d,True,(1,4),data)
            self.assertAlmostEqual(duration(folder/'sample_Test.mkv')[0],3,delta=.1)
            with av.open(str(folder/'sample_Test_Highlight 001.mp4')) as c:
                self.assertAlmostEqual(len(list(c.decode(video=0)))/25,1.2,delta=.05)
            with (folder/'metadata.csv').open(encoding='utf-8-sig') as f:
                entries=list(csv.DictReader(f))
            self.assertEqual([e['Title'] for e in entries],['Test','Test'])
            self.assertTrue(all((folder/e['File']).is_file() for e in entries))
            with (folder/'index.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual([e['file'] for e in csv.DictReader(f)],[e['File'] for e in entries])
            self.assertFalse(any(p.is_dir() for p in folder.iterdir()))
    def test_preview_volume(self):
        pcm=np.array([-32768,-1234,0,2468,32766],dtype='<i2')
        data=pcm.tobytes()
        self.assertEqual(preview_audio(data,0),b'')
        self.assertEqual(preview_audio(data,100),data)
        self.assertEqual(preview_audio(data,50),(pcm//2).tobytes())

    def test_denied_segment_list(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'sample.mpg'
            p.write_bytes(sp.run(ff('-v','error','-f','lavfi','-i','testsrc2=size=320x240:rate=25:d=5',
                                    '-c:v','mpeg2video','-g',1,'-f','mpeg','pipe:1'),
                                 capture_output=True,check=True).stdout)
            real=sp.run
            def deny(cmd,**kw):
                if '-segment_list' in cmd:
                    kw['stderr'].write(b'Permission denied')
                    return sp.CompletedProcess(cmd,1)
                return real(cmd,**kw)
            with patch('engine.sp.run',deny):
                folder=export(p,[dict(t=2,mode='Shot',why='manual')],d,False,(1,4))
            files=sorted(folder.rglob('*.mkv'))
            self.assertEqual(len(files),2)
            self.assertAlmostEqual(duration(files[0])[0],1,delta=.09)
            self.assertAlmostEqual(duration(files[1])[0],2,delta=.09)
            for part in files:
                real(ff('-v','error','-xerror','-i',part,'-f','null','-'),check=True)
            self.assertIn('completed successfully',(folder/'decoder.log').read_text())
