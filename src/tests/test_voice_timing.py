"""Russian speech keeps its start, uses silence, and stays inside the known PCM."""
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from engine.shared.audio import RATE
from engine.media.mixing.service import run

class TimingTests(unittest.TestCase):
    def fit(self,folder,following,end):
        raw=np.full(32340,.12,dtype=np.float32)
        def fit_audio(x,tempo,style):return x[:round(len(x)/tempo)]
        engine=SimpleNamespace(fit_audio=fit_audio)
        runtime=SimpleNamespace(ensure=lambda *a:engine)
        rows=[dict(utterance_id="a",translation_ru="Слово.",start_s=1.42,end_s=1.86)]
        if following is not None:
            rows.append(dict(utterance_id="b",translation_ru=None,start_s=following,end_s=following+.5))
        context=dict(rate=RATE,original=np.zeros((round(end*RATE),2)),vocals=np.zeros((round(end*RATE),2)),
            synthesis={'a':dict(wave=raw,rate=RATE)},prepared_synthesis={'a':dict(utterances=rows,artifacts=[])})
        job=dict(view=dict(utterances=rows),range=dict(from_s=0.,to_s=end),context=context,directory=folder)
        result=run(runtime,job,lambda m:None,lambda:None)
        import soundfile as sf
        pcm,rate=sf.read(folder/'mix.wav')
        self.assertEqual(len(pcm),round(end*rate))
        self.assertEqual(np.flatnonzero(pcm[:,0])[0],round(1.42*rate)+1)
        self.assertEqual(result['artifacts'][0]['offset_s'],1.42)
        return result['utterances'][0]['fit']

    def test_does_not_squeeze_into_original_length_when_pause_is_available(self):
        with tempfile.TemporaryDirectory() as folder:
            fit=self.fit(Path(folder),3.2,4.)
            self.assertEqual(fit['tempo'],1.)
            self.assertAlmostEqual(fit['duration_s'],32340/RATE)
            self.assertLess(fit['slot_end_s'],2.16)

    def test_real_next_voice_and_end_still_bound_the_tempo(self):
        with tempfile.TemporaryDirectory() as folder:
            for following,end in [(1.92,4.),(None,1.92)]:
                fit=self.fit(Path(folder),following,end)
                self.assertAlmostEqual(fit['tempo'],32340/22050)
                self.assertLessEqual(fit['slot_end_s'],1.92)

    def test_adjacent_pcm_windows_use_only_observed_silence(self):
        from engine.audio_translation.playback.window_pause import extend
        raw=np.arange(12,dtype=np.float32)
        group=[dict(start=0.,end=.6,original=raw[:6],vocals=raw[:6])]
        later=dict(start=.6,end=1.2,original=raw[6:],vocals=raw[6:],first_voice=.9)
        extended=extend(group,later,10)
        self.assertEqual(extended[-1]['end'],.9)
        self.assertEqual(later['start'],.9)
        for key in ('original','vocals'):
            np.testing.assert_array_equal(np.concatenate([item[key] for item in extended]+[later[key]]),raw)
        self.assertEqual(len(later['original']),3)

    def test_arc03_nested_voice_cannot_extend_over_other_speaker(self):
        from engine.media.mixing.timing import following_boundary
        rows=[dict(start_s=0.,end_s=4.),dict(start_s=1.,end_s=2.),dict(start_s=6.,end_s=7.)]
        self.assertEqual(following_boundary(rows,1,10.),2.)
        self.assertEqual(following_boundary(rows,0,10.),4.)
        self.assertEqual(following_boundary(rows,2,10.),10.)
        rows[1]['end_s']=5.
        self.assertEqual(following_boundary(rows,1,10.),6.)

    def test_arc03_mixer_continues_each_wave_at_its_exact_offset(self):
        from engine.media.mixing.audio import compose
        size=40
        raw=np.zeros((size,2),np.float32)
        a=np.arange(1,32,dtype=np.float32)/100
        b=np.full(9,.25,np.float32)
        voices=[dict(utterance_id='a',start_frame=3,end_frame=34,wave=a),
                dict(utterance_id='b',start_frame=15,end_frame=24,wave=b)]
        result=compose(raw,raw,voices,10,allow_overlap=True,block_frames=8)
        expected=np.zeros(size,dtype=np.float32)
        expected[3:34]=a
        expected[15:24]+=b
        for channel in result.T:np.testing.assert_array_equal(channel,expected)

    def test_arc03_overlap_across_player_reads_preserves_both_voices(self):
        import soundfile as sf
        from engine.audio_translation.playback.audio import GrowingAudio, FRAME_BYTES
        from engine.media.mixing.audio import compose
        rows=[dict(utterance_id=key,translation_ru=key,start_s=start,end_s=start+2.,overlap=True)
              for key,start in [('a',0.),('b',1.)]]
        zero=np.zeros((3*RATE,2),np.float32)
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            context=dict(rate=RATE,original=zero,vocals=zero,
                         synthesis={k:dict(wave=np.ones(2*RATE,np.float32)*.1,rate=RATE) for k in 'ab'},
                         prepared_synthesis={k:dict(utterances=rows,artifacts=[]) for k in 'ab'})
            job=dict(view=dict(utterances=rows,profile=dict(id='ru-single-voice-react',version='5')),
                     range=dict(from_s=0.,to_s=3.),context=context,directory=folder)
            runtime=SimpleNamespace(ensure=lambda *args:SimpleNamespace())
            result=run(runtime,job,lambda m:None,lambda:None)
            self.assertEqual([r['fit']['tempo'] for r in result['utterances']],[1.,1.])
            pcm,rate=sf.read(folder/'mix.wav',dtype='int16')
            stream=GrowingAudio(folder/'out.pcm',3.)
            stream.append(pcm.tobytes())
            split=round(1.5*rate)*FRAME_BYTES
            chunks=[stream.read(len(stream.header)+i,split) for i in (0,split)]
            self.assertEqual(b''.join(chunks),pcm.tobytes())
            self.assertAlmostEqual(int(pcm[rate*3//2,0]),2*int(pcm[rate//2,0]),delta=2)
            self.assertGreater(int(pcm[rate*5//2,0]),0)
            item=dict(utterance_id='x',start_frame=0,end_frame=4,wave=np.ones(4))
            with self.assertRaises(ValueError):
                compose(zero,zero,[item,item],rate,allow_overlap=True)

    def test_v5_transfers_recognized_pause_without_recognizing_twice(self):
        from engine.audio_translation.sessions import SessionStore
        from tests.support_playback_integration import Pipeline
        from tests.test_streaming import until
        from tests.support_coordinator import event
        from tests.test_v5 import PROFILE
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'clip.mp4'
            path.touch()
            pipeline=Pipeline([event('a','Hello!','A',19.42,19.86), event('b','Welcome!','B',27.,28.)])
            pipeline.describe=lambda source:dict(duration=40.,track=dict(index=0),tracks=[dict(index=0)])
            store=SessionStore(Path(tmp)/'sessions',pipeline)
            try:
                sid=store.create(dict(client='lab',mode='playback',source=dict(kind='file',path=str(path)),
                    profile=PROFILE,playback=dict(position_s=0.,rate=1.,paused=True)))['session_id']
                state=until(lambda:(v if (v:=store.snapshot(sid))['stage']=='complete' or v['state']=='failed' else None),8.)
                self.assertEqual(state['stage'],'complete',state.get('message'))
                self.assertEqual(state['ready_until_s'],40.)
                self.assertEqual([r['start_s'] for r in state['utterances']],[19.42,27.])
                self.assertEqual(pipeline.recognized,[(0.,8.),(8.,20.),(20.,32.),(32.,40.)])
                self.assertEqual(pipeline.mixed,[(0.,8.),(8.,19.42),(19.42,21.25),(21.25,32.),(32.,40.)])
            finally:
                store.close()

    def test_raw_audio_carry_is_consumed_once_and_cannot_shift_the_timeline(self):
        from engine.media.recognition.speech_boundary import read_block
        raw=np.arange(14*100*2,dtype=np.float32).reshape(-1,2)
        calls=[]
        def read(a,b):
            calls.append((a,b))
            return raw[round(a*100):round(b*100)]
        context={}
        one,bound=read_block(read,context,0.,8.,100,lambda *_:6.49)
        self.assertAlmostEqual(bound,6.49)
        next_context=dict(source_prefix=context['source_tail'])
        two,end=read_block(read,next_context,bound,14.,100,None)
        self.assertEqual(end,14.)
        self.assertEqual(calls,[(0.,8.),(8.,14.)])
        np.testing.assert_array_equal(np.concatenate([one,two]),raw)
        self.assertFalse(next_context)

    def test_v5_uses_shortened_recognition_span_and_carries_tail_without_replaying_it(self):
        from engine.audio_translation.sessions import SessionStore
        from tests.support_playback_integration import Pipeline
        from tests.test_streaming import until
        from tests.support_coordinator import event
        from tests.test_v5 import PROFILE
        class WindowPipeline(Pipeline):
            received=None
            def recognize(self,job,report,check):
                result=super().recognize(job,report,check)
                ctx=job['context']
                if job['range']['from_s']==0. and job.get('speech_boundary'):
                    result['processed_to_s']=6.5
                    ctx['source_tail']=ctx['original'][round(6.5*RATE):]
                    for k in ('original','vocals'):ctx[k]=ctx[k][:round(6.5*RATE)]
                elif job['range']['from_s']==6.5:
                    self.received=ctx['source_prefix'].shape
                return result
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'clip.mp4'
            path.touch()
            p=WindowPipeline([event('a','Complete sentence.','A',8.12,10.2)])
            store=SessionStore(Path(tmp)/'sessions',p)
            try:
                sid=store.create(dict(client='lab',mode='playback',source=dict(kind='file',path=str(path)),
                    profile=PROFILE,playback=dict(position_s=0.,rate=1.,paused=True)))['session_id']
                state=until(lambda:(v if (v:=store.snapshot(sid))['stage']=='complete' or v['state']=='failed' else None),8.)
                self.assertEqual(state['stage'],'complete',state.get('message'))
                self.assertEqual(state['ready_until_s'],20.)
                self.assertEqual(p.received,(round(1.5*RATE),2))
                self.assertEqual([r['start_s'] for r in state['utterances']],[8.12])
                self.assertEqual(p.mixed,[(0.,6.5),(6.5,8.12),(8.12,20.)])
            finally:
                store.close()
