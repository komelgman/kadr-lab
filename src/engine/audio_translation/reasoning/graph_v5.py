"""One utterance per graph invocation. The coordinator alone resumes an open phrase."""

import json
from http.client import HTTPException

from engine.shared.instrumentation import observe

from . import continuation, decisions, evaluator, prompts, scene, speech_edit
from .assembly import _terminal

NODES = (
    "reason_cut",
    "assemble",
    "observe",
    "reason_check",
    "reconcile",
    "translate",
    "evaluator_optimizer",
    "finish",
)


def connect(builder, start, end):
    builder.add_edge(start, "reason_cut")
    builder.add_conditional_edges(
        "reason_cut", lambda s: s["route"], {"assemble": "assemble", "check": "reason_check"}
    )
    builder.add_edge("assemble", "observe")
    builder.add_conditional_edges(
        "observe", lambda s: s["route"], {"suspend": end, "check": "reason_check"}
    )
    builder.add_conditional_edges(
        "reason_check", lambda s: s["route"], {"reconcile": "reconcile", "translate": "translate"}
    )
    builder.add_edge("reconcile", "translate")
    builder.add_edge("translate", "evaluator_optimizer")
    builder.add_edge("evaluator_optimizer", "finish")
    builder.add_edge("finish", end)


def _admit(c, tool, *, reason=False):
    c._refresh_budget()
    c._bind_translator()
    provider = c.job["react_v5"].get("reason_mode", "local")
    price = c.costs.estimate(c.model, "reconcile") if tool == "reconcile" else 0.0
    model = decisions.MODEL if provider == "decisions" else c.model
    estimate = c.costs.estimate(model, "reason") if reason else 0.0
    # No cloud warm-up. Bound the first request by the optional time remaining.
    if provider == "decisions" and estimate is None:
        estimate = 0.0
    ok = c._admit(tool, c._reserve(), estimate, price)
    c._record_gate(
        [tool, "translate"] if ok else ["translate"], tool if ok else "translate", recheck=not reason
    )
    return ok


def _ask(c, question, context, tool):
    if not _admit(c, tool, reason=True):
        c._event("reason", "skipped", reason="budget", action_selected="translate")
        return None
    provider = c.job["react_v5"].get("reason_mode", "local")
    model = decisions.MODEL if provider == "decisions" else c.model
    deadline = min(c.deadline, c.job.get("_optional_until", c.deadline)) - c._reserve()
    started = c.clock()
    if deadline <= started:
        return None
    c.check()
    try:
        with observe(
            c.job,
            "tool.reason",
            "translation",
            [c.trace_id],
            parameters={"model": model, "query": question["name"]},
        ) as capture:
            with c.costs.measure(model, "reason", clock=c.clock):
                value = decisions.decide(
                    c.translator,
                    provider,
                    question,
                    context.local_reason if provider == "local" else context.reason,
                    deadline - started,
                    c.check,
                )
            c.check()
            capture.result = {"answer": value}
    except InterruptedError:
        raise
    except (OSError, HTTPException, RuntimeError, ValueError) as error:
        c.check()
        c._event(
            "reason",
            "failed",
            reason="timeout" if isinstance(error, TimeoutError) else "provider_error",
            error=type(error).__name__,
            query=question["name"],
            duration_s=max(0.0, c.clock() - started),
            action_selected="translate",
        )
        return None
    if c.clock() >= deadline:
        _admit(c, tool)
        c._event("reason", "skipped", reason="late", action_selected="translate")
        return None
    selected = tool if value in (True, "noise", "conflict") else "translate"
    c._event(
        "reason",
        "completed",
        query=question["name"],
        action_selected=selected,
        duration_s=max(0.0, c.clock() - started),
    )
    return value


def _cut(c):
    target = c.data["target"]
    if (
        "assemble" not in c.enabled
        or "assemble" in c.attempted
        or c.source_ended
        or target.get("overlap")
        or _terminal(target["text"])
    ):
        return False
    mixed = continuation.possible(c)
    c.cut = bool(
        target.get("speaker_id")
        and _ask(c, prompts.CUT, scene.build(c.data, c.voice_labels, cut=True), "assemble")
    )
    return (c.cut or mixed) and _admit(c, "assemble")


def _check(c, ctx):
    text = c.data["target"]["text"]
    if "reconcile" not in c.enabled or not ctx.captions:
        return False
    if speech_edit.words(text) == speech_edit.words(ctx.original):
        return False
    if _ask(c, prompts.CHECK, ctx, "reconcile") not in ("conflict", "noise"):
        return False
    norm = speech_edit.normalize(text)
    if not norm or norm in speech_edit.normalize(ctx.original) or not ctx.original:
        c._event("reconcile", "skipped", reason="no_original_conflict")
        return False
    return _admit(c, "reconcile")


