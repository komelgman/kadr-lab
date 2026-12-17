"""Small local TorrServer fixture. No magnet submission to an external server."""
import json
import re
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs


class RangeServer:
    def __init__(self, path):
        self.path=path
        self.requests=[]
        self.failure=None
        fixture=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                u=urlsplit(self.path)
                q=parse_qs(u.query,keep_blank_values=True)
                if u.path!='/ts/stream' or q!={'link':['b'*40],'index':['3'],'play':['']}:
                    self.send_error(404);return
                if self.headers.get('Authorization')!='Basic YTpi':
                    self.send_error(401);return
                size=fixture.path.stat().st_size
                header=self.headers.get('Range')
                match=re.fullmatch(r'bytes=(\d+)-(\d*)',header or '')
                if header and not match:self.send_error(400);return
                a=int(match[1]) if match else 0
                b=int(match[2]) if match and match[2] else size-1
                if a>=size or b<a:self.send_error(416);return
                fixture.requests.append((a,b))
                if fixture.failure=='redirect':
                    self.send_response(302);self.send_header('Location','/wrong');self.end_headers();return
                b=min(b,size-1)
                self.send_response(206 if header else 200)
                self.send_header('Accept-Ranges','bytes')
                self.send_header('Content-Type','video/x-matroska')
                if header:self.send_header('Content-Range',f"bytes {a}-{b}/{size+int(fixture.failure=='size')}")
                self.send_header('Content-Length',str(b-a+1))
                self.end_headers()
                with fixture.path.open('rb') as content:
                    content.seek(a)
                    try:
                        remaining=b-a+1
                        while remaining:
                            block=content.read(min(remaining,65536))
                            if not block:break
                            self.wfile.write(block)
                            remaining-=len(block)
                    except (ConnectionResetError,BrokenPipeError,ConnectionAbortedError):pass
        self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.http.serve_forever,args=(.05,),daemon=True)
        self.thread.start()
        self.source=dict(kind='torrserver',server=f'http://127.0.0.1:{self.http.server_port}/ts',
                         torrent_hash='b'*40,file_index=3,size=path.stat().st_size,authorization='Basic YTpi')

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(2)


