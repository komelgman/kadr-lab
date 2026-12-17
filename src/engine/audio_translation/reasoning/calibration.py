"""Measure tool costs before the playback clock starts; keep samples per model."""

import time
from http.client import HTTPException
from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
from engine.shared.instrumentation import observe


def reason_probe(costs, model, probe, reason):
    """Recheck a slow cold probe once. This threshold never limits playback."""
    cold_probe_seconds = 3.0
    if costs.estimate(model, "reason") is not None:
        return False
    probe("reason_startup", reason)
    first = costs.estimate(model, "reason_startup")
    if first is None:
        return True
    success = costs.counts(model, "reason_startup")["succeeded"]
    if success and first >= cold_probe_seconds:
        return True
    costs.record(model, "reason", first, status="succeeded" if success else "failed")
    return False


def prepare(runtime, job, report, check):
    costs = getattr(runtime, "v5_costs", None)
    if costs is None:
        costs = runtime.v5_costs = AdaptiveCosts(playout=True)
    options = job["react_v5"]
    translator = runtime.engine.translator
    model = translator.model_id
    translator.trace = job.get("trace")
    translator.measurements = job
    sample = dict(
        language="en",
        target=dict(
            id=1,
            source_id="calibration",
            text="I am ready.",
            speaker_id="A",
            start_s=0.0,
            end_s=1.0,
            confirmed=True,
            uncertain=False,
            source_ids=["calibration"],
        ),
        subtitles=[],
        observations=[],
        facts={},
    )
    from . import decisions, graph_v5, prompts, scene

    context = scene.build(sample, cut=True)

    def reason():
        return decisions.decide(translator, "local", prompts.CUT, context.local_reason, 0.0)

    def reconcile():
        return graph_v5.edit(translator, context.context, "I am ready.", False, "I was ready.")

    def translate():
        return graph_v5.translate(translator, context.context, "I am ready.")

    def probe(name, operation):
        if costs.estimate(model, name) is not None and (
            name != "tts" or costs.counts(model, name)["succeeded"]
        ):
            return
        started = time.monotonic()
        check()
        try:
            with observe(
                job, "calibration." + name, "translation", parameters=dict(model=model)
            ) as capture:
                with costs.measure(model, name, clock=time.monotonic):
                    operation()
                capture.result = dict(status="completed")
        except InterruptedError:
            raise
        except (OSError, HTTPException, ValueError, RuntimeError, KeyError, TypeError):
            # Failed attempts remain measured and visible; a later real call can update the estimate.
            check()
        report("Калибруем время инструментов…", calibration_last_s=round(time.monotonic() - started, 3))

    recheck = False
    optional = options.get("assemble", True) or options.get("reconcile", True)
    reason_needed = optional and options.get("reason_mode", "local") == "local"
    if reason_needed:
        recheck = reason_probe(costs, model, probe, reason)
    for name, operation, needed in [
        ("reconcile", reconcile, options.get("reconcile", True)),
        ("translate", translate, optional),
    ]:
        if needed:
            probe(name, operation)
    if recheck:
        # Interleave other prompts to avoid measuring an identical cached prefix.
        probe("reason", reason)
        if not costs.counts(model, "reason")["succeeded"]:
            first = costs.estimate(model, "reason_startup")
            if first is not None:
                costs.record(model, "reason", first, status="failed")
    if optional and not costs.counts(model, "tts")["succeeded"]:
        # TTS may already be warm from an earlier session. Measure an actual
        # short synthesis rather than inventing a starting duration.
        def synthesize():
            directory = job["directory"] / "v5-tts-calibration"
            directory.mkdir(exist_ok=True)
            context = {"language": "en"}
            if job.get("context", {}).get("voice_sha"):
                context["voice_sha"] = job["context"]["voice_sha"]
            row = dict(
                utterance_id="v5-calibration",
                start_s=0.0,
                end_s=1.0,
                translation_ru="Проверка голоса.",
                status="translated",
                clips=[],
            )
            trial = dict(
                job, directory=directory, context=context, view=dict(job["view"], utterances=[row])
            )
            runtime.synthesize(trial, row["utterance_id"], report, check)

        probe("tts", synthesize)
    return costs
