"""One bounded, ordered handoff on either side of the generation's translator."""
from queue import Empty, Full, Queue
from threading import Event, Thread


class Lanes:
    def __init__(self, current):
        self.current = current
        self.stop = Event()
        self.analysis = Queue(maxsize=1)
        self.consumed = Event()
        self.delivery = Queue(maxsize=2)
        self.threads = []
        self.errors = Queue()

    def check(self):
        self.current()
        if self.stop.is_set():
            raise InterruptedError()

    def _run(self, name, operation):
        def work():
            try:
                operation()
            except BaseException as error:
                self.errors.put(error)
                self.stop.set()
        thread = Thread(name=name, target=work, daemon=True)
        thread.start()
        self.threads.append(thread)

    def _put(self, queue, item):
        while True:
            self.check()
            try:
                queue.put(item, timeout=.05)
                return
            except Full:
                pass

    def _take(self, queue, idle=None):
        while True:
            self.check()
            try:
                return queue.get(timeout=.1)
            except Empty:
                if idle:
                    idle()

    def start(self, produce):
        def analyze():
            for part in produce():
                # Wait before starting another expensive media call. While the
                # translator owns this part the producer can prepare its successor.
                self._put(self.analysis, part)
                while not self.consumed.wait(.05):
                    self.check()
                self.consumed.clear()
            self._put(self.analysis, None)

        def deliver():
            while (operation := self._take(self.delivery)) is not None:
                self.check()
                operation()

        self._run('v5-delivery', deliver)
        self._run('v5-analysis', analyze)

    def results(self, idle):
        while (part := self._take(self.analysis, idle)) is not None:
            self.consumed.set()
            yield part

    def submit(self, operation):
        self._put(self.delivery, operation)

    def finish(self):
        self.submit(None)
        for thread in self.threads:
            thread.join()
        self.check()

    def close(self):
        self.stop.set()
        for thread in self.threads:
            thread.join()
