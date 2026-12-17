"""Shared observer; stage services do not depend on their facade."""
from contextlib import nullcontext,contextmanager
class Capture:
    def __init__(self,ids=()):self.ids=list(ids);self.result=None;self.raw=None;self.checks=[]

@contextmanager
def observe(job,kind,stage,ids=(),**details):
    recorder=job.get('trace')
    context=recorder.operation(kind,stage,ids,**details) if recorder else nullcontext(Capture(ids))
    from engine.shared.measurements import measuring
    with context as capture,measuring(job,kind,capture):
        yield capture
