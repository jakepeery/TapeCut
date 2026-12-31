import io
import unittest
from engine import audio_levels,np

class StreamingAudio(unittest.TestCase):
    def test_partial_block_and_levels(self):
        data=np.repeat(np.array([0,16384,-16384],dtype='<i2'),1000)
        levels=audio_levels(io.BytesIO(data.tobytes()+b'partial'))
        np.testing.assert_allclose(levels,[-100,-6.0206,-6.0206],atol=.001)

    def test_empty_audio(self):
        self.assertEqual(len(audio_levels(io.BytesIO())),0)

    def test_chunk_boundary(self):
        data=np.full(257000,8192,dtype='<i2')
        levels=audio_levels(io.BytesIO(data.tobytes()))
        self.assertEqual(len(levels),257)
        self.assertAlmostEqual(float(levels[-1]),-12.0412,places=3)
