"""An immutable audio capability issued for one strict processing window."""
from dataclasses import dataclass
import math

@dataclass(frozen=True)
class AudioAccess:
    start: float
    end: float

    def allow(self,start,end):
        from engine.audio_translation.sessions import APIError
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end)) or not self.start<=start<end<=self.end+1e-8:
            raise APIError('Аудио находится за границей разрешённого окна.',403,'audio_access_denied')
