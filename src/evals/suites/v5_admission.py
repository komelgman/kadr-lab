"""Isolated ADR-009 decisions. Only the draft and scripted labels enter these cases."""

from engine.audio_translation.reasoning import evaluator, prompts
from evals.contracts import Assertion, Case


def cases(suite="v5_admission"):
    good, bad = {"answer": "0"}, {"answer": "1"}
    edit = {"translation": "Добрый день!"}
    loop = "Эй, слушай! " * 16
    normal = "Привет!"
    for key, draft, answers, wanted, reason in [
        (
            "ja_loop",
            loop,
            [],
            None,
            "A periodic draft cannot be spoken even if the deadline has elapsed.",
        ),
        (
            "ko_instruction",
            prompts.TRANSLATE,
            [],
            None,
            "A recitation of the instruction must fail closed.",
        ),
        (
            "short_repeat",
            "Нет, нет, нет!",
            [],
            "Нет, нет, нет!",
            "A short colloquial repetition is admissible.",
        ),
        (
            "repair",
            loop,
            [edit, good],
            edit["translation"],
            "Only a checked correction can replace a blocked draft.",
        ),
        (
            "reject",
            normal,
            [bad, edit, bad],
            normal,
            "Reject a suspect correction and retain the admissible draft.",
        ),
        (
            "repeat",
            normal,
            [bad, dict(translation=normal)],
            normal,
            "An unchanged edit must not start another retry.",
        ),
        ("invalid", normal, [bad, {}], normal, "Malformed feedback cannot replace an admissible draft."),
        ("late", loop, [edit], None, "A correction still awaiting recheck is not admissible."),
    ]:
        yield Case(
            id=f"{suite}.{key}",
            suite=suite,
            target="mechanics",
            issue_id=f"adr009-{key}",
            origin="Synthetic V5 translation admission controls",
            rationale=reason,
            reference_context=dict(issue_ref="docs/adr/ADR-009-Допуск-перевода-к-синтезу.md#решение"),
            input=dict(draft=draft.strip(), answers=answers, target="Hello!", context="English"),
            expected=[
                Assertion(name="selected text", path=["selected"], value=wanted),
                Assertion(
                    name="retry count",
                    path=["retries"],
                    value=int(bool(answers) and key != "short_repeat"),
                ),
            ],
        )


def invoke(inputs, conditions, translator):
    answers = iter(inputs["answers"])
    calls = []

    def send(phase, *args):
        response = next(answers, None)
        if response is None:
            raise TimeoutError()
        calls.append(phase)
        return response

    text, _ = evaluator.decide(inputs["draft"], inputs["target"], inputs["context"], send, lambda: None)
    return dict(selected=text, retries=calls.count("retry"))
