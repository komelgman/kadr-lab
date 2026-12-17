"""Session lifecycle independent of the GPU implementation."""

import copy
import hashlib
import json
import math
import queue
from pathlib import Path
import secrets
import threading
import uuid
import sqlite3
from engine.audio_translation.history.store import (
    HistoryStore,
    HistoryError,
    recording_options,
    archive_view,
)
from engine.contracts import SessionCommand, validate_command
from engine.shared.errors import APIError
from engine.shared.source_identity import signature

MAX_SECONDS = 60


class SessionStore:
    def __init__(self, directory, pipeline, instance_id=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.pipeline = pipeline
        from engine.audio_translation.playback.sessions import ContinuousSessions

        self.continuous = ContinuousSessions(self)
        self.lock = threading.RLock()
        self.tasks = queue.Queue()
        self.jobs = {}
        self.current = None
        self.keys = {}
        self.closed = False
        self.history = HistoryStore(self.directory.parent / "history", instance_id=instance_id)
        from engine.context.subtitles.service import SubtitleService
        from engine.context.subtitles.catalogs import Catalogs

        context_service = getattr(type(pipeline), "context_service", None)
        directory = self.directory.parent / "subtitles"
        self.subtitles = (
            pipeline.context_service(directory)
            if context_service
            else SubtitleService(directory, Catalogs())
        )
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    def _configure(self, job, payload):
        from engine.contracts import react_options

        job["react_v5"] = react_options(payload["profile"], payload.get("react_v5"))

    def _profile_snapshot(self, job, payload):
        from engine.audio_translation.workflows import configuration

        return dict(configuration(payload["profile"]), react_v5_options=copy.deepcopy(job["react_v5"]))

    def create(self, payload, key=None, expected_current=None):
        if not isinstance(payload, dict):
            raise APIError("Требуется объект сеанса.")
        recording_options(payload.get("recording"))
        validate_command(SessionCommand, payload)
        options = payload.get("react_v5") or {}
        if options.get("reason_mode") == "decisions" and (
            options.get("assemble", True) or options.get("reconcile", True)
        ):
            import os

            if not os.environ.get("OPENAI_API_KEY", "").strip():
                raise APIError(
                    "Для OpenAI Decisions задайте OPENAI_API_KEY в окружении движка или выберите локальный Reason.",
                    422,
                    "decisions_key_missing",
                )
        source, interval = payload.get("source"), payload.get("range")
        if source["kind"] == "pcm_stream":
            from engine.media.pcm import PCMSource, RATE

            stream = PCMSource.open(source)
            if interval or (payload.get("playback") or {}).get("position_s", 0) != source["start_s"]:
                raise APIError("Поток начинается с указанной позиции.", 422, "invalid_interval")
            scene = dict(from_s=stream.first / RATE, to_s=stream.last / RATE)
            return self.continuous.create(
                payload,
                stream,
                stream.identity,
                stream.track,
                key,
                scene=scene,
                expected_current=expected_current,
            )
        if source["kind"] == "torrserver":
            from engine.media.torrserver import TorrentSource

            if "range" in payload or (payload.get("subtitles") or {}).get("mode", "none") != "none":
                raise APIError(
                    "TorrServer поддерживает непрерывный просмотр без локальных подсказок.",
                    422,
                    "unsupported_source_mode",
                )
            stream = TorrentSource.from_command(source)
            return self.continuous.create(
                payload, stream, stream.identity, source.get("audio_stream_index"), key
            )
        if (
            not isinstance(source, dict)
            or set(source) - {"kind", "path", "audio_stream_index", "expected_signature"}
            or source.get("kind") != "file"
        ):
            raise APIError("Сейчас обработка доступна для локального видео.")
        value = source.get("path")
        if not isinstance(value, str) or not value.strip() or len(value) > 32768:
            raise APIError("Укажите существующий локальный видеофайл.")
        path = Path(value).resolve()
        if not path.is_file() or path.suffix.lower() not in {
            ".mp4",
            ".m4v",
            ".webm",
            ".mkv",
            ".avi",
            ".mov",
            ".ts",
        }:
            raise APIError("Не найден поддерживаемый локальный видеофайл.")
        accepted_signature = signature(path)
        expected = source.get("expected_signature")
        if expected is not None:
            if (
                not isinstance(expected, list)
                or len(expected) != 4
                or any(type(v) is not int for v in expected)
            ):
                raise APIError("Неверная привязка исходного видео.")
            if expected != list(accepted_signature):
                raise APIError(
                    "Исходный файл изменился после открытия. Откройте видео заново.",
                    409,
                    "source_changed",
                )
        track = source.get("audio_stream_index")
        if track is not None and (type(track) is not int or track < 0):
            raise APIError("Неверный индекс аудиодорожки.", code="invalid_stream")
        if "range" not in payload:
            return self.continuous.create(payload, path, accepted_signature, track, key)
        if "playback" in payload:
            raise APIError("Для обработки сцены используйте только range.")
        if not isinstance(interval, dict) or set(interval) != {"from_s", "to_s"}:
            raise APIError("Выберите начало и конец отрезка.", code="invalid_interval")
        start, end = interval["from_s"], interval["to_s"]
        if (
            any(type(v) not in (float, int) or not math.isfinite(v) for v in (start, end))
            or not 0 <= start < end
            or end - start > MAX_SECONDS
        ):
            raise APIError("Выберите отрезок длительностью от 0 до 60 секунд.", code="invalid_interval")
        if key is not None and (not isinstance(key, str) or not 1 <= len(key) <= 128):
            raise APIError("Неверный ключ повтора запроса.")
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self.lock:
            if self.closed:
                raise APIError("Движок завершает работу.", 503)
            if key in self.keys:
                old, fingerprint = self.keys[key]
                if fingerprint != digest:
                    raise APIError(
                        "Ключ уже использован с другими параметрами.", 409, "idempotency_conflict"
                    )
                return self.snapshot(old)
            session_id = uuid.uuid4().hex
            folder = self.directory / session_id
            folder.mkdir()
            job = dict(
                source=str(path),
                signature=accepted_signature,
                range=dict(interval),
                track=track,
                directory=folder,
                cancelled=threading.Event(),
                context={},
                artifacts={},
                media_key=secrets.token_urlsafe(24),
                revision=0,
            )
            self._configure(job, payload)
            job["view"] = dict(
                session_id=session_id,
                generation=1,
                revision=0,
                state="processing",
                stage="recognition",
                message="Подготовка распознавания…",
                profile=dict(payload["profile"]),
                range=dict(interval),
                source_name=path.name,
                language=None,
                utterances=[],
                outputs={},
                completed_stages=[],
            )
            from engine.context.subtitles.service import bind_job

            bind_job(job, self.subtitles, payload.get("subtitles"), path)
            self._history_begin(job, payload)
            if self.current:
                self.cancel(self.current)
            self.jobs[session_id] = job
            self.current = session_id
            if key is not None:
                self.keys[key] = (session_id, digest)
            self._launch(job, "recognition")
            return self.snapshot(session_id)

    def process(self, session_id, args):
        from engine.contracts import StageCommand, validate_command

        validate_command(StageCommand, args)
        if not isinstance(args, dict) or args.get("stage") not in {"translation", "synthesis", "mix"}:
            raise APIError("Неизвестная стадия обработки.")
        stage = args["stage"]
        allowed = {"stage", "utterance_id"} if stage == "synthesis" else {"stage"}
        if set(args) != allowed:
            raise APIError("Неверные параметры стадии.")
        with self.lock:
            job = self._mutable_job(session_id)
            if job["view"].get("continuous"):
                raise APIError(
                    "Ручные стадии недоступны во время непрерывного просмотра.",
                    409,
                    "continuous_session",
                )
            if job["cancelled"].is_set():
                raise APIError("Сеанс закрыт.", 409, "session_closed")
            if job["view"]["state"] == "processing":
                raise APIError("Предыдущая обработка ещё не завершена.", 409, "processing_busy")
            prerequisite = "recognition" if stage == "translation" else "translation"
            if prerequisite not in job["view"].get("completed_stages", []):
                raise APIError("Сначала выполните предыдущую стадию.", 409, "stage_not_ready")
            if stage == "synthesis":
                utterance_id = args["utterance_id"]
                row = next(
                    (r for r in job["view"]["utterances"] if r["utterance_id"] == utterance_id), None
                )
                if not row or not row.get("translation_ru"):
                    raise APIError(
                        "Выберите реплику с готовым русским переводом.", 409, "translation_not_ready"
                    )
            self._launch(job, stage, [utterance_id] if stage == "synthesis" else None)
            return self.snapshot(session_id)

    def playback(self, session_id, args):
        return self.continuous.command(session_id, args)

    def _job(self, session_id):
        try:
            return self.jobs[session_id]
        except (KeyError, TypeError):
            raise APIError("Сеанс не найден.", 404, "session_not_found") from None

    def _mutable_job(self, session_id):
        if session_id not in self.jobs and self._read_history("contains", session_id):
            raise APIError("Сохранённый сеанс доступен только для чтения.", 409, "historical_read_only")
        return self._job(session_id)

    def _read_history(self, method, *args, **kwargs):
        try:
            return getattr(self.history, method)(*args, **kwargs)
        except HistoryError as error:
            raise APIError(str(error), error.status, error.code) from None
        except (OSError, sqlite3.Error):
            raise APIError("История недоступна.", 503, "history_unavailable") from None

    def artifacts(self, sid, filters=None):
        try:
            return self.history.audio.items(sid, filters)
        except HistoryError as error:
            raise APIError(str(error), error.status, error.code) from None

    def archived_media(self, sid, aid, key):
        try:
            return self.history.audio.media(sid, aid, key)
        except HistoryError as error:
            raise APIError(str(error), error.status, error.code) from None

    def _archive_pending(self, job):
        items = job.pop("archive_pending", [])
        for item in items:
            try:
                result = self.history.audio.publish(
                    job["view"]["session_id"], job["view"]["generation"], item
                )
                if result["availability"] == "unavailable":
                    self._history_failure(job)
            except Exception:
                self._history_failure(job)

    def recorder(self, job, generation=None, prefix=""):
        from engine.audio_translation.history.trace import TraceRecorder

        return TraceRecorder(self, job, generation, prefix)

    def trace(self, sid, filters=None):
        try:
            return self.history.details.records(sid, filters)
        except HistoryError as error:
            raise APIError(str(error), error.status, error.code) from None
        except (OSError, sqlite3.Error):
            raise APIError("Трасса недоступна.", 503, "history_unavailable") from None

    def sessions(self, filters=None):
        return self._read_history("sessions", filters)

    def delete_history(self, body):
        if not isinstance(body, dict) or set(body) != {"session_ids"}:
            raise APIError("Укажите список сеансов для удаления.")
        with self.lock:
            result = self._read_history("delete_sessions", body["session_ids"])
            removed = set(result["deleted"])
            for sid in removed:
                self.jobs.pop(sid, None)
            if self.current in removed:
                self.current = None
            for key, (sid, _) in list(self.keys.items()):
                if sid in removed:
                    del self.keys[key]
            return result

    def diagnostics(self, sid, generation=None):
        return self._read_history("diagnostics", sid, generation)

    def snapshot(self, session_id, generation=None):
        with self.lock:
            if generation is None and session_id in self.jobs:
                return copy.deepcopy(self.jobs[session_id]["view"])
            return self._read_history("snapshot", session_id, generation=generation)

    def utterances(self, session_id, generation=None):
        return dict(items=self.snapshot(session_id, generation)["utterances"], next_cursor=None)

    def utterance(self, session_id, utterance_id, generation=None, revision_id=None):
        with self.lock:
            if generation is not None or revision_id is not None or session_id not in self.jobs:
                return self._read_history(
                    "utterance", session_id, utterance_id, generation=generation, revision_id=revision_id
                )
            row = next(
                (
                    r
                    for r in self.snapshot(session_id)["utterances"]
                    if r["utterance_id"] == utterance_id
                ),
                None,
            )
            if row is None:
                raise APIError("Реплика не найдена.", 404, "utterance_not_found")
            return row

    def _history_begin(self, job, payload):
        job["recording"] = recording_options(payload.get("recording"))
        job["view"]["recording"] = copy.deepcopy(job["recording"])
        config = (
            self.pipeline.history_configuration()
            if hasattr(self.pipeline, "history_configuration")
            else {}
        )
        config.update(self._profile_snapshot(job, payload))
        try:
            identifiers = self.history.begin(
                job["view"]["session_id"], payload, job["view"], job["signature"], config=config
            )
        except HistoryError as error:
            raise APIError(str(error), error.status, error.code) from None
        except (OSError, sqlite3.Error):
            raise APIError("Не удалось открыть запись истории.", 503, "history_unavailable") from None
        job["view"].update(identifiers, history=dict(status="recording", reason=None))

    def _history_failure(self, job):
        job["history_broken"] = True
        job["view"]["history"] = dict(status="unavailable", reason="storage_write_failed")
        try:
            self.history.mark_partial(job["view"]["session_id"])
        except Exception:
            pass

    def _record(self, job, event, reason=None, finish=False, preserve_snapshot=False):
        if "_measurements" in job:
            from engine.shared.measurements import snapshot

            job["view"]["execution_stats"] = snapshot(job)
        if job.get("history_broken") and not finish:
            return
        try:
            if finish:
                self.history.finish(
                    job["view"]["session_id"],
                    job["view"],
                    reason or "closed",
                    partial=job.get("history_broken", False),
                )
            else:
                self.history.record(
                    job["view"]["session_id"],
                    job["view"],
                    event,
                    reason=reason,
                    preserve_snapshot=preserve_snapshot,
                )
                self._archive_pending(job)
            if finish:
                job["view"]["history"] = dict(
                    status="partial" if job.get("history_broken") else "saved", reason=reason
                )
        except Exception:
            self._history_failure(job)

    def _write_result(self, job, path):
        try:
            safe = archive_view(job["view"], job["recording"]["save_text"])
            path.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            self._history_failure(job)

    def _write_error(self, job, path, error):
        try:
            path.write_text(
                json.dumps(
                    dict(
                        stage=job["view"].get("stage"),
                        error_type=type(error).__name__,
                        code="processing_error",
                    )
                ),
                encoding="utf-8",
            )
        except OSError:
            self._history_failure(job)

    def _cleanup_scene(self, job):
        owner = job["directory"].resolve()
        if owner.parent != self.directory.resolve() or len(owner.name) != 32:
            return
        for path in owner.glob("*.wav"):
            resolved = path.resolve()
            if resolved.parent != owner:
                continue
            try:
                resolved.unlink(missing_ok=True)
            except OSError:
                job["view"]["cache_cleanup_error"] = "Не удалось очистить рабочий звук."

    def _launch(self, job, stage, utterance_ids=None):
        job["revision"] += 1
        revision = job["revision"]
        job["view"].update(state="processing", stage=stage, revision=revision)
        self._record(
            job,
            "stage.started",
            preserve_snapshot=stage == "translation" and "mix" in job["view"]["outputs"],
        )

        def check():
            if self.closed or job["cancelled"].is_set() or job["revision"] != revision:
                raise InterruptedError()

        def report(message, **values):
            with self.lock:
                check()
                job["view"].update(message=message, **values)

        def run():
            recorder = None
            measurement_generation = job["view"]["generation"]
            working = job
            promoted = False
            charged = False
            recorded = False

            def account_rejected():
                nonlocal charged
                if working is not job and not promoted and not charged:
                    from engine.shared.measurements import charge_failed_candidate

                    charge_failed_candidate(job, working)
                    charged = True

            try:
                check()
                if stage == "translation" and "mix" in job["view"]["outputs"]:
                    from engine.shared.measurements import fresh

                    working = dict(
                        job,
                        view=copy.deepcopy(job["view"]),
                        context=dict(job["context"]),
                        dialogue_state={},
                        _measurements=fresh(),
                    )
                    working["view"]["generation"] = measurement_generation + 1
                    for key in ("rows", "translations"):
                        if key in working["context"]:
                            working["context"][key] = copy.deepcopy(working["context"][key])
                    for key in ("synthesis", "prepared_synthesis", "refinement_dialogue"):
                        working["context"].pop(key, None)
                recorder = self.recorder(job)
                job["trace"] = working["trace"] = recorder
                with recorder.operation(
                    "stage." + stage,
                    stage,
                    utterance_ids
                    if utterance_ids is not None
                    else [r["utterance_id"] for r in job["view"]["utterances"]],
                    parameters=dict(range=job["range"], audio_stream_index=job["track"]),
                ) as operation:
                    from engine.audio_translation.workflows import run_stage

                    result = run_stage(
                        self.pipeline,
                        working,
                        stage,
                        report,
                        check,
                        utterance_ids[0] if stage == "synthesis" else None,
                    )
                    check()
                    operation.ids = (
                        utterance_ids
                        if utterance_ids is not None
                        else [r["utterance_id"] for r in result.get("utterances", [])]
                    )
                    operation.result = dict(utterance_ids=operation.ids)
                check()
                if signature(Path(job["source"])) != job["signature"]:
                    raise APIError(
                        "Исходный файл изменился. Откройте его заново.", 409, "source_changed"
                    )
                with self.lock:
                    check()
                    artifacts = result.pop("artifacts", [])
                    if stage != "recognition":
                        old = {
                            r["utterance_id"]: (r["start_s"], r["end_s"], r["original_text"])
                            for r in job["view"]["utterances"]
                        }
                        new = {
                            r["utterance_id"]: (r["start_s"], r["end_s"], r["original_text"])
                            for r in result.get("utterances", [])
                        }
                        if old != new or len(result.get("utterances", [])) != len(old):
                            raise ValueError("Результат изменил идентичность или границы реплик.")
                    if stage == "translation":
                        if working is not job:
                            job["context"] = working["context"]
                            job["dialogue_state"] = working["dialogue_state"]
                            job["_measurements"] = working["_measurements"]
                            job["view"]["generation"] = working["view"]["generation"]
                            promoted = True
                        for row in result.get("utterances", []):
                            row.pop("synthesis", None)
                            row.pop("fit", None)
                            row["clips"] = [
                                c
                                for c in row.get("clips", [])
                                if c["stage"] not in {"tts_before_fit", "tts_after_fit", "mix"}
                            ]
                        job["artifacts"] = {
                            key: item
                            for key, item in job["artifacts"].items()
                            if item["stage"] not in {"tts_before_fit", "tts_after_fit", "mix"}
                        }
                        job["view"]["outputs"].pop("mix", None)
                        job["view"]["ready_until_s"] = job["range"]["from_s"]
                        job["view"]["mixed_utterances"] = 0
                        job["view"].pop("audio_url", None)
                        job["view"]["completed_stages"] = [
                            s for s in job["view"]["completed_stages"] if s not in {"synthesis", "mix"}
                        ]
                        job["context"].pop("synthesis", None)
                    job["view"].update(result)
                    for item in artifacts:
                        self._artifact(job, item)
                    completed = job["view"]["completed_stages"]
                    if stage not in completed:
                        completed.append(stage)
                    job["view"].update(state="ready", message="Обработка завершена.")
                    self._record(
                        job,
                        "stage.completed",
                        reason="translation_restarted" if stage == "translation" else None,
                    )
                    recorded = True
                    recorder.bind(job["view"]["generation"])
                    self._write_result(job, job["directory"] / "result.json")
            except InterruptedError:
                if recorder:
                    recorder.bind()
            except Exception as error:
                if recorder:
                    recorder.bind()
                with self.lock:
                    if not job["cancelled"].is_set() and job["revision"] == revision:
                        account_rejected()
                        message = (
                            str(error)
                            if isinstance(error, ValueError)
                            else "Ошибка обработки. Подробности в локальном журнале движка."
                        )
                        job["view"].update(state="failed", message=message)
                        self._record(job, "stage.failed", reason="processing_error")
                        recorded = True
                        self._write_error(job, job["directory"] / "error.log", error)
            finally:
                from engine.shared.measurements import persist

                with self.lock:
                    account_rejected()
                if not recorded:
                    persist(
                        self,
                        job,
                        job["view"]["generation"]
                        if job["revision"] == revision
                        else measurement_generation,
                    )
                if job["cancelled"].is_set():
                    job["context"].clear()

        self.tasks.put(run)

    def _work(self):
        try:
            while True:
                task = self.tasks.get()
                if task is None:
                    return
                task()
        finally:
            if hasattr(self.pipeline, "close"):
                self.pipeline.close()

    def _artifact(self, job, item):
        path = Path(item["path"]).resolve()
        if not path.is_relative_to(job["directory"].resolve()) or not path.is_file():
            raise ValueError("Недопустимый звуковой результат.")
        job.setdefault("archive_pending", []).append(dict(item, path=path))
        artifact_id = uuid.uuid4().hex
        stage, utterance_id = item["stage"], item.get("utterance_id")
        job["artifacts"][artifact_id] = dict(path=path, stage=stage, utterance_id=utterance_id)
        session = job["view"]["session_id"]
        clip = dict(
            stage=stage,
            artifact_id=artifact_id,
            duration_s=item["duration_s"],
            offset_s=item.get("offset_s", 0),
            url=f"/api/v1/sessions/{session}/clips/{stage}?artifact_id={artifact_id}&key={job['media_key']}",
        )
        if utterance_id:
            row = next(r for r in job["view"]["utterances"] if r["utterance_id"] == utterance_id)
            row["clips"] = [c for c in row.get("clips", []) if c["stage"] != stage] + [clip]
        else:
            job["view"]["outputs"][stage] = clip
        if stage == "mix" and utterance_id is None:
            job["view"]["audio_url"] = (
                f"/api/v1/sessions/{session}/audio/{job['view']['generation']}?key={job['media_key']}"
            )

    def audio(self, session_id, key, generation, original=False):
        with self.lock:
            job = self._job(session_id)
            if job["view"].get("continuous"):
                return self.continuous.audio(job, key, generation, original)
            if job["cancelled"].is_set() or generation != job["view"]["generation"]:
                raise APIError("Версия дорожки устарела.", 410, "generation_expired")
            if not key or not secrets.compare_digest(key, job["media_key"]):
                raise APIError("Доступ запрещён.", 403, "forbidden")
            clip = job["view"]["outputs"].get("mix")
            if not clip:
                raise APIError("Дорожка ещё не готова.", 409, "audio_not_ready")
            return self.media(session_id, key, clip["artifact_id"], "mix")

    def media(self, session_id, key, artifact_id, stage):
        with self.lock:
            job = self._job(session_id)
            if job["cancelled"].is_set():
                raise APIError("Сеанс закрыт.", 410, "session_closed")
            if not key or not secrets.compare_digest(key, job["media_key"]):
                raise APIError("Доступ запрещён.", 403, "forbidden")
            item = job["artifacts"].get(artifact_id)
            if not item or item["stage"] != stage:
                raise APIError("Запись не найдена.", 404, "artifact_not_found")
            if not item["path"].is_file():
                raise APIError("Запись больше недоступна.", 404, "artifact_not_found")
            return item["path"], job["cancelled"]

    def cancel(self, session_id):
        with self.lock:
            job = self._mutable_job(session_id)
            if job["cancelled"].is_set():
                return self.snapshot(session_id)
            if job["view"]["state"] != "processing":
                job["context"].clear()
            job["cancelled"].set()
            job.pop("analysis_state", None)
            if job["view"].get("continuous"):
                self.continuous.retire(job)
            if job.get("wake"):
                job["wake"].set()
            job["revision"] += 1
            job["view"].update(state="cancelled", message="Обработка отменена.", outputs={})
            job["view"].pop("audio_url", None)
            job["view"].pop("original_audio_url", None)
            for row in job["view"]["utterances"]:
                row["clips"] = []
            self._record(
                job, "session.closed", reason="engine_shutdown" if self.closed else "closed", finish=True
            )
            if not job["view"].get("continuous"):
                self.tasks.put(lambda: self._cleanup_scene(job))
            return self.snapshot(session_id)

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            for session_id in list(self.jobs):
                self.cancel(session_id)
        self.tasks.put(None)
        self.worker.join(timeout=20)
        if hasattr(self.subtitles, "close"):
            self.subtitles.close()
        for job in self.jobs.values():
            for driver in job.get("_drivers", []):
                driver.join(timeout=2)
        self.history.close()
