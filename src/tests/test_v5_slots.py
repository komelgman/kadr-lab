"""V5-SLOTS-01. Keep the first two calls open on the real playback path."""
import threading
from unittest.mock import patch

from tests.test_v5_playback_contracts import ControlledMedia, PlaybackFixture, event


class SlotPlayback(PlaybackFixture):
    def test_slot_review_cases(self):
        from evals.suites import v5_stream
        cases = [case for case in v5_stream.cases() if 'slots_probe' in case.input]
        self.assertEqual(len(cases), 2)
        for case in cases:
            with self.subTest(case=case.id):
                result = v5_stream.invoke(case.input, case.conditions, None)
                self.assertEqual(result['result'], case.expected[0].value)

    def open_queue(self, slots=2, *, fail=None):
        texts = ['One.', 'Two.', 'Three.', 'Four.', 'New.']
        self.enter = {t: threading.Event() for t in texts}
        self.gates = {t: threading.Event() for t in texts}
        self.contexts = {}
        self.ids = {}
        self.lines = dict(zip(texts, ['Один.', 'Два.', 'Три.', 'Четыре.', 'Новая.']))
        original = ControlledMedia.__init__
        test = self

        class Endpoint:
            model_id = 'controlled-model'
            inference = dict(backend='ollama', parallel_requested=slots, continuous_batching_requested=True)

            def evaluator_chat(self,phase,system,payload,schema,limit,check):
                check()
                return {"answer":"0"}

            def _chat(self, system, data, schema):
                text = data
                test.contexts[text] = system
                test.enter[text].set()
                for _ in range(800):
                    if test.gates[text].wait(.01):
                        break
                    getattr(self, 'check', lambda: None)()
                else:
                    raise TimeoutError(text)
                if text == fail:
                    raise ValueError('Failed translation')
                test.ids[text] = list(self.trace_map.values())
                return dict(translation=test.lines[text])

        def prepare(media, *args, **kwargs):
            original(media, *args, **kwargs)
            media.model = media.engine.translator = Endpoint()

        rows = [event(str(i), text, 'A', at, at+.8)
                for i, (text, at) in enumerate(zip(texts, [0., 2., 4., 6., 12.]))]
        with patch.object(ControlledMedia, '__init__', prepare):
            self.start(rows, lines=self.lines)
        for gate in self.gates.values():
            self.addCleanup(gate.set)
        self.gates['New.'].set()
        self.assertTrue(self.enter['One.'].wait(4), self.snapshot()['message'])

    def test_two_slots_refill_by_position_and_publish_in_order(self):
        self.open_queue()
        self.assertTrue(self.enter['Two.'].wait(1), 'Second request blocked behind the first')
        self.assertIn('One.', str(self.contexts['Two.']))
        self.assertFalse(self.enter['Three.'].wait(.1))
        self.gates['Two.'].set()
        self.assertTrue(self.enter['Three.'].wait(2))
        self.assertFalse(self.enter['Four.'].is_set())
        self.assertFalse(self.media.submitted)
        for gate in self.gates.values():
            gate.set()
        self.assert_complete(self.completed())
        self.assertEqual(self.media.submitted, list(self.lines.values()))
        for i, text in enumerate(list(self.lines)[:4]):
            self.assertEqual(self.ids[text], [f'0-u{i+1}'])

    def test_seek_rejects_both_old_answers_and_pending_work(self):
        self.open_queue()
        self.assertTrue(self.enter['Two.'].wait(1))
        self.store.playback(self.sid, dict(command_seq=1, action='seek', position_s=10.))
        self.gates['One.'].set()
        self.gates['Two.'].set()
        self.assert_complete(self.completed())
        self.assertFalse(self.enter['Three.'].is_set())
        self.assertEqual(self.media.submitted, ['Новая.'])

    def test_single_slot_stays_serial(self):
        self.open_queue(1)
        self.assertFalse(self.enter['Two.'].wait(.15))
        for gate in self.gates.values():
            gate.set()
        self.assert_complete(self.completed())
        self.assertEqual(self.media.submitted, list(self.lines.values()))

    def test_first_prefix_available_while_second_slot_busy(self):
        from tests.test_streaming import until
        self.open_queue()
        self.assertTrue(self.enter['Two.'].wait(1))
        self.gates['One.'].set()
        until(lambda: self.snapshot()['ready_until_s'] == 2., 2.)
        self.assertEqual(self.media.submitted, ['Один.'])
        for gate in self.gates.values():
            gate.set()
        self.assert_complete(self.completed())

    def test_second_failure_stops_other_slot_before_releasing_worker(self):
        from tests.test_streaming import until
        self.open_queue(fail='Two.')
        self.assertTrue(self.enter['Two.'].wait(1))
        self.gates['Two.'].set()
        until(lambda: self.snapshot()['state'] == 'failed', 1.)
        self.assertFalse(self.media.submitted)
        self.assertFalse(self.enter['Three.'].is_set())
