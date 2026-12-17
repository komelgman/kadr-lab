"""Cross actual OS boundaries. No user media, credentials or model downloads."""
import os, tempfile, time, unittest
from pathlib import Path


class MediaFixture:
    def __init__(self,**config): pass
    def recognize(self,job,report,check):
        import numpy as np
        from engine.shared.instrumentation import observe
        with observe(job,'model.asr','recognition') as capture:
            report('recognition')
            capture.raw='sample'
            wave=np.full((10,2),job['range']['from_s'],dtype=np.float32)
            if job.get('speech_boundary'):
                job['context']['source_tail']=wave[-3:]
                wave=wave[:-3]
            if 'source_prefix' in job['context']:
                wave=np.concatenate([job['context'].pop('source_prefix'),wave])
            job['context'].update(original=wave,vocals=wave.copy(),rate=10,rows=[],language='en')
            job['analysis_state']['frame']=1
        return dict(utterances=[])
    def mix(self,job,report,check):
        return list(job['context']['original'][:,0].tolist())
    def close(self): pass


def media_fixture(**options):
    from engine.media.service import MediaService
    return MediaService(runtime=MediaFixture())


class CrashFixture:
    def handle(self, action, payload, events):
        with events.operation('model.asr','recognition'):
            if action=='crash':
                os._exit(21)
            if action=='wait':
                events.report('running')
                while True:
                    events.check()
                    time.sleep(.01)
            return os.getpid()

    def close(self): pass


