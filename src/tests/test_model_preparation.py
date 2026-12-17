"""Model loading belongs to preparation, before any working graph node."""
from pathlib import Path
from types import SimpleNamespace
import ast
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from engine.media.backends.runtime import ModelRuntime


def preparation_pair():
    """Exercise both sides of the actual prepare contract without loading GPU models."""
    from engine.pipeline import LocalPipeline
    from engine.media.service import MediaService
    controller=LocalPipeline('.',voice_bank='.')
    controller.engine=SimpleNamespace(translator=None,generate=None)
    runtime=ModelRuntime('.',voice_bank='.')
    runtime.engine=SimpleNamespace(generate=None)
    runtime.ensure=Mock(return_value=runtime.engine)
    service=MediaService(runtime=runtime)
    def prepare(action,job,report,check,**params):
        return service.execute(action,job,params,SimpleNamespace(report=report,check=check))
    controller.media.run=prepare
    return controller,runtime


class RuntimePreparationTests(unittest.TestCase):
    def runtime(self):
        controller,self.models=preparation_pair()
        return controller

    def test_full_preparation_precedes_work_and_reuses_source_analyzer(self):
        runtime=self.runtime();events=[]
        analyzer=Mock();analyzer.load.side_effect=lambda:events.append('source')
        with patch('engine.media.recognition.analysis.SourceAnalyzer',return_value=analyzer) as factory, \
             patch('engine.audio_translation.translation.service.prepare',side_effect=lambda *a:events.append('translation'),create=True), \
             patch('engine.media.synthesis.service.prepare',side_effect=lambda *a:events.append('synthesis'),create=True):
            runtime.prepare_graph({},Mock(),lambda:None)
            runtime.prepare_graph({},Mock(),lambda:None)
        self.assertEqual(events,['source','synthesis','translation','synthesis','translation'])
        factory.assert_called_once()

    def test_recognition_stage_does_not_prepare_translation_or_voice(self):
        runtime=self.runtime()
        with patch('engine.media.recognition.analysis.SourceAnalyzer') as factory, \
             patch('engine.audio_translation.translation.service.prepare',create=True) as translation, \
             patch('engine.media.synthesis.service.prepare',create=True) as synthesis:
            runtime.prepare_graph({},Mock(),lambda:None,stage='recognition')
        factory.return_value.load.assert_called_once()
        translation.assert_not_called();synthesis.assert_not_called()

    def test_optional_source_failure_is_remembered_without_retry_in_work(self):
        runtime=self.runtime();analyzer=Mock();analyzer.load.side_effect=ValueError('missing optional model')
        with patch('engine.media.recognition.analysis.SourceAnalyzer',return_value=analyzer):
            runtime.prepare_graph({},Mock(),lambda:None,stage='recognition')
            runtime.prepare_graph({},Mock(),lambda:None,stage='recognition')
        self.assertIsNotNone(self.models.source_analysis_error)
        analyzer.load.assert_called_once()

    def test_cancellation_during_optional_preparation_is_propagated(self):
        runtime=self.runtime();analyzer=Mock();analyzer.load.side_effect=InterruptedError()
        with patch('engine.media.recognition.analysis.SourceAnalyzer',return_value=analyzer):
            with self.assertRaises(InterruptedError):
                runtime.prepare_graph({},Mock(),lambda:None,stage='recognition')


