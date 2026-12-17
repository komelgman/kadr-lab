"""Public execution facade. Only the media process imports the GPU backends."""

import os
from types import SimpleNamespace
from engine import VERSION
from engine.media.config import MediaConfig
from engine.media.recognition.acoustic import acoustic_profile
from engine.media.recognition.diarization import profile as diarization_profile
from engine.context.client import ContextClient
from engine.shared.instrumentation import observe
from engine.media.client import MediaClient


class LocalPipeline(MediaConfig):
    def context_service(self, directory):
        return ContextClient(directory, self.media, allowed=self.allowed_subtitle_catalogs)

    def __init__(self, *args, llm_model=None, allowed_subtitle_catalogs=(), **options):
        from engine.shared.catalog_policy import catalog_ids

        self.allowed_subtitle_catalogs = tuple(catalog_ids(allowed_subtitle_catalogs))
        from engine.audio_translation.translation.provider import MODEL

        self.llm_model = llm_model or MODEL
        self.engine = None
        super().__init__(*args, **options)
        self.media = MediaClient(
            components=self.components,
            voice_bank=self.voice_bank,
            runtime_directory=self.runtime_directory,
            model_assets=self.assets,
        )

    def history_configuration(self):
        from engine.media.recognition.reproducibility import SEPARATION_SEED, SEPARATION_SHIFTS
        from engine.audio_translation.translation.provider import flash_attention_for

        # Keep existing experiment fingerprints intact for the original runner.
        llm = dict(model=self.llm_model, revision=None)
        if not flash_attention_for(self.llm_model):
            llm["flash_attention"] = False
        return dict(
            engine_version=VERSION,
            policy="react_v5",
            model_revisions=dict(
                asr=dict(model="whisper-large-v3-turbo", revision=None),
                separation=dict(
                    model="htdemucs",
                    revision=None,
                    shifts=SEPARATION_SHIFTS,
                    random_seed=SEPARATION_SEED,
                ),
                llm=llm,
                tts=dict(model="ZONOS3-Mini", backend="fast", revision=None),
                source_analysis=dict(**diarization_profile(), **acoustic_profile()),
                status="exact_weight_hashes_unavailable",
            ),
        )

    def source_audio(self, job):
        from engine.audio_translation.playback.source_audio import SourceAudio

        return SourceAudio(
            job["source"],
            job["track"],
            job["view"]["audio_start_s"],
            job["view"]["source_duration_s"],
            job["signature"],
        )

    def describe(self, source):
        return self.media.describe(source)

    def ensure(self, job, report, check):
        self.check, self.report = check, report
        check()
        if self.engine is None:
            directory = self.runtime_directory or job["directory"] / "runtime"
            directory.mkdir(parents=True, exist_ok=True)
            self.engine = SimpleNamespace(runtime_directory=directory, translator=None, generate=None)
        return self.engine

    def warmup_state(self):
        ready = self.media.ready
        live = self.media.worker.pid is not None and self.media.worker.pid == ready.get("pid")
        process = getattr(getattr(self.engine, "translator", None), "process", None)
        return dict(
            audio=live and bool(ready.get("audio")),
            llm=process is not None and process.poll() is None,
            tts=live and bool(ready.get("tts")),
            source_analysis=live and bool(ready.get("source_analysis")),
        )

    def prepare_graph(self, job, report, check, *, stage=None):
        from engine.audio_translation.translation.service import prepare

        with observe(job, "runtime.prepare", stage or "recognition") as op:
            control = self.ensure(job, report, check)
            ready = self.media.run("prepare", job, report, check, stage=stage)
            control.generate = True if ready["tts"] else None
            if stage != "recognition":
                prepare(self, job, report, check)
            check()
            op.result = dict(
                process_id=os.getpid(),
                media_process_id=self.media.worker.pid,
                source_analysis="ready" if ready["source_analysis"] else "unavailable",
                llm_process_id=getattr(getattr(control.translator, "process", None), "pid", None),
                inference=getattr(control.translator, "inference", None),
                synthesis_ready=ready["tts"],
            )

    def recognize(self, job, report, check):
        return self.media.run("recognize", job, report, check)

    def translate(self, job, report, check):
        from engine.audio_translation.translation.scene import run

        return run(self, job, report, check)

    def synthesize(self, job, utterance_id, report, check):
        return self.media.run("synthesize", job, report, check, utterance_id=utterance_id)

    def prepare_mix(self, job, report, check):
        return self.media.run("prepare_mix", job, report, check)

    def mix(self, job, report, check):
        return self.media.run("mix", job, report, check)

    def close(self):
        try:
            self.media.close()
        finally:
            if self.engine and self.engine.translator:
                self.engine.translator.close()
            self.engine = None
