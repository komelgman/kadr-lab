"""Map playback positions to startup and running deadlines."""

import time

STARTUP_SECONDS = 15.0


class Deadlines:
    """Startup is anchored after warmup; ongoing deadlines follow real playback P/rate."""

    def __init__(self, start, started):
        self.start, self.started = start, started

    def due(self, at, clock):
        if clock.paused:
            # A pause freezes the playout clock, even long after startup.
            return time.monotonic() + max(0.0, at - clock.position) / clock.rate
        if clock.position <= self.start + 1e-4:
            return self.started + STARTUP_SECONDS + (at - self.start) / clock.rate
        return clock.due(at)
