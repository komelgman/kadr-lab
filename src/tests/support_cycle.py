"""A real per-utterance Reason cycle must not block other utterances."""

import copy


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Model:
    model_id = "controlled-model"

    def __init__(self, actions=(), clock=None, reason_time=0.0):
        self.actions = list(actions)
        self.calls = []
        self.trace_kind = ""
        self.clock = clock
        self.reason_time = reason_time

    def check(self):
        pass

    def evaluator_chat(self,phase,system,payload,schema,limit,check):
        check()
        return {"answer":"0"}

    def _chat(self, system, data, schema):
        self.calls.append(
            dict(
                kind=self.trace_kind,
                data=copy.deepcopy(data),
                **({"system": system} if isinstance(data, str) else {}),
            )
        )
        if isinstance(data, str):
            if self.trace_kind == "llm.v5_translation":
                return dict(translation="Переведено.")
            if self.trace_kind == "llm.v5_reason":
                if "answer" in schema["properties"]:
                    return dict(
                        answer="1" if self.actions and self.actions.pop(0) == "assemble" else "0"
                    )
            if self.trace_kind == "llm.v5_reconcile":
                return dict(action="keep", original="", replacement="")
        raise AssertionError(self.trace_kind)


def target(text="I am ready.", speaker="A"):
    return dict(
        id=1,
        source_id="u1",
        text=text,
        start_s=0.0,
        end_s=1.0,
        speaker_id=speaker,
        confirmed=True,
        uncertain=False,
        source_ids=["u1"],
    )


def setup(actions=(), *, enabled=(), text="I am ready.", deadline=30.0, reason_time=0.0, warm=True):
    from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
    from engine.audio_translation.reasoning.cycle import UtteranceCycle

    clock = Clock()
    model = Model(actions, clock, reason_time)
    costs = AdaptiveCosts()
    if warm:
        for operation in (
            "reason",
            "reconcile",
            "translate",
            "tts",
        ):
            costs.record(model.model_id, operation, 1.0)
    cycle = UtteranceCycle(
        generation=1,
        target=target(text),
        language="en",
        subtitles=[],
        observations=[],
        facts={},
        translator=model,
        costs=costs,
        clock=clock,
        deadline=deadline,
        enabled=set(enabled),
        check=lambda: None,
    )
    return cycle, model, clock
