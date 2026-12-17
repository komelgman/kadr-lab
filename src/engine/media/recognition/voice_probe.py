"""Classify one speaker's selected speech from streaming Nemotron BF16 features."""
import hashlib
from time import perf_counter

from .acoustic import _MIN_VOICE_SAMPLES, _speaker_audio, voice_hint, voice_parts

SHA256 = '6d24ca0bd4315afa0fd15186d47410f6164fcfbe11faa419321cf67728ef6635'


class VoiceProbe:
    def __init__(self, weights, intercept):
        self.weights = weights
        self.intercept = intercept

    @classmethod
    def load(cls, root):
        import numpy as np
        path = root / 'layer16-gpu.npz'
        if not path.exists():
            return None
        with path.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != SHA256:
                raise ValueError('Неверная версия классификатора Nemotron 16.')
            f.seek(0)
            with np.load(f, allow_pickle=False) as z:
                return cls(z['weights'], float(z['intercept']))

    def _scores(self, frames, indices):
        import numpy as np
        from scipy.special import expit
        # Weight each 80 ms frame by its retained samples, including partial edges.
        bins = np.minimum(indices // 1280, len(frames) - 1)
        counts = np.bincount(bins, minlength=len(frames))
        active = frames[counts > 0].astype(float)
        w = counts[counts > 0] / len(indices)
        mean = w @ active
        std = np.sqrt(w @ ((active - mean) ** 2))
        male = float(expit(np.r_[mean, std] @ self.weights + self.intercept))
        return 1 - male, male, 0.

    def classify(self, frames, turns, length, offset):
        import numpy as np
        samples = np.arange(length)
        result = {}
        for slot in {t['speaker'] for t in turns}:
            selected, _ = _speaker_audio(samples, turns, slot)
            if len(selected) >= _MIN_VOICE_SAMPLES:
                started = perf_counter()
                hint = voice_hint(self._scores(frames, part + offset)
                                  for part in voice_parts(selected))
                result[slot] = (*hint, (perf_counter() - started) * 1000)
        return result
