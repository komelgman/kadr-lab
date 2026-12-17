"""Repeated windows must not inherit the random state of earlier model calls."""
import random,unittest

class RecognitionReproducibilityTests(unittest.TestCase):
    def test_separation_shift_is_repeatable_without_changing_callers_random_state(self):
        from engine.media.recognition.reproducibility import separation_random
        original=random.getstate();self.addCleanup(random.setstate,original)
        results=[]
        for seed in (11,47):
            random.seed(seed);before=random.getstate()
            with separation_random():results.append([random.randint(0,22050) for _ in range(4)])
            self.assertEqual(random.getstate(),before)
        self.assertEqual(results[0],results[1])
        before=random.getstate()
        with self.assertRaises(OSError),separation_random():random.random();raise OSError('deliberate')
        self.assertEqual(random.getstate(),before)

    def test_frozen_model_configuration_records_the_real_shift_policy(self):
        from engine.pipeline import LocalPipeline
        config=LocalPipeline('C:/test-model-assets').history_configuration()
        self.assertEqual(config['model_revisions']['separation']['shifts'],1)
        self.assertEqual(config['model_revisions']['separation']['random_seed'],0)

if __name__=='__main__':unittest.main()
