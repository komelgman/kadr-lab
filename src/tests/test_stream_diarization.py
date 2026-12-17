import unittest
from unittest.mock import Mock


class StreamingTests(unittest.TestCase):
    def test_archive_only_keeps_known_classifier_names(self):
        from engine.audio_translation.history.store import archive_view
        view = dict(utterances=[dict(source_analysis=dict(acoustic_classifier=name))
                                for name in ('nemotron16', 'audeering', 'private')])
        rows = archive_view(view, False)['utterances']
        self.assertEqual([r['source_analysis'].get('acoustic_classifier') for r in rows],
                         ['nemotron16', 'audeering', None])

    def test_archive_keeps_device_without_recording_inputs(self):
        from engine.audio_translation.history.store import archive_view
        view = dict(utterances=[dict(source_analysis=dict(diarization_device='cpu', private='raw'))])
        row, = archive_view(view, False)['utterances']
        self.assertEqual(row['source_analysis'], {'diarization_device': 'cpu'})

    def test_cancellation_clears_the_partial_cache(self):
        import numpy as np
        from engine.media.recognition.diarization import Stream
        def infer(data, first, last, cache):
            return np.ones((2, 1), bool), 1
        stream = Stream(infer, step=320, first_size=480, size=480, left=0)
        audio = np.zeros(480)
        uid = stream.feed(audio, ('a',1,0), 0, lambda: None)[0]['speaker_id']
        with self.assertRaises(InterruptedError):
            stream.feed(audio, ('a',1,0), .03, Mock(side_effect=InterruptedError))
        resumed = stream.feed(audio, ('a',1,0), .03, lambda: None)
        self.assertNotEqual(resumed[0]['speaker_id'], uid)

    def test_same_slot_persists_only_across_contiguous_windows_on_one_track(self):
        import numpy as np
        from engine.media.recognition.diarization import Stream
        observed = []

        def infer(samples, first, last, cache):
            observed.append((first, last, cache))
            mask = np.zeros((len(samples)//160 if last else 2, 2), bool)
            mask[:, 1] = True
            return mask, (cache or 0) + 1

        stream = Stream(infer, step=320, first_size=480, size=480, left=0)
        def run(start, generation=1, track=0, session='a'):
            turns = stream.feed(np.zeros(800, np.float32), (session, generation, track),
                                start, lambda: None)
            self.assertEqual(len(turns), 1)
            self.assertAlmostEqual(turns[0]['end'], .05)
            return turns[0]['speaker_id']
        one = run(0)
        self.assertEqual(one, run(.05))
        self.assertEqual(observed[3][2], 2)  # final partial step was speculative
        two = run(10)
        three = run(10.05, 2)
        four = run(10.10, 2, 1)
        five = run(10.15, 2, 1, 'b')
        self.assertEqual(len({one,two,three,four,five}), 5)
        self.assertEqual(sum(first for first, _, _ in observed), 5)

    def test_short_window_can_report_overlap_without_forcing_identity(self):
        import numpy as np
        from engine.media.recognition.analysis import label_rows
        from engine.media.recognition.diarization import Stream
        def infer(data, first, last, cache):
            return np.ones((20, 2), bool), 1
        stream = Stream(infer, step=4000, first_size=5000, size=5000, left=0)
        turns = stream.feed(np.zeros(3200), ('a',1,0), 0, lambda: None)
        row, = label_rows([dict(start=0,end=.2)], turns)
        self.assertTrue(row['overlap'])
        self.assertIsNone(row['speaker_id'])


class ScoringTests(unittest.TestCase):
    def test_permutation_is_free_but_splits_merges_and_misses_are_not(self):
        from evals.diarization import alignment, pair_errors
        truth = ['a', 'b', 'a', 'b', 'a', 'b', 'a']
        found = [7, 2, 7, 7, 1, 2, None]
        self.assertEqual(alignment(truth, found), {7: 'a', 2: 'b'})
        self.assertEqual(pair_errors(truth, found),
                         dict(same=6, split=4, different=9, merged=2))

    def test_an_unvoiced_or_tied_interval_has_no_dominant_speaker(self):
        import numpy as np
        from evals.diarization import dominant
        self.assertIsNone(dominant(np.zeros((5, 2), bool)))
        self.assertIsNone(dominant(np.ones((5, 2), bool)))
        self.assertEqual(dominant(np.array([[0, 1], [0, 1], [1, 0]], bool)), 1)
