"""History commands through the engine HTTP adapter."""
def dispatch(engine,action,args):
    if action == "history/monitoring/start":
        if args:
            raise ValueError("Для запуска стенда параметры не нужны.")
        from .monitoring import start
        return start(engine.root)

    if action == "history/telemetry":
        from . import telemetry
        return telemetry.dispatch(engine,args)

    if action == "workflows":
        return engine.workflows()

    if action == "history/artifacts":
        return engine.history_artifacts(args.get("session_id"),args.get("filters"))

    if action == "history/trace":
        return engine.history_trace(args.get("session_id"),args.get("filters"))

    if action == "history/list":
        return engine.history_list(args.get("filters"))

    if action == "history/delete":
        return engine.history_delete(args)

    if action == "history/session":
        return engine.history_session(args.get("session_id"),args.get("generation"))

    if action == "history/utterance":
        return engine.history_utterance(args.get("session_id"),args.get("utterance_id"),args.get("generation"),args.get("revision_id"))

    raise ValueError("Неизвестная команда.")
