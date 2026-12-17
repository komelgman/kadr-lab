"""Only bounded source observations, never model hypotheses, enter dialogue memory."""
from engine.shared.audio import bounds, allowed
from numbers import Real

LIMIT=12

def observation(row):
    text=row.get('text',row.get('verified_text') or row.get('original_text') or '')
    times={}
    for key in ('start_s','end_s'):
        value=row[key]
        if isinstance(value,bool) or not isinstance(value,Real):raise ValueError('Неверный тип временной метки наблюдения.')
        times[key]=float(value)
    result=dict(source_id=row.get('source_id') or f"{row['start_s']:.6f}:{row['utterance_id']}",
                **times,speaker_id=row.get('speaker_id'),text=text)
    if row.get('subtitle_dependency'):result['subtitle_dependency']=dict(row['subtitle_dependency'])
    return result

def usable_observations(rows):
    return [observation(r) for r in rows if r.get('participant_decision',{}).get('reason_code')!='source_rejected']

def state(job):
    memory=job.setdefault('dialogue_state',{});generation=job['view'].get('generation',1)
    if memory.get('generation')!=generation:memory.clear();memory.update(generation=generation,rows=[])
    return memory

def dialogue(job,current,exclude_ids=()):
    scope=bounds(job);excluded=set(exclude_ids)
    def text_allowed(row):
        dependency=row.get('subtitle_dependency')
        if not dependency:return True
        options=job.get('subtitle_options',{})
        if options.get('access')=='full' and options.get('mode')!='none':return True
        return options.get('access')=='window' and scope[0]<=dependency['from_s']<dependency['to_s']<=scope[1]+1e-8
    values={r['source_id']:dict(r) for r in state(job)['rows'] if r['source_id'] not in excluded and allowed(r,scope) and text_allowed(r)}
    for row in current:
        item=observation(row)
        if not allowed(item,scope):raise ValueError('Наблюдение находится за разрешённой границей диалога.')
        if item['text'] and text_allowed(item):values[item['source_id']]=item
    return sorted(values.values(),key=lambda r:(r['start_s'],r['end_s'],r['source_id']))

def remember(job,rows,exclude_ids=()):
    state(job)['rows']=dialogue(job,rows,exclude_ids)[-LIMIT:]
