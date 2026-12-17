"""Model-specific, measured estimates for admission and deadline reserves."""
from collections import defaultdict,deque
from contextlib import contextmanager
import math
import threading
import time


class AdaptiveCosts:
    def __init__(self,*,history=64,playout=False):
        self.playout=playout
        if type(history) is not int or history<1:raise ValueError('Invalid cost history size.')
        self.history=history;self._samples=defaultdict(lambda:deque(maxlen=history))
        self._counts=defaultdict(lambda:dict(succeeded=0,failed=0,cancelled=0))
        self._lock=threading.RLock()

    @staticmethod
    def _key(model,operation):
        if not isinstance(model,str) or not model or not isinstance(operation,str) or not operation:
            raise ValueError('A model and operation are required.')
        return model,operation

    @staticmethod
    def _units(units):
        if type(units) not in (int,float) or not math.isfinite(units) or units<=0:raise ValueError('Invalid work units.')

    def record(self,model,operation,seconds,*,units=1,status='succeeded'):
        key=self._key(model,operation);self._units(units)
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<0:raise ValueError('Invalid observed duration.')
        if status not in ('succeeded','failed','cancelled'):raise ValueError('Invalid measurement status.')
        with self._lock:
            self._counts[key][status]+=1
            if status!='cancelled':self._samples[key].append((float(seconds),float(units)))

    def estimate(self,model,operation,*,units=1):
        key=self._key(model,operation);self._units(units)
        with self._lock:
            values=list(self._samples.get(key,()))
        if not values:return None
        # Never scale a measured call down: fixed request overhead is unknown.
        samples=[seconds*max(1.,units/observed_units) for seconds,observed_units in values]
        if not self.playout or len(samples)<3:return max(samples)
        # Keep sustained slowdowns, but don't charge a single retry to every queued line.
        typical=sorted(samples)[min(len(samples)-2,math.ceil(.9*len(samples))-1)]
        recent=sorted(samples[-3:])[1]
        return max(typical,recent)

    def reserve(self,model,steps):
        estimates=[self.estimate(model,operation,units=units) for operation,units in steps]
        return None if any(value is None for value in estimates) else sum(estimates)

    def counts(self,model,operation):
        key=self._key(model,operation)
        with self._lock:return dict(self._counts.get(key,dict(succeeded=0,failed=0,cancelled=0)))

    @contextmanager
    def measure(self,model,operation,*,units=1,clock=time.monotonic):
        self._key(model,operation);self._units(units);started=clock();status='succeeded'
        try:yield
        except BaseException as error:
            status='cancelled' if isinstance(error,InterruptedError) else 'failed'
            raise
        finally:self.record(model,operation,max(0.,clock()-started),units=units,status=status)
