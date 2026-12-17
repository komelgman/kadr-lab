"""Strict public commands; file identity and session ownership remain domain gates."""

from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from engine.context.subtitles.contracts import SubtitleOptions

Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Nonnegative = Annotated[Number, Field(ge=0)]
Index = Annotated[int, Field(strict=True, ge=0)]


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class ProfileRef(Contract):
    id: Literal["ru-single-voice-react"]
    version: Literal["5"]


PROFILES = [ProfileRef(id="ru-single-voice-react", version="5").model_dump()]


class ReactV5Options(Contract):
    reason_mode: Literal["local", "decisions"] = "local"
    assemble: bool = True
    reconcile: bool = True


def react_options(profile, options=None):
    """Return the effective, versioned settings for session and experiment snapshots."""
    ProfileRef.model_validate(profile)
    return ReactV5Options.model_validate(options or {}).model_dump()


class RecordingOptions(Contract):
    save_text: bool = False
    save_inputs: bool = False
    save_stage_audio: list[
        Literal["original", "speech", "background", "tts_before_fit", "tts_after_fit", "mix"]
    ] = Field(default_factory=list)

    @model_validator(mode="after")
    def permissions(self):
        if self.save_inputs and not self.save_text:
            raise ValueError("Input recording requires text recording.")
        if len(set(self.save_stage_audio)) != len(self.save_stage_audio):
            raise ValueError("Audio stages must be unique.")
        return self


class FileSource(Contract):
    kind: Literal["file"]
    path: str = Field(min_length=1, max_length=32768)
    audio_stream_index: Index | None = None
    expected_signature: (
        Annotated[list[Annotated[int, Field(strict=True)]], Field(min_length=4, max_length=4)] | None
    ) = None


class PCMStream(Contract):
    kind: Literal["pcm_stream"]
    path: str = Field(min_length=1, max_length=32768)
    start_s: Nonnegative
    end_s: Annotated[Number, Field(gt=0, le=86400)]
    audio_stream_index: Index
    video_signature: (
        Annotated[list[Annotated[int, Field(strict=True)]], Field(min_length=4, max_length=4)] | None
    ) = None