def edit(translator, context, text, uncertain, original):
    data = context + "\nРаспознавание сомнительно: " + ("да" if uncertain else "нет")
    data += "\nТекущая реплика ASR: " + json.dumps(text, ensure_ascii=False)
    translator.trace_kind = "llm.v5_reconcile"
    answer = translator._chat(prompts.RECONCILE, data, prompts.EDIT_SCHEMA)
    return speech_edit.apply(text, answer, original)


def _reconcile(c, ctx):
    started = c.clock()
    try:
        with observe(
            c.job, "tool.reconcile", "translation", [c.trace_id], parameters={"model": c.model}
        ) as capture:
            with c.costs.measure(c.model, "reconcile", clock=c.clock):
                changed, why = edit(
                    c.translator, ctx.context, c.source["text"], c.asr_uncertain, ctx.original
                )
            c.check()
            if c.clock() >= min(c.deadline, c.job.get("_optional_until", c.deadline)) - c._reserve():
                raise TimeoutError("Late edit")
            if changed != c.source["text"]:
                c.source.update(text=changed, status="reconciled", basis=why)
                c.data["facts"].clear()
            capture.result = {"reason": why}
        c._event("reconcile", "completed", reason=why, duration_s=max(0.0, c.clock() - started))
    except InterruptedError:
        raise
    except (OSError, HTTPException, ValueError) as error:
        c.check()
        c._event(
            "reconcile", "failed", error=type(error).__name__, duration_s=max(0.0, c.clock() - started)
        )


def translate(translator, context, text):
    translator.trace_kind = "llm.v5_translation"
    answer = translator._chat(prompts.TRANSLATE + context, text, prompts.TRANSLATION_SCHEMA)
    return speech_edit.Translation.model_validate(answer).translation


def _translate(c, ctx):
    c._refresh_budget()
    c._bind_translator()
    c.check()
    started = c.clock()
    with observe(
        c.job, "tool.translate", "translation", [c.trace_id], parameters={"model": c.model}
    ) as capture:
        with c.costs.measure(c.model, "translate", clock=c.clock):
            c.translation_initial = translate(c.translator, ctx.context, c.source["text"])
            c.translation = c.translation_initial
        capture.result = {"status": "translated", "text": c.translation}
    if c.data["subtitles"]:
        t = c.data["target"]
        options = c.job.get("subtitle_options", {})
        cues = [
            dict(v, overlap_s=round(min(t["end_s"], v["end_s"]) - max(t["start_s"], v["start_s"]), 6))
            for v in ctx.captions.values()
        ]
        total = len(c.data["subtitles"])
        c.subtitle_context = {
            "mode": options.get("mode"),
            "access": options.get("access"),
            "cues": cues,
            "provided": len(cues),
            "available": total,
            "omitted": total - len(cues),
        }
    direct = not any(
        e["action"] in ("reason", "assemble", "reconcile") and e["status"] != "skipped" for e in c.events
    )
    c._event(
        "translate",
        "completed",
        duration_s=max(0.0, c.clock() - started),
        direct=direct,
        voice_supplied=ctx.voices,
        dialogue_supplied=ctx.history,
        facts_supplied=False,
        subtitle_languages=list(ctx.captions),
    )
    c.status = "translated"


def drive(cycle, deadline):
    from engine.audio_translation.workflows import execute

    ctx = None

    def check():
        nonlocal ctx
        ctx = scene.build(cycle.data, cycle.voice_labels)
        target = cycle.data["target"]
        cycle.source = {
            "original_text": target["text"],
            "text": target["text"],
            "uncertain": target.get("uncertain", False),
            "basis": "ASR",
            "source_ids": list(target.get("source_ids", [target["source_id"]])),
            "status": "unchanged",
        }
        return {"route": "reconcile" if _check(cycle, ctx) else "translate"}

    steps = {
        "reason_cut": lambda: {"route": "assemble" if _cut(cycle) else "check"},
        "assemble": cycle._assemble_start,
        "observe": lambda: {"route": "suspend" if cycle.status == "waiting_phrase" else "check"},
        "reason_check": check,
        "reconcile": lambda: _reconcile(cycle, ctx),
        "translate": lambda: _translate(cycle, ctx),
        "evaluator_optimizer": lambda: evaluator.evaluate(cycle, ctx.context),
        "finish": lambda: cycle._finish(deadline),
    }
    execute("react_v5", cycle.job, cycle.check, steps, selection=(cycle.trace_id,))