class ProcessBoundaries(unittest.TestCase):
    def test_worker_receives_catalog_policy_and_restarts_with_it(self):
        from engine.pipeline import LocalPipeline
        from engine.shared.errors import SubtitleError
        pipeline=LocalPipeline(self.root,allowed_subtitle_catalogs=['opensubtitles'])
        client=pipeline.context_service(self.root/'prepared')
        self.addCleanup(client.close)
        for attempt in range(2):
            self.assertEqual([p['id'] for p in client.providers() if p['allowed']],['opensubtitles'])
            with self.assertRaises(SubtitleError) as error:
                client.search(dict(catalog='gestdown',title='Example',languages=['en']))
            self.assertEqual((error.exception.status,error.exception.code),(403,'catalog_not_allowed'))
            client.worker.stop()

    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root=Path(root.name)

    def test_crash_is_reported_once_and_next_command_uses_fresh_process(self):
        from engine.shared.process import Worker, WorkerUnavailable
        worker=Worker('test-media', CrashFixture)
        self.addCleanup(worker.close)
        job={}
        with self.assertRaises(WorkerUnavailable):
            worker.call('crash',job=job,timeout=6)
        self.assertIsNone(worker.pid)
        stats=job['_measurements']['calls']['model.asr']
        self.assertEqual((stats['attempts'],stats['failed'],stats['running']),(1,1,0))
        self.assertNotEqual(worker.call('pid',job=job),os.getpid())

    def test_cooperative_cancellation_drains_messages_and_retains_models(self):
        from engine.shared.process import Worker
        worker=Worker('test-media', CrashFixture)
        self.addCleanup(worker.close)
        job={}; progress=[]
        def check():
            if progress:raise InterruptedError()
        with self.assertRaises(InterruptedError):
            worker.call('wait',job=job,report=progress.append,check=check,timeout=6)
        self.assertEqual(job['_measurements']['calls']['model.asr']['cancelled'],1)
        self.assertEqual(worker.pid,worker.call('pid',job=job))

    def test_seek_during_progress_cancels_the_call_and_keeps_the_warm_worker(self):
        from engine.shared.process import Worker
        worker=Worker('test-media', CrashFixture)
        self.addCleanup(worker.close)
        job={}
        warm=worker.call('pid',job=job)
        def report(message):
            # The playback generation changed between polling the pipe and reporting.
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            worker.call('wait',job=job,report=report,check=lambda:None,timeout=6)
        self.assertEqual(worker.pid,warm)
        self.assertEqual(job['_measurements']['calls']['model.asr']['cancelled'],1)
        self.assertEqual(worker.call('pid',job=job),warm)

    def test_context_isolated_and_restores_prepared_source(self):
        from engine.context.client import ContextClient
        from engine.context.subtitles.context import context_for
        from engine.context.subtitles.service import bind_job
        client=ContextClient(self.root/'prepared')
        self.addCleanup(client.close)
        video=self.root/'clip.mp4'
        video.write_bytes(b'clip')
        source=video.with_suffix('.pl.vtt')
        source.write_text("WEBVTT\n\n00:00:00.010 --> 00:00:01.000\n<v Max>Wyszłam.\n",encoding='utf8')
        found=client.nearby(dict(video_path=str(video)))
        self.assertEqual(len(found['items']),1)
        ready=client.prepare(dict(video_path=str(video),source=dict(kind='file',path=str(source)),language='pl',confirmed=True))
        first=client.worker.pid
        self.assertNotEqual(first,os.getpid())
        client.worker.stop()
        selection=dict(mode='all',access='window',sources=[ready['source_id']])
        job={'view':{},'range':dict(from_s=0.,to_s=1.)}
        bind_job(job,client,selection,video)
        self.assertNotEqual(client.worker.pid,first)
        client.worker.stop()
        self.assertEqual(context_for(job,0,1,'en')['cues'][0]['annotations']['speaker'],'Max')
        job['range']['to_s']=.8
        self.assertEqual(context_for(job,0,1,'en')['cues'],[])
        video.write_bytes(b'changed')
        with self.assertRaises(ValueError):client.bind(selection,video)
        client.close()
        self.assertIsNone(client.worker.pid)

    def test_source_tail_is_scoped_and_carried_as_an_opaque_media_handle(self):
        from engine.media.client import MediaClient
        from engine.media.buffers import Samples
        media=MediaClient(factory=media_fixture)
        self.addCleanup(media.close)
        job=dict(range=dict(from_s=0.,to_s=1.),context={},view=dict(session_id='s',generation=1),
                 directory=self.root,speech_boundary=True)
        media.run('recognize',job,None,lambda:None)
        tail=job['context']['source_tail']
        self.assertIsInstance(tail,Samples)
        self.assertEqual(tail.shape,(3,2))
        job.update(context=dict(source_prefix=tail),speech_boundary=False,range=dict(from_s=1.,to_s=2.))
        media.run('recognize',job,None,lambda:None)
        self.assertEqual(media.run('mix',job,None,lambda:None),[0.]*3+[1.]*10)
        job['view']['generation']=2
        job['context']=dict(source_prefix=tail)
        with self.assertRaises(ValueError):media.run('recognize',job,None,lambda:None)

    def test_stems_stay_in_media_process_across_two_windows(self):
        from engine.media.client import MediaClient
        from engine.media.buffers import join, Samples
        from tests.test_v5_graph_routes import Recording
        media=MediaClient(factory=media_fixture)
        self.addCleanup(media.close)
        blocks=[]; progress=[]
        for t in (0.,1.):
            job=dict(range=dict(from_s=t,to_s=t+1),context={},view=dict(session_id='test',generation=1),
                     directory=self.root,analysis_state={},trace=Recording())
            media.run('recognize',job,progress.append,lambda:None)
            self.assertEqual(job['analysis_state']['frame'],1)
            self.assertEqual(job['_measurements']['calls']['model.asr']['succeeded'],1)
            samples=job['context']['original']
            self.assertIsInstance(samples,Samples)
            blocks.append(samples)
        self.assertEqual(progress,['recognition','recognition'])
        job['context']['original']=join(blocks)[5:15]
        self.assertEqual(media.run('mix',job,None,lambda:None),[0.]*5+[1.]*5)
        job['view']['generation']=2
        with self.assertRaises(ValueError):media.run('mix',job,None,lambda:None)
