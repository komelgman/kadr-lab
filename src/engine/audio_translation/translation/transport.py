"""OpenAI-compatible transport over the existing private Kadr translator."""

import json
from http.client import HTTPException
from contextlib import nullcontext
from engine.audio_translation.history.trace import Capture
from engine.audio_translation.model_io import decode_response, encode_request
from engine.audio_translation.translation.provider import NUM_BATCH
import queue
import threading
import time
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def openai_chat(
    url,
    model,
    system,
    data,
    schema,
    check,
    abort,
    trace=None,
    utterance_ids=(),
    kind="llm.chat",
    measurements=None,
):
    check()
    payload = dict(
        model=model,
        stream=False,
        temperature=0,
        max_tokens=1800,
        reasoning_effort="none",
        response_format=dict(
            type="json_schema", json_schema=dict(name="kadr_result", strict=True, schema=schema)
        ),
        messages=[
            dict(role="system", content=system),
            dict(role="user", content=json.dumps(data, ensure_ascii=False, allow_nan=False)),
        ],
    )
    results = queue.Queue(maxsize=1)

    def request():
        try:
            req = Request(
                url + "/v1/chat/completions",
                data=encode_request(payload),
                headers={"Content-Type": "application/json"},
            )
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=90) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError("Слишком большой ответ модели.")
            results.put((True, raw))
        except HTTPException:
            results.put((False, ValueError("Прерван или повреждён HTTP-ответ модели.")))
        except BaseException as error:
            results.put((False, error))

    context = (
        trace.operation(kind, "translation", utterance_ids, input=payload, instructions=system)
        if trace
        else nullcontext(Capture())
    )
    from engine.shared.measurements import measuring

    with context as operation, measuring(measurements, kind, operation):
        thread = threading.Thread(target=request, daemon=True)
        thread.start()
        while True:
            try:
                check()
            except InterruptedError:
                abort()
                raise
            try:
                ok, value = results.get(timeout=0.1)
            except queue.Empty:
                continue
            check()
            if not ok:
                raise value
            operation.raw = value.decode("utf-8")
            envelope = decode_response(value)
            if not isinstance(envelope, dict):
                raise ValueError("Некорректная структура ответа модели.")
            operation.usage = envelope.get("usage")
            choices = envelope.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise ValueError("Ответ модели не содержит результата.")
            first = choices[0]
            message = first.get("message")
            if not isinstance(message, dict) or not isinstance(message.get("content"), str):
                raise ValueError("Ответ модели не содержит текстового результата.")
            if first.get("finish_reason") == "length":
                raise ValueError("Модель исчерпала лимит ответа. Выберите более короткий отрезок.")
            result = decode_response(message["content"])
            if not isinstance(result, dict):
                raise ValueError("Результат модели должен быть объектом JSON.")
            operation.result = result
            return result


def checked_request(job, kind, check):
    if (
        not job
        or "react_v5" not in job
        or "_optional_until" not in job
        or kind
        not in ("llm.v5_reason", "llm.semantic_context", "llm.v5_translation_check", "llm.v5_reconcile")
    ):
        return check
    deadline = job["_optional_until"] - job.get("_delivery_reserve", 0.0)

    def bounded():
        check()
        if time.monotonic() >= deadline:
            raise TimeoutError("Optional V5 refinement exhausted its budget.")

    return bounded


class RunnerError(ValueError):
    def __init__(self, status):
        self.status = status
        self.code = f"local_http_{status}"
        super().__init__(f"Ошибка локального LLM-запроса (HTTP {status}).")


def required_translation(request, check):
    """One new traced request if Ollama lost its runner. Never replay a stale job."""
    try:
        return request()
    except RunnerError as error:
        if error.status not in (500, 502, 503, 504):
            raise
    check()
    return request()


