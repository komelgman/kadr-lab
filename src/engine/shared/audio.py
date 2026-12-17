"""Audio sampling and the observation interval shared by ASR and dialogue."""
import math

RATE = 44100

def bounds(job):
    scope=job.get('access_scope')
    if scope is not None:return scope.start,scope.end
    return job.get('view',{}).get('range',job['range'])['from_s'],job.get('observation_until_s',job['range']['to_s'])

def allowed(row,scope):
    return all(type(row[k]) in (int,float) and math.isfinite(row[k]) for k in ('start_s','end_s')) and scope[0]-1e-8<=row['start_s']<row['end_s']<=scope[1]+1e-8
