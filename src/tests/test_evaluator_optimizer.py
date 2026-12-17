"""ADR-009 at the LangGraph and PCM boundaries, with a controlled clock."""

import unittest
from tests.support_cycle import setup
from tests.support_coordinator import event
from tests.test_v5_playback_contracts import PlaybackFixture

LOOP = "Эй, слушай! " * 16
BAD = {"answer": "1"}
GOOD = {"answer": "0"}
EDIT = {"translation": "Добрый день!"}


class AdmissionTests(unittest.TestCase):
    def run_case(self, draft, replies=(), deadline=30.0, source="Hello."):
        cycle, model, clock = setup(text=source, deadline=deadline)
        cycle.job["react_v5"] = {}
        model._chat = lambda *a: dict(translation=draft)
        self.requests = []

        def evaluate(phase, system, payload, schema, limit, check):
            check()
            self.requests.append((phase, payload, limit))
            answer = replies[len(self.requests) - 1]
            if isinstance(answer, Exception):
                raise answer
            if answer == "late":
                clock.now += 2
                return GOOD
            return answer

        model.evaluator_chat = evaluate
        result = cycle.advance()
        self.assertEqual(result["translation_initial"], draft.strip())
        return result["translation"]

    def test_reserve_never_relaxes_hard_veto(self):
        from engine.audio_translation.reasoning.prompts import TRANSLATE

        for draft in (LOOP, TRANSLATE):
            self.assertIsNone(self.run_case(draft, deadline=0.0))
            self.assertFalse(self.requests)
        self.assertEqual(self.run_case("Нет, нет, нет!", deadline=0.0), "Нет, нет, нет!")

    def test_one_retry_reuses_context_and_is_checked(self):
        result = self.run_case("Привет!", [BAD, EDIT, GOOD])
        self.assertEqual(result, EDIT["translation"])
        self.assertEqual([limit for _, _, limit in self.requests], [20, 180, 20])
        first, retry, last = [p for _, p, _ in self.requests]
        self.assertEqual(list(first), ["context", "target", "translation"])
        self.assertEqual(list(last), list(first))
        self.assertEqual(list(retry), ["target", "context", "previous_translation"])
        self.assertEqual(retry["context"], first["context"])
        self.assertEqual(retry["previous_translation"], first["translation"])
        self.assertEqual(last, dict(first, **EDIT))

    def test_fallback_is_only_the_first_admissible_text(self):
        for replies in (
            [BAD, EDIT, BAD],
            [BAD, EDIT, "late"],
            [BAD, dict(translation=LOOP)],
            [BAD, TimeoutError()],
            [BAD, dict(translation="Привет!")],
            [{}],
        ):
            self.assertEqual(self.run_case("Привет!", replies), "Привет!")
        self.assertIsNone(self.run_case(LOOP, [EDIT, BAD]))
        self.assertEqual(self.run_case(LOOP, [EDIT, GOOD]), EDIT["translation"])
        self.assertEqual(self.run_case("Hello.", [GOOD, EDIT, GOOD]), EDIT["translation"])

    def test_cancellation_is_not_a_semantic_rejection(self):
        with self.assertRaises(InterruptedError):
            self.run_case("Привет!", [InterruptedError()])

    def test_first_playback_line_is_filtered_before_synthesis(self):
        fixture = PlaybackFixture()
        self.addCleanup(fixture.doCleanups)
        fixture.start([event("a", "Hello.", "A", 2.0, 3.0)], lines={"Hello.": LOOP})
        state = fixture.completed()
        fixture.assert_complete(state)
        self.assertEqual(fixture.media.submitted, [])
        row = state["utterances"][0]
        self.assertIsNone(row["translation_ru"])
        self.assertEqual(row["translation_check"]["status"], "blocked")

    def test_shared_allowance_cannot_be_spent_by_both_slots(self):
        from engine.audio_translation.reasoning.evaluator import ReviewBudget

        ledger = ReviewBudget()
        self.assertEqual(ledger.take(0.0, 10.0), 1.5)
        self.assertEqual(ledger.take(0.0, 10.0), 0.5)
        self.assertEqual(ledger.take(0.0, 10.0), 0.0)
        ledger.settle(1.5, 0.25)
        self.assertEqual(ledger.take(0.0, 10.0), 1.25)
        self.assertEqual(ledger.take(1.0, 10.0), 0.0)
        self.assertEqual(ledger.take(2.0, 10.0), 0.5)
        self.assertEqual(ledger.take(1.0, 10.0), 0.0)

    def test_native_evaluator_uses_existing_model_and_utterance(self):
        from unittest.mock import patch
        from engine.audio_translation.translation import transport, provider
        from engine.audio_translation.reasoning import evaluator

        with patch.object(provider.Translator, "__init__", return_value=None):
            model = transport.make_translator(None, lambda: None)
        model.model_id = provider.MODEL
        model.url = "http://127.0.0.1:12345"
        model.check = lambda: None
        model.trace_map = {"1": "u1"}
        model.measurements = {"react_v5": {}}
        case = dict(target="Hi", context="English", translation="Привет")
        with patch.object(transport, "resident_chat", return_value=GOOD) as call:
            model.evaluator_chat("check", evaluator.CRITERIA, case, evaluator.BINARY, 20, lambda: None)
        self.assertEqual(
            call.call_args.args[1:5], (provider.MODEL, evaluator.CRITERIA, case, evaluator.BINARY)
        )
        self.assertEqual(call.call_args.kwargs["utterance_ids"], ["u1"])
        self.assertEqual(call.call_args.kwargs["eo_limit"], 20)
        self.assertEqual(call.call_args.kwargs["kind"], "llm.eo_check")

    def test_only_admitted_version_reaches_playback(self):
        from unittest.mock import patch
        from tests.support_cycle import Model
        from engine.audio_translation.reasoning.evaluator import ReviewBudget

        for replies, wanted in [
            ([BAD, EDIT, GOOD], "Добрый день!"),
            ([BAD, EDIT, BAD], "Привет!"),
            ([BAD, TimeoutError()], "Привет!"),
        ]:
            fixture = PlaybackFixture()
            try:
                with (
                    patch.object(Model, "evaluator_chat", side_effect=replies) as calls,
                    patch.object(ReviewBudget, "take", return_value=1.5),
                    patch(
                        "engine.audio_translation.playback.playout_budget.PlayoutBudget.refresh",
                        side_effect=lambda c: c.job.update(_optional_until=c.clock() + 5),
                    ),
                ):
                    fixture.start([event("a", "Hello.", "A", 2.0, 3.0)], lines={"Hello.": "Привет!"})
                    state = fixture.completed()
                    fixture.assert_complete(state)
                    self.assertEqual(fixture.media.submitted, [wanted])
                    self.assertEqual(calls.call_count, len(replies))
            finally:
                fixture.doCleanups()

    def test_timeout_blocks_the_next_check_until_native_worker_stops(self):
        import threading
        from copy import copy
        from unittest.mock import patch
        from engine.audio_translation.translation import transport, provider

        entered, release = threading.Event(), threading.Event()
        workers = []

        class Held:
            sock = None

            def __init__(self, *args, **kwargs):
                pass

            def connect(self):
                workers.append(threading.current_thread())
                entered.set()
                release.wait(2)
                raise TimeoutError()

            def close(self):
                pass

        def stop():
            if entered.is_set():
                raise TimeoutError()

        with patch.object(provider.Translator, "__init__", return_value=None):
            model = transport.make_translator(None, lambda: None)
        model.url = "http://127.0.0.1:12345"
        model.model_id = "local"
        model.check = lambda: None
        model.measurements = {}
        model.trace_map = {"1": "a"}

        def request():
            with self.assertRaises(TimeoutError):
                copy(model).evaluator_chat("check", "prompt", {}, {}, 20, stop)

        with patch("http.client.HTTPConnection", Held):
            try:
                request()
                entered.clear()
                request()
                self.assertEqual(len(workers), 1)
            finally:
                release.set()
                for w in workers:
                    w.join(1)
            entered.clear()
            request()
            self.assertEqual(len(workers), 2)
