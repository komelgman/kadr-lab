"""Admission for one generation of V5. Times are monotonic wall seconds."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Work:
    start: float
    translated: bool = False


def queue_limit(now, lead, tasks, current, due, translate, tts, delivery, busy=0., *, through=None):
    """Absolute cutoff including this line's own translation/TTS reserve.

    Charge all earlier work and check every later prefix against its own due
    time. The first gap must be filled before contiguous audio runs out.
    The caller separately prices the action and its own mandatory tail.
    """
    if translate is None or tts is None or current not in tasks or lead <= 0:
        return now
    own = tts + (0. if tasks[current].translated else translate)
    barrier = tasks[current].start if through is None else max(through, tasks[current].start)
    elapsed = busy
    slack = float('inf')
    for work in sorted(tasks.values(), key=lambda w: w.start):
        elapsed += tts + delivery
        if not work.translated:
            elapsed += translate
        available = due(work.start) - now
        # Earlier lines still in this ledger cannot be handed to TTS until
        # the current call returns (e.g. B has just resolved a waiting A).
        if work.start <= barrier:
            available = min(available, lead)
        slack = min(slack, available - elapsed)
    return now + own + slack


class PlayoutBudget:
    """One shared ledger. Access to the clock and the ledger uses the session lock."""

    def __init__(self, lock, costs, model, deadlines, job, view, now):
        self.lock, self.costs, self.model = lock, costs, model
        self.deadlines, self.job, self.view, self.now = deadlines, job, view, now
        self.tasks = {}
        self.in_delivery = 0
        self.media_until = 0.
        self.analysis_done = False
        self.submitted_through = None

    def reported_position(self):
        # Evaluation compares player reports, not extrapolated wall time.
        with self.lock:
            return self.view['playback']['position_s']

    def submitting(self, start):
        # submit(B) can resume A, but cannot publish it until B returns.
        with self.lock:
            self.submitted_through = start

    def analyzing(self, span):
        with self.lock:
            cost = self.costs.estimate(self.model, 'recognition', units=span)
            self.media_until = self.now() + (cost or 0.)

    def recognized(self, work, *, final=False):
        with self.lock:
            self.media_until = 0.
            self.tasks.update(work)
            self.analysis_done = final

    def translated(self, ids):
        with self.lock:
            # Combined fragments produce exactly one translation and one synthesis.
            if not ids:return
            first, *others = ids
            if first in self.tasks:
                self.tasks[first] = Work(self.tasks[first].start, True)
            for key in others:
                self.tasks.pop(key, None)

    def prepared(self, ids):
        with self.lock:
            for key in ids:
                self.tasks.pop(key, None)
            self.in_delivery += 1

    def published(self):
        with self.lock:
            self.in_delivery -= 1

    def refresh(self, cycle):
        with self.lock:
            now = self.now()
            clock = self.job['playback_clock']
            position = clock.position
            if not clock.paused and position > self.deadlines.start + 1e-4:
                position += max(0., now - clock.received) * clock.rate
            lead = max(0., self.view['ready_until_s'] - position) / clock.rate
            def due(at):
                return self.deadlines.due(at, clock)
            cycle.deadline = due(cycle.data['target']['start_s'])
            key = cycle.trace_id
            if cycle.translation:
                self.translated(cycle.data['target']['source_ids'])
            # Before first delivery there is no playable slack. Use measurements
            # once PCM has been published, including the cost of the final write.
            delivery = (self.costs.estimate(self.model, 'mix') or 0.) + (
                self.costs.estimate(self.model, 'publication') or 0.)
            # A fresh ASR call can acquire the same media lock before TTS.
            # Charge one non-preemptible turn, never one per queued utterance.
            turn = 0. if self.analysis_done else self.costs.estimate(self.model, 'recognition') or 0.
            busy = max(turn, self.media_until - now) + self.in_delivery * delivery
            translation = self.costs.estimate(self.model, 'translate')
            tts = self.costs.estimate(self.model, 'tts')
            limit = queue_limit(now, lead, self.tasks, key, due, translation, tts, delivery, busy,
                                through=self.submitted_through)
            cycle.job['_optional_until'] = min(cycle.deadline, limit)
            cycle.job['_budget_sample'] = dict(lead_s=lead, due_s=cycle.deadline-now,
                pending=len(self.tasks), busy_s=busy, delivery_s=delivery,
                translate_s=translation, tts_s=tts, available_s=max(0., cycle.job['_optional_until']-now))
