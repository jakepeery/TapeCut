from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import batch

class BatchTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/'source.mpg'
        self.path.write_bytes(b'capture')
        self.q=batch.Batch(self.root/'queue.json')
        self.rows=[dict(t=1,mode='Shot'),dict(t=2,mode='Event'),dict(t=3,mode='Ignore')]
        self.q.approve(self.path,self.rows,False,True,batch.identity(self.path))

    def test_snapshot_and_invalidation(self):
        self.rows[0]['mode']='Ignore'
        self.assertEqual(len(self.q.ready()[0]['cuts']),2)
        self.q.invalidate(self.path,False)
        self.assertTrue(self.q.ready())
        self.q.invalidate(self.path,True)
        self.assertFalse(batch.Batch(self.q.file).ready())
        self.q.approve(self.path,self.rows,True,True,batch.identity(self.path))
        self.assertEqual(len(self.q.items),1)
        self.assertEqual(len(self.q.items[0]['cuts']),1)

    def test_source_changed(self):
        self.path.write_bytes(b'new capture')
        with patch('batch.export') as run:
            self.assertEqual(self.q.process(self.q.items[0],self.root),'Failed')
            run.assert_not_called()

    def test_interrupted(self):
        self.q.items[0]['state']='Running'
        self.q.save()
        self.assertEqual(batch.Batch(self.q.file).items[0]['state'],'Interrupted')

    def test_space(self):
        with patch('batch.shutil.disk_usage') as disk:
            disk.return_value.free=1
            with self.assertRaises(ValueError):self.q.preflight(self.root)

    def test_no_repeated_export(self):
        with patch('batch.export',return_value=self.root):
            self.assertEqual(self.q.process(self.q.items[0],self.root),'Done')
            self.assertEqual(batch.Batch(self.q.file).ready(),[])
            with self.assertRaises(ValueError):self.q.process(self.q.items[0],self.root)
