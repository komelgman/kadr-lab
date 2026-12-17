"""A lightweight playback driver submits inference to the resident worker."""

import threading
from contextvars import copy_context


def on_worker(store, operation, check, *, join=False):
    check()
    done = threading.Event()
    result = []

    def work():
        try:
            check()
            result.append((True, operation()))
        except BaseException as error:
            result.append((False, error))
        finally:
            done.set()

    context = copy_context()
    if join:
        # Enqueue before SessionStore.close can post its stop marker.
        with store.lock:
            check()
            store.tasks.put(lambda: context.run(work))
    else:
        store.tasks.put(lambda: context.run(work))
    # A dispatch owns coordinator state until its slot threads have stopped.
    if join:
        done.wait()
    else:
        while not done.wait(0.05):
            check()
    check()
    ok, value = result[0]
    if not ok:
        raise value
    return value
