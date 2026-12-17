import unittest
from pathlib import Path


class QueueConfigurationTests(unittest.TestCase):
    def test_topology_only_exposes_scene_and_v5(self):
        from engine.audio_translation.workflows import topology
        self.assertEqual(set(topology()),{'scene','react_v5'})


    def test_lab_uses_v5_without_retired_profile_selector(self):
        root=Path(__file__).resolve().parents[1]
        html=(root/'lab/web/index.html').read_text(encoding='utf-8')
        self.assertNotIn('value="ru-single-voice',html)
        js=(root/'lab/features/processing/web/processing.js').read_text(encoding='utf-8')
        self.assertIn('return {id:"ru-single-voice-react",version:"5"}',js)

    def test_metadata_and_fallback_text_follow_recording_permission(self):
        from engine.audio_translation.history.store import archive_view
        row=dict(utterance_id='a',start_s=0.,end_s=1.,translation_neutral='Private neutral',translation_contextual='Private contextual',
            react_v2=dict(status='fallback',admission='protect_next_text',quotas=dict(context=0,audio=1,translate=1)))
        view=dict(scheduling=dict(policy='queue',profile_version='2',secret='private'),utterances=[row])
        private=archive_view(view,False);text=archive_view(view,True)
        self.assertEqual(private['scheduling']['policy'],'queue');self.assertNotIn('secret',private['scheduling'])
        self.assertIsNone(private['utterances'][0]['translation_neutral'])
        self.assertEqual(text['utterances'][0]['translation_neutral'],'Private neutral')
        self.assertEqual(private['utterances'][0]['react_v2']['status'],'fallback')
