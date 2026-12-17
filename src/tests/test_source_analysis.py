"""Source identity and research labels must stay independent of the Russian narrator."""
import unittest


class VoiceSampleTests(unittest.TestCase):
    """Exercise the media worker boundary without loading a model."""
    def analyze(self, *intervals, predictions=None, layer16=None):
        from unittest.mock import Mock
        import numpy as np
        from engine.media.recognition.analysis import SourceAnalyzer

        audio = np.arange(5 * 16000, dtype=np.float32)
        turns = [dict(speaker=s, speaker_id=f'id-{s}', start=a, end=b) for s, a, b in intervals]
        worker = SourceAnalyzer('.')
        worker.sd = Mock()
        if layer16 is not None:
            for turn in turns:
                turn['layer16_hint'] = layer16.get(turn['speaker'])
        worker.sd.call.return_value = 'cuda' if layer16 is not None else 'cpu', turns
        worker.category = Mock()
        worker.category.predict.return_value = 'male', .96
        worker.category.predict.side_effect = predictions
        result = worker.analyze(audio, 16000, ('session', 1, 0), 0, lambda: None)
        np.testing.assert_array_equal(audio, np.arange(len(audio), dtype=np.float32))
        return result, [call.args[0] for call in worker.category.predict.call_args_list]

    def test_only_abstaining_voice_needs_audeering(self):
        turns, calls = self.analyze((0, 0, 2), (1, 1.9, 4), (0, 4.5, 4.8),
                                    layer16={0: ('female', .94, .5), 1: ('unknown', .76, .4)})
        self.assertEqual([t['acoustic_class'] for t in turns], ['female', 'male', 'female'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0][0]), 32000)
        self.assertEqual(turns[0]['acoustic_sample']['classifier'], 'nemotron16')
        self.assertEqual(turns[1]['acoustic_sample']['classifier'], 'audeering')
        self.assertEqual(turns[1]['acoustic_sample']['strategy'], 'exclusive')
        self.assertEqual(turns[1]['acoustic_sample']['layer16_score'], .76)
        self.assertEqual(turns[0]['score'], .94)
        self.assertEqual(turns[0]['acoustic_sample']['elapsed_ms'], .5)

    def test_probe_uses_offset_exclusive_samples_and_agreement(self):
        import numpy as np
        from engine.media.recognition.voice_probe import VoiceProbe
        probe = VoiceProbe(np.r_[1., np.zeros(1023)], 0.)
        frames = np.full((60, 512), -5.)
        frames[20:35] = 5.
        turns = [dict(speaker=0, start=0, end=2.8), dict(speaker=1, start=0, end=1.6)]
        hints = probe.classify(frames, turns, 44800, 0)
        self.assertEqual(hints[0][0], 'male')
        self.assertNotIn(1, hints)  # the second voice has no exclusive speech
        self.assertEqual(probe.classify(frames, turns, 44800, 15*1280)[0][0], 'female')
        frames[:30] = 5.
        frames[30:] = -5.
        long_turn = [dict(speaker=1, start=0, end=4.8)]
        self.assertEqual(probe.classify(frames, long_turn, 76800, 0)[1][0], 'unknown')
        self.assertEqual(probe.classify(frames, long_turn, 19199, 0), {})

    def test_missing_probe_allows_existing_profile_but_wrong_weights_are_rejected(self):
        import tempfile
        from pathlib import Path
        from engine.media.recognition.voice_probe import VoiceProbe
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(VoiceProbe.load(Path(tmp)))
            (Path(tmp) / 'layer16-gpu.npz').write_bytes(b'wrong')
            with self.assertRaises(ValueError):
                VoiceProbe.load(Path(tmp))

    def test_short_overlap_does_not_discard_a_complete_phrase(self):
        # Only the last 50 ms overlap the next speaker.
        import numpy as np
        from engine.media.recognition.analysis import label_rows
        from engine.audio_translation.reasoning.v5 import voice_hint
        turns, calls = self.analyze((0, 0, 2.64), (1, 2.59, 3.1))
        self.assertEqual(len(calls), 1)
        np.testing.assert_array_equal(calls[0][0], np.arange(round(2.59 * 16000)))
        tag, = label_rows([dict(start=.139, end=2.524)], turns)
        self.assertEqual(voice_hint(tag), dict(gender='male', score=.96))
        self.assertEqual(turns[0]['acoustic_sample']['strategy'], 'exclusive')
        self.assertEqual(turns[0]['acoustic_sample']['samples'], 41440)

    def test_multiple_overlaps_are_removed_once_and_edges_stay_in_order(self):
        import numpy as np
        from engine.media.recognition.analysis import label_rows
        turns, calls = self.analyze((2, .8, 1.1), (0, 0, 1.8), (1, .6, .9), (2, 1.4, 1.5))
        self.assertEqual(len(calls), 1)
        # 0.6 + 0.3 + 0.3 = exactly 1.2 seconds of exclusive speech.
        np.testing.assert_array_equal(calls[0][0], np.r_[0:9600, 17600:22400, 24000:28800])
        tag, = label_rows([dict(start=.5, end=1.2)], turns)
        self.assertTrue(tag['overlap'])
        self.assertIsNone(tag['speaker_id'])

    def test_existing_clean_audio_has_priority_over_extra_fragments(self):
        import numpy as np
        turns, calls = self.analyze((0, 0, 1.25), (0, 2, 4), (1, 3, 3.1))
        self.assertEqual(len(calls), 1)
        np.testing.assert_array_equal(calls[0][0], np.arange(20000))
        self.assertEqual(turns[0]['acoustic_sample']['strategy'], 'whole_turns')

    def test_too_little_exclusive_speech_still_abstains(self):
        turns, calls = self.analyze((0, 0, 1.5), (1, .5, .81))
        self.assertEqual(calls, [])
        self.assertTrue(all(t['acoustic_class'] == 'unknown' for t in turns))
        self.assertTrue(all(t['acoustic_sample']['status'] == 'too_short' for t in turns))

    def test_recovery_failure_preserves_another_speakers_hint(self):
        turns, calls = self.analyze((0, 0, 1.25), (1, 2, 4.4), (2, 4.29, 4.8),
                                    predictions=[('male', .96), ValueError('bad input')])
        self.assertEqual(len(calls), 2)
        self.assertEqual(turns[0]['acoustic_class'], 'male')
        self.assertEqual(turns[1]['acoustic_class'], 'unknown')
        self.assertIsNone(turns[1]['score'])
        self.assertEqual(turns[1]['acoustic_sample']['status'], 'failed')
        self.assertEqual(turns[1]['acoustic_sample']['error_type'], 'ValueError')

    def test_recovery_does_not_swallow_cancellation_or_normal_path_errors(self):
        with self.assertRaises(InterruptedError):
            self.analyze((0, 0, 2), (1, 1.9, 2.2), predictions=[InterruptedError()])
        with self.assertRaises(ValueError):
            self.analyze((0, 0, 2), predictions=[ValueError('bad input')])