class TranslationPreparationTests(unittest.TestCase):
    def setup_runtime(self):
        engine=SimpleNamespace(translator=None,runtime_directory=Path('.'))
        return SimpleNamespace(ensure=Mock(return_value=engine),check=lambda:None),engine

    def test_llm_is_loaded_once_and_stays_resident_between_jobs(self):
        from engine.audio_translation.translation import service
        runtime,engine=self.setup_runtime();translator=Mock();translator.process.poll.return_value=None
        with patch('engine.audio_translation.translation.transport.make_translator',return_value=translator) as make:
            service.prepare(runtime,{},Mock(),lambda:None)
            service.prepare(runtime,{},Mock(),lambda:None)
        make.assert_called_once();translator.preload.assert_called_once()
        self.assertIs(engine.translator,translator)

    def test_failed_preload_closes_its_process_and_can_be_retried(self):
        from engine.audio_translation.translation import service
        runtime,engine=self.setup_runtime();translator=Mock();translator.preload.side_effect=InterruptedError()
        with patch('engine.audio_translation.translation.transport.make_translator',return_value=translator):
            with self.assertRaises(InterruptedError):service.prepare(runtime,{},Mock(),lambda:None)
        translator.close.assert_called_once();self.assertIsNone(engine.translator)

    def test_dead_llm_is_replaced_only_in_preparation(self):
        from engine.audio_translation.translation import service
        runtime,engine=self.setup_runtime();old=Mock();old.process.poll.return_value=1
        engine.translator=old;new=Mock();new.process.poll.return_value=None
        with patch('engine.audio_translation.translation.transport.make_translator',return_value=new):
            service.prepare(runtime,{},Mock(),lambda:None)
        old.close.assert_called_once();new.preload.assert_called_once();self.assertIs(engine.translator,new)


    def test_cancelled_blocked_preload_releases_the_owned_process_promptly(self):
        from engine.audio_translation.translation import service
        from engine.audio_translation.translation.provider import Translator
        runtime,engine=self.setup_runtime();entered=threading.Event();release=threading.Event()
        translator=Translator.__new__(Translator);translator.url='http://127.0.0.1:1'
        from engine.audio_translation.translation.provider import MODEL
        translator.model_id=MODEL
        def check():
            if entered.is_set():raise InterruptedError()
        translator.check=check;translator.close=Mock(side_effect=release.set)
        def response(*_):entered.set();release.wait(2);return {}
        with patch('engine.audio_translation.translation.transport.make_translator',return_value=translator), \
             patch('engine.audio_translation.translation.provider.urllib.request.urlopen'), \
             patch('engine.audio_translation.translation.provider.json.load',side_effect=response):
            began=time.monotonic()
            try:
                with self.assertRaises(InterruptedError):service.prepare(runtime,{},Mock(),check)
                elapsed=time.monotonic()-began
            finally:release.set()
        self.assertLess(elapsed,.8)
        translator.close.assert_called_once();self.assertIsNone(engine.translator)



class SynthesisPreparationTests(unittest.TestCase):
    def setup_runtime(self):
        engine=SimpleNamespace(generate=None,references={},synthesis=Mock(),cancelled=lambda:False)
        runtime=SimpleNamespace(ensure=Mock(return_value=engine),voice_bank=Path('.'),assets=dict(zonos_root='root',zonos_runtime='vendor'))
        voice=dict(reference=Path('voice.wav'),reference_sha256='voice-hash',voice_id='test',name='test',seed=42)
        return runtime,engine,voice

    def test_weights_reference_and_inference_warmup_are_reused(self):
        from engine.media.synthesis import service
        runtime,engine,voice=self.setup_runtime();generator=Mock()
        backend=SimpleNamespace(load_zonos=Mock(return_value=(generator,44100,dict(load_seconds=1))))
        with patch.dict(sys.modules,{'engine.media.backends.zonos':backend}), \
             patch('engine.media.synthesis.voice.voice_reference',return_value=voice):
            service.prepare(runtime,dict(context={}),Mock(),lambda:None)
            service.prepare(runtime,dict(context={}),Mock(),lambda:None)
        backend.load_zonos.assert_called_once();engine.synthesis.assert_called_once()
        self.assertIs(engine.generate,generator);self.assertEqual(runtime.synthesis_rate,44100)

    def test_cancelled_warmup_is_not_marked_ready(self):
        from engine.media.synthesis import service
        runtime,engine,voice=self.setup_runtime();engine.synthesis.side_effect=InterruptedError()
        backend=SimpleNamespace(load_zonos=Mock(return_value=(Mock(),44100,{})))
        with patch.dict(sys.modules,{'engine.media.backends.zonos':backend}), \
             patch('engine.media.synthesis.voice.voice_reference',return_value=voice):
            with self.assertRaises(InterruptedError):service.prepare(runtime,dict(context={}),Mock(),lambda:None)
        self.assertFalse(getattr(runtime,'synthesis_warmed',False))

    def test_warmup_generation_has_its_own_measured_model_call(self):
        from engine.media.synthesis import service
        from engine.shared.measurements import snapshot
        runtime,engine,voice=self.setup_runtime();job=dict(context={})
        def synthesis(*_,**values):
            with values['observation'](dict(attempt=1,temperature=.65,laci=True)):pass
        engine.synthesis.side_effect=synthesis
        backend=SimpleNamespace(load_zonos=Mock(return_value=(Mock(),44100,{})))
        with patch.dict(sys.modules,{'engine.media.backends.zonos':backend}), \
             patch('engine.media.synthesis.voice.voice_reference',return_value=voice):
            service.prepare(runtime,job,Mock(),lambda:None)
        self.assertEqual(snapshot(job)['calls']['model.tts_warmup']['attempts'],1)

    def test_working_synthesis_cannot_load_an_unprepared_model(self):
        from engine.media.synthesis import service
        runtime,engine,voice=self.setup_runtime()
        backend=SimpleNamespace(load_zonos=Mock())
        with patch.dict(sys.modules,{'engine.media.backends.zonos':backend}):
            with self.assertRaisesRegex(ValueError,'подготов'):
                service.run(runtime,{},'u1',Mock(),lambda:None)
        backend.load_zonos.assert_not_called()

    def test_recognition_reset_keeps_prepared_voice_codes_and_indices_together(self):
        # Load the real class without importing native ASR/CUDA packages on a test-only host.
        path=Path(__file__).parents[1]/'engine/media/backends/models.py'
        definition=next(n for n in ast.parse(path.read_text(encoding='utf-8')).body if isinstance(n,ast.ClassDef) and n.name=='LocalModels')
        namespace={};exec(compile(ast.Module(body=[definition],type_ignores=[]),str(path),'exec'),namespace)
        engine=namespace['LocalModels'].__new__(namespace['LocalModels'])
        codes=['original voice','new voice']
        def clear():del codes[1:]
        engine.generate=SimpleNamespace(clear_references=clear)
        engine.references={'old-hash':0,'new-hash':1};engine.recognizer=SimpleNamespace(last_speech_timestamp=2)
        engine.clear_session();engine.clear_session()
        self.assertEqual(codes[engine.references['new-hash']],'new voice')
        self.assertEqual(engine.recognizer.last_speech_timestamp,0)


