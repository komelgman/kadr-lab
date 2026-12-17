"""Single-question Reason. Network access requires an explicit per-session choice."""

import json
import os
import socket
import threading
import time
from concurrent.futures import Future
from http.client import HTTPSConnection
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from engine.shared.instrumentation import observe
from engine.audio_translation.model_io import decode_response, encode_request

from .prompts import LOCAL_SYSTEM, LOCAL_QUESTION

MODEL = "gpt-6-luna"


class Cut(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    name: Literal["cut"]
    type: Literal["predicate"]
    probability: float = Field(ge=0, le=1)


class Check(BaseModel):
    model_config = ConfigDict(strict=True)
    name: Literal["check"]
    type: Literal["choice"]
    choice: Literal["same", "conflict", "noise"]


class Reply(BaseModel):
    model_config = ConfigDict(strict=True)
    model: Literal["gpt-6-luna"]
    answers: list[Cut | Check] = Field(min_length=1, max_length=1)


class LocalAnswer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    answer: Literal["0", "1"]


LOCAL_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string", "enum": ["0", "1"]}},
    "required": ["answer"],
    "additionalProperties": False,
}


def request(payload, timeout, cancelled, sockets, replies):
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Для OpenAI Decisions нужен OPENAI_API_KEY в окружении движка.")
    conn = HTTPSConnection("api.openai.com", timeout=min(timeout, 90.0))
    try:
        conn.connect()
        sockets.append(conn.sock)
        if cancelled.is_set():
            raise InterruptedError()
        conn.auto_open = False
        conn.request(
            "POST",
            "/v1/decisions",
            encode_request(payload),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        with conn.getresponse() as response:
            if response.status != 200:
                raise RuntimeError(f"OpenAI Decisions HTTP {response.status}")
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError("Oversized Decisions reply.")
            replies.append(raw)
            answer = Reply.model_validate(decode_response(raw)).answers[0]
        if answer.name != payload["questions"][0]["name"]:
            raise ValueError("Unexpected Reason answer.")
        return answer.probability >= 0.5 if isinstance(answer, Cut) else answer.choice
    finally:
        conn.close()


def _remote(payload, timeout, check, replies):
    """Release the coordinator on seek, even when the peer stops sending bytes."""
    timeout = min(timeout, 90.0)
    expires = time.monotonic() + timeout
    result = Future()
    cancelled = threading.Event()
    sockets = []

    def send():
        try:
            result.set_result(request(payload, timeout, cancelled, sockets, replies))
        except Exception as error:  # noqa: BLE001 - propagate worker exceptions to the caller
            result.set_exception(error)

    check()
    threading.Thread(target=send, daemon=True, name="reason-decision").start()
    try:
        while not result.done():
            check()
            remaining = expires - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            try:
                result.exception(timeout=min(0.05, remaining))
            except TimeoutError:
                continue
        check()
        if time.monotonic() >= expires:
            raise TimeoutError()
        return result.result()
    finally:
        cancelled.set()
        if not result.done():
            for sock in sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


def decide(translator, mode, question, text, timeout, check=lambda: None):
    if mode == "decisions":
        payload = {"model": MODEL, "input": text, "questions": [question]}
        job = getattr(translator, "measurements", None)
        ids = list((getattr(translator, "trace_map", None) or {}).values())
        replies = []
        with observe(
            job if job is not None else {},
            "llm.decisions",
            "translation",
            ids,
            input=payload,
            parameters={"model": MODEL},
        ) as capture:
            try:
                value = _remote(payload, timeout, check, replies)
            finally:
                if replies:
                    capture.raw = replies[0].decode("utf-8", errors="replace")
            if replies:
                capture.result = json.loads(capture.raw)
                usage = capture.result.get("usage")
                if isinstance(usage, dict):
                    capture.usage = {
                        "prompt_tokens": usage.get("input_tokens"),
                        "completion_tokens": usage.get("output_tokens"),
                    }
            return value
    if mode != "local":
        raise ValueError("Unknown Reason mode.")
    name = question["name"]
    translator.trace_kind = "llm.v5_reason"
    raw = translator._chat(LOCAL_SYSTEM[name], text + "\n" + LOCAL_QUESTION[name], LOCAL_SCHEMA)
    selected = LocalAnswer.model_validate(raw).answer == "1"
    if name == "cut":
        return selected
    return "conflict" if selected else "same"
