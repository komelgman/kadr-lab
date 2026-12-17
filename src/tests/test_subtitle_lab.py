import tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from engine.shared.source_identity import signature
from lab.features.subtitles.service import Subtitles

class SubtitleLabTests(unittest.TestCase):
    def test_catalog_policy_comes_from_engine_runtime_not_keys_or_requests(self):
        import json,sys
        from lab.adapters.engine import EngineClient
        root=self.path.parent
        (root/'whisper-large-v3-turbo').mkdir(parents=True)
        client=EngineClient(root/'sessions',root)
        def configure(**options):
            (root/'engine-runtime.json').write_text(json.dumps(dict(components=str(root),python=sys.executable,**options)))
            return client.configuration()['allowed_subtitle_catalogs']
        self.assertEqual(configure(),[])
        self.assertEqual(configure(allowed_subtitle_catalogs=['gestdown']),['gestdown'])
        for value in ('gestdown',None,{},['other'],['https://example.org'],['gestdown','gestdown']):
            with self.subTest(value=value),self.assertRaises(ValueError):
                configure(allowed_subtitle_catalogs=value)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'video.mp4';self.path.write_bytes(b'video')
        self.playback=SimpleNamespace(lock=threading.RLock(),job=dict(source=str(self.path),file_signature=signature(self.path),cancelled=threading.Event(),view=dict(id='job',owner='owner')))
        self.calls=[]
        self.engine=SimpleNamespace(subtitle_request=lambda action,payload=None:self.calls.append((action,payload)) or dict(source_id='a'*32))
        self.service=Subtitles(self.playback,self.engine)
    def args(self):return dict(job='job',owner='owner',source=dict(kind='file',path='C:/one.srt'),language='en',confirmed=True)

    def test_preparation_binds_to_opened_source_and_owner_and_detects_late_source_change(self):
        result=self.service.dispatch('subtitles/prepare',self.args())
        self.assertEqual(result['source_id'],'a'*32);self.assertEqual(self.calls[0][1]['video_path'],str(self.path))
        wrong=self.args();wrong['owner']='another'
        with self.assertRaises(ValueError):self.service.dispatch('subtitles/prepare',wrong)
        def late(*_):self.playback.job=None;return dict(source_id='a'*32)
        self.engine.subtitle_request=late
        with self.assertRaises(ValueError):self.service.dispatch('subtitles/prepare',self.args())

    def test_package_subtitles_belong_to_the_exact_video_entry(self):
        import json
        root=self.path.parent
        video=root/'media/sample/preview.mp4'
        video.parent.mkdir(parents=True)
        video.write_bytes(b'clip')
        subtitles=root/'subtitles/sample'
        subtitles.mkdir(parents=True)
        for name in ('fr-abcdef0123.srt','en.srt','readme.srt','secret.txt'):
            (subtitles/name).write_bytes(b'local')
        self.playback.job.update(source=str(video),file_signature=signature(video))
        self.engine.subtitle_request=lambda action,payload:dict(items=[])
        def local():
            return self.service.dispatch('subtitles/nearby',dict(job='job',owner='owner'))['items']
        self.assertEqual(local(),[])
        index=video.parent.parent/'index.json'
        index.write_text(json.dumps({'sample':{'video':'media/sample/other.mp4'}}))
        self.assertEqual(local(),[])
        index.write_text(json.dumps({'sample':{'video':'media/sample/preview.mp4'}}))
        self.assertEqual([item['language'] for item in local()],['en','fr'])

    def test_native_file_picker_is_scoped_to_subtitles(self):
        with patch('lab.features.subtitles.service.select_file',return_value='C:/one.srt') as select:
            self.assertEqual(self.service.dispatch('subtitles/select-file',{}),dict(path='C:/one.srt'))
            self.assertIn('*.srt',select.call_args.args[1]);self.assertIn('*.vtt',select.call_args.args[1])

if __name__=='__main__':unittest.main()
