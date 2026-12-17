import unittest
import numpy as np
from engine.media.mixing.audio import compose


class MixingTests(unittest.TestCase):
    def test_keeps_background_and_places_russian_speech_at_correct_frame(self):
        original=np.full((10,2),.5,dtype=np.float32)
        vocals=np.full_like(original,.3)
        wave=np.array([.1,.2,.1],np.float32)
        result=compose(original,vocals,[dict(start_frame=2,end_frame=5,wave=wave)],10)
        np.testing.assert_allclose(result[:2],original[:2])
        np.testing.assert_allclose(result[2:5,0],.2+.3*.06+wave,rtol=1e-6)
        np.testing.assert_allclose(result[5:],original[5:])
        self.assertEqual(result.shape,original.shape)

    def test_no_speech_and_final_silence_are_preserved(self):
        original=np.zeros((10,2),np.float32);original[:3]=.2
        np.testing.assert_array_equal(compose(original,np.zeros_like(original),[],10),original)

    def test_stereo_background_is_not_replaced_by_mono(self):
        vocals=np.full((10,2),.2,np.float32)
        background=np.tile([.1,.3],(10,1)).astype(np.float32)
        result=compose(background+vocals,vocals,[dict(start_frame=1,end_frame=3,wave=np.ones(2,np.float32)*.1)],10)
        self.assertAlmostEqual(float(result[1,1]-result[1,0]),.2,places=6)

    def test_invalid_placement_never_silently_truncates_a_phrase(self):
        original=np.zeros((10,2),np.float32)
        for placement in [dict(start_frame=-1,end_frame=2,wave=np.ones(2)),dict(start_frame=1,end_frame=2,wave=np.ones(3)),
                          dict(start_frame=1,end_frame=3,wave=np.array([float("nan")])),dict(start_frame=1,end_frame=3,wave=np.array([]))]:
            with self.subTest(placement=placement),self.assertRaises(ValueError):
                compose(original,original,[placement],10)

    def test_limiter_is_finite_and_bounded(self):
        original=np.full((10,2),.8,np.float32)
        result=compose(original,np.zeros_like(original),[dict(start_frame=2,end_frame=5,wave=np.ones(3))],10)
        self.assertTrue(np.isfinite(result).all())
        self.assertLess(float(np.abs(result).max()),.981)
