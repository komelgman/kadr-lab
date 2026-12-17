import threading,unittest
from engine.audio_translation.workflows import run_stage, topology

class WorkflowTests(unittest.TestCase):
    def test_models_are_prepared_on_caller_and_graph_runs_selected_stage(self):
        caller=threading.get_ident();seen=[]
        class Pipeline:
            def prepare_graph(self,job,report,check,*,stage=None):seen.append(('prepare',threading.get_ident()));self_stage.append(stage)
            def translate(self,job,report,check):seen.append(('translation',threading.get_ident()));return dict(utterances=[])
            def recognize(self,*args):raise AssertionError('wrong route')
        self_stage=[]
        result=run_stage(Pipeline(),dict(view=dict(utterances=[])),'translation',lambda *a,**k:None,lambda:None)
        self.assertEqual(self_stage,['translation'])
        self.assertEqual(result,dict(utterances=[]));self.assertEqual(seen[0],('prepare',caller))
        self.assertEqual([s[0] for s in seen],['prepare','translation'])
        self.assertEqual({n['id'] for n in topology()['scene']['nodes']}-{'__start__','__end__'},{'recognition','translation','synthesis','mix'})
    def test_cancelled_node_cannot_publish_or_run_next_stage(self):
        cancelled=threading.Event()
        class Pipeline:
            def mix(self,*args):cancelled.set();return dict(utterances=[dict(translation_ru='private')])
        def check():
            if cancelled.is_set():raise InterruptedError()
        with self.assertRaises(InterruptedError):run_stage(Pipeline(),dict(view=dict(utterances=[])),'mix',lambda *a:None,check)

class MixGraphTests(unittest.TestCase):
    def test_mix_routes_through_synthesis_before_composition(self):
        seen=[]
        class Pipeline:
            def prepare_mix(self,*args):seen.append('synthesis')
            def mix(self,*args):seen.append('mix');return dict(utterances=[])
        run_stage(Pipeline(),dict(view=dict(utterances=[])),'mix',lambda *a:None,lambda:None)
        self.assertEqual(seen,['synthesis','mix'])
    def test_cancelled_synthesis_never_starts_mix(self):
        cancelled=[];seen=[]
        class Pipeline:
            def prepare_mix(self,*args):seen.append('synthesis');cancelled.append(True)
            def mix(self,*args):seen.append('mix');return dict(utterances=[])
        def check():
            if cancelled:raise InterruptedError()
        with self.assertRaises(InterruptedError):run_stage(Pipeline(),dict(view=dict(utterances=[])),'mix',lambda *a:None,check)
        self.assertEqual(seen,['synthesis'])

class PrivacyWorkflowTests(unittest.TestCase):
    def test_external_tracing_stays_disabled_even_if_environment_enables_it(self):
        import os
        from unittest.mock import patch
        from langsmith.run_helpers import get_tracing_context
        seen=[]
        class Pipeline:
            def translate(self,*args):seen.append(get_tracing_context()['enabled']);return dict(utterances=[])
        with patch.dict(os.environ,{'LANGSMITH_TRACING':'true','LANGCHAIN_TRACING_V2':'true'}):
            run_stage(Pipeline(),dict(view=dict(utterances=[])),'translation',lambda *a:None,lambda:None)
        self.assertEqual(seen,[False])
