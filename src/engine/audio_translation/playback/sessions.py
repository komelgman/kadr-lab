"""Continuous playback on the same serialized, resident stage executor."""

import copy
import hashlib
import json
import math
from pathlib import Path
import secrets
import shutil
import re
import threading
from engine.media.pcm import PCMSource
import time
import uuid
from engine.audio_translation.playback.audio import GrowingAudio, RATE
from engine.audio_translation.playback.deadline import PlaybackClock


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


class ContinuousSessions:
    def __init__(self, store):
        self.store = store

    def create(self, payload, path, accepted_signature, track, key, scene=None, expected_current=None):
        from engine.audio_translation.sessions import APIError

        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        if key is not None and (not isinstance(key, str) or not 1 <= len(key) <= 128):
            raise APIError("Неверный ключ повтора запроса.")
        store = self.store
        with store.lock:
            if key is not None and key in store.keys:
                old, fingerprint = store.keys[key]
                if fingerprint != digest:
                    raise APIError(
                        "Ключ уже использован с другими параметрами.", 409, "idempotency_conflict"
                    )
                return store.snapshot(old)
        from engine.media.torrserver import TorrentSource

        source = path if isinstance(path, (TorrentSource, PCMSource)) else str(path)
        try:
            info = (
                source.describe() if isinstance(source, PCMSource) else store.pipeline.describe(source)
            )
        except (ValueError, RuntimeError) as error:
            if not isinstance(source, TorrentSource):
                raise
            message = str(error) if isinstance(error, ValueError) else "Сервис медиа не ответил вовремя."
            raise APIError(message, 422, "torrserver_unavailable") from None
        duration = info["duration"]
        if not number(duration) or not 0 < duration <= 86400:
            raise APIError("Для просмотра нужна известная длительность видео до 24 часов.")
        indices = {t["index"] for t in info["tracks"]}
        if track is not None and track not in indices:
            raise APIError("В исходнике нет выбранной аудиодорожки.", 422, "invalid_stream")
        track = track if track is not None else info["track"]["index"]
        if scene is not None:
            if scene["to_s"] > duration + 0.01:
                raise APIError("Сцена выходит за длительность видео.", 422, "invalid_interval")
        playback = dict(position_s=0, rate=1, paused=False)
        supplied = payload.get("playback", {})
        if not isinstance(supplied, dict) or set(supplied) - set(playback):
            raise APIError("Неверные параметры просмотра.")
        playback.update(supplied)
        if isinstance(source, PCMSource):
            playback["position_s"] = scene["from_s"]
        self.validate(playback, duration)
        with store.lock:
            if store.closed:
                raise APIError("Движок завершает работу.", 503)
            # A concurrent duplicate can finish probing after the first request.
            if key is not None and key in store.keys:
                old, fingerprint = store.keys[key]
                if fingerprint != digest:
                    raise APIError(
                        "Ключ уже использован с другими параметрами.", 409, "idempotency_conflict"
                    )
                return store.snapshot(old)
            if expected_current is not None:
                current = store.jobs.get(store.current)
                active = store.current if current and not current["cancelled"].is_set() else "-"
                if expected_current != active:
                    raise APIError("Текущий сеанс изменился.", 409, "stale_execution")
            sid = uuid.uuid4().hex
            folder = store.directory / sid
            folder.mkdir()
            job = dict(
                source=source,
                signature=accepted_signature,
                track=track,
                directory=folder,
                cancelled=threading.Event(),
                wake=threading.Event(),
                context={},
                artifacts={},
                media_key=secrets.token_urlsafe(24),
                revision=0,
            )
            store._configure(job, payload)
            if isinstance(source, PCMSource):
                job["streaming_input"] = source.available
            job["view"] = dict(
                session_id=sid,
                generation=0,
                revision=0,
                continuous=True,
                state="processing",
                stage="recognition",
                message="Подготовка непрерывного просмотра…",
                profile=dict(payload["profile"]),
                range=dict(scene or dict(from_s=0, to_s=duration)),
                source_duration_s=duration,
                source_name=path.name,
                audio_start_s=round(playback["position_s"] * RATE) / RATE,
                playback=playback,
                audio_streams=info["tracks"],
                audio_stream_index=track,
                utterances=[],
                outputs={},
                completed_stages=[],
                last_command_seq=0,
            )
            from engine.context.subtitles.service import bind_job

            bind_job(job, store.subtitles, payload.get("subtitles"), path)
            store._history_begin(job, payload)
            if store.current:
                store.cancel(store.current)
            store.jobs[sid] = job
            store.current = sid
            if key is not None:
                store.keys[key] = (sid, digest)
            self.restart(job)
            return store.snapshot(sid)

    def validate(self, values, duration):
        from engine.audio_translation.sessions import APIError

        if "position_s" in values and (
            not number(values["position_s"]) or not 0 <= values["position_s"] <= duration
        ):
            raise APIError("Позиция должна находиться в пределах видео.")
        if "rate" in values and (not number(values["rate"]) or values["rate"] <= 0):
            raise APIError("Скорость должна быть положительной.")
        if "paused" in values and type(values["paused"]) is not bool:
            raise APIError("Неверное значение паузы.")

    def command(self, sid, args):
        from engine.contracts import PlaybackCommand, validate_command

        validate_command(PlaybackCommand, args)
        from engine.audio_translation.sessions import APIError

        if not isinstance(args, dict):
            raise APIError("Требуется команда просмотра.")
        seq = args.get("command_seq")
        action = args.get("action")
        if type(seq) is not int or seq < 1:
            raise APIError("Требуется возрастающий command_seq.")
        allowed = {"command_seq", "position_s", "rate", "paused"}
        if action == "seek":
            allowed.add("action")
        elif action == "select_audio_stream":
            allowed.update({"action", "audio_stream_index"})
        elif action is not None:
            raise APIError("Неизвестное действие просмотра.")
        if set(args) - allowed or not (set(args) - {"command_seq"}):
            raise APIError("Неверные поля команды просмотра.")
        if action == "seek" and "position_s" not in args:
            raise APIError("Для перемотки нужна позиция.")
        if action == "select_audio_stream" and "audio_stream_index" not in args:
            raise APIError("Выберите исходную дорожку.")
        store = self.store
        with store.lock:
            job = store._mutable_job(sid)
            view = job["view"]
            if not view.get("continuous"):
                raise APIError("Этот сеанс обрабатывает выбранную сцену.", 409)
            if job["cancelled"].is_set():
                raise APIError("Сеанс закрыт.", 409, "session_closed")
            if job.get("streaming_input"):
                if action in ("seek", "select_audio_stream") or (
                    "position_s" in args
                    and (
                        not number(args["position_s"])
                        or not view["playback"]["position_s"]
                        <= args["position_s"]
                        <= view["range"]["to_s"]
                    )
                ):
                    raise APIError(
                        "Поток PCM допускает только продвижение вперёд в пределах дорожки.",
                        409,
                        "stream_position_conflict",
                    )
            last = view["last_command_seq"]
            if seq < last:
                raise APIError("Команда устарела.", 409, "stale_command")
            if seq == last:
                if args != job["last_command"]:
                    raise APIError("Номер команды повторён с другим телом.", 409, "command_conflict")
                return copy.deepcopy(job["last_response"])
            values = {k: args[k] for k in ("position_s", "rate", "paused") if k in args}
            self.validate(values, view["source_duration_s"])
            if action == "select_audio_stream":
                track = args["audio_stream_index"]
                if type(track) is not int or track not in {t["index"] for t in view["audio_streams"]}:
                    raise APIError("В исходнике нет выбранной аудиодорожки.", 422, "invalid_stream")
                job["track"] = track
                view["audio_stream_index"] = track
            job["playback_clock"].update(values, time.monotonic())
            view["playback"].update(values)
            view["last_command_seq"] = seq
            if action in ("seek", "select_audio_stream"):
                self.restart(job, reason=action)
            else:
                view["revision"] += 1
            self.prune(job)
            job["wake"].set()
            job["last_command"] = copy.deepcopy(args)
            job["last_response"] = store.snapshot(sid)
            return copy.deepcopy(job["last_response"])

    def restart(self, job, reason="opened"):
        from engine.shared.measurements import fresh

        job["_measurements"] = fresh()
        job["view"].pop("execution_stats", None)
        view = job["view"]
        self.retire(job)
        job["dialogue_state"] = {}
        job["committed_audio"] = {}
        job["analysis_state"] = {}
        job["revision"] += 1
        view["revision"] += 1
        view["generation"] += 1
        job["playback_clock"] = PlaybackClock(view["playback"], time.monotonic())
        start = round(view["playback"]["position_s"] * RATE) / RATE
        folder = job["directory"] / ("generation-" + str(view["generation"]))
        folder.mkdir()
        target = view["range"]["to_s"]
        remaining = max(0, target - start)
        job["audio"] = GrowingAudio(folder / "audio.pcm", remaining)
        job["generation_directory"] = folder
        job["artifacts"] = {}
        job["parts"] = []
        sid = view["session_id"]
        generation = view["generation"]
        view.update(
            state="processing",
            stage="recognition",
            message="Готовим озвучку с выбранной позиции…",
            ready_until_s=start,
            ready_from_s=start,
            audio_start_s=start,
            utterances=[],
            outputs={},
            completed_stages=[],
            audio_url=f"/api/v1/sessions/{sid}/audio/{generation}?key={job['media_key']}",
            waiting_reason="preparing_dub",
        )
        view.pop("scheduling", None)
        if hasattr(self.store.pipeline, "source_audio") and not job.get("streaming_input"):
            job["original_audio"] = self.store.pipeline.source_audio(job)
            view["original_audio_url"] = (
                f"/api/v1/sessions/{sid}/original/{generation}?key={job['media_key']}"
            )
        self.store._record(job, "generation.started", reason=reason)
        driver = threading.Thread(
            target=self.run, args=(job, generation), daemon=True, name="playback-" + sid[:8]
        )
        job["_drivers"] = [t for t in job.get("_drivers", []) if t.is_alive()] + [driver]
        driver.start()

    def run(self, job, generation):
        from engine.audio_translation.playback.stream import run

        return run(self, job, generation)

    def cleanup(self, job, target):
        """Remove only this engine's verified generation/window directory."""
        base = self.store.directory.resolve()
        owner = job["directory"].resolve()
        target = Path(target).resolve()
        allowed = (target.parent == owner and re.fullmatch(r"generation-\d+", target.name)) or (
            target.parent.parent == owner
            and re.fullmatch(r"generation-\d+", target.parent.name)
            and re.fullmatch(r"(?:at|v5-output)-\d+", target.name)
        )
        if not owner.is_relative_to(base) or not target.is_relative_to(owner) or not allowed:
            return False
        if not target.exists():
            return True
        try:
            shutil.rmtree(target)
            return True
        except OSError:
            job["view"]["cache_cleanup_error"] = "Не удалось полностью удалить отозванные рабочие файлы."
            return False

    def retire(self, job):
        changed = False
        for row in job["view"].get("utterances", []):
            task = row.get("continuation", {})
            if task.get("status") in ("waiting", "resuming"):
                task.update(
                    status="cancelled",
                    outcome=None,
                    reason_code="cancelled",
                    remaining_ms=0,
                    version=task["version"] + 1,
                )
                changed = True
        if changed:
            self.store._record(job, "utterance.cancelled")
        if job.get("audio"):
            job["audio"].close()
        if job.get("original_audio"):
            job["original_audio"].close()
        target = job.get("generation_directory")
        # Queuing after the running inference ensures no producer still writes here.
        if target:
            drivers = tuple(job.get("_drivers", ()))
            released = threading.Event()
            self.store.tasks.put(released.set)

            def cleanup_when_idle():
                for thread in drivers:
                    thread.join()
                released.wait()
                self.cleanup(job, target)

            threading.Thread(target=cleanup_when_idle, daemon=True, name="retire-playback").start()

    def prune(self, job):
        cutoff = job["view"]["playback"]["position_s"] - 120
        expired = [part for part in job.get("parts", []) if part["end_s"] <= cutoff]
        if not expired:
            return
        for part in expired:
            folder = part["directory"].resolve()
            dropped = {
                key
                for key, item in job["artifacts"].items()
                if item["path"].resolve().is_relative_to(folder)
            }
            job["artifacts"] = {
                key: item for key, item in job["artifacts"].items() if key not in dropped
            }
            for row in job["view"]["utterances"]:
                row["clips"] = [c for c in row.get("clips", []) if c["artifact_id"] not in dropped]
            job["view"]["outputs"] = {
                key: clip
                for key, clip in job["view"]["outputs"].items()
                if clip["artifact_id"] not in dropped
            }
            self.cleanup(job, folder)
        job["parts"] = [part for part in job["parts"] if part not in expired]

    def audio(self, job, key, generation, original=False):
        from engine.audio_translation.sessions import APIError

        if job["cancelled"].is_set() or generation != job["view"]["generation"]:
            raise APIError("Версия дорожки устарела.", 410, "generation_expired")
        if not key or not secrets.compare_digest(key, job["media_key"]):
            raise APIError("Доступ запрещён.", 403, "forbidden")
        if original and "original_audio" not in job:
            raise APIError("Оригинал этой дорожки недоступен.", 404)
        return job["original_audio" if original else "audio"], job["cancelled"]
