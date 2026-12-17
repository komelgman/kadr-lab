"""Load the translator once per resident runtime."""


def prepare(runtime, job, report, check):
    from engine.shared.instrumentation import observe
    from engine.audio_translation.translation.transport import make_translator

    engine = runtime.ensure(job, report, check)
    if engine.translator is not None and engine.translator.process.poll() is None:
        return
    if engine.translator is not None:
        engine.translator.close()
        engine.translator = None
    with observe(job, "runtime.load_llm", "translation") as operation:
        report("Загружаем и прогреваем локальную модель перевода…")
        options = dict(model=runtime.llm_model) if hasattr(runtime, "llm_model") else {}
        if hasattr(runtime, "components"):
            options["ollama_models"] = runtime.components / "ollama"
        translator = make_translator(engine.runtime_directory, lambda: runtime.check(), **options)
        try:
            translator.preload()
            check()
        except BaseException:
            translator.close()
            raise
        engine.translator = translator
        operation.result = dict(process_id=translator.process.pid)
