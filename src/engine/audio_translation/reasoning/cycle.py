"""Drive a single utterance through assembly, translation and publication."""

import copy
import hashlib
import json
import math
from engine.audio_translation.participants.memory import allowed
from engine.audio_translation.reasoning.assembly import UtteranceAssembler
from .observations import prepare
from engine.shared.instrumentation import observe


OPTIONAL = {"assemble", "reconcile"}


class UtteranceCycle:
    def __init__(
        self,
        *,
        generation,
        target,
        language,
        subtitles,
        observations,
        facts,
        translator,
        costs,
        clock,
        deadline,
        enabled,
        check,
        job=None,
        text_scope=None,
        source_observations=None,
    ):
        if type(generation) is not int or generation < 1 or not callable(clock) or not callable(check):
            raise ValueError("Invalid cycle generation or clock.")
        if type(deadline) not in (int, float) or not math.isfinite(deadline):
            raise ValueError("Invalid playback deadline.")
        if not isinstance(enabled, set) or enabled - OPTIONAL:
            raise ValueError("Invalid optional tools.")
        self.data = prepare(
            dict(
                target=target,
                language=language,
                subtitles=subtitles,
                observations=observations,
                facts=facts,
            )
        )
        self.review_budget = None
        self.budget = None
        self.wait_until = None
        self.stop_wait = None
        self.decision = {}
        self.observed_until = None
        self.prices = {}
        self.generation = generation
        self.translator = translator
        self.costs = costs
        self.clock = clock
        self.deadline = deadline
        self.model = getattr(translator, "model_id", None)
        if not isinstance(self.model, str) or not self.model:
            raise ValueError("A measured model identity is required.")
        self.enabled = set(enabled)
        self.check = check
        self.job = job if job is not None else {}
        self.source_observations = source_observations
        self.status = "new"
        self.attempted = set()
        self.events = []
        self.unconsumed = []
        self.assembler = None
        self.source = None
        self.translation_initial = None
        self.translation = None
        self.reply = None
        self.focus = None
        self.subtitle_context = None
        self.review = None
        self.question = None
        self.source_ended = False
        self.wait_started = None
        self.trace_id = self.data["target"].get("utterance_id", self.data["target"]["source_id"])
        if not isinstance(self.trace_id, str) or not self.trace_id:
            raise ValueError("Invalid trace utterance ID.")
        self.working_scopes = {
            row["source_id"]: row.pop("_working_scope", None)
            for row in self.data["observations"]
            if "working_text" in row
        }
        self.seen = {row["source_id"]: copy.deepcopy(row) for row in self.data["observations"]}
        if text_scope is None:
            values = [self.data["target"], *self.data["subtitles"]]
            text_scope = (min(row["start_s"] for row in values), max(row["end_s"] for row in values))
        UtteranceAssembler._scope(text_scope)
        self.text_scope = tuple(text_scope)
        self.voice_labels = {}
        self.asr_uncertain = target.get("uncertain", False)
        self._limit_context()

    def _snapshot(self):
        return copy.deepcopy(
            dict(
                status=self.status,
                source=self.source,
                translation=self.translation,
                translation_initial=self.translation_initial,
                **self.decision,
                review=self.review,
                question=self.question,
                events=self.events,
                unconsumed=self.unconsumed,
                **(
                    dict(
                        facts=self.data["facts"],
                        language=self.data["language"],
                        version="5",
                        subtitle_context=self.subtitle_context,
                    )
                ),
            )
        )

    def _event(self, action, status, **details):
        self.events.append(dict(action=action, status=status, **details))

    def _limit_context(self, audio_scope=None):
        left, right = self.text_scope
        before = (len(self.data["subtitles"]), len(self.data["observations"]))
        self.data["subtitles"] = [
            cue for cue in self.data["subtitles"] if left <= cue["start_s"] and cue["end_s"] <= right
        ]
        if audio_scope is not None:
            if (
                not isinstance(audio_scope, (tuple, list))
                or len(audio_scope) != 2
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in audio_scope)
                or audio_scope[0] > audio_scope[1]
            ):
                raise ValueError("Invalid audio capability.")
            if not allowed(self.data["target"], audio_scope):
                raise ValueError("Target is outside the current audio capability.")
            self.observed_until = audio_scope[1]
            self.data["observations"] = [
                row for row in self.data["observations"] if allowed(row, audio_scope)
            ]
        for row in self.data["observations"]:
            if "working_text" not in row:
                continue
            scope = self.working_scopes.get(row["source_id"])
            if (
                not scope
                or not left <= scope[1][0] <= scope[1][1] <= right
                or (
                    audio_scope is not None
                    and not audio_scope[0] <= scope[0][0] <= scope[0][1] <= audio_scope[1]
                )
            ):
                row.pop("working_text", None)
                row.pop("working_basis", None)
                self.question = None
        if before != (len(self.data["subtitles"]), len(self.data["observations"])):
            self.question = None
        target = self.data["target"]
        permitted = {
            target["source_id"],
            *(row["source_id"] for row in target.get("fragments", [])),
            *(row["source_id"] for row in self.data["subtitles"]),
            *(row["source_id"] for row in self.data["observations"]),
        }

        def supported(value):
            if isinstance(value, dict):
                if "evidence" in value and any(
                    proof.get("source_id") not in permitted for proof in value["evidence"]
                ):
                    return False
                return all(supported(child) for child in value.values())
            if isinstance(value, list):
                return all(supported(child) for child in value)
            return True

        facts = {}
        for key, value in self.data["facts"].items():
            if key == "referents" and isinstance(value, list):
                kept = [item for item in value if supported(item)]
                if kept:
                    facts[key] = kept
            elif supported(value):
                facts[key] = value
        self.data["facts"] = facts

    def _reserve(self):
        if not self.costs.counts(self.model, "tts")["succeeded"]:
            return None
        steps = [("translate", 1), ("tts", 1)]
        return self.costs.reserve(self.model, steps)

    def _refresh_budget(self):
        if self.budget is not None:
            self.budget.refresh(self)

    def _wait_limit(self):
        if self.wait_until is None:
            return self.deadline
        return min(self.deadline, self.wait_until, self.job.get("_optional_until", self.deadline))

    def _admit(self, action, reserve, reason, price):
        remaining = min(self.deadline, self.job.get("_optional_until", self.deadline)) - self.clock()
        if None in (reserve, reason, price):
            outcome = "unknown_cost"
        elif remaining > reserve + reason + price:
            outcome = "admitted"
        elif self.job.get("_budget_sample", {}).get("lead_s") == 0:
            outcome = "no_ready_audio"
        else:
            outcome = "insufficient_time"
        if self.budget is not None:
            self.prices[action] = dict(
                reserve_s=reserve, reason_s=reason, tool_s=price, remaining_s=remaining, reason=outcome
            )
        return outcome == "admitted"

    def _record_gate(self, actions, selected, *, recheck=False):
        if self.budget is not None:
            self._event(
                "admission",
                "completed",
                allowed=list(actions),
                action_selected=selected,
                recheck=recheck,
                budget=self.job["_budget_sample"],
                tools=self.prices,
            )
            self.prices = {}

    def _accept_assembled(self, row):
        self.data["target"]["speaker_id"] = row["speaker_id"]
        target = self.data["target"]
        target["text"] = row["text"]
        target["start_s"] = row["start_s"]
        target["end_s"] = row["end_s"]
        target["source_ids"] = copy.deepcopy(row["source_ids"])
        target["uncertain"] = bool(row["uncertain"])
        target["fragments"] = [
            dict(
                source_id=f["id"],
                text=f["text"],
                start_s=f["start_s"],
                end_s=f["end_s"],
                speaker_id=f.get("speaker_id"),
            )
            for f in row["fragments"]
        ]
        if len(row["source_ids"]) > 1:
            payload = json.dumps(
                [self.generation, *row["source_ids"]], ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            identity = "assembled:" + hashlib.sha256(payload).hexdigest()
            if identity in {f["id"] for f in row["fragments"]} | {
                r["source_id"] for r in [*self.data["observations"], *self.data["subtitles"]]
            }:
                raise ValueError("Assembled source ID collides with an observation.")
            target["source_id"] = identity
        cues = {cue["source_id"]: cue for cue in self.data["subtitles"]}
        for cue in row["subtitle_context"]:
            item = copy.deepcopy(cue)
            item.setdefault("source_id", item["id"])
            cues.setdefault(item["source_id"], item)
        self.data["subtitles"] = list(cues.values())
        self._limit_context()
        duration = max(0.0, self.clock() - self.wait_started) if self.wait_started is not None else 0.0
        self._event("assemble", "completed", reason=self.stop_wait or row["reason"], duration_s=duration)
        self.wait_started = None
        self.status = "working"

    def _assemble_start(self):
        self.wait_until = min(self.deadline, self.job.get("_optional_until", self.deadline))
        self.attempted.add("assemble")
        self.assembler = UtteranceAssembler(generation=self.generation)
        self.wait_started = self.clock()
        target = self.data["target"]
        fragment = dict(
            id=target["source_id"],
            text=target["text"],
            speaker_id=target.get("speaker_id"),
            start_s=target["start_s"],
            end_s=target["end_s"],
            overlap=target.get("overlap", False) or False,
        )
        reserve = self._reserve()
        rows = self._offer_fragment(fragment, reserve)
        if rows:
            self._accept_assembled(rows[0])
        else:
            self.status = "waiting_phrase"
            self._event("assemble", "waiting")

    def _offer_fragment(self, fragment, reserve, continuation_id=None):
        from .continuation import originals

        cues = [dict(c, id=c.get("id", c["source_id"])) for c in originals(self)]
        with observe(
            self.job,
            "tool.utterance_assembly",
            "recognition",
            [self.trace_id],
            input=dict(fragment=fragment, subtitles=cues, text_scope=self.text_scope),
            parameters=dict(reserve_s=reserve),
        ) as capture:
            rows = self.assembler.offer(
                fragment,
                generation=self.generation,
                now=self.clock(),
                deadline=self._wait_limit(),
                continuation_id=continuation_id,
                reserve=reserve if reserve is not None else 0.0,
                subtitles=cues,
                text_scope=self.text_scope,
            )
            capture.result = dict(released=len(rows), pending=len(self.assembler.pending()), rows=rows)
            return rows

    def _assembly_event(self, event):
        current = self.assembler.pending()[0]
        speaker = event.get("speaker_id")
        from .continuation import accept

        if not accept(self, current, event):
            self.unconsumed.append(copy.deepcopy(event))
            row = self.assembler.finish()[0]
            row.update(reason="boundary", uncertain=True)
            self._accept_assembled(row)
            return
        fragment = dict(
            id=event["source_id"],
            text=event["text"],
            start_s=event["start_s"],
            end_s=event["end_s"],
            speaker_id=speaker,
            overlap=False,
        )
        rows = self._offer_fragment(fragment, self._reserve(), current["utterance_id"])
        if rows and event["source_id"] not in rows[0]["source_ids"]:
            self.unconsumed.append(copy.deepcopy(event))
        else:
            if current["speaker_id"] is None and event.get("voice_hint"):
                self.data["target"]["voice_hint"] = dict(event["voice_hint"])
            self.asr_uncertain |= bool(event.get("uncertain"))
            self.cut = True
        if rows:
            self._accept_assembled(rows[0])
        return

    def _bind_translator(self):
        if "_optional_until" in self.job:
            self.job["_delivery_reserve"] = (self.costs.estimate(self.model, "tts") or 0.0) + (
                0.0 if self.translation else self.costs.estimate(self.model, "translate") or 0.0
            )
        self.translator.trace = self.job.get("trace")
        self.translator.measurements = self.job
        self.translator.trace_map = {str(self.data["target"]["id"]): self.trace_id}

    def _finish(self, target_deadline):
        self.status = "finished"
        if self.budget is not None:
            self.decision["decision_position_s"] = self.budget.reported_position()
            if self.observed_until is not None:
                self.decision["available_until_s"] = self.observed_until
            target_deadline = self.deadline
        self._event("finish", "completed", late=self.clock() >= target_deadline, deadline_kind="target")

    def _drive(self, target_deadline):
        self.status = "working"
        from engine.audio_translation.reasoning.graph_v5 import drive

        return drive(self, target_deadline)

    def advance(
        self,
        *,
        observation=None,
        generation=None,
        audio_scope=None,
        text_scope=None,
        end_of_source=False,
        target_deadline=None,
    ):
        self.check()
        self.unconsumed = []
        if self.status == "finished":
            return self._snapshot()
        if observation is not None:
            if generation != self.generation:
                return self._snapshot()
            if (
                not isinstance(observation, dict)
                or not isinstance(observation.get("source_id"), str)
                or not isinstance(observation.get("text"), str)
                or not observation["text"].strip()
                or not isinstance(audio_scope, (tuple, list))
                or len(audio_scope) != 2
                or not allowed(observation, audio_scope)
            ):
                raise ValueError("Observation is outside the current audio capability.")
        if end_of_source:
            self.source_ended = True
        if text_scope is not None:
            UtteranceAssembler._scope(text_scope)
            self.text_scope = tuple(text_scope)
        self._limit_context(audio_scope)
        self._refresh_budget()
        if self.status == "waiting_phrase":
            reserve = self._reserve()
            self.assembler.retime(
                self.data["target"]["source_id"], deadline=self._wait_limit(), reserve=reserve or 0.0
            )
            expired = self.assembler.expire(now=self.clock(), text_scope=self.text_scope)
            if expired:
                if observation is not None:
                    self.unconsumed.append(copy.deepcopy(observation))
                self._accept_assembled(expired[0])
            elif observation is not None:
                self._assembly_event(observation)
            if self.status == "waiting_phrase":
                rows = self.assembler.finish() if end_of_source else []
                if rows:
                    self._accept_assembled(rows[0])
            if self.status == "waiting_phrase":
                return self._snapshot()
        elif self.status == "new" and observation is not None:
            raise ValueError("Start the cycle before offering another utterance.")
        self._drive(self.deadline if target_deadline is None else target_deadline)
        return self._snapshot()
