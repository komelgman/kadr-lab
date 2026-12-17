"""Measured calls survive text-off history; missing usage is never zero cost."""
from engine.audio_translation.translation.provider import MODEL
import json,unittest
from unittest.mock import patch

class MeasurementsTests(unittest.TestCase):
    def manual_scene(self):
        import tempfile
        from pathlib import Path
        from engine.audio_translation.sessions import SessionStore
        from engine.shared.instrumentation import observe
        from test_processing import FakePipeline
        from test_streaming import until
        class Pipeline(FakePipeline):
            def __init__(inner):super().__init__();inner.memories=[]
            def recognize(inner,job,*args):
                with observe(job,'model.asr','recognition'):return super().recognize(job,*args)
            def translate(inner,job,*args):
                inner.memories.append(job.get('dialogue_state',{}).copy())
                job['dialogue_state']=dict(generation=job['view']['generation'],rows=['current source'])
                job['context']['translations']={'u1':'current'}
                with observe(job,'llm.translation','translation'):return super().translate(job,*args)
            def mix(inner,job,*args):
                with observe(job,'model.tts','synthesis'):return super().mix(job,*args)
        root=Path(self.enterContext(tempfile.TemporaryDirectory()));video=root/'source.mp4';video.write_bytes(b'video')
        pipeline=Pipeline();store=SessionStore(root/'sessions',pipeline);self.addCleanup(store.close)
        sid=store.create(dict(client='lab',mode='playback',profile=dict(id='ru-single-voice-react',version='5'),source=dict(kind='file',path=str(video)),range=dict(from_s=0,to_s=3)))['session_id']
        def finished():
            import threading
            until(lambda:store.snapshot(sid) if store.snapshot(sid)['state']!='processing' else None)
            done=threading.Event();store.tasks.put(done.set);self.assertTrue(done.wait(3))
            return store.snapshot(sid)
        finished()
        for stage in ('translation','mix'):store.process(sid,dict(stage=stage));finished()
        return store,pipeline,sid,finished

    def test_manual_retranslation_uses_fresh_generation_before_execution(self):
        store,pipeline,sid,finished=self.manual_scene();before=store.snapshot(sid)
        old=store.history.snapshot(sid,generation=1)
        self.assertIsNotNone(before['execution_stats']['timing']['first_ready_wall_s'])
        store.process(sid,dict(stage='translation'));after=finished()
        self.assertEqual(after['generation'],2);self.assertEqual(pipeline.memories[-1],{})
        calls=after['execution_stats']['calls']
        self.assertEqual(set(calls),{'llm.translation'});self.assertEqual(calls['llm.translation']['attempts'],1)
        self.assertIsNone(after['execution_stats']['timing']['first_ready_wall_s'])
        self.assertEqual(store.jobs[sid]['dialogue_state']['generation'],2)
        self.assertEqual(store.history.snapshot(sid,generation=1)['execution_stats'],old['execution_stats'])

    def test_failed_manual_generation_preserves_verified_state_and_accounts_attempt(self):
        store,pipeline,sid,finished=self.manual_scene();before=store.snapshot(sid)
        previous=store.jobs[sid]['dialogue_state'].copy();pipeline.translation_error=True
        store.process(sid,dict(stage='translation'));after=finished()
        self.assertEqual(after['state'],'failed');self.assertEqual(after['generation'],1)
        self.assertEqual(after['utterances'],before['utterances']);self.assertEqual(after['outputs'],before['outputs'])
        self.assertEqual(store.jobs[sid]['dialogue_state'],previous);self.assertEqual(pipeline.memories[-1],{})
        self.assertEqual(after['execution_stats']['calls']['llm.translation']['attempts'],2)
        self.assertEqual(after['execution_stats']['calls']['llm.translation']['failed'],1)
        self.assertEqual(after['execution_stats']['timing']['first_ready_wall_s'],before['execution_stats']['timing']['first_ready_wall_s'])

    def test_completion_time_is_frozen_and_report_diagnostics_survive_restart(self):
        import tempfile
        from pathlib import Path
        from engine.shared.measurements import complete,snapshot
        from engine.shared.instrumentation import observe
        from lab.features.evaluation.service import evaluate
        from lab.features.evaluation.store import ReportStore
        from test_evaluation import ReleaseFixture,digest
        job={}
        with observe(job,'model.asr','recognition'):pass
        complete(job);before=snapshot(job)
        with patch('engine.shared.measurements.time.monotonic',return_value=job['_measurements']['ended']+100):complete(job)
        self.assertEqual(snapshot(job)['timing']['elapsed_wall_s'],before['timing']['elapsed_wall_s'])
        root=Path(self.enterContext(tempfile.TemporaryDirectory()));release=ReleaseFixture(root/'gold')
        experiment=dict(experiment_id='e',conditions_sha256='a'*64,execution=dict(session_id='s'),conditions=dict(source=dict(sha256=digest(release.original)),range=dict(from_s=0,to_s=14)))
        session=dict(session_id='s',stage='complete',range=dict(from_s=0,to_s=14),utterances=[],execution_stats=before)
        report=evaluate(experiment,session,str(release.root),'clip');saved=ReportStore(root/'reports').save(report)
        read=ReportStore(root/'reports').get(saved['report_id']);self.assertEqual(read['execution_diagnostics'],before)

    def test_reason_call_is_linked_to_its_question_replicas(self):
        from engine.audio_translation.translation.transport import make_translator
        with patch('engine.audio_translation.translation.provider.Translator.__init__',return_value=None),patch('engine.audio_translation.translation.transport.openai_chat') as chat:
            translator=make_translator(None,lambda:None);translator.model_id=MODEL;translator.url='http://unused';translator.check=lambda:None
            translator._chat('rules',dict(questions=[dict(question_id='u1')]),{})
            self.assertEqual(chat.call_args.kwargs['utterance_ids'],['u1'])

    def test_continuous_windows_are_counted_once_and_reset_on_new_generation(self):
        import tempfile
        from pathlib import Path
        from engine.audio_translation.sessions import SessionStore
        from engine.shared.instrumentation import observe
        from test_streaming import StreamPipeline,until
        class Pipeline(StreamPipeline):
            def prepare_chunk(inner,job,*args):
                with observe(job,'model.asr','recognition'):result=super().prepare_chunk(job,*args)
                return result
        root=Path(self.enterContext(tempfile.TemporaryDirectory()));video=root/'source.mp4';video.write_bytes(b'video')
        pipeline=Pipeline();pipeline.duration=20;store=SessionStore(root/'sessions',pipeline);self.addCleanup(store.close)
        sid=store.create(dict(client='lab',mode='playback',profile=dict(id='ru-single-voice-react',version='5'),source=dict(kind='file',path=str(video))))['session_id']
        state=until(lambda:store.snapshot(sid) if store.snapshot(sid)['stage']=='complete' else None)
        self.assertEqual(state['execution_stats']['calls']['model.asr']['attempts'],2)
        self.assertEqual(pipeline.recognized,[(0.,8.),(8.,20.)])
        self.assertEqual(len({row['utterance_id'] for row in state['utterances']}),2)
        self.assertTrue(all(row['react_v5']['source_ids'] for row in state['utterances']))
        store.playback(sid,dict(command_seq=1,action='seek',position_s=0))
        state=until(lambda:store.snapshot(sid) if store.snapshot(sid)['stage']=='complete' else None)
        self.assertEqual(state['execution_stats']['calls']['model.asr']['attempts'],2)
        store.cancel(sid)
        archived=store.history.snapshot(sid)
        self.assertEqual(archived['execution_stats']['calls']['model.asr']['attempts'],2)
        self.assertGreaterEqual(archived['execution_stats']['timing']['first_ready_wall_s'],0)

    def test_cancelled_inflight_cost_is_saved_after_the_worker_returns(self):
        import tempfile
        from pathlib import Path
        from engine.audio_translation.sessions import SessionStore
        from engine.shared.instrumentation import observe
        from test_streaming import StreamPipeline,until
        class Pipeline(StreamPipeline):
            def prepare_chunk(inner,job,*args):
                with observe(job,'model.asr','recognition'):return super().prepare_chunk(job,*args)
        root=Path(self.enterContext(tempfile.TemporaryDirectory()));video=root/'source.mp4';video.write_bytes(b'video')
        pipeline=Pipeline();pipeline.gate.clear();store=SessionStore(root/'sessions',pipeline);self.addCleanup(store.close)
        sid=store.create(dict(client='lab',mode='playback',profile=dict(id='ru-single-voice-react',version='5'),source=dict(kind='file',path=str(video))))['session_id']
        self.assertTrue(pipeline.entered.wait(2));store.cancel(sid);pipeline.gate.set()
        def archived():
            value=store.history.snapshot(sid).get('execution_stats',{})
            return value if value.get('calls',{}).get('model.asr',{}).get('cancelled')==1 else None
        result=until(archived);self.assertEqual(result['calls']['model.asr']['running'],0)

    def test_actual_transport_usage_and_absence_are_counted_independently(self):
        from engine.shared.measurements import snapshot
        from engine.audio_translation.translation.transport import openai_chat
        job={}
        class Response:
            def __init__(self,usage):self.usage=usage
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self,*a):
                value=dict(choices=[dict(message=dict(content='{"ok":true}'),finish_reason='stop')])
                if self.usage is not None:value['usage']=self.usage
                return json.dumps(value).encode()
        for usage in [dict(prompt_tokens=11,completion_tokens=7,total_tokens=18),None]:
            with patch('engine.audio_translation.translation.transport.build_opener') as opener:
                opener.return_value.open.return_value=Response(usage)
                self.assertTrue(openai_chat('http://unused','model','rules',{}, {},lambda:None,lambda:None,measurements=job)['ok'])
        result=snapshot(job);self.assertEqual(result['calls']['llm.chat']['attempts'],2)
        self.assertEqual(result['tokens']['reported_calls'],1);self.assertEqual(result['tokens']['missing_calls'],1)
        self.assertEqual(result['tokens']['prompt'],11);self.assertFalse(result['tokens']['complete'])

    def test_failed_and_cancelled_operations_are_costs_and_nested_graphs_do_not_double_count(self):
        from engine.shared.instrumentation import observe
        from engine.shared.measurements import snapshot
        job={}
        with observe(job,'graph.node.recognition','recognition'):
            with self.assertRaises(OSError),observe(job,'model.asr','recognition'):raise OSError('PRIVATE')
            with self.assertRaises(InterruptedError),observe(job,'model.asr','recognition'):raise InterruptedError()
        result=snapshot(job)
        self.assertEqual(set(result['calls']),{'model.asr'});self.assertEqual(result['calls']['model.asr']['failed'],1)
        self.assertEqual(result['calls']['model.asr']['cancelled'],1);self.assertNotIn('PRIVATE',str(result))
        self.assertIsNone(result['tokens']['prompt'])

    def test_archive_whitelists_measured_values_without_text_or_credentials(self):
        from engine.audio_translation.history.store import archive_view
        from engine.shared.measurements import snapshot
        from engine.shared.instrumentation import observe
        job={}
        with observe(job,'model.asr','recognition'):pass
        value=snapshot(job);value['private']='PRIVATE TRACE'
        archived=archive_view(dict(utterances=[],execution_stats=value),False)
        self.assertEqual(archived['execution_stats']['calls']['model.asr']['attempts'],1)
        self.assertNotIn('PRIVATE',str(archived))

if __name__=='__main__':unittest.main()
