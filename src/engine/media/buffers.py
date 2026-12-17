"""Small opaque views of immutable audio buffers held by the media process."""
from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True, eq=False)
class Handle:
    key: str

    def __deepcopy__(self, memo):
        return self


@dataclass(frozen=True)
class Samples:
    spans: tuple
    channels: tuple

    @property
    def shape(self):
        return (sum(end-start for _, start, end in self.spans), *self.channels)

    def __getitem__(self, key):
        if not isinstance(key, slice) or key.step not in (None, 1):
            raise TypeError('Only contiguous time intervals are supported')
        left, right, _ = key.indices(self.shape[0])
        offset = 0
        parts = []
        for handle, start, end in self.spans:
            a, b = max(start, start+left-offset), min(end, start+right-offset)
            if b > a:
                parts.append((handle, a, b))
            offset += end-start
        return Samples(tuple(parts), self.channels)


def join(arrays):
    if isinstance(arrays[0], Samples):
        if any(a.channels != arrays[0].channels for a in arrays):
            raise ValueError('Несовместимые каналы аудио.')
        return Samples(tuple(span for a in arrays for span in a.spans), arrays[0].channels)
    import numpy as np
    return np.concatenate(arrays)


class Buffers:
    def __init__(self):
        self.values = {}

    def retain(self, active):
        for key in self.values.keys() - active:
            del self.values[key]

    def store(self, owner, array):
        handle = Handle(uuid4().hex)
        self.values[handle.key] = owner, array
        return Samples(((handle, 0, len(array)),), tuple(array.shape[1:]))

    def read(self, owner, samples):
        parts = []
        for handle, start, end in samples.spans:
            entry = self.values.get(handle.key)
            if entry is None or entry[0] != owner or not 0 <= start < end <= len(entry[1]):
                raise ValueError('Устаревший или недоступный аудиоблок.')
            parts.append(entry[1][start:end])
        if not parts:
            raise ValueError('Пустой интервал аудио.')
        return parts[0] if len(parts) == 1 else join(parts)
