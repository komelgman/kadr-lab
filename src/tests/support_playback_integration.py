"""A fake media backend tests the actual playback path and PCM continuity."""

import threading
from types import SimpleNamespace

from engine.audio_translation.playback.audio import RATE
from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
from tests.support_cycle import Model


class Pipeline:
    def __init__(self, events):
        self.events = events
        self.model = Model()
        self.engine = SimpleNamespace(translator=self.model)
        self.v5_costs = AdaptiveCosts()
        self.recognized = []
        self.mixed = []
        for action in ("reason", "translate", "tts", "reconcile"):
            self.v5_costs.record(self.model.model_id, action, 0.01)
        self.next_started = threading.Event()
        self.release = threading.Event()
        self.pause_second = False

    def describe(self, source):
        return dict(duration=20.0, track=dict(index=0), tracks=[dict(index=0)])

    def prepare_graph(self, job, report, check):
        check()

    def recognize(self, job, report, check):
        import numpy as np

        start, end = job["range"]["from_s"], job["range"]["to_s"]
        self.recognized.append((start, end))
        if self.pause_second and start >= 8.0:
            self.next_started.set()
            while not self.release.wait(0.01):
                check()
        frames = round(end * RATE) - round(start * RATE)
        audio = np.zeros((frames, 2), dtype=np.float32)
        selected = [e for e in self.events if start <= e["start_s"] < end]
        rows = [
            dict(
                utterance_id="u" + str(i + 1),
                original_text=e["text"],
                status="recognized",
                clips=[],
                start_s=e["start_s"],
                end_s=e["end_s"],
                speaker_id=e["speaker_id"],
                overlap=False,
                acoustic_class="unknown",
                grammatical_gender="unknown",
                asr={},
                vad_coverage=1.0,
            )
            for i, e in enumerate(selected)
        ]
        job["context"].update(original=audio, vocals=audio.copy(), rate=RATE, language="en", rows=[])
        return dict(utterances=rows, artifacts=[], models=dict(asr="fake"))

    def prepare_mix(self, job, report, check):
        check()

    def mix(self, job, report, check):
        import numpy as np
        import soundfile as sf

        check()
        start, end = job["range"]["from_s"], job["range"]["to_s"]
        self.mixed.append((start, end))
        sf.write(
            job["directory"] / "mix.wav",
            np.zeros((round(end * RATE) - round(start * RATE), 2), dtype=np.float32),
            RATE,
        )
        rows = [
            dict(r, status="mixed" if r.get("translation_ru") else "skipped")
            for r in job["view"]["utterances"]
        ]
        return dict(utterances=rows, artifacts=[], models=dict(tts="fake"))

    def close(self):
        self.release.set()
