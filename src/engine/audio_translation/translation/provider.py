"""Owned local LLM provider; no import of the legacy application."""

import json, os, re, socket, subprocess, time, urllib.request
from pathlib import Path
from engine.audio_translation.model_io import decode_response, encode_request
from engine.shared.model_paths import ollama_directory

MODEL = "hf.co/Vikhrmodels/QVikhr-3-8B-Instruction-GGUF:Q8_0"
NUM_BATCH = 512


def flash_attention_for(model, *, platform=os.name):
    """kadr-v5-runner-001: avoid the failing CUDA prefill path on Windows QVikhr Q8."""
    return not (
        platform == "nt" and model == MODEL and os.getenv("KADR_Q8_DISABLE_FLASH_ATTENTION") == "1"
    )


def corroborated(row):
    """Matching independent text protects quiet dialogue/lyrics from an over-eager veto."""
    if row.get("confirmed"):
        return True
    words = re.findall(r"\w+", row["text"].casefold())
    hint = re.findall(r"\w+", row.get("subtitle_hint", "").casefold())
    return (
        row.get("subtitle_kind") in ("speech", "lyrics")
        and (len(words) > 1 or sum(map(len, words)) >= 5)
        and bool(words)
        and any(hint[i : i + len(words)] == words for i in range(len(hint) - len(words) + 1))
    )


class Translator:
    def __init__(self, directory, check, model=MODEL, *, ollama_models=None):
        self.check, self.model_id = check, model
        executable = ollama_directory() / "ollama.exe"
        if not executable.is_file():
            raise ValueError("В выбранном каталоге Ollama нет ollama.exe.")
        models_directory = os.environ.get("OLLAMA_MODELS") or ollama_models
        if not models_directory:
            raise ValueError("Укажите каталог моделей Ollama в OLLAMA_MODELS.")
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        # A private serve process gets paths and GPU selection, not credentials,
        # proxy settings, browser origins or unrelated Ollama configuration.
        allowed = {
            "SYSTEMROOT",
            "WINDIR",
            "SYSTEMDRIVE",
            "PATH",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "HOME",
            "LOCALAPPDATA",
            "APPDATA",
            "CUDA_VISIBLE_DEVICES",
            "HIP_VISIBLE_DEVICES",
            "ROCR_VISIBLE_DEVICES",
            "GGML_VK_VISIBLE_DEVICES",
        }
        environment = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        environment.update(
            OLLAMA_MODELS=str(models_directory),
            OLLAMA_HOST=self.url,
            OLLAMA_NO_CLOUD="1",
            OLLAMA_MAX_LOADED_MODELS="1",
            OLLAMA_NUM_PARALLEL="2" if model == MODEL else "1",
            LLAMA_ARG_CONT_BATCHING="1",
            OLLAMA_CONTEXT_LENGTH="4096",
            OLLAMA_KEEP_ALIVE="-1",
            OLLAMA_FLASH_ATTENTION=str(int(flash_attention_for(self.model_id))),
        )
        self.log = (Path(directory) / "translator.log").open("ab")
        self.process = subprocess.Popen(
            [str(executable), "serve"],
            env=environment,
            stdout=self.log,
            stderr=self.log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            for _ in range(100):
                self.check()
                if self.process.poll() is not None:
                    raise ValueError("Не запустилась локальная модель перевода.")
                try:
                    with urllib.request.urlopen(self.url + "/api/tags", timeout=0.5) as response:
                        models = json.load(response)["models"]
                    selected = next((m for m in models if m["name"] == self.model_id), None)
                    if selected is None:
                        raise ValueError("Не установлена модель локального перевода: " + self.model_id)
                    self.inference = dict(
                        backend="ollama",
                        version=self._server_version(),
                        model=self.model_id,
                        model_digest=selected.get("digest"),
                        flash_attention_requested=environment["OLLAMA_FLASH_ATTENTION"] == "1",
                        parallel_requested=int(environment["OLLAMA_NUM_PARALLEL"]),
                        continuous_batching_requested=True,
                        num_batch=NUM_BATCH,
                    )
                    break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.1)
            else:
                raise ValueError("Локальная модель перевода не ответила.")
        except BaseException:
            self.close()
            raise

    def _server_version(self):
        # Query the private daemon once. Older builds may not provide this endpoint.
        try:
            with urllib.request.urlopen(self.url + "/api/version", timeout=0.5) as response:
                reply = json.load(response)
            version = reply.get("version") if isinstance(reply, dict) else None
            return version if isinstance(version, str) and len(version) <= 80 else None
        except (OSError, ValueError):
            return None

    def preload(self):
        import queue, threading

        payload = dict(
            model=self.model_id,
            stream=False,
            keep_alive=-1,
            options=dict(num_ctx=4096, num_batch=NUM_BATCH),
        )
        request = urllib.request.Request(
            self.url + "/api/generate",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.check()
        results = queue.Queue(maxsize=1)

        def load():
            try:
                with urllib.request.urlopen(request, timeout=150) as response:
                    json.load(response)
                results.put((True, None))
            except BaseException as error:
                results.put((False, error))

        threading.Thread(target=load, daemon=True).start()
        stop = time.monotonic() + 150
        while True:
            self.check()
            if time.monotonic() >= stop:
                raise ValueError("Истекло время прогрева локальной модели перевода.")
            try:
                ok, error = results.get(timeout=0.1)
            except queue.Empty:
                continue
            self.check()
            if not ok:
                raise error
            return

    def _chat(self, system, data, schema):
        payload = dict(
            model=self.model_id,
            stream=False,
            format=schema,
            keep_alive=-1,
            think=False,
            options=dict(temperature=0, num_ctx=4096, num_batch=NUM_BATCH, num_predict=1600),
            messages=[
                dict(role="system", content=system),
                dict(role="user", content=json.dumps(data, ensure_ascii=False)),
            ],
        )
        request = urllib.request.Request(
            self.url + "/api/chat",
            data=encode_request(payload),
            headers={"Content-Type": "application/json"},
        )
        self.check()
        with urllib.request.urlopen(request, timeout=150) as response:
            result = decode_response(decode_response(response.read())["message"]["content"])
        self.check()
        return result

    def close(self):
        process = getattr(self, "process", None)
        if process and process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=10,
                )
            else:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        if getattr(self, "log", None):
            self.log.close()
