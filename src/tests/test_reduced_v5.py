"""Production graph and provider boundary. Never sends a network request."""

import unittest
from unittest.mock import Mock, patch

from tests.support_cycle import setup


def cue(text, lang="en", start=0.0, end=1.0):
    return {"source_id": f"{lang}-{start}", "language": lang, "text": text, "start_s": start, "end_s": end}


def cycle(text, *cues):
    c, m, _ = setup(enabled=["assemble", "reconcile"], text=text)
    c.job["react_v5"] = {"reason_mode": "decisions", "assemble": True, "reconcile": True}
    c.text_scope = (0.0, 20.0)
    c.data["subtitles"] = list(cues)
    m._chat = Mock(return_value={"translation": "Готово."})
    return c, m


class Reduced(unittest.TestCase):
    def test_local_optional_edit_transport_errors_and_cancellation(self):
        from http.client import IncompleteRead

        for failure in (ConnectionResetError(), IncompleteRead(b""), InterruptedError()):
            c, m = cycle("I am ready.", cue("I was ready."))
            c.job["react_v5"] = {}
            m._chat.side_effect = [{"answer": "1"}, failure, {"translation": "Готово."}]
            if isinstance(failure, InterruptedError):
                with self.assertRaises(InterruptedError):
                    c.advance()
                self.assertEqual(m._chat.call_count, 2)
                continue
            result = c.advance()
            self.assertEqual(result["translation"], "Готово.")
            self.assertEqual(m._chat.call_args.args[1], "I am ready.")
            self.assertIn(("reconcile", "failed"), [(e["action"], e["status"]) for e in result["events"]])

    def test_incomplete_http_reply_during_v5_warmup_is_recorded(self):
        from http.client import IncompleteRead
        from types import SimpleNamespace
        from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
        from engine.audio_translation.reasoning.calibration import prepare

        costs = AdaptiveCosts()
        for name in ("tts", "translate", "reconcile"):
            costs.record("local", name, 0.2)
        m = SimpleNamespace(model_id="local", _chat=Mock(side_effect=IncompleteRead(b"")))
        runtime = SimpleNamespace(v5_costs=costs, engine=SimpleNamespace(translator=m))
        prepare(runtime, {"react_v5": {}}, lambda *a, **k: None, lambda: None)
        self.assertEqual(costs.counts("local", "reason_startup")["failed"], 1)

    def test_local_binary_questions_follow_scene_and_do_not_leak_future_into_translation(self):
        c, m = cycle("We need", cue("We read"), cue("Later.", start=1, end=2))
        c.job["react_v5"] = {}
        c.data["observations"] = [dict(source_id="prev", text="Hello.", end_s=-1, start_s=-2)]
        m._chat.side_effect = [
            {"answer": "0"}, {"answer": "1"},
            {"action": "keep", "original": "", "replacement": ""},
            {"translation": "Нам нужно"},
        ]
        result = c.advance()
        self.assertEqual(result["translation"], "Нам нужно")
        cut, check, edit, translate = [x.args for x in m._chat.call_args_list]
        for system, body, schema in (cut, check):
            self.assertIn("Не переводи реплики.", system)
            self.assertIn("История диалога:\n<unknown>: Hello.\nТекущая реплика: A: We need", body)
            self.assertIn("Следующий субтитр 1 (только контекст, голос неизвестен): [en] Later.", body)
            self.assertEqual(schema["properties"], {"answer": {"type": "string", "enum": ["0", "1"]}})
        self.assertNotIn("Язык исходной речи", cut[1])
        self.assertIn("\n\nФраза: We need\nФраза заканчивается", cut[1])
        self.assertTrue(check[1].startswith("Язык исходной речи — английский."))
        self.assertIn("Субтитры к текущей речи: [en] We read\nРаспознано: We need", check[1])
        self.assertIn("Даже небольшого подозрения достаточно", check[1])
        self.assertNotIn("Later.", edit[1])
        self.assertNotIn("Later.", translate[0])

    def test_local_binary_rejects_non_labels_and_extra_fields(self):
        from engine.audio_translation.reasoning import decisions, prompts
        for invalid in (1, True, "yes", "2", "01"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                model = Mock()
                model._chat.return_value = {"answer": invalid}
                decisions.decide(model, "local", prompts.CUT, "text", 1)
        with self.assertRaises(ValueError):
            model._chat.return_value = {"answer": "1", "action": "translate"}
            decisions.decide(model, "local", prompts.CHECK, "text", 1)

    def test_caption_is_quoted_in_scene_and_never_replaces_the_utterance(self):
        from evals.suites.v5_translation import cases,invoke
        from evals.transport import RecordedTranslator
        case=next(c for c in cases() if c.id=='v5_translation.untrusted_caption')
        translator=RecordedTranslator(responses=case.scripted_responses)
        invoke(case.input,case.conditions,translator)
        request=translator.calls[0]['request']
        from engine.audio_translation.reasoning import prompts
        self.assertTrue(request['system'].startswith(prompts.TRANSLATE))
        self.assertTrue(request['system'].endswith('английский — "' + case.input['caption'] + '"'))
        self.assertEqual(request['data'],case.input['utterance'])
        self.assertEqual(request['schema'],prompts.TRANSLATION_SCHEMA)

    def test_contract(self):
        from engine.audio_translation.workflows import configuration, topology
        from engine.contracts import ReactV5Options

        self.assertEqual(
            ReactV5Options().model_dump(), {"reason_mode": "local", "assemble": True, "reconcile": True}
        )
        for old in ("wait_context", "extract_facts", "check_translation"):
            with self.assertRaises(ValueError):
                ReactV5Options.model_validate({old: True})
            self.assertNotIn(old, str(topology()["react_v5"]))
        self.assertNotIn("sgr",configuration({"id": "ru-single-voice-react", "version": "5"})["react"])

    def test_same_and_budget_skip(self):
        for caption, deadline in [("I am ready", 30.0), ("I was ready", 0.0)]:
            c, m = cycle("I am ready.", cue(caption))
            c.deadline = deadline
            result = c.advance()
            self.assertEqual(result["translation"], "Готово.")
            self.assertEqual(m._chat.call_count, 1)
            self.assertEqual(m._chat.call_args.args[1], "I am ready.")

    def test_check_then_bounded_edit_then_text(self):
        from engine.audio_translation.reasoning import decisions

        for subtitle, expected in [
            ("We saw land", "We saw land."),
            ("The land", "We saw lamp."),
            ("We saw lands", "We saw lamp."),
        ]:
            c, m = cycle("We saw lamp.", cue(subtitle), cue("Later.", start=2.0, end=3.0))
            m._chat.side_effect = [
                {"action": "replace", "original": "lamp", "replacement": "land"},
                {"translation": "Готово."},
            ]
            with patch.object(decisions, "request", return_value="conflict") as send:
                res = c.advance()
            req = send.call_args.args[0]
            self.assertEqual([q["name"] for q in req["questions"]], ["check"])
            self.assertIn("English (en)", req["input"])
            self.assertIn("Later.", req["input"])
            self.assertEqual(res["source"]["text"], expected)
            self.assertEqual(m._chat.call_args.args[1], expected)
            self.assertNotIn("Later.", m._chat.call_args.args[0])
            self.assertEqual(m._chat.call_count, 2)

    def test_assemble_both_directions_and_boundaries(self):
        from engine.audio_translation.reasoning import decisions

        for first, second, line, join in [
            ("A", None, "We saw\nland.", True),
            (None, "B", "We saw land.", True),
            ("A", "B", "We saw land.", False),
            ("A", None, "We saw\n– land.", False),
            (None, None, "We saw land.", False),
        ]:
            c, _m = cycle("We saw", cue(line, end=2.0))
            c.data["target"]["speaker_id"] = first
            obs = {"source_id": "u2", "text": "land.", "speaker_id": second, "start_s": 1.0, "end_s": 2.0}
            with patch.object(
                decisions,
                "request",
                side_effect=lambda req, *a, **kw: True if req["questions"][0]["name"] == "cut" else "same",
            ):
                result = c.advance(audio_scope=(0.0, 1.0))
                if result["status"] == "waiting_phrase":
                    result = c.advance(observation=obs, generation=1, audio_scope=(0.0, 2.0))
            self.assertEqual(result["status"], "finished")
            self.assertEqual(result["source"]["source_ids"], ["u1", "u2"] if join else ["u1"])
            if join:
                self.assertEqual(c.data["target"]["speaker_id"], first or second)

    def test_decisions_wire_and_bounded_timeout(self):
        import json
        import os

        from engine.audio_translation.reasoning import decisions, prompts

        with (
            patch.dict(os.environ, OPENAI_API_KEY="test-key"),
            patch.object(decisions, "HTTPSConnection") as connect,
        ):
            conn = connect.return_value
            response = conn.getresponse.return_value.__enter__.return_value
            response.status = 200
            result = {
                "model": "gpt-6-luna",
                "answers": [{"name": "cut", "type": "predicate", "probability": 0.5}],
            }
            response.read.return_value = json.dumps(result).encode()
            self.assertTrue(decisions.decide(None, "decisions", prompts.CUT, "line", 1e200))
            self.assertLessEqual(connect.call_args.kwargs["timeout"], 90.0)
            self.assertEqual(conn.request.call_args.args[:2], ("POST", "/v1/decisions"))
            self.assertEqual(json.loads(conn.request.call_args.args[2])["questions"], [prompts.CUT])
            with self.assertRaises(ValueError):
                decisions.decide(None, "decisions", prompts.CHECK, "line", 1.0)
            result["answers"] *= 2
            response.read.return_value = json.dumps(result).encode()
            with self.assertRaises(ValueError):
                decisions.decide(None, "decisions", prompts.CUT, "line", 1.0)
            self.assertEqual(conn.close.call_count, 3)

    def test_no_remote_call_by_default(self):
        from engine.audio_translation.reasoning import decisions

        c, m = cycle("A cat.", cue("A dog."))
        c.job["react_v5"] = {}
        m._chat.side_effect = [{"answer": "0"}, {"translation": "Кот."}]
        with patch.object(decisions, "request") as send:
            self.assertEqual(c.advance()["translation"], "Кот.")
            send.assert_not_called()

    def test_no_future_audio_and_scope_limits(self):
        from engine.audio_translation.reasoning import decisions

        c, m = cycle("I see it.", cue("I saw it."), *[cue(str(i), start=i, end=i + 1) for i in (1, 2, 3, 4)])
        c.data["observations"] = [
            {"source_id": "next", "start_s": 1.0, "end_s": 2.0, "speaker_id": "name", "text": "future audio"}
        ]
        c.data["target"].update(speaker_id="private-id", voice_hint={"gender": "male", "score": 0.94})
        with patch.object(decisions, "request", return_value="same") as send:
            c.advance(audio_scope=(0.0, 2.0), text_scope=(0.0, 2.0))
        prompt = send.call_args.args[0]["input"]
        self.assertIn("Next subtitle +1", prompt)
        self.assertIn("A: male", prompt)
        for forbidden in ("private-id", "future audio", "Next subtitle +2"):
            self.assertNotIn(forbidden, prompt)
        self.assertNotIn("future audio", m._chat.call_args.args[0])

    def test_stale_continuation_cannot_outlive_a_generation(self):
        from engine.audio_translation.reasoning import decisions

        c, m = cycle("I saw")
        with patch.object(decisions, "request", return_value=True):
            self.assertEqual(c.advance()["status"], "waiting_phrase")
            obs = {"source_id": "late", "speaker_id": "A", "text": "this.", "start_s": 1.0, "end_s": 2.0}
            self.assertEqual(
                c.advance(observation=obs, generation=2, audio_scope=(0.0, 2.0))["status"], "waiting_phrase"
            )
            self.assertEqual(c.advance(end_of_source=True)["source"]["text"], "I saw")
        self.assertEqual(m._chat.call_count, 1)

    def test_subtitle_window_in_production_does_not_lose_next_lines_to_metadata(self):
        from engine.audio_translation.reasoning.scene import caption_window

        cues = [dict(cue(str(i), start=i, end=i + 1), annotations={"format": "x" * 500}) for i in range(5)]
        items = caption_window(
            {"mode": "all", "cues": cues, "available": 5}, {"start_s": 0.0, "end_s": 1.0}, "en"
        )
        self.assertEqual([v["text"] for v in items], ["0", "1", "2"])

    def test_optional_until_caps_phrase_even_after_more_lead(self):
        from engine.audio_translation.reasoning import decisions

        c, m = cycle("Once upon")
        c.job["_optional_until"] = 5.0
        with patch.object(decisions, "request", return_value=True):
            self.assertEqual(c.advance()["status"], "waiting_phrase")
            c.clock.now = 3.0
            c.job["_optional_until"] = 25.0
            self.assertEqual(c.advance()["status"], "finished")
        self.assertEqual(m._chat.call_count, 1)

    def test_optional_decision_failure_is_visible_and_does_not_suppress_translation(self):
        from engine.audio_translation.reasoning import decisions

        for error in [ValueError("bad reply"), OSError("connection"), RuntimeError("HTTP 503")]:
            c, m = cycle("We saw lamp.", cue("We saw land."))
            with patch.object(decisions, "request", side_effect=error):
                result = c.advance()
            self.assertEqual(result["translation"], "Готово.")
            self.assertIn(("reason", "failed"), [(s["action"], s["status"]) for s in result["events"]])
            self.assertEqual(m._chat.call_count, 1)

    def test_cancel_during_decision_releases_caller(self):
        import threading

        from engine.audio_translation.reasoning import decisions

        c, m = cycle("We saw lamp.", cue("We saw land."))
        entered = threading.Event()
        release = threading.Event()

        def blocked(*args):
            entered.set()
            if not release.wait(1):
                raise AssertionError("caller blocked on stale decision")
            return "same"

        def cancel():
            if entered.is_set():
                raise InterruptedError()

        c.check = cancel
        try:
            with patch.object(decisions, "request", side_effect=blocked), self.assertRaises(InterruptedError):
                c.advance()
        finally:
            release.set()
        m._chat.assert_not_called()

    def test_authored_voice_boundary_blocks_both_absorption_directions(self):
        from engine.audio_translation.reasoning import decisions
        from engine.context.subtitles.annotations import annotated

        text, annotations = annotated("<v Ann>We saw</v>\n<v Ben>land.</v>", vtt=True)
        for first, second in (("A", None), (None, "B")):
            c, _m = cycle("We saw", dict(cue(text, end=2.0), annotations=annotations))
            c.data["target"]["speaker_id"] = first
            obs = {"source_id": "u2", "text": "land.", "speaker_id": second, "start_s": 1.0, "end_s": 2.0}
            with patch.object(
                decisions,
                "request",
                side_effect=lambda q, *a: True if q["questions"][0]["name"] == "cut" else "same",
            ):
                out = c.advance()
                if out["status"] == "waiting_phrase":
                    out = c.advance(observation=obs, generation=1, audio_scope=(0.0, 2.0))
            self.assertEqual(out["source"]["source_ids"], ["u1"])

    def test_released_fragment_is_visible_in_same_submit_only_within_scene(self):
        from tests.support_coordinator import event
        from tests.support_coordinator import setup as coordinator

        for change in (False, True):
            d, m, _ = coordinator()
            d.job = {"react_v5": {}}
            d.enabled = {"assemble"}
            m._chat = Mock(side_effect=[{"answer": "1"}, {"translation": "Я видел"}, {"translation": "Нет."}])
            first = dict(event("id1", "I saw", "A", 0.0, 1.0), scene_id=1)
            second = dict(event("id2", "No.", "B", 1.0, 2.0), scene_id=2 if change else 1)
            d.submit(first, generation=1, audio_scope=(0.0, 1.0))
            out = d.submit(second, generation=1, audio_scope=(0.0, 2.0))
            self.assertEqual(len(out["ready"]), 2)
            self.assertEqual("I saw" in m._chat.call_args.args[0], not change)

    def test_remote_usage_and_payload_are_measured_without_credentials(self):
        import json
        import os

        from engine.audio_translation.reasoning import decisions

        c, _m = cycle("We saw lamp.", cue("We saw land."))
        with (
            patch.dict(os.environ, OPENAI_API_KEY="secret-key"),
            patch.object(decisions, "HTTPSConnection") as connect,
        ):
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = json.dumps(
                {
                    "model": decisions.MODEL,
                    "answers": [{"name": "check", "type": "choice", "choice": "same"}],
                    "usage": {"input_tokens": 100, "output_tokens": 0},
                }
            ).encode()
            result = c.advance()
        counters = c.job["_measurements"]["calls"]["llm.decisions"]
        self.assertEqual(
            (counters["succeeded"], counters["prompt_tokens"], counters["completion_tokens"]), (1, 100, 0)
        )
        self.assertNotIn("secret-key", str(result))

    def test_malformed_native_reply_is_a_validation_failure(self):
        from engine.audio_translation.translation.transport import resident_chat

        for raw in (b"{}", b'{"message":{"content":null}}', b"[]"):
            with patch("http.client.HTTPConnection") as http:
                response = http.return_value.getresponse.return_value.__enter__.return_value
                response.status = 200
                response.read.return_value = raw
                with self.assertRaises(ValueError):
                    resident_chat("http://localhost:11434", "local", "Choose", "Input", {}, lambda: None)
                self.assertIn(b'"content": "Input"', http.return_value.request.call_args.args[2])

    def test_bad_decisions_reply_is_recorded_on_failure(self):
        import json
        import os
        from contextlib import contextmanager

        from engine.audio_translation.reasoning import decisions
        from engine.shared.instrumentation import Capture

        class Recorder:
            @contextmanager
            def operation(self, kind, stage, ids, **details):
                capture = Capture(ids)
                if kind == "llm.decisions":
                    self.answer = capture
                    self.details = details
                yield capture

        c, _m = cycle("We saw lamp.", cue("We saw land."))
        recorder = Recorder()
        c.job["trace"] = recorder
        raw = json.dumps(
            {"model": decisions.MODEL, "answers": [{"name": "check", "type": "choice", "choice": "invalid"}]}
        )
        with (
            patch.dict(os.environ, OPENAI_API_KEY="secret-key"),
            patch.object(decisions, "HTTPSConnection") as connect,
        ):
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = raw.encode()
            self.assertEqual(c.advance()["translation"], "Готово.")
        self.assertEqual(recorder.answer.raw, raw)
        self.assertNotIn("secret-key", str(recorder.details))
        self.assertEqual(c.job["_measurements"]["calls"]["llm.decisions"]["failed"], 1)

    def test_assembly_counts_distinct_lines_not_repetitions_within_one_line(self):
        from engine.audio_translation.reasoning import decisions

        for first, second, subtitle, voice in (
            ("ロ", "ーズさん!?", "ローズさんって、このローズさん？", None),
            ("A mardi,", "on s'appelle !", "-A\u0300 mardi, on s'appelle.", "A"),
            ("no,", "no.", "♪ NO, NO, NO ♪", None),
        ):
            c, _m = cycle(first, cue(subtitle, end=2.0))
            c.data["target"]["speaker_id"] = voice
            obs = {
                "source_id": "u2",
                "text": second,
                "speaker_id": None if voice else "B",
                "start_s": 1.0,
                "end_s": 2.0,
            }
            with patch.object(
                decisions,
                "request",
                side_effect=lambda q, *a: False if q["questions"][0]["name"] == "cut" else "same",
            ):
                self.assertEqual(c.advance()["status"], "waiting_phrase")
                row = c.advance(observation=obs, generation=1, audio_scope=(0.0, 2.0))
            self.assertEqual(row["source"]["source_ids"], ["u1", "u2"])

    def test_fresh_scene_accepts_overlapping_subtitle_but_not_past_dialogue(self):
        from tests.support_coordinator import event
        from tests.support_coordinator import setup as coordinator

        d, m, _ = coordinator()
        d.job = {"react_v5": {}}
        d.enabled = set()
        d.submit(event("id1", "Previous.", "s1", 0.0, 1.0), generation=1, audio_scope=(0.0, 1.0))
        d.submit(
            event("id2", "Hello.", "s2", 10.0, 11.0),
            generation=1,
            audio_scope=(0.0, 11.0),
            subtitles=[
                cue("Current.", start=9.8, end=11.0),
                dict(cue("Earlier.", lang="ru", start=8.0, end=9.0)),
            ],
            text_scope=(0.0, 11.0),
        )
        prompt = m.calls[-1]["system"]
        self.assertIn("Current.", prompt)
        self.assertNotIn("Previous.", prompt)
        self.assertNotIn("Earlier.", prompt)
        self.assertIn("участник B.", prompt)

    def test_history_uses_source_observations_before_assembly(self):
        from engine.audio_translation.translation.results import remember_source
        from tests.support_coordinator import event
        from tests.support_coordinator import setup as coordinator

        d, m, _ = coordinator()
        d.job = {"react_v5": {}}
        d.enabled = {"assemble"}
        known = {}
        m._chat = Mock(side_effect=[{"answer": "1"}, {"translation": "Я видел."}, {"translation": "Нет."}])
        for index, (text, speaker) in enumerate([("I saw", "s1"), ("it.", "s1"), ("No.", "s2")]):
            rows = d.submit(
                event(str(index), text, speaker, index, index + 1.0),
                generation=1,
                audio_scope=(0.0, index + 1.0),
                observations=list(known.values()),
            )
            for row in rows["ready"]:
                remember_source(known, row)
        prompt = m._chat.call_args.args[0]
        self.assertIn('A — "I saw"', prompt)
        self.assertIn('A — "it."', prompt)
        self.assertNotIn('"I saw it."', prompt)

    def test_voice_order_and_explicit_conflict_in_frozen_prompts(self):
        from engine.audio_translation.reasoning import decisions

        c, m = cycle("I saw")
        c.data["target"].update(start_s=2.0, end_s=3.0, voice_hint={"gender": "male", "score": 0.99})
        c.voice_labels = {"s": "B", "A": "A"}
        c.data["observations"] = [
            dict(
                cue("Yes.", start=i, end=i + 1),
                speaker_id=sid,
                voice_hint={"gender": "female", "score": 0.99},
            )
            for i, sid in enumerate(("s", "A"))
        ]
        with patch.object(decisions, "request", return_value=False) as ask:
            c.advance()
        prompt = ask.call_args.args[0]["input"]
        self.assertNotIn("Primary language", prompt)
        self.assertIn("A: unknown, B: female", prompt)
        self.assertIn("A — неизвестен, B — женский", m._chat.call_args.args[0])

    def test_history_limit_after_access_and_completion(self):
        from tests.support_coordinator import event
        from tests.support_coordinator import setup as coordinator

        d, m, _ = coordinator()
        d.job = {"react_v5": {}}
        d.enabled = set()
        known = []
        for index in range(12):
            row = event(str(index), f"Line {index}.", "s1", index, index + 1.0)
            unseen = event("after", "Future.", "s2", 16.0, 17.0)
            d.submit(row, generation=1, audio_scope=(0.0, index + 1.0), observations=[*known, unseen])
            self.assertIn("участник A.", m.calls[-1]["system"])
            known.append(row)
        other = event("other", "Ongoing.", "s3", 12.0, 15.0)
        d.submit(other, generation=1, audio_scope=(0.0, 15.0), observations=known)
        d.submit(
            event("target", "Target.", "s1", 13.0, 14.0),
            generation=1,
            audio_scope=(0.0, 15.0),
            observations=[*known, other],
        )
        prompt = m.calls[-1]["system"]
        self.assertIn("Line 0.", prompt)
        self.assertNotIn("Ongoing.", prompt)
        self.assertNotIn("Future.", prompt)

    def test_asr_confidence_is_independent_of_assembly_release(self):
        from engine.audio_translation.reasoning import decisions

        for joined in (True, False):
            c, m = cycle("I saw", cue("I see land.", end=2.0))
            m._chat.side_effect = [
                {"action": "keep", "original": "", "replacement": ""},
                {"translation": "Готово."},
            ]
            with patch.object(decisions, "request", side_effect=[True, "conflict"]):
                self.assertEqual(c.advance()["status"], "waiting_phrase")
                if joined:
                    obs = {
                        "source_id": "u2",
                        "text": "land.",
                        "speaker_id": "A",
                        "start_s": 1.0,
                        "end_s": 2.0,
                        "uncertain": True,
                    }
                    c.advance(observation=obs, generation=1, audio_scope=(0.0, 2.0))
                else:
                    c.advance(end_of_source=True)
            self.assertIn(
                "Распознавание сомнительно: " + ("да" if joined else "нет"), m._chat.call_args_list[0].args[1]
            )
