"""Bounded V5 admission. Only the owner mutates the coordinator or publishes PCM."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from threading import Event
from copy import copy

from engine.audio_translation.reasoning.assembly import _terminal


def dual_slots(translator):
    profile = getattr(translator, 'inference', None) or {}
    return (profile.get('backend') == 'ollama' and profile.get('continuous_batching_requested')
            and profile.get('parallel_requested') == 2)


def dispatch(events, driver, submit, receive, publish_before, scope, text_scope):
    """Admit in playout order. Later answers may free a slot but cannot pass a missing prefix."""
    active = set()
    ordered = deque()
    failed = Event()
    check = driver.check

    def request_check():
        check()
        if failed.is_set():
            raise InterruptedError()

    def collect():
        check()
        done, _ = wait(active, timeout=.05, return_when=FIRST_COMPLETED)
        for future in done:
            future.result()  # Propagate failure even when a preceding reply is still pending.
        active.difference_update(done)
        while ordered and ordered[0][1].done():
            cycle, future, boundary = ordered.popleft()
            check()
            # The owner may resume this cycle with a newly identified speaker.
            cycle.voice_labels = driver.voice_labels
            receive(driver.collect_start(cycle, future.result(), scope, text_scope))
            if boundary is not None:
                publish_before(boundary)

    def drain():
        while active:
            collect()

    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='v5-slot')
    try:
        for i, event in enumerate(events):
            while len(active) >= 2:
                collect()
            check()
            if not i:
                publish_before(event['start_s'])
            boundary = events[i+1]['start_s'] if i+1 < len(events) else None
            if driver.entries:
                # Resolve open phrases in the coordinator before admitting another source.
                receive(submit(event, False))
                if boundary is not None:
                    publish_before(boundary)
                continue
            cycle = submit(event, True)
            cycle.check = request_check
            cycle.translator = copy(driver.translator)
            cycle.translator.check = request_check
            cycle.voice_labels = dict(cycle.voice_labels)
            future = pool.submit(copy_context().run, cycle.advance,
                                 audio_scope=scope, text_scope=text_scope)
            ordered.append((cycle, future, boundary))
            active.add(future)
            # The next observation could be consumed by Assemble.
            if 'assemble' in cycle.enabled and not _terminal(event['text']) and not event.get('overlap'):
                drain()
        drain()
    except BaseException:
        failed.set()
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
