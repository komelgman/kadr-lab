"""Text-free measurements of actual model calls; graph wrappers are not costs."""
from contextlib import contextmanager
import copy,math,re,time

FIELDS=('attempts','succeeded','failed','cancelled','running','duration_ms','usage_reported_calls','prompt_tokens','completion_tokens')
def fresh():
    return dict(started=time.monotonic(),ended=None,first_ready=None,processing_s=0,calls={})
def state(job):return job.setdefault('_measurements',fresh())
def ready(job):
    meter=state(job)
    if meter['first_ready'] is None:meter['first_ready']=time.monotonic()-meter['started']
def complete(job):
    meter=state(job)
    if meter['ended'] is None:meter['ended']=time.monotonic()
def processed(job,seconds):state(job)['processing_s']+=max(0,seconds)

def charge_failed_candidate(job,candidate):
    """A rejected replacement has costs, but cannot replace the published meter."""
    source=candidate.get('_measurements')
    if source is None:return
    target=state(job);target['processing_s']+=source['processing_s']
    for kind,row in source['calls'].items():
        old=target['calls'].setdefault(kind,{k:0 for k in FIELDS})
        for key in FIELDS:old[key]+=row[key]

def usage(value):
    if not isinstance(value,dict):return None
    a,b=value.get('prompt_tokens'),value.get('completion_tokens')
    return (a,b) if type(a) is int and a>=0 and type(b) is int and b>=0 else None

@contextmanager
def measuring(job,kind,capture):
    if job is None or not kind.startswith(('llm.','model.')):
        yield;return
    meter=state(job);calls=meter['calls']
    row=calls.setdefault(kind,{k:0 for k in FIELDS});row['attempts']+=1;row['running']+=1
    began=time.monotonic();status='succeeded'
    try:yield
    except BaseException as error:
        status='cancelled' if isinstance(error,InterruptedError) else 'failed'
        raise
    finally:
        row['running']-=1;row[status]+=1;row['duration_ms']+=(time.monotonic()-began)*1000
        tokens=usage(getattr(capture,'usage',None))
        if tokens is not None and kind.startswith('llm.'):
            row['usage_reported_calls']+=1;row['prompt_tokens']+=tokens[0];row['completion_tokens']+=tokens[1]

def public(calls,timing):
    result=dict(version='execution-diagnostics/1',availability='measured' if calls else 'not_recorded',calls=copy.deepcopy(calls),timing=timing)
    llm=[r for kind,r in calls.items() if kind.startswith('llm.')]
    reported=sum(r.get('usage_reported_calls',0) for r in llm)
    attempted=sum(r.get('attempts',0) for r in llm)
    result['tokens']=dict(prompt=sum(r.get('prompt_tokens',0) for r in llm) if reported else None,
        completion=sum(r.get('completion_tokens',0) for r in llm) if reported else None,
        reported_calls=reported,missing_calls=attempted-reported,complete=bool(reported) and reported==attempted)
    for row in result['calls'].values():
        if not row.get('usage_reported_calls'):row.update(prompt_tokens=None,completion_tokens=None)
    return result

def persist(store,job,generation=None,meter=None):
    value=meter if meter is not None else job.get('_measurements')
    if value is None:return
    summary=snapshot(dict(_measurements=value));gen=generation or job['view']['generation']
    if gen==job['view']['generation']:job['view']['execution_stats']=summary
    try:store.history.save_measurements(job['view']['session_id'],gen,summary)
    except Exception:store._history_failure(job)

def snapshot(job):
    meter=job.get('_measurements')
    if not meter:return public({},dict(first_ready_wall_s=None,processing_wall_s=None,elapsed_wall_s=None))
    return public(meter['calls'],dict(first_ready_wall_s=meter['first_ready'],processing_wall_s=meter['processing_s'],
        elapsed_wall_s=max(0,(meter['ended'] or time.monotonic())-meter['started'])))

def archive(value):
    """Whitelist metadata even when a caller supplies additional private fields."""
    calls={}
    for kind,row in value.get('calls',{}).items():
        if not isinstance(kind,str) or not re.fullmatch(r'(model|llm)\.[a-z0-9_.]{1,60}',kind) or not isinstance(row,dict):continue
        calls[kind]={key:v for key in FIELDS if type(v:=row.get(key)) in (int,float) and math.isfinite(v) and v>=0}
    timing={}
    for key in ('first_ready_wall_s','processing_wall_s','elapsed_wall_s'):
        v=value.get('timing',{}).get(key)
        timing[key]=v if type(v) in (int,float) and math.isfinite(v) and v>=0 else None
    return public(calls,timing)
