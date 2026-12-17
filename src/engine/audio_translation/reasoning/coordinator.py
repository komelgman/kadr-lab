"""Coordinate independent utterances across a continuous scene."""

import copy
from numbers import Real
from engine.audio_translation.participants.memory import allowed
from engine.audio_translation.reasoning.cycle import UtteranceCycle
from engine.audio_translation.reasoning import v5

# A conservative dialogue-memory reset, not a visual shot detector.
CONTEXT_GAP_S = 8.0


class UtteranceCoordinator:
    def __init__(self, *, generation, translator, costs, clock, deadline_for, enabled, check, job=None):
        if type(generation) is not int or generation < 1 or not callable(deadline_for):
            raise ValueError("Invalid coordinator.")
        self.generation = generation
        self.translator = translator
        self.costs = costs
        self.clock = clock
        self.deadline_for = deadline_for
        self.enabled = set(enabled)
        self.check = check
        self.job = job if job is not None else {}
        self.entries = []
        self.seen = {}
        self.ready = []
        self.counter = 0
        self.closed = False
        self.watermark = None
        from .evaluator import ReviewBudget
        self.review_budget=ReviewBudget()
        self.budget = None
        self.voice_labels = {}
        self.scene_id = None
        self.scene_start = None
        self.scene_end = None
        self.scene_sources = {}

    def _enter_scene(self, event, audio_scope, text_scope):
        label = event.get("scene_id")
        if label is not None and (type(label) not in (str, int) or label == ""):
            raise ValueError("Invalid scene identity.")
        gap = self.scene_end is not None and event["start_s"] - self.scene_end >= CONTEXT_GAP_S
        changed = label is not None and self.scene_id is not None and label != self.scene_id
        reason = None
        if changed or gap:
            reason = "scene_change" if changed else "dialogue_gap"
            # Release waiting cycles before the new voice can answer an old question.
            self._tick(audio_scope, text_scope, end_of_source=True)
            self.scene_start = event["start_s"]
            self.scene_end = None
            self.scene_sources = {}
        if label is not None or reason:
            self.scene_id = label
        self.scene_end = max(self.scene_end or 0.0, event["end_s"])
        return reason

    def _result(self):
        result = dict(ready=copy.deepcopy(self.ready), pending=len(self.entries))
        self.ready.clear()
        return result

    def _collect(self, entry, result, audio_scope, text_scope):
        cycle = entry["cycle"]
        if result["status"] == "finished" and entry in self.entries:
            value = copy.deepcopy(result)
            value["target"] = copy.deepcopy(cycle.data["target"])
            if (
                cycle.source
                and cycle.source.get("status") == "reconciled"
                and cycle.source.get("text") != value["target"]["text"]
            ):
                value["working_scope"] = (tuple(audio_scope), cycle.text_scope)
            self.ready.append(value)
            self.entries.remove(entry)

    def _tick(self, audio_scope, text_scope, *, end_of_source=False):
        for entry in list(self.entries):
            if entry not in self.entries:
                continue
            cycle = entry["cycle"]
            cycle.deadline = self.deadline_for(cycle.data["target"]["start_s"])
            result = cycle.advance(
                audio_scope=audio_scope, text_scope=text_scope, end_of_source=end_of_source
            )
            self._collect(entry, result, audio_scope, text_scope)

    def submit(
        self,
        event,
        *,
        generation,
        audio_scope,
        text_scope=None,
        language="en",
        subtitles=(),
        observations=(),
        facts=None,
        defer_start=False,
    ):
        self.check()
        if defer_start and (
            generation != self.generation
            or "react_v5" not in self.job
            or self.entries
            or event["source_id"] in self.seen
        ):
            raise ValueError("Only a fresh V5 cycle can be dispatched.")
        if generation != self.generation:
            return self._result()
        if self.closed:
            raise ValueError("Source already ended.")
        # Recognizers may return NumPy real scalars. Normalize them before the
        # strict capability check; booleans, non-finite values and out-of-scope
        # timestamps remain invalid.
        if isinstance(event, dict):
            event = dict(event)
            for key in ("start_s", "end_s"):
                value = event.get(key)
                if isinstance(value, Real) and not isinstance(value, bool):
                    try:
                        event[key] = float(value)
                    except OverflowError:
                        event[key] = float("inf")
        if (
            not isinstance(event, dict)
            or not isinstance(event.get("source_id"), str)
            or not event["source_id"]
            or not isinstance(event.get("text"), str)
            or not event["text"].strip()
            or not isinstance(audio_scope, (tuple, list))
            or len(audio_scope) != 2
            or not allowed(event, audio_scope)
        ):
            raise ValueError("Source event is outside the audio capability.")
        previous = self.seen.get(event["source_id"])
        if previous is not None:
            if previous != event:
                raise ValueError("Source event identity changed.")
            self._tick(audio_scope, text_scope)
            return self._result()
        if self.watermark is not None and event["start_s"] < self.watermark:
            raise ValueError("Out-of-order source event.")
        if self.budget is not None:
            self.budget.submitting(event["start_s"])
        boundary = self._enter_scene(event, audio_scope, text_scope)

        def visible(row):
            return (self.scene_start is None or row["start_s"] >= self.scene_start) and (
                self.scene_id is None or row.get("scene_id") in (None, self.scene_id)
            )

        observations = [r for r in observations if visible(r)]
        # A synchronous cue may start just before speech, even after a dialogue gap.
        # _limit_context still enforces the complete permitted text interval.
        subtitles = [
            r
            for r in subtitles
            if visible(r)
            or (
                r.get("scene_id") in (None, self.scene_id)
                and r["start_s"] < event["end_s"]
                and r["end_s"] > event["start_s"]
            )
        ]

        # History follows available ASR observations, not translation completion.
        # An assembled result must not duplicate its component fragments.
        def completed(row):
            return allowed(row, audio_scope) and row["end_s"] <= event["start_s"] and visible(row)

        recent = {
            row["source_id"]: row
            for row in observations
            if completed(row) and not row["source_id"].startswith("assembled:")
        }
        count = 0
        for sid, row in reversed(self.scene_sources.items()):
            if not completed(row):
                continue
            recent[sid] = row
            count += 1
            if count == v5.MEMORY_ROWS:
                break
        observations, inherited = v5.scene_context(event, list(recent.values()), language)
        for row in [*observations, event]:
            voice = row.get("speaker_id")
            if voice and not row.get("overlap") and voice not in self.voice_labels:
                self.voice_labels[voice] = v5.voice_label(len(self.voice_labels))
        facts = {**inherited, **(facts or {})}
        if facts and (self.scene_start is not None or self.scene_id is not None):
            ids = {event["source_id"], *(r["source_id"] for r in observations + subtitles)}

            def valid(item):
                if isinstance(item, dict):
                    return all(p.get("source_id") in ids for p in item.get("evidence", [])) and all(
                        valid(v) for v in item.values()
                    )
                return not isinstance(item, list) or all(valid(v) for v in item)

            facts = {k: v for k, v in facts.items() if valid(v)}
        self.seen[event["source_id"]] = copy.deepcopy(event)
        self.scene_sources[event["source_id"]] = self.seen[event["source_id"]]
        self.watermark = event["start_s"]
        self._tick(audio_scope, text_scope)
        pending = [entry for entry in self.entries if entry["cycle"].status == "waiting_phrase"]
        consumed = False
        for entry in list(pending):
            if entry not in self.entries:
                continue
            if consumed:
                continue
            cycle = entry["cycle"]
            seen = {c["source_id"] for c in cycle.data["subtitles"]}
            cycle.data["subtitles"].extend(
                copy.deepcopy(c) for c in subtitles if c["source_id"] not in seen
            )
            old = cycle.data["target"]
            cycle.deadline = self.deadline_for(old["start_s"])
            result = cycle.advance(
                observation=event, generation=generation, audio_scope=audio_scope, text_scope=text_scope
            )
            if not result["unconsumed"]:
                consumed = True
            self._collect(entry, result, audio_scope, text_scope)
        if not consumed:
            self.counter += 1
            target = dict(
                id=self.counter,
                source_id=event["source_id"],
                text=event["text"],
                speaker_id=event.get("speaker_id"),
                start_s=event["start_s"],
                end_s=event["end_s"],
                confirmed=bool(event.get("confirmed", False)),
                uncertain=bool(event.get("uncertain", False) or event.get("overlap", False)),
                overlap=bool(event.get("overlap", False)),
                source_ids=[event["source_id"]],
                utterance_id=event["source_id"],
            )
            if event.get("complete") is True:
                target["complete"] = True
            if event.get("voice_hint") and not target["overlap"]:
                target["voice_hint"] = dict(event["voice_hint"])
            cycle = UtteranceCycle(
                generation=generation,
                target=target,
                language=language,
                subtitles=list(subtitles),
                observations=list(observations),
                facts=facts or {},
                translator=self.translator,
                costs=self.costs,
                clock=self.clock,
                deadline=self.deadline_for(target["start_s"]),
                enabled=self.enabled,
                check=self.check,
                job=dict(self.job),
                text_scope=text_scope,
                source_observations=self.scene_sources,
            )
            cycle.budget = self.budget
            if self.budget is not None:
                cycle.review_budget=self.review_budget
            cycle.voice_labels = self.voice_labels
            if boundary:
                cycle._event("scene_boundary", "completed", reason=boundary)
            if defer_start:
                return cycle
            entry = dict(cycle=cycle)
            self.entries.append(entry)
            # A complete ASR observation is independent of its translation.
            result = cycle.advance(audio_scope=audio_scope, text_scope=text_scope)
            self._collect(entry, result, audio_scope, text_scope)
        return self._result()

    def collect_start(self, cycle, result, audio_scope, text_scope):
        self.check()
        if cycle.generation != self.generation or self.closed:
            raise InterruptedError()
        entry = dict(cycle=cycle)
        self.entries.append(entry)
        self._collect(entry, result, audio_scope, text_scope)
        return self._result()

    def end_batch(self, *, generation, audio_scope, text_scope, pressure):
        # Only the consumer knows that all observations up to this point
        # have been offered. A future scene cannot resolve the old one.
        self.check()
        if generation != self.generation or self.closed:
            return self._result()
        gap = self.scene_end is not None and audio_scope[1] - self.scene_end >= CONTEXT_GAP_S
        if gap or pressure:
            for entry in self.entries:
                entry["cycle"].stop_wait = "dialogue_gap" if gap else "memory_pressure"
            self._tick(audio_scope, text_scope, end_of_source=True)
        return self._result()

    def tick(self, *, generation, audio_scope, text_scope=None):
        self.check()
        if generation == self.generation and not self.closed:
            self._tick(audio_scope, text_scope)
        return self._result()

    def finish(self, *, generation, audio_scope, text_scope=None):
        self.check()
        if generation == self.generation and not self.closed:
            self._tick(audio_scope, text_scope, end_of_source=True)
            self.closed = True
        return self._result()

    def cancel(self):
        for entry in self.entries:
            if entry["cycle"].assembler is not None:
                entry["cycle"].assembler.cancel()
        self.entries.clear()
        self.ready.clear()
        self.seen.clear()
        self.scene_sources.clear()
        self.closed = True
        self.watermark = None