def make_translator(directory, check, *, model=None, ollama_models=None):
    from engine.audio_translation.translation.provider import Translator

    # Shallow slot copies share the same native backend. A cancelled connect or
    # read may outlive the caller. Do not spend another optional request on it.
    draining = set()
    drain_lock = threading.Lock()

    def pending(worker):
        with drain_lock:
            draining.add(worker)

    class LocalTranslator(Translator):
        def evaluator_chat(self, phase, system, payload, schema, limit, check):
            with drain_lock:
                draining.difference_update([w for w in draining if not w.is_alive()])
                if draining:
                    raise TimeoutError("Previous evaluator request is still draining")

            def current():
                self.check()
                check()

            return resident_chat(
                self.url,
                self.model_id,
                system,
                payload,
                schema,
                current,
                trace=getattr(self, "trace", None),
                utterance_ids=list(self.trace_map.values()),
                kind="llm.eo_" + phase,
                measurements=self.measurements,
                eo_limit=limit,
                on_abandoned=pending,
            )

        def resident_chat(self, system, data, schema):
            from engine.context.subtitles.prompt import pack

            system, data = pack(system, data)
            targets = data.get("targets", []) if isinstance(data, dict) else ()
            ids = [getattr(self, "trace_map", {}).get(str(r.get("id"))) for r in targets]
            if not any(ids) and "react_v5" in (getattr(self, "measurements", None) or {}):
                ids = list(dict.fromkeys(getattr(self, "trace_map", {}).values()))
            check = checked_request(
                getattr(self, "measurements", None), getattr(self, "trace_kind", None), self.check
            )
            return resident_chat(
                self.url,
                self.model_id,
                system,
                data,
                schema,
                check,
                trace=getattr(self, "trace", None),
                utterance_ids=[i for i in ids if i],
                kind=getattr(self, "trace_kind", "llm.react_translation"),
                measurements=getattr(self, "measurements", None),
            )

        def _chat(self, system, data, schema):
            from engine.context.subtitles.prompt import pack

            if isinstance(data, str) and "react_v5" in (getattr(self, "measurements", None) or {}):
                fields = {}
            else:
                system, data = pack(system, data)
                fields = data
            ids = [
                getattr(self, "trace_map", {}).get(str(r.get("id")))
                for r in fields.get("lines", fields.get("targets", []))
                if isinstance(r, dict)
            ]
            ids.extend(
                r["question_id"]
                for r in fields.get("questions", [])
                if isinstance(r, dict) and isinstance(r.get("question_id"), str)
            )
            if not any(ids):
                known = {
                    value
                    for value in getattr(self, "trace_map", {}).values()
                    if isinstance(value, str) and value
                }
                if len(known) == 1:
                    ids.extend(known)
            if "react_v5" in (getattr(self, "measurements", None) or {}):
                kind = getattr(self, "trace_kind", "llm.chat")
                check = checked_request(self.measurements, kind, self.check)

                def request():
                    return resident_chat(
                        self.url,
                        self.model_id,
                        system,
                        data,
                        schema,
                        check,
                        trace=getattr(self, "trace", None),
                        utterance_ids=[i for i in ids if i],
                        kind=kind,
                        measurements=self.measurements,
                    )

                return (
                    required_translation(request, check) if kind == "llm.v5_translation" else request()
                )
            return openai_chat(
                self.url,
                self.model_id,
                system,
                data,
                schema,
                self.check,
                self.close,
                trace=getattr(self, "trace", None),
                utterance_ids=[i for i in ids if i],
                kind=getattr(self, "trace_kind", "llm.chat"),
                measurements=getattr(self, "measurements", None),
            )

    options = {}
    if model is not None:
        options["model"] = model
    if ollama_models is not None:
        options["ollama_models"] = ollama_models
    return LocalTranslator(directory, check, **options)


def resident_chat(
    url,
    model,
    system,
    data,
    schema,
    check,
    *,
    trace=None,
    utterance_ids=(),
    kind="llm.react_translation",
    measurements=None,
    eo_limit=None,
    on_abandoned=None,
):
    """Cancel one native Ollama request; model/server lifetime belongs to runtime.prepare."""
    from http.client import HTTPConnection
    from urllib.parse import urlsplit
    import socket

    address = urlsplit(url)
    if address.scheme != "http" or address.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Требуется локальный LLM endpoint.")
    payload = dict(
        model=model,
        stream=False,
        format=schema,
        keep_alive=-1,
        think=False,
        options=dict(temperature=0, num_ctx=4096, num_batch=NUM_BATCH, num_predict=1600),
        messages=[
            dict(role="system", content=system),
            dict(
                role="user",
                content=data
                if isinstance(data, str)
                else json.dumps(data, ensure_ascii=False, allow_nan=False),
            ),
        ],
    )
    if eo_limit is not None:
        payload["options"].update(num_predict=eo_limit, seed=23)
    connection = HTTPConnection(address.hostname, address.port, timeout=90)
    cancelled = threading.Event()
    sockets = []
    results = queue.Queue(maxsize=1)

    def request():
        try:
            connection.connect()
            sockets.append(connection.sock)
            if cancelled.is_set():
                return
            connection.request(
                "POST", "/api/chat", encode_request(payload), {"Content-Type": "application/json"}
            )
            with connection.getresponse() as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if response.status != 200:
                    raise RunnerError(response.status)
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError("Превышен размер ответа локальной LLM.")
            results.put((True, raw))
        except BaseException as error:
            results.put((False, error))
        finally:
            connection.close()

    context = (
        trace.operation(kind, "translation", utterance_ids, input=payload, instructions=system)
        if trace
        else nullcontext(Capture())
    )
    from engine.shared.measurements import measuring

    check()
    with context as operation, measuring(measurements, kind, operation):
        worker = threading.Thread(target=request, daemon=True)
        worker.start()
        received = False
        try:
            while True:
                check()
                try:
                    ok, value = results.get(timeout=0.05)
                    received = True
                except queue.Empty:
                    continue
                check()
                if not ok:
                    raise value
                operation.raw = value.decode("utf-8")
                envelope = decode_response(operation.raw)
                message = envelope.get("message") if isinstance(envelope, dict) else None
                if not isinstance(message, dict) or not isinstance(message.get("content"), str):
                    raise ValueError("Некорректный ответ локальной модели.")
                operation.usage = dict(
                    prompt_tokens=envelope.get("prompt_eval_count"),
                    completion_tokens=envelope.get("eval_count"),
                )
                if envelope.get("done_reason") == "length":
                    raise ValueError("Модель исчерпала лимит ответа.")
                if eo_limit is not None and envelope.get("done_reason") != "stop":
                    raise ValueError("Незавершённый ответ проверки перевода.")
                result = decode_response(message["content"])
                if not isinstance(result, dict):
                    raise ValueError("Ожидался объект JSON от переводчика.")
                operation.result = result
                return result
        finally:
            if on_abandoned is not None and not received:
                on_abandoned(worker)
            cancelled.set()
            for sock in sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            connection.close()
