"""Run translation over the already recognized, bounded source of one finite scene."""

import copy
import sys
import time
from engine.audio_translation.participants.memory import allowed
from engine.audio_translation.reasoning.coordinator import UtteranceCoordinator
from engine.audio_translation.reasoning.v5 import voice_hint
from engine.audio_translation.reasoning.calibration import prepare as calibrate
from engine.audio_translation.reasoning.scene import caption_window
from engine.context.subtitles.context import caption_pool
from engine.audio_translation.translation.results import materialize, remember_source


def run(runtime, job, report, check):
    engine = runtime.ensure(job, report, check)
    translator = engine.translator
    if (
        translator is None
        or getattr(translator, "process", None) is not None
        and translator.process.poll() is not None
    ):
        raise ValueError("Модель перевода не подготовлена.")
    costs = calibrate(runtime, job, report, check)
    language = job["context"]["language"]
    scope = job.get("access_scope")
    audio_scope = (
        (scope.start, scope.end) if scope is not None else (job["range"]["from_s"], job["range"]["to_s"])
    )
    options = job.get("subtitle_options", {})
    text_scope = (
        (0.0, job["view"].get("source_duration_s", job["range"]["to_s"]))
        if options.get("access") == "full"
        else audio_scope
    )
    captions = caption_pool(job, audio_scope[0], min(audio_scope[1] + 15, text_scope[1]), language)
    driver = UtteranceCoordinator(
        generation=job["view"].get("generation", 1),
        translator=translator,
        costs=costs,
        clock=time.monotonic,
        deadline_for=lambda _: sys.float_info.max,
        enabled={k for k, v in job["react_v5"].items() if v is True},
        check=check,
        job=job,
    )
    source_rows = {}
    known = {}
    ready = []

    def receive(value):
        for item in value["ready"]:
            ready.append(item)
            remember_source(known, item)

    rows = sorted(
        job["view"]["utterances"], key=lambda row: (row["start_s"], row["end_s"], row["utterance_id"])
    )
    for row in rows:
        check()
        sid = row["utterance_id"]
        source_rows[sid] = copy.deepcopy(row)
        event = dict(
            source_id=sid,
            text=row["original_text"],
            speaker_id=row.get("speaker_id"),
            scene_id=row.get("scene_id"),
            start_s=row["start_s"],
            end_s=row["end_s"],
            overlap=bool(row.get("overlap", False)),
            confirmed=bool(row.get("confirmed", False)),
            uncertain=row.get("speaker_id") is None or bool(row.get("overlap", False)),
        )
        if hint := voice_hint(row):
            event["voice_hint"] = hint
        observations = [value for value in known.values() if allowed(value, audio_scope)]
        receive(
            driver.submit(
                event,
                generation=driver.generation,
                audio_scope=audio_scope,
                text_scope=text_scope,
                language=language,
                subtitles=caption_window(captions, event, original=language),
                observations=observations,
            )
        )
    receive(driver.finish(generation=driver.generation, audio_scope=audio_scope, text_scope=text_scope))
    if driver.entries:
        raise ValueError("Не завершены реплики сцены.")
    ready.sort(key=lambda item: (item["target"]["start_s"], item["target"]["end_s"]))
    public = [materialize(item, source_rows) for item in ready]
    start = job["range"]["from_s"]
    job["context"]["rows"] = [
        dict(
            id=item["target"]["id"],
            utterance_id=item["target"]["utterance_id"],
            text=item["target"]["text"],
            start=item["target"]["start_s"] - start,
            end=item["target"]["end_s"] - start,
        )
        for item in ready
    ]
    job["context"]["translations"] = {row["utterance_id"]: row.get("translation_ru") for row in public}
    return dict(
        utterances=public,
        artifacts=[],
        models=dict(job["view"].get("models", {}), llm=translator.model_id),
    )
