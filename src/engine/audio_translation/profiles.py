"""Resolve profile defaults and prepared text bindings without opening a session."""

from engine import VERSION
from engine.contracts import ProfileResolution, validate_command
from engine.shared.errors import APIError


def configuration_for(runtime, profile, subtitles=False, react_v5=None):
    from engine.audio_translation.workflows import configuration

    config = configuration(profile)
    from engine.contracts import react_options

    options = react_options(profile, react_v5)
    config.update(
        engine_version=VERSION,
        model_revisions=runtime.get("model_revisions", dict(status="not_reported")),
        features=dict(
            translation_check=True,
            participants=False,
            react=True,
            dialogue_memory=True,
            subtitles=subtitles,
        ),
        react_v5_options=options,
    )
    return config


def resolve(store, body):
    from engine.shared.source_identity import VideoBinding

    command = validate_command(ProfileResolution, body).model_dump(exclude_none=True)
    options = command.get("subtitles")
    active = bool(options and options["mode"] != "none")
    sources = []
    if active:
        binding = VideoBinding(tuple(command["video_signature"]))
        try:
            sources = [s.summary() for s in store.subtitles.bind(options, binding)]
        except ValueError as error:
            raise APIError(str(error), 422, "invalid_subtitle_binding") from None
    runtime = (
        store.pipeline.history_configuration()
        if hasattr(store.pipeline, "history_configuration")
        else {}
    )
    config = configuration_for(runtime, command["profile"], active, command.get("react_v5"))
    return dict(configuration=config, recording=command["recording"], subtitle_sources=sources)
