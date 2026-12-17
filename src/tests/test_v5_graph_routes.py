"""A real graph with controlled tool responses, no GPU or model scoring."""
from contextlib import contextmanager
import unittest
from tests.support_cycle import setup

class Recording:
    def __init__(self): self.nodes=[]
    @contextmanager
    def operation(self, kind, stage, ids=(), **kwargs):
        from engine.audio_translation.history.trace import Capture
        if kind.startswith('graph.node.'):
            self.nodes.append(kind.removeprefix('graph.node.'))
        yield Capture(ids)

class GraphRouting(unittest.TestCase):
    def test_direct_and_resumed_translation_use_the_same_compiled_graph(self):
        from engine.audio_translation.workflows import topology
        self.assertIn('react_v5',topology())
        for wait in (False,True):
            with self.subTest(wait=wait):
                c,m,_=setup(['assemble'] if wait else [],enabled=['assemble'] if wait else [],text='After the' if wait else 'Hi.')
                rec=Recording()
                c.job.update(react_v5={},trace=rec)

                result=c.advance()
                if wait:
                    self.assertEqual(result['status'],'waiting_phrase')
                    self.assertNotIn('translate',rec.nodes)
                    result=c.advance(end_of_source=True)
                self.assertEqual(result['status'],'finished')
                self.assertEqual(rec.nodes.count('translate'),1)
                self.assertEqual(rec.nodes[-3:],['translate','evaluator_optimizer','finish'])
                self.assertEqual(sum(r['kind']=='llm.v5_translation' for r in m.calls),1)
                self.assertEqual(rec.nodes.count('assemble'),int(wait))