class PreparationAcceptanceTests(unittest.TestCase):
    def test_v5_trials_use_idle_engine_and_close_only_the_created_session(self):
        from tests import model_preparation_acceptance as acceptance
        from lab.adapters.engine import default_profile
        client=Mock()
        client.experiment_create.return_value={'experiment_id':'new','conditions':{'source':{'sha256':'verified'}}}
        client.experiment_start.return_value={'execution':{'session_id':'owned'}}
        client.request.side_effect=[dict(session_id='owned',state='active',stage='complete'),{}]
        scene=dict(variants=[dict(kind='original',path='a.mp4',audio_stream_index=1,sha256='verified')])
        result=acceptance.execute(client,scene,0,8,1)
        conditions=client.experiment_create.call_args.args[0]
        self.assertEqual(conditions['profile'],default_profile())
        self.assertEqual(conditions['range'],dict(from_s=0,to_s=8))
        client.experiment_start.assert_called_once_with('new',expected_session='-')
        self.assertEqual(result['state']['session_id'],'owned')
        client.request.assert_called_with('POST','/api/v1/sessions/owned/close',{})
        client.experiments.close.assert_called_once()

    def test_v5_trial_closes_its_session_after_an_error(self):
        from tests import model_preparation_acceptance as acceptance
        client=Mock()
        client.experiment_create.return_value={'experiment_id':'new','conditions':{'source':{'sha256':'verified'}}}
        client.experiment_start.return_value={'execution':{'session_id':'owned'}}
        client.request.side_effect=[ValueError('read failed'),{}]
        scene=dict(variants=[dict(kind='original',path='a.mp4',audio_stream_index=1,sha256='verified')])
        with self.assertRaisesRegex(ValueError,'read failed'):acceptance.execute(client,scene,0,8,1)
        client.request.assert_called_with('POST','/api/v1/sessions/owned/close',{})
        client.experiments.close.assert_called_once()

    def test_fractional_intervals_release_the_last_sample(self):
        import math
        from lab.features.experiments.feed import Feed,RATE
        from tests import model_preparation_acceptance as acceptance
        for start,end in [(0.,8.),(2.2,10.4),(1.1,5.2),(.4,1.7)]:
            with self.subTest(start=start,end=end):
                client=Mock()
                client.experiment_create.return_value={'experiment_id':'e','conditions':{'source':{'sha256':'h'}}}
                client.experiment_start.return_value={'execution':{'session_id':'s'}}
                client.request.return_value=dict(state='active',stage='complete')
                acceptance.execute(client,dict(variants=[dict(kind='original',path='a',audio_stream_index=1,sha256='h')]),start,end,1)
                feed=Feed.__new__(Feed)
                feed.changed=threading.Condition()
                feed.last=math.floor(end*RATE)
                feed.advance(start,client.experiment_create.call_args.args[0]['experiment']['lookahead_s'])
                self.assertEqual(feed.limit,feed.last)


if __name__=='__main__':unittest.main()
