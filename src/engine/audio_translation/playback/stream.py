"""Streaming driver: recognize ahead, resolve individual cycles, publish PCM."""

import copy
import hashlib
from .source import source_id, source_language
import time
from engine.audio_translation.playback.audio import RATE
from engine.audio_translation.playback.publication import publish
from engine.audio_translation.playback.queue import Deadlines
from engine.audio_translation.reasoning.coordinator import UtteranceCoordinator
from engine.audio_translation.playback.worker import on_worker
from engine.media.torrserver import current_identity


FIRST_SPAN = 8.0
SPAN = 12.0
CAPTION_MARGIN = 15.0


def run(continuous, job, generation):
    from engine.media.buffers import join
    import soundfile as sf
    from engine.audio_translation.experiments.access import AudioAccess
    from engine.shared.measurements import complete, persist
    from engine.audio_translation.participants.memory import allowed
    from engine.audio_translation.reasoning.calibration import prepare as calibrate
    from engine.audio_translation.reasoning.scene import caption_window
    from engine.context.subtitles.context import caption_pool
    from engine.audio_translation.translation.results import materialize, remember_source
    from engine.shared.instrumentation import observe

    store = continuous.store
    view = job["view"]
    runtime = store.pipeline
    version = "5"
    policy = "react_v5"
    with store.lock:
        if generation != view["generation"]:
            return
        folder = job["generation_directory"]
        start = view["audio_start_s"]
        position = start
        target = view["range"]["to_s"]
        meter = job["_measurements"]
        analysis_state = job.setdefault("analysis_state", {})
        dialogue = job.setdefault("dialogue_state", {})

    def current():
        if store.closed or job["cancelled"].is_set() or generation != view["generation"]:
            raise InterruptedError()

    from engine.audio_translation.playback.lanes import Lanes

    lanes = Lanes(current)
    check = lanes.check

    def report(message, **values):
        with store.lock:
            check()
            view.update(message=message, **values)

    blocks = []
    finished = []
    source_rows = {}
    known = {}
    recorders = []
    driver = None
    costs = None
    prefix = f"g{generation}-"
    observed = start
    caption_index = {}
    try:
        warm = dict(
            job,
            range=dict(from_s=start, to_s=min(target, start + FIRST_SPAN)),
            directory=folder,
            context={},
            view=dict(view, utterances=[]),
            _measurements=meter,
        )
        warm["trace"] = store.recorder(job, generation, prefix)
        recorders.append(warm["trace"])
        on_worker(store, lambda: runtime.prepare_graph(warm, report, check), check)
        with store.lock:
            check()
            if warm["context"].get("voice_sha"):
                job["voice_sha"] = warm["context"]["voice_sha"]
        costs = on_worker(store, lambda: calibrate(runtime, warm, report, check), check)
        warm["trace"].bind(generation)
        recorders.remove(warm["trace"])
        translator = runtime.engine.translator
        model = translator.model_id
        deadlines = Deadlines(start, time.monotonic())
        from engine.audio_translation.playback.playout_budget import PlayoutBudget, Work

        budget = PlayoutBudget(store.lock, costs, model, deadlines, job, view, time.monotonic)

        def due(at):
            with store.lock:
                check()
                return deadlines.due(at, job["playback_clock"])

        def text_bounds(end):
            options = job.get("subtitle_options", {})
            return (
                (0.0, view["source_duration_s"])
                if options.get("access") == "full"
                else (view["range"]["from_s"], end)
            )

        driver = UtteranceCoordinator(
            generation=generation,
            translator=translator,
            costs=costs,
            clock=time.monotonic,
            deadline_for=due,
            enabled={k for k, v in job.get(policy, {}).items() if v is True},
            check=check,
            job=job,
        )
        driver.budget = budget

        def receive(value):
            for result in value["ready"]:
                budget.translated(result["target"]["source_ids"])
                finished.append(result)
                remember_source(known, result)
            if len(known) > 80:
                for key, _ in sorted(known.items(), key=lambda item: item[1]["start_s"])[:-80]:
                    known.pop(key, None)

        def prepare_output(group, selected, *, resident=False):
            left, right = group[0]["start"], group[-1]["end"]
            directory = folder / ("v5-output-" + str(round(left * RATE)))
            directory.mkdir(exist_ok=True)
            rows = []
            mapping = {}
            positions = {}
            for result in sorted(
                selected, key=lambda item: (item["target"]["start_s"], item["target"]["end_s"])
            ):
                source = result.get("source") or {}
                ids = source.get("source_ids", [])
                row = materialize(result, source_rows)
                uid = row["utterance_id"]
                positions[uid] = {
                    k: result[k] for k in ("decision_position_s", "available_until_s") if k in result
                }
                for sid in ids:
                    mapping[sid] = uid
                rows.append(row)
            original = join([b["original"] for b in group])
            vocals = join([b["vocals"] for b in group])
            expected = round(right * RATE) - round(left * RATE)
            if original.shape != (expected, 2) or vocals.shape != original.shape:
                raise ValueError("Нарушена непрерывность исходных аудиоблоков.")
            context = dict(
                original=original,
                vocals=vocals,
                rate=RATE,
                language=group[0]["language"],
                rows=[
                    dict(
                        id=r["target"]["id"],
                        utterance_id=r["target"]["utterance_id"],
                        text=r["target"]["text"],
                        start=r["target"]["start_s"],
                        end=r["target"]["end_s"],
                    )
                    for r in selected
                ],
            )
            if job.get("voice_sha"):
                context["voice_sha"] = job["voice_sha"]
            part = dict(
                job,
                range=dict(from_s=left, to_s=right),
                directory=directory,
                context=context,
                view=dict(view, utterances=rows, models=group[-1]["models"]),
                _measurements=meter,
                publication_prefix=prefix,
                observation_until_s=observed,
            )
            revision = tuple(
                (r["utterance_id"], r.get("translation_ru"), r["start_s"], r["end_s"]) for r in rows
            )
            identity = (
                view["session_id"],
                generation,
                part["track"],
                round(left * RATE),
                round(right * RATE),
                context.get("voice_sha"),
                revision,
            )
            part["operation_id"] = hashlib.sha256(repr(identity).encode()).hexdigest()
            part["trace"] = store.recorder(job, generation, prefix)
            recorders.append(part["trace"])
            artifacts = []
            for block in group:
                for artifact in block["artifacts"]:
                    item = copy.deepcopy(artifact)
                    uid = item.get("utterance_id")
                    if uid:
                        sid = block["source_ids"].get(uid)
                        if sid not in mapping:
                            continue
                        item["utterance_id"] = mapping[sid]
                    artifacts.append(item)

            def synthesize():
                active = [r for r in rows if r.get("translation_ru")]
                lines = [
                    dict(
                        utterance_id=r["utterance_id"],
                        text=r["translation_ru"],
                        start_s=r["start_s"],
                        end_s=r["end_s"],
                    )
                    for r in active
                ]
                if active:
                    with observe(
                        part,
                        "tool.v5_synthesis",
                        "synthesis",
                        [r["utterance_id"] for r in active],
                        input=dict(
                            lines=lines,
                            reference_sha256=context.get("voice_sha"),
                            operation_id=part.get("operation_id"),
                        ),
                    ) as capture:
                        began = time.monotonic()
                        runtime.prepare_mix(part, report, check)
                        elapsed = time.monotonic() - began
                        position = budget.reported_position()
                        # One media request may synthesize several lines together.
                        for row in active:
                            stamps = positions[row["utterance_id"]]
                            stamps["synthesis_ready_position_s"] = position
                            if "_media_execution_s" in part and "_media_wait_s" in part:
                                stamps["synthesis_batch"] = dict(
                                    media_wait_s=part["_media_wait_s"],
                                    execution_s=part["_media_execution_s"],
                                    lines=len(active),
                                )
                        costs.record(model, "tts", part.get("_media_execution_s", elapsed) / len(active))
                        capture.result = dict(
                            media_wait_s=part.get("_media_wait_s"),
                            execution_s=part.get("_media_execution_s"),
                            prepared_ids=list(context.get("prepared_synthesis", {})),
                            reference_sha256=context.get("voice_sha"),
                        )
                return lines

            if not rows:
                lines = []
            elif resident:
                lines = synthesize()
            else:
                lines = on_worker(store, synthesize, check)
            budget.prepared(mapping)

            def render():
                with observe(
                    part,
                    "tool.v5_mix",
                    "mix",
                    [r["utterance_id"] for r in rows],
                    input=dict(lines=lines, from_s=left, to_s=right, sample_rate=RATE),
                ) as capture:
                    began = time.monotonic()
                    part.pop("_media_execution_s", None)
                    mixed = runtime.mix(part, report, check)
                    costs.record(model, "mix", part.get("_media_execution_s", time.monotonic() - began))
                    capture.result = dict(
                        lines=[
                            dict(
                                utterance_id=r["utterance_id"], status=r.get("status"), fit=r.get("fit")
                            )
                            for r in mixed["utterances"]
                        ]
                    )
                return mixed

            def deliver():
                check()
                mixed = render()
                pcm, rate = sf.read(directory / "mix.wav", dtype="int16", always_2d=True)
                if rate != RATE or pcm.shape != (expected, 2):
                    raise ValueError("Неверная длительность готового звука.")
                for row in mixed["utterances"]:
                    row.update(positions[row["utterance_id"]])
                result = dict(
                    end_s=right,
                    pcm=pcm.astype("<i2", copy=False).tobytes(),
                    utterances=mixed["utterances"],
                    artifacts=artifacts + mixed.get("artifacts", []),
                    models=mixed.get("models", {}),
                )
                with observe(
                    part,
                    "queue.v5_publication",
                    "mix",
                    [r["utterance_id"] for r in rows],
                    input=dict(
                        from_s=left,
                        to_s=right,
                        frames=expected,
                        sample_rate=rate,
                        operation_id=part.get("operation_id"),
                    ),
                ) as capture:
                    began = time.monotonic()
                    ready_until = publish(continuous, job, generation, part, result, check)
                    costs.record(model, "publication", time.monotonic() - began)
                    budget.published()
                    capture.result = dict(ready_until_s=ready_until)
                with store.lock:
                    check()
                    if context.get("voice_sha"):
                        job["voice_sha"] = context["voice_sha"]
                # flush() holds all blocks touched by a pending or assembled utterance.
                # Only now do these operations have their final replica revisions.
                for recorder in [
                    *(block["trace"] for block in group if block.get("trace")),
                    part["trace"],
                ]:
                    recorder.bind(generation)
                    recorders.remove(recorder)

            lanes.submit(deliver)
            for sid in mapping:
                source_rows.pop(sid, None)

        def publish_before(at, *, resident=False):
            # Keep overlapping speakers and unresolved assemblies together.
            if len(blocks) != 1 or driver.entries:
                return
            block = blocks[0]
            cut = round(at * RATE)
            length = cut - round(block["start"] * RATE)
            if not 0 < length < block["original"].shape[0]:
                return
            if any(round(r["target"]["end_s"] * RATE) > cut for r in finished):
                return
            # Session-wide artifacts and the original recognition trace belong to the remainder.
            first = dict(
                block,
                end=cut / RATE,
                trace=None,
                artifacts=[a for a in block["artifacts"] if a.get("utterance_id")],
            )
            for key in ("original", "vocals"):
                first[key] = block[key][:length]
                block[key] = block[key][length:]
            block["start"] = cut / RATE
            prepare_output([first], list(finished), resident=resident)
            finished.clear()

        def flush(allow_pause=False):
            from engine.audio_translation.playback.window_pause import near_boundary, extend

            while blocks:
                count = 1
                right = blocks[0]["end"]
                while True:
                    if any(
                        entry["cycle"].data["target"]["start_s"] < right - 0.5 / RATE
                        for entry in driver.entries
                    ):
                        return
                    selected = [r for r in finished if r["target"]["start_s"] < right - 0.5 / RATE]
                    latest = max((r["target"]["end_s"] for r in selected), default=right)
                    if latest <= right + 0.5 / RATE:
                        break
                    if count >= len(blocks):
                        return
                    right = blocks[count]["end"]
                    count += 1
                group = blocks[:count]
                if near_boundary(selected, right):
                    if count < len(blocks):
                        group = extend(group, blocks[count], RATE)
                    elif allow_pause and right < target - 0.5 / RATE:
                        # Wait only for an ordinary scheduled ASR window, never at startup or a seek.
                        with store.lock:
                            clock = view["playback"]
                            if not job.get("streaming_input") and (
                                clock["paused"]
                                or view["ready_until_s"] - clock["position_s"] >= 12 * clock["rate"]
                            ):
                                return
                prepare_output(group, selected)
                selected_ids = {id(r) for r in selected}
                finished[:] = [r for r in finished if id(r) not in selected_ids]
                del blocks[:count]

        def idle():
            if driver.entries:
                scope = (view["range"]["from_s"], observed)
                receive(
                    on_worker(
                        store,
                        lambda: driver.tick(
                            generation=generation, audio_scope=scope, text_scope=text_bounds(observed)
                        ),
                        check,
                    )
                )
                flush()

        def inputs():
            position = start
            source_prefix = trace = None
            while position < target - 0.5 / RATE:
                check()
                carried = source_prefix.shape[0] if source_prefix is not None else 0
                with store.lock:
                    from engine.media.pcm import available

                    horizon = available(job, target, target)
                    span = FIRST_SPAN if position == start else SPAN
                    from engine.media.recognition.speech_boundary import stream_end

                    end = stream_end(position, carried / RATE, horizon, target, span, RATE)
                if round(end * RATE) - round(position * RATE) <= carried or (
                    not carried and end - position < 1.0 - 0.5 / RATE and end < target - 0.5 / RATE
                ):
                    if job.get("streaming_input"):
                        with store.lock:
                            check()
                            view.update(
                                waiting_reason="source_data",
                                message="Ожидание следующего фрагмента звука.",
                            )
                            view["scheduling"]["requested_after_s"] = horizon
                    job["wake"].wait(0.1)
                    job["wake"].clear()
                    continue
                if current_identity(job["source"]) != job["signature"]:
                    raise ValueError("Исходный файл изменился. Откройте видео заново.")
                directory = folder / ("v5-input-" + str(round(position * RATE)))
                directory.mkdir(exist_ok=True)
                part = dict(
                    source=job["source"],
                    track=job["track"],
                    range=dict(from_s=position, to_s=end),
                    directory=directory,
                    context={},
                    analysis_state=analysis_state,
                    dialogue_state={},
                    _measurements=meter,
                    view=dict(view, utterances=[], outputs={}),
                    **{policy: job.get(policy, {})},
                    access_scope=AudioAccess(view["range"]["from_s"], end),
                    observation_until_s=end,
                )
                if source_prefix is not None:
                    part["context"]["source_prefix"] = source_prefix
                if end < target - 0.5 / RATE:
                    part["speech_boundary"] = "stream"
                if "subtitle_options" in job:
                    part.update(
                        subtitle_options=job["subtitle_options"],
                        subtitle_sources=job["subtitle_sources"],
                    )
                if job.get("voice_sha"):
                    part["context"]["voice_sha"] = job["voice_sha"]
                if trace is None:
                    trace = store.recorder(job, generation, prefix)
                    recorders.append(trace)
                part["trace"] = trace
                if job.get("streaming_input"):
                    with store.lock:
                        check()
                        job["last_access_scope"] = part["access_scope"]
                        store._record(job, "source.audio_opened")
                with store.lock:
                    check()
                    view["scheduling"].pop("requested_after_s", None)
                report(
                    "Распознаём следующий участок…", stage="recognition", waiting_reason="preparing_dub"
                )
                with observe(
                    part,
                    "chunk.v5_recognition",
                    "recognition",
                    parameters=dict(from_s=position, to_s=end),
                    input=dict(audio_stream_index=job["track"], from_s=position, to_s=end),
                ) as capture:
                    budget.analyzing(end - position)
                    with costs.measure(model, "recognition", units=end - position):
                        recognized = runtime.recognize(part, report, check)
                    source_prefix = part["context"].pop("source_tail", None)
                    closed = recognized.get("processed_to_s", end)
                    if recognized.get("needs_input"):
                        budget.recognized({})
                        with store.lock:
                            check()
                            view["scheduling"]["read_until_s"] = end
                        if (
                            closed != position
                            or source_prefix is None
                            or source_prefix.shape != (round(end * RATE) - round(position * RATE), 2)
                        ):
                            raise ValueError("Неверный остаток незавершённой речи.")
                        capture.result = dict(processed_to_s=position, needs_input=True)
                        continue
                    if (
                        not position < closed <= end
                        or (closed != end and not part.get("speech_boundary"))
                        or (
                            source_prefix is not None
                            and source_prefix.shape != (round(end * RATE) - round(closed * RATE), 2)
                        )
                        or (closed != end and source_prefix is None)
                    ):
                        raise ValueError("Нарушена непрерывность отложенного звука.")
                    read_to = end
                    end = closed
                    part["range"]["to_s"] = end
                    part["observation_until_s"] = end
                    capture.result = dict(
                        processed_to_s=end,
                        utterances=[
                            {
                                k: r[k]
                                for k in (
                                    "utterance_id",
                                    "original_text",
                                    "start_s",
                                    "end_s",
                                    "speaker_id",
                                    "overlap",
                                    "confirmed",
                                )
                                if k in r
                            }
                            for r in recognized["utterances"]
                        ],
                    )
                audio = part["context"]["original"]
                vocals = part["context"]["vocals"]
                frames = round(end * RATE) - round(position * RATE)
                if (
                    part["context"].get("rate") != RATE
                    or audio.shape != (frames, 2)
                    or vocals.shape != audio.shape
                ):
                    raise ValueError("Неверная длительность исходного блока.")

                with store.lock:
                    check()
                    view["scheduling"].update(read_until_s=read_to, analyzed_until_s=end)
                budget.recognized(
                    {
                        source_id(round(position * RATE), row["utterance_id"]): Work(
                            float(row["start_s"])
                        )
                        for row in recognized["utterances"]
                    },
                    final=end >= target - 0.5 / RATE,
                )
                yield part, recognized
                position = end
                trace = None

        from engine.audio_translation.reasoning.v5 import voice_hint

        with store.lock:
            check()
            view["scheduling"] = dict(
                policy=policy,
                revision="parallel/1",
                profile_version=version,
                read_until_s=start,
                analyzed_until_s=start,
                prepared_until_s=start,
                pending=0,
            )
        lanes.start(inputs)
        for part, recognized in lanes.results(idle):
            check()
            position, end = part["range"]["from_s"], part["range"]["to_s"]
            part["dialogue_state"] = dialogue
            driver.job = part
            audio = part["context"]["original"]
            vocals = part["context"]["vocals"]
            source_ids = {}
            events = []
            for row in recognized["utterances"]:
                sid = source_id(round(position * RATE), row["utterance_id"])
                source_ids[row["utterance_id"]] = sid
                source_rows[sid] = copy.deepcopy(row)
                events.append(
                    dict(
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
                )
                if hint := voice_hint(row):
                    events[-1]["voice_hint"] = hint
            language = part["context"]["language"]
            with store.lock:
                check()
                language = source_language(
                    job.setdefault("source_languages", {}),
                    job["track"],
                    language,
                    any(e["text"].strip() for e in events),
                )
            blocks.append(
                dict(
                    start=position,
                    end=end,
                    original=audio,
                    vocals=vocals,
                    source_ids=source_ids,
                    trace=part["trace"],
                    first_voice=min((e["start_s"] for e in events), default=end),
                    artifacts=recognized.get("artifacts", []),
                    models=recognized.get("models", {}),
                    language=language,
                )
            )
            observed = end
            scope = (view["range"]["from_s"], end)
            text_scope = text_bounds(end)
            captions = caption_pool(
                part,
                max(view["range"]["from_s"], position - CAPTION_MARGIN),
                min(target, end + CAPTION_MARGIN),
                language,
                index=caption_index,
            )
            from engine.audio_translation.playback.slots import dispatch, dual_slots

            events.sort(key=lambda r: (r["start_s"], r["end_s"], r["source_id"]))

            def submit(event, defer_start=False):
                observations = [r for r in known.values() if allowed(r, scope)]
                return driver.submit(
                    event,
                    generation=generation,
                    audio_scope=scope,
                    text_scope=text_scope,
                    language=language,
                    subtitles=caption_window(captions, event, original=language),
                    observations=observations,
                    defer_start=defer_start,
                )

            if len(events) > 1 and dual_slots(translator):
                on_worker(
                    store,
                    lambda: dispatch(
                        events,
                        driver,
                        submit,
                        receive,
                        lambda at: publish_before(at, resident=True),
                        scope,
                        text_scope,
                    ),
                    check,
                    join=True,
                )
            else:
                for event in events:
                    publish_before(event["start_s"])
                    receive(on_worker(store, lambda e=event: submit(e), check))
            if driver.entries and end < target - 0.5 / RATE:
                # Two stereo float32 tracks. Finish held work explicitly on
                # memory pressure instead of blocking the next observation.
                held = sum(b["original"].shape[0] for b in blocks) * 16
                receive(
                    on_worker(
                        store,
                        lambda: driver.end_batch(
                            generation=generation,
                            audio_scope=scope,
                            text_scope=text_scope,
                            pressure=held >= 32 * 1024 * 1024,
                        ),
                        check,
                    )
                )
            position = end
            flush(allow_pause=True)
            with store.lock:
                check()
                view["scheduling"].update(prepared_until_s=position, pending=len(driver.entries))
        scope = (view["range"]["from_s"], observed)
        receive(
            on_worker(
                store,
                lambda: driver.finish(
                    generation=generation, audio_scope=scope, text_scope=text_bounds(observed)
                ),
                check,
            )
        )
        flush()
        if blocks or finished or driver.entries:
            raise ValueError("Не завершены реплики или аудиоблоки.")
        lanes.finish()
        if job["audio"].ready_frames != round((target - start) * RATE):
            raise ValueError("Нарушена непрерывность готового звука.")
        with store.lock:
            check()
            view["scheduling"]["pending"] = 0
            view.update(
                state="active",
                stage="complete",
                message="Озвучка подготовлена до конца видео.",
                waiting_reason=None,
            )
            store._record(job, "generation.completed")
    except Exception as error:
        # A failure from another lane wakes the controller by cancellation.
        if isinstance(error, InterruptedError) and not lanes.errors.empty():
            error = lanes.errors.get()
        if isinstance(error, InterruptedError):
            return
        with store.lock:
            if generation == view["generation"] and not job["cancelled"].is_set():
                message = (
                    str(error)
                    if isinstance(error, ValueError)
                    else "Ошибка обработки. Подробности в локальном журнале движка."
                )
                view.update(state="failed", message=message, waiting_reason="failed")
                job["audio"].close(message)
                store._record(job, "stage.failed", reason="processing_error")
                store._write_error(job, folder / "error.log", error)
    finally:
        lanes.close()
        if driver is not None:
            driver.cancel()
        for recorder in recorders:
            recorder.bind(generation)
        complete(dict(_measurements=meter))
        persist(store, job, generation, meter)
