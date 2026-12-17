"""Lab commands use the real authenticated engine HTTP API."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from lab.application import Application
from engine.audio_translation.sessions import SessionStore
from engine.server import create_server
from test_experiments import NoInference


class ExperimentBridgeTests(unittest.TestCase):
    def test_only_inactive_snapshot_fields_may_be_ignored(self):
        from lab.features.experiments.registry import same_configuration
        current=dict(policy='react_v5',react={'enabled':True},features={'react':True})
        archived=dict(current,sgr=dict(enabled=False,schema_sha256=None,max_translation_retries=0),
                      react=dict(enabled=True,sgr=False),features=dict(react=True,sgr_review=False))
        self.assertTrue(same_configuration(archived,current))
        self.assertIn('sgr',archived['react'])
        self.assertFalse(same_configuration(dict(archived,react=dict(enabled=False,sgr=False)),current))
        self.assertFalse(same_configuration(dict(archived,sgr=dict(enabled=True)),current))
        self.assertFalse(same_configuration(dict(archived,features=dict(react=True,sgr_review=True)),current))

    def test_retired_snapshot_never_replaces_current_playback(self):
        from unittest.mock import MagicMock
        from lab.features.experiments.service import Experiments
        playback,engine=MagicMock(),MagicMock()
        service=Experiments(playback,engine)
        for version in ('1','2','3','4'):
            conditions=dict(source=dict(path='saved.mp4'),profile=dict(id='ru-single-voice-react',version=version))
            engine.experiment_get.return_value=dict(execution=None,conditions=conditions)
            with self.subTest(version=version):
                with self.assertRaisesRegex(ValueError,'профил'):
                    service.start('archived','owner')
                playback.start.assert_not_called()
                engine.experiment_start.assert_not_called()

    def test_lab_create_list_get_preserve_playback_owner_and_restart_data(self):
        temp=self.enterContext(tempfile.TemporaryDirectory())
        root=Path(temp);source=root/'scene.mp4';source.write_bytes(b'video')
        store=SessionStore(root/'engine/sessions',NoInference())
        self.addCleanup(store.close)
        server=create_server(store,'secret');threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        app=Application(root/'lab');app.engine.connection=dict(url='http://127.0.0.1:'+str(server.server_port),token='secret')
        before=json.dumps(app.state(),sort_keys=True)
        conditions=dict(source=dict(kind='file',path=str(source)),range=dict(from_s=0,to_s=4),
            profile=dict(id='ru-single-voice-react',version='5'),experiment=dict(lookahead_s=5))
        saved=app.dispatch('experiments/create',dict(conditions=conditions,idempotency_key='bridge'))
        self.assertEqual(saved['status'],'prepared')
        self.assertNotIn('sgr_review',saved['conditions']['configuration']['features'])
        self.assertEqual(app.dispatch('experiments/list',{})['items'][0]['experiment_id'],saved['experiment_id'])
        self.assertEqual(app.dispatch('experiments/get',dict(experiment_id=saved['experiment_id'])),saved)
        self.assertEqual(json.dumps(app.state(),sort_keys=True),before)
        self.assertIsNone(app.engine.current);self.assertIsNone(app.engine.source_id)
        with self.assertRaises(ValueError):app.dispatch('experiments/get',dict(experiment_id=saved['experiment_id'],reference='answer'))


if __name__=='__main__':unittest.main()
