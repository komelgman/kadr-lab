"""Continuous-view contract tests. Only costly model inference is substituted."""
import copy
import struct
from pathlib import Path
import tempfile
import threading
import time
import unittest
from engine.audio_translation.sessions import APIError, SessionStore

RATE=44100

def until(predicate, timeout=4):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        value=predicate()
        if value:return value
        time.sleep(.01)
    raise AssertionError("Condition did not become true")

from tests.support_playback_integration import Pipeline


class StreamPipeline(Pipeline):
    def __init__(self):
        super().__init__([])
        self.gate=threading.Event();self.gate.set()
        self.entered=threading.Event();self.calls=[];self.duration=600;self.closed=False
        self.failure=False
    def describe(self, source):
        return dict(duration=self.duration,track=dict(index=1,language="en",title="English"),
                    tracks=[dict(index=1,language="en",title="English"),dict(index=3,language="fr",title="French")])
    def prepare_graph(self,job,report,check):
        # This fixture has no models to load, but still honors the queued profile contract.
        check()
    def prepare_chunk(self,job,start,end,report,check):
        self.entered.set()
        while not self.gate.wait(.01):check()
        check()
        if self.failure:raise ValueError("Deliberate model failure")
        stop=min(end,start+24)
        self.calls.append((job['view']['generation'],start,stop,job['track']))
        if getattr(self,"work_files",False):
            (job["directory"]/"work.bin").write_bytes(b"x"*1024)
            self.folders=getattr(self,"folders",[])+[(stop,job["directory"])]
        frames=round(stop*RATE)-round(start*RATE)
        marker=int(start*10)+1
        row=dict(utterance_id=f"at-{start}",start_s=start+.1,end_s=min(start+1,stop),
                 original_text="Original",translation_ru="Перевод",status="mixed",clips=[])
        return dict(end_s=stop,pcm=struct.pack('<hh',marker,marker)*frames,utterances=[row],artifacts=[],models={})
    def recognize(self,job,report,check):
        start,end=job['range']['from_s'],job['range']['to_s']
        chunk=self.prepare_chunk(job,start,end,report,check)
        self.events=[dict(text=r['original_text'],speaker_id='A',start_s=r['start_s'],end_s=r['end_s']) for r in chunk['utterances']]
        return super().recognize(job,report,check)
    def close(self):self.closed=True

class ContinuousTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.source=self.root/'source.mp4';self.source.write_bytes(b'original video')
        self.pipeline=StreamPipeline();self.store=SessionStore(self.root/'sessions',self.pipeline)
    def tearDown(self):
        self.pipeline.gate.set()
        self.store.close()
        # The playback owner retires generation folders asynchronously.
        until(lambda: not any((self.root/'sessions').glob('*/generation-*')))
        self.temp.cleanup()
    def payload(self,position=0):
        return dict(client='lab',mode='playback',profile=dict(id='ru-single-voice-react',version='5'),
                    source=dict(kind='file',path=str(self.source)),playback=dict(position_s=position,rate=1,paused=False))
    def start(self,position=0):return self.store.create(self.payload(position))['session_id']
    def state(self,sid):return self.store.snapshot(sid)
    def ready(self,sid,seconds=24):
        return until(lambda:self.state(sid) if self.state(sid).get('ready_until_s',0)>=seconds else None)
    def command(self,sid,seq,**values):return self.store.playback(sid,dict(command_seq=seq,**values))
    def test_quarter_speed_prepares_a_first_window_inside_horizon(self):
        payload=self.payload();payload['playback']['rate']=.25
        sid=self.store.create(payload)['session_id']
        state=until(lambda:self.state(sid) if self.state(sid).get('ready_until_s',0)>0 else None,timeout=.6)
        self.assertLessEqual(state['ready_until_s'],30)
    def test_exact_end_is_an_empty_completed_wave_not_a_missing_frame(self):
        sid=self.start(600);state=until(lambda:self.state(sid) if self.state(sid)['stage']=='complete' else None)
        audio=self.store.jobs[sid]['audio']
        self.assertEqual(audio.size,len(audio.header));self.assertEqual(audio.read(len(audio.header),4),b'')
        self.assertEqual(state['state'],'active')
    def test_revoked_generations_release_work_files_and_preserve_source(self):
        self.pipeline.gate.clear();sid=self.start();self.pipeline.entered.wait(1)
        job=self.store.jobs[sid];old=job['generation_directory'];(old/'obsolete.bin').write_bytes(b'x'*1024)
        self.command(sid,1,action='seek',position_s=300);self.pipeline.gate.set();self.ready(sid,324)
        until(lambda:not old.exists(),timeout=1)
        current=job['generation_directory'];self.assertTrue(current.exists());self.assertTrue(self.source.exists())
        self.store.cancel(sid);until(lambda:not current.exists(),timeout=1);self.assertTrue(self.source.exists())
    def test_continuous_starts_without_preparing_entire_source(self):
        try:sid=self.start()
        except APIError as error:self.fail('Continuous playback must be accepted: '+str(error))
        state=self.ready(sid)
        self.assertTrue(state['continuous']);self.assertLess(state['ready_until_s'],600)
        self.assertEqual(state['audio_start_s'],0);self.assertIn('/audio/1?',state['audio_url'])
        self.assertEqual(state['utterances'][0]['translation_ru'],'Переведено.')
    def test_model_error_is_visible_without_silent_success(self):
        self.pipeline.failure=True;sid=self.start()
        state=until(lambda:self.state(sid) if self.state(sid)['state']=='failed' else None)
        self.assertIn('Deliberate model failure',state['message']);self.assertEqual(state['ready_until_s'],0)
    def test_manual_stage_cannot_race_continuous_processing(self):
        sid=self.start();self.ready(sid)
        with self.assertRaises(APIError):self.store.process(sid,dict(stage='mix'))
    def test_modified_source_is_not_committed(self):
        self.pipeline.gate.clear();sid=self.start();self.pipeline.entered.wait(2)
        self.source.write_bytes(b'changed source');self.pipeline.gate.set()
        state=until(lambda:self.state(sid) if self.state(sid)['state']=='failed' else None)
        self.assertEqual(state['ready_until_s'],0);self.assertIn('изменился',state['message'])
    def test_repeated_open_key_does_not_replace_session(self):
        a=self.store.create(self.payload(),key='open');b=self.store.create(self.payload(),key='open')
        self.assertEqual(a['session_id'],b['session_id'])
    def test_seek_retires_old_audio_and_old_work(self):
        self.pipeline.gate.clear();sid=self.start();self.pipeline.entered.wait(2);before=self.state(sid)
        after=self.command(sid,1,action='seek',position_s=300)
        self.assertEqual(after['generation'],2);self.assertEqual(after['ready_until_s'],300)
        self.pipeline.gate.set();self.ready(sid,324)
        self.assertGreaterEqual(self.state(sid)['utterances'][0]['start_s'],300)
        from urllib.parse import urlsplit,parse_qs
        key=parse_qs(urlsplit(before['audio_url']).query)['key'][0]
        with self.assertRaises(APIError) as error:self.store.audio(sid,key,1)
        self.assertEqual(error.exception.status,410)
    def test_command_repeat_conflict_and_stale_are_distinct(self):
        sid=self.start();first=self.command(sid,1,action='seek',position_s=300)
        self.assertEqual(self.command(sid,1,action='seek',position_s=300),first)
        with self.assertRaises(APIError) as error:self.command(sid,1,action='seek',position_s=200)
        self.assertEqual(error.exception.code,'command_conflict')
        self.command(sid,2,paused=True)
        with self.assertRaises(APIError) as error:self.command(sid,1,paused=True)
        self.assertEqual(error.exception.code,'stale_command')
    def test_two_seeks_only_commit_latest(self):
        self.pipeline.gate.clear();sid=self.start();self.pipeline.entered.wait(2)
        self.command(sid,1,action='seek',position_s=100);self.command(sid,2,action='seek',position_s=400)
        self.pipeline.gate.set();state=self.ready(sid,424)
        self.assertEqual(state['generation'],3);self.assertTrue(all(r['start_s']>=400 for r in state['utterances']))
    def test_select_track_preserves_clock_rate_pause(self):
        sid=self.start();self.command(sid,1,position_s=50,rate=1.25,paused=True)
        state=self.command(sid,2,action='select_audio_stream',audio_stream_index=3)
        self.assertEqual(state['playback'],dict(position_s=50,rate=1.25,paused=True))
        self.assertEqual(state['audio_stream_index'],3);self.assertEqual(state['generation'],2)
        self.ready(sid,74);self.assertEqual(self.pipeline.calls[-1][3],3)
    def test_bad_track_does_not_retire_current_audio(self):
        sid=self.start()
        with self.assertRaises(APIError) as error:self.command(sid,1,action='select_audio_stream',audio_stream_index=99)
        self.assertEqual(error.exception.code,'invalid_stream');self.assertEqual(self.state(sid)['generation'],1)
    def test_nan_bool_position_and_outside_duration_are_rejected(self):
        sid=self.start()
        for value in [True,float('nan'),-1,601]:
            with self.subTest(value=value),self.assertRaises(APIError):self.command(sid,1,action='seek',position_s=value)
    def test_replacing_session_cancels_old_generation(self):
        first=self.start();second=self.start(200)
        self.ready(second,224);self.assertEqual(self.state(first)['state'],'cancelled')
        self.assertNotEqual(first,second)

class GrowingAudioTests(unittest.TestCase):
    def make(self,root,duration=4):
        from engine.audio_translation.playback.audio import GrowingAudio
        return GrowingAudio(Path(root)/'stream.pcm',duration)
    def test_read_waits_for_real_samples_and_close_unblocks(self):
        with tempfile.TemporaryDirectory() as root:
            audio=self.make(root);result=[];entered=threading.Event()
            def read():
                entered.set()
                try:result.append(audio.read(len(audio.header),16))
                except OSError:result.append('closed')
            thread=threading.Thread(target=read);thread.start();entered.wait(1);time.sleep(.05)
            self.assertEqual(result,[])
            audio.append(struct.pack('<hh',111,222)*4);thread.join(1)
            self.assertEqual(result,[struct.pack('<hh',111,222)*4])
            result.clear();thread=threading.Thread(target=lambda:None)
            def pending():
                try:audio.read(len(audio.header)+16,4)
                except OSError:result.append('closed')
            thread=threading.Thread(target=pending);thread.start();audio.close();thread.join(1)
            self.assertEqual(result,['closed'])
    def test_pcm_is_contiguous_and_never_padded(self):
        with tempfile.TemporaryDirectory() as root:
            audio=self.make(root,2/RATE);audio.append(struct.pack('<hh',1,2));audio.append(struct.pack('<hh',3,4))
            self.assertEqual(audio.read(len(audio.header),8),struct.pack('<hhhh',1,2,3,4))
            self.assertEqual(audio.ready_frames,2)
            with self.assertRaises(ValueError):audio.append(b'bad')
            audio.close()
    def test_long_video_uses_rf64_without_allocating_entire_file(self):
        with tempfile.TemporaryDirectory() as root:
            audio=self.make(root,24*3600)
            self.assertEqual(audio.header[:4],b'RF64');self.assertGreater(audio.size,2**32)
            self.assertEqual(audio.path.stat().st_size,0);audio.close()

if __name__=='__main__':unittest.main()