class TorrServerCommand(Contract):
    kind: Literal["torrserver"]
    server: str = Field(min_length=8, max_length=2048, repr=False)
    torrent_hash: str = Field(pattern=r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$", repr=False)
    file_index: int = Field(strict=True, gt=0, le=2147483647)
    size: int = Field(strict=True, gt=0, le=9223372036854775807)
    authorization: str | None = Field(
        default=None, pattern=r"^Basic [A-Za-z0-9+/]+={0,2}$", max_length=4096, repr=False
    )
    audio_stream_index: Index | None = None


class SceneRange(Contract):
    from_s: Nonnegative
    to_s: Nonnegative

    @model_validator(mode="after")
    def ordered(self):
        if not 0 < self.to_s - self.from_s <= 60:
            raise ValueError("Scene must span at most 60 seconds.")
        return self


class Playback(Contract):
    position_s: Nonnegative = 0
    rate: Annotated[Number, Field(gt=0)] = 1
    paused: bool = False


class LaunchCommand(Contract):
    profile: ProfileRef
    react_v5: ReactV5Options | None = None

    @model_validator(mode="after")
    def explicit_options(self):
        if "react_v5" in self.model_fields_set and self.react_v5 is None:
            raise ValueError("Explicit settings must be an object.")
        return self


class ResolutionFields(Contract):
    recording: RecordingOptions = Field(default_factory=RecordingOptions)
    subtitles: SubtitleOptions | None = None
    video_signature: Annotated[
        list[Annotated[int, Field(strict=True)]], Field(min_length=4, max_length=4)
    ]


class SessionFields(Contract):
    client: Literal["lab", "kadr"]
    mode: Literal["playback"]
    source: Annotated[FileSource | PCMStream | TorrServerCommand, Field(discriminator="kind")]
    range: SceneRange | None = None
    playback: Playback | None = None
    recording: RecordingOptions | None = None
    subtitles: SubtitleOptions | None = None

    @model_validator(mode="after")
    def mode_fields(self):
        if "range" in self.model_fields_set and (
            self.range is None or "playback" in self.model_fields_set
        ):
            raise ValueError("Scene requires a range and no playback fields.")
        if "playback" in self.model_fields_set and self.playback is None:
            raise ValueError("Playback must be an object.")
        return self


class ProfileResolution(ResolutionFields, LaunchCommand):
    pass


class SessionCommand(SessionFields, LaunchCommand):
    pass


class StageCommand(Contract):
    stage: Literal["translation", "synthesis", "mix"]
    utterance_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def selection(self):
        if (self.stage == "synthesis") != (
            "utterance_id" in self.model_fields_set and self.utterance_id is not None
        ):
            raise ValueError("Only synthesis requires an utterance.")
        if self.stage != "synthesis" and "utterance_id" in self.model_fields_set:
            raise ValueError("Unexpected utterance.")
        return self


class PlaybackCommand(Contract):
    command_seq: Annotated[int, Field(strict=True, ge=1)]
    action: Literal["seek", "select_audio_stream"] | None = None
    position_s: Nonnegative | None = None
    rate: Annotated[Number, Field(gt=0)] | None = None
    paused: bool | None = None
    audio_stream_index: Index | None = None

    @model_validator(mode="after")
    def action_fields(self):
        fields = self.model_fields_set - {"command_seq"}
        if not fields or any(getattr(self, k) is None for k in fields):
            raise ValueError("Empty command.")
        if self.action == "seek" and self.position_s is None:
            raise ValueError("Seek needs a position.")
        if self.action == "select_audio_stream" and self.audio_stream_index is None:
            raise ValueError("Track selection needs an index.")
        if self.action != "select_audio_stream" and "audio_stream_index" in fields:
            raise ValueError("Unexpected stream index.")
        return self


class ReplicaResult(Contract):
    # Stage-specific diagnostics are owned by their feature, not the command API.
    model_config = ConfigDict(strict=True, extra="allow", hide_input_in_errors=True)
    utterance_id: str = Field(min_length=1, max_length=128)
    start_s: Nonnegative
    end_s: Nonnegative

    @model_validator(mode="after")
    def ordered(self):
        if self.end_s <= self.start_s:
            raise ValueError("Invalid utterance interval.")
        return self


class ArtifactResult(Contract):
    stage: Literal["original", "speech", "background", "tts_before_fit", "tts_after_fit", "mix"]
    path: str = Field(min_length=1)
    duration_s: Nonnegative
    offset_s: Nonnegative = 0
    utterance_id: str | None = None


class StageResult(Contract):
    utterances: list[ReplicaResult]
    artifacts: list[ArtifactResult] = Field(default_factory=list)
    language: str | None = None
    source_duration_s: Nonnegative | None = None
    audio_stream_index: Index | None = None
    audio_streams: list[dict] | None = None
    ready_from_s: Nonnegative | None = None
    ready_until_s: Nonnegative | None = None
    audio_start_s: Nonnegative | None = None
    mixed_utterances: Index | None = None
    voice: dict | None = None
    models: dict | None = None
    reasoning: dict | None = None
    execution_stats: dict | None = None


class ModelAssets(Contract):
    asr: str = Field(min_length=1)
    demucs: str = Field(min_length=1)
    zonos_root: str = Field(min_length=1)
    zonos_runtime: str = Field(min_length=1)
    source_analysis: str = Field(min_length=1)
    diarization: str | None = Field(default=None, min_length=1)


def validate_command(model, payload):
    """Do not expose Pydantic input values, paths or validation internals in API errors."""
    from pydantic import ValidationError
    from engine.audio_translation.sessions import APIError

    try:
        return model.model_validate(payload)
    except ValidationError as error:
        field = error.errors(include_input=False, include_context=False)[0]["loc"]
        if field and field[0] == "profile":
            message, code = "Недоступная версия профиля.", "profile_incompatible"
        elif field and field[0] == "recording":
            message, code = "Неверные настройки записи.", "invalid_recording"
        elif field and field[0] == "range":
            message, code = "Выберите отрезок длительностью от 0 до 60 секунд.", "invalid_interval"
        elif "audio_stream_index" in field:
            message, code = "Неверный индекс аудиодорожки.", "invalid_stream"
        else:
            message, code = "Неверные параметры запроса.", "invalid_request"
        raise APIError(message, code=code) from None
