"""Single-flight, private parent/child pipe. Never accept connections from clients."""
import multiprocessing
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass


class WorkerUnavailable(RuntimeError):
    """The request may have run. Only the owner of the task may decide on a retry."""


@dataclass(frozen=True)
class Failure:
    kind: str
    message: str
    status: int = 0
    code: str = ''

    @classmethod
    def from_error(cls, error):
        message = str(error) if isinstance(error, ValueError) else ''
        return cls(type(error).__name__, message, getattr(error, 'status', 0), getattr(error, 'code', ''))

    def raise_error(self):
        if self.kind == 'InterruptedError':
            raise InterruptedError()
        if self.kind == 'APIError':
            from engine.shared.errors import APIError
            raise APIError(self.message, self.status, self.code)
        if self.kind == 'SubtitleError':
            from engine.shared.errors import SubtitleError
            raise SubtitleError(self.message, self.status, self.code)
        if self.message:
            raise ValueError(self.message)
        raise WorkerUnavailable('Ошибка исполнителя (' + self.kind + ').')


class Events:
    """Stream nested operations back to the sole history writer, including cancellations."""
    def __init__(self, pipe, cancel):
        self.send = pipe.send
        self.cancel = cancel

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError()

    def report(self, *args, **fields):
        self.send(('progress', (args, fields)))

    @contextmanager
    def operation(self, kind, stage, ids=(), **details):
        from engine.shared.instrumentation import Capture
        self.send(('begin', (kind, stage, ids, details)))
        capture = Capture(ids)
        failure = None
        try:
            yield capture
        except Exception as error:
            failure = Failure.from_error(error)
            raise
        finally:
            self.send(('end', (vars(capture), failure)))


def serve(pipe, cancel, factory, config):
    service = None
    try:
        service = factory(**config)
        events = Events(pipe, cancel)
        while True:
            request = pipe.recv()
            if request is None:
                break
            try:
                events.check()
                result = service.handle(*request, events)
                pipe.send(('result', result))
                del result
            except Exception as error:
                pipe.send(('failure', Failure.from_error(error)))
            finally:
                del request
    except (EOFError, BrokenPipeError):
        pass
    finally:
        pipe.close()
        if service is not None:
            service.close()


class Worker:
    def __init__(self, name, factory, **config):
        self.name, self.factory, self.config = name, factory, config
        self.lock = threading.Lock()
        self.process = self.pipe = self.cancel = None
        self.closed = False

    @property
    def pid(self):
        return self.process.pid if self.process is not None and self.process.is_alive() else None

    def _start(self):
        if self.closed:
            raise WorkerUnavailable('Сервис остановлен.')
        if self.pid:
            return
        self._stop()
        ctx = multiprocessing.get_context('spawn')
        self.pipe, child = ctx.Pipe()
        self.cancel = ctx.Event()
        process = ctx.Process(name=self.name, target=serve, args=(child, self.cancel, self.factory, self.config))
        try:
            process.start()
            self.process = process
        finally:
            child.close()

    def _stop(self, force=False):
        process = self.process
        if process is not None:
            if not force and process.is_alive():
                try:
                    self.pipe.send(None)
                except (OSError, EOFError):
                    pass
                process.join(3)
            if process.is_alive():
                process.terminate()
                process.join(3)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()
        if self.pipe is not None:
            self.pipe.close()
        self.process = self.pipe = self.cancel = None

    def stop(self):
        with self.lock:
            self._stop()

    def close(self):
        self.closed = True
        if self.cancel is not None:
            self.cancel.set()
        self.stop()

    def call(self, method, payload=None, *, check=None, report=None, job=None, timeout=60):
        deadline = time.monotonic() + timeout
        while not self.lock.acquire(timeout=.05):
            if check:
                check()
            if self.closed or time.monotonic() >= deadline:
                raise WorkerUnavailable('Сервис занят или остановлен.')
        try:
            if check:
                check()
            self._start()
            self.cancel.clear()
            try:
                self.pipe.send((method, payload))
                kind, value = self._receive(deadline, check, report, job)
            except (EOFError, OSError) as error:
                self._stop(force=True)
                raise WorkerUnavailable(self.name + ' прервал обработку.') from error
            except BaseException:
                self._stop(force=True)
                raise
            if check:
                check()
            if kind == 'failure':
                value.raise_error()
            return value
        finally:
            self.lock.release()

    def _receive(self, deadline, check, report, job):
        from engine.shared.instrumentation import observe
        stack = []
        cancelled = False

        def cancel_request():
            nonlocal cancelled, deadline
            cancelled = True
            self.cancel.set()
            deadline = min(deadline, time.monotonic()+10)

        try:
            while True:
                if self.closed or time.monotonic() >= deadline:
                    raise WorkerUnavailable(self.name + ' не ответил в срок.')
                if check and not cancelled:
                    try:
                        check()
                    except InterruptedError:
                        cancel_request()
                if not self.pipe.poll(.05):
                    if not self.pid:
                        raise WorkerUnavailable(self.name + ' завершился.')
                    continue
                kind, value = self.pipe.recv()
                if kind == 'progress':
                    if report and not cancelled:
                        try:
                            report(*value[0], **value[1])
                        except InterruptedError:
                            # A seek can invalidate this generation while poll waits.
                            # Drain its terminal reply before reusing the warm worker.
                            cancel_request()
                elif kind == 'begin':
                    name, stage, ids, details = value
                    op = observe(job, name, stage, ids, **details)
                    stack.append((op, op.__enter__()))
                elif kind == 'end':
                    attrs, failure = value
                    op, capture = stack.pop()
                    vars(capture).update(attrs)
                    if failure:
                        try:
                            failure.raise_error()
                        except Exception as error:
                            op.__exit__(type(error), error, error.__traceback__)
                    else:
                        op.__exit__(None, None, None)
                elif kind in ('result', 'failure') and not stack:
                    if cancelled:
                        return 'failure', Failure('InterruptedError', '')
                    return kind, value
                else:
                    raise WorkerUnavailable('Нарушен протокол исполнителя.')
        except BaseException as error:
            for op, _ in reversed(stack):
                op.__exit__(type(error), error, error.__traceback__)
            raise