class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from imageio_ffmpeg import get_ffmpeg_exe
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.media=Path(tmp.name)/'audio.mkv'
        subprocess.run([get_ffmpeg_exe(),'-nostdin','-v','error','-f','lavfi','-i',
            'sine=frequency=440:duration=14:sample_rate=44100','-ac','2','-c:a','pcm_s16le',
            '-f','matroska',str(cls.media)],check=True,timeout=8)

    def setUp(self):
        self.fixture=RangeServer(self.media)
        self.addCleanup(self.fixture.close)
        self.source=self.fixture.source

    def test_lab_selected_file_reaches_engine_without_browser_supplied_address(self):
        from lab.features.playback.sources import TorrServer
        from lab.features.playback.service import PlaybackSession
        from lab.features.processing.service import Processing
        from lab.adapters.engine import EngineClient
        from types import SimpleNamespace
        from unittest.mock import patch
        cfg=dict(torrserver_url=self.source['server'],username='a',password='b')
        engine=EngineClient(Path('.'),Path('.'))
        requests=[]
        def request(method,path,payload,**options):
            requests.append(payload)
            return dict(session_id='test')
        engine.request=request
        engine.ensure=lambda:None
        playback=PlaybackSession(SimpleNamespace(read=lambda:cfg),engine)
        playback.run=lambda job,fn:fn()
        files=[dict(name='a.mp4',index=1,size=1),dict(name='b.mp4',index=3,size=self.source['size'])]
        with patch.object(TorrServer,'resolve',return_value=('b'*40,files)):
            reply=playback.start('torrent','magnet:?xt=urn:btih:'+'b'*40,'browser','tab')
            job=reply['playback']['id']
            chosen=playback.choose(job,3)
        self.assertNotIn('YTpi',json.dumps(chosen))
        processing=Processing(playback,engine)
        args=dict(job=job,owner='tab',profile=dict(id='ru-single-voice-react',version='5'))
        with self.assertRaises(ValueError):
            processing.watch_action('watch/start',dict(args,owner='stranger'))
        with self.assertRaises(ValueError):
            processing.watch_action('watch/start',dict(args,source=dict(server='http://other')))
        processing.watch_action('watch/start',args)
        self.assertEqual([r['source'] for r in requests],[self.source])
        self.assertEqual(requests[0]['profile'],args['profile'])

    def test_range_access_check_identity_and_avoid_fetching_unneeded_bytes(self):
        from engine.media.torrserver import TorrentSource, RangeReader
        stream=TorrentSource.from_command(self.source)
        self.assertNotIn('YTpi',repr(stream))
        self.assertNotIn('b'*40,repr(stream))
        with RangeReader(stream,lambda:None) as reader:
            expected=self.media.read_bytes()
            self.assertEqual(reader.read(91),expected[:91])
            reader.seek(-78,2)
            self.assertEqual(reader.read(90),expected[-78:])
            self.assertEqual(reader.read(12),b'')
        self.assertLess(sum(b-a+1 for a,b in self.fixture.requests),len(expected)//2)
        for issue in ('size','redirect'):
            self.fixture.failure=issue
            with RangeReader(stream,lambda:None) as reader,self.assertRaises(ValueError):
                reader.read(256)
        count=len(self.fixture.requests)
        def cancel():raise InterruptedError()
        with RangeReader(stream,cancel) as reader,self.assertRaises(InterruptedError):
            reader.read(4)
        self.assertEqual(len(self.fixture.requests),count)

    def test_recognition_reuses_validated_stream_metadata_per_window(self):
        from engine.media.backends.runtime import ModelRuntime
        from engine.media.client import MediaClient
        from engine.media.recognition.service import source_info
        from engine.media.torrserver import TorrentSource
        from types import SimpleNamespace
        runtime=ModelRuntime('.')
        source=TorrentSource.from_command(self.source)
        probed=runtime.describe(source)
        view=dict(source_duration_s=probed['duration'],audio_streams=probed['tracks'])
        count=len(self.fixture.requests)
        media=MediaClient()
        def call(action,params,**kwargs):
            payload=params[0]
            return dict(handles=[],analysis_state={},context={},result=source_info(runtime,payload))
        media.worker=SimpleNamespace(call=call,pid=1)
        for _ in range(2):
            job=dict(context={},source=source,track=0,view=view)
            self.assertEqual(media.run('recognize',job,lambda *a:None,lambda:None),probed)
        self.assertEqual(len(self.fixture.requests),count)
        self.fixture.failure='size'
        with self.assertRaises(ValueError):
            runtime.describe(source)

    def test_real_media_process_probes_and_decodes_seekable_audio(self):
        from engine.pipeline import LocalPipeline
        from engine.media.torrserver import TorrentSource, read_window
        from engine.audio_translation.playback.source_audio import SourceAudio
        source=TorrentSource.from_command(self.source)
        pipeline=LocalPipeline('.')
        self.addCleanup(pipeline.close)
        info=pipeline.describe(source)
        self.assertAlmostEqual(info['duration'],14,places=1)
        self.assertFalse(pipeline.media.ready)
        wave=read_window(source,0,9.25,10.25,lambda:None)
        self.assertEqual(wave.shape,(44100,2))
        self.assertGreater(abs(wave).mean(),.02)
        original=SourceAudio(source,0,9.25,10.25,source.identity)
        self.addCleanup(original.close)
        data=original.read(len(original.header),44100*4)
        self.assertEqual(len(data),44100*4)
        self.assertTrue(any(data))
        self.assertTrue(any(a>0 for a,b in self.fixture.requests))

    def test_seek_replaces_generation_and_history_contains_no_address_or_auth(self):
        from tests.test_streaming import StreamPipeline,until
        from engine.audio_translation.sessions import SessionStore, APIError
        from engine.media.torrserver import TorrentSource
        with tempfile.TemporaryDirectory() as root:
            pipeline=StreamPipeline()
            store=SessionStore(Path(root)/'sessions',pipeline)
            body=dict(client='lab',mode='playback',source=self.source,profile=dict(id='ru-single-voice-react',version='5'))
            try:
                for bad in [dict(server='file:///tmp/x'),dict(server='https://a:b@example.org/'),dict(server='http://host?x'),dict(server='http://host/../x'),
                            dict(authorization='Basic bad\r\nOther: header'),dict(size=0),dict(file_index=True),dict(torrent_hash='bad')]:
                    with self.subTest(bad=list(bad)),self.assertRaises(APIError):
                        store.create(dict(body,source=dict(self.source,**bad)))
                with self.assertRaises(APIError):store.create(dict(body,range=dict(from_s=0.,to_s=2.)))
                reply=store.create(body)
                sid=reply['session_id']
                self.assertIsInstance(store.jobs[sid]['source'],TorrentSource)
                until(lambda:store.snapshot(sid)['ready_until_s']>0.)
                store.playback(sid,dict(command_seq=1,action='seek',position_s=276.,paused=False))
                until(lambda:store.snapshot(sid)['ready_until_s']>276.)
                self.assertEqual(store.snapshot(sid)['generation'],2)
                store.cancel(sid)
            finally:store.close()
            record=next(Path(root).rglob('history.sqlite3')).read_bytes()+json.dumps(reply).encode()
            for secret in (self.source['server'],'YTpi','b'*40):
                self.assertNotIn(secret.encode(),record)