class SourceAnalysisTests(unittest.TestCase):
    def test_audeering_maps_only_confident_adult_classes_to_hints(self):
        from engine.media.recognition.acoustic import voice_hint
        self.assertEqual(voice_hint([[.97, .02, .01]]), ('female', .97))
        self.assertEqual(voice_hint([[.06, .90, .04], [.03, .96, .01]]), ('male', .90))
        for scores in ([[.01, .01, .98]], [[.89, .10, .01]],
                       [[.98, .01, .01], [.01, .98, .01]]):
            with self.subTest(scores=scores):
                self.assertEqual(voice_hint(scores)[0], 'unknown')

    def test_history_identifies_the_acoustic_model_independently_of_translation(self):
        from types import SimpleNamespace
        from engine.pipeline import LocalPipeline
        snapshot = LocalPipeline.history_configuration(SimpleNamespace(llm_model='local'))
        model = snapshot['model_revisions']['source_analysis']
        self.assertEqual(model['acoustic'], 'audeering/wav2vec2-large-robust-24-ft-age-gender')
        self.assertEqual(model['revision'], 'bad2737f529168bc3d3fcd97edfaba9583c7d36d')
        self.assertEqual(model['acoustic_threshold'], .9)
        self.assertEqual(model['acoustic_sampling'], 'whole_then_exclusive_v1')

    def test_another_voice_checkpoint_cannot_silently_replace_audeering(self):
        import tempfile
        from pathlib import Path
        from engine.media.recognition.acoustic import AudEeringClassifier
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'model.safetensors').write_bytes(b'wrong checkpoint')
            with self.assertRaisesRegex(ValueError, 'audEERING'):
                AudEeringClassifier(root)

    def test_stream_profile_has_no_cross_window_cosine_matcher(self):
        from engine.pipeline import LocalPipeline
        from types import SimpleNamespace
        snapshot = LocalPipeline.history_configuration(SimpleNamespace(llm_model='local'))
        model = snapshot['model_revisions']['source_analysis']
        self.assertEqual(model['diarization'], 'nvidia/Nemotron-3-Diarization')
        self.assertNotIn('identity_cosine_threshold', model)

    def test_real_source_fields_are_separate_and_overlap_is_not_a_single_speaker(self):
        from engine.media.recognition.analysis import label_rows
        rows=[dict(start=0,end=1),dict(start=1,end=2),dict(start=3,end=4)]
        turns=[dict(start=0,end=1.5,speaker='source-A',acoustic_class='female',score=.99),dict(start=1,end=2,speaker='source-B',acoustic_class='male',score=.99)]
        result=label_rows(rows,turns)
        self.assertEqual(result[0]['speaker_id'],'source-A');self.assertEqual(result[0]['acoustic_class'],'female')
        self.assertTrue(result[1]['overlap']);self.assertIsNone(result[1]['speaker_id'])
        self.assertEqual(result[2]['acoustic_class'],'unknown');self.assertIsNone(result[2]['overlap'])
        self.assertTrue(all(r['grammatical_gender']=='unknown' for r in result))
    def test_grammar_labels_come_from_explicit_source_dialogue_not_acoustic_class(self):
        from engine.media.recognition.analysis import grammar_labels
        class Translator:
            def _chat(self,system,data,schema):
                self.data=data;return {'lines':{'1':'male','2':'unknown'}}
        translator=Translator()
        rows=[dict(id=1,text='Я был прав.',acoustic_class='female'),dict(id=2,text='Hello.',acoustic_class='male')]
        result=grammar_labels(translator,rows,'ru')
        self.assertEqual(result[1],'male');self.assertEqual(result[2],'unknown')
        self.assertNotIn('acoustic_class',str(translator.data));self.assertNotIn('voice_id',str(translator.data))
    def test_incomplete_grammar_result_never_fabricates_a_label(self):
        from engine.media.recognition.analysis import grammar_labels
        class Translator:
            def _chat(self,*args):return {'lines':{'1':'not-a-gender'}}
        with self.assertRaises(ValueError):grammar_labels(Translator(),[dict(id=1,text='text')],'en')

if __name__=='__main__':unittest.main()
