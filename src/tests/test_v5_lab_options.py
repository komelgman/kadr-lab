"""V5 switches must reach the engine through the ordinary lab adapter."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from lab.adapters.engine import EngineClient


class V5LabOptionsTests(unittest.TestCase):
    def test_scene_and_watch_forward_exact_tool_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            client=EngineClient(Path(directory),Path(directory));calls=[]
            client.ensure=lambda:None;client.public=lambda value:value
            def request(method,path,body):calls.append(body);return dict(session_id='session')
            client.request=request
            options=dict(assemble=False,reconcile=True,reason_mode='local')
            profile=dict(id='ru-single-voice-react',version='5')
            client.start('movie.mp4',0.,5.,'source',profile=profile,react_v5=options)
            client.watch('movie.mp4',dict(position_s=0.,rate=1.,paused=False),'source',profile=profile,react_v5=options)
            self.assertEqual([call['react_v5'] for call in calls],[options,options])

    def test_lab_processing_forwards_options_for_scene_and_watch(self):
        from engine.shared.source_identity import signature
        from lab.features.processing.service import Processing
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'movie.mp4';path.write_bytes(b'video')
            job=dict(source=str(path),file_signature=signature(path),cancelled=threading.Event(),
                     view=dict(id='source',owner='owner',target='browser'))
            calls=[]
            def call(*args,**kwargs):calls.append(kwargs);return {}
            engine=SimpleNamespace(start=call,watch=call)
            service=Processing(SimpleNamespace(lock=threading.RLock(),job=job),engine)
            options=dict(assemble=False,reconcile=True,reason_mode='local')
            args=dict(job='source',owner='owner',profile=dict(id='ru-single-voice-react',version='5'),react_v5=options)
            service.dispatch('processing/start',dict(args,from_s=0.,to_s=5.))
            service.dispatch('watch/start',dict(args,playback=dict(position_s=0.,rate=1.,paused=False)))
            self.assertEqual([call['react_v5'] for call in calls],[options,options])


if __name__=='__main__':unittest.main()
