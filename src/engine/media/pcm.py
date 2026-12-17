"""Local append-only stereo f32le source. A short read is never EOF."""
from dataclasses import dataclass
from pathlib import Path
import math
import re
from engine.shared.audio import RATE
from engine.shared.errors import APIError

WIDTH = 8


@dataclass(frozen=True)
class PCMSource:
    path: Path
    first: int
    last: int
    track: int
    identity: tuple
    video_signature: tuple = ()

    @classmethod
    def open(cls, data):
        path = Path(data['path'])
        first, last = math.ceil(data['start_s'] * RATE), math.floor(data['end_s'] * RATE)
        if (not path.is_absolute() or not re.fullmatch('[a-f0-9]{32}[.]f32le', path.name)
                or first >= last or not path.is_file() or path.is_symlink()):
            raise APIError('Неверный локальный поток PCM.', 422, 'invalid_source')
        stat = path.stat()
        return cls(path, first, last, data['audio_stream_index'], (stat.st_dev, stat.st_ino),
                   tuple(data.get('video_signature') or ()))

    @property
    def name(self):
        return 'PCM · ' + self.path.stem

    def describe(self):
        track = dict(index=self.track, language='und', title='PCM')
        return dict(duration=self.last / RATE, tracks=[track], track=track)

    def available(self):
        if self.path.with_suffix('.error').exists():
            raise ValueError('Ошибка чтения исходного звука.')
        done = self.path.with_suffix('.done').exists()
        stat = self.path.stat()
        size = stat.st_size
        total = (self.last - self.first) * WIDTH
        if (stat.st_dev, stat.st_ino) != self.identity or size > total or (done and size != total):
            raise ValueError('Источник PCM изменился или оборвался.')
        # The last sample is committed together with the end marker.
        return min(self.last - int(not done), self.first + size // WIDTH) / RATE

    def read(self, start, end):
        import numpy as np
        left, right = round(start * RATE), round(end * RATE)
        if not self.first <= left < right <= round(self.available() * RATE):
            raise ValueError('Запрошенный звук ещё не поступил.')
        with self.path.open('rb') as stream:
            stream.seek((left - self.first) * WIDTH)
            data = stream.read((right - left) * WIDTH)
        if len(data) != (right - left) * WIDTH:
            raise ValueError('Неполное чтение PCM.')
        return np.frombuffer(data, dtype='<f4').reshape(-1, 2).copy()


def available(job, target, fallback):
    frontier = job.get('streaming_input')
    return min(target, frontier() if frontier else fallback)
