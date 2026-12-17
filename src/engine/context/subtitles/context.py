"""Only permitted, relevant source text can cross into an EO or tool observation."""
from bisect import bisect_left,bisect_right
from itertools import accumulate
import copy,json

ALIASES={'eng':'en','rus':'ru','fra':'fr','fre':'fr','deu':'de','ger':'de','spa':'es','ita':'it','por':'pt','jpn':'ja','kor':'ko','zho':'zh','chi':'zh','pol':'pl','ukr':'uk'}
def language(value):return ALIASES.get(value,value).split('-')[0]

def _candidates(source,start,end,index):
    if index is None:
        return enumerate(source.cues)
    # Parsed tracks are immutable and sorted by start; overlapping ends can be out of order.
    key=(id(source.cues),source.offset_s)
    if key not in index:
        index[key]=list(accumulate((cue.end_s+source.offset_s for cue in source.cues),max))
    first=bisect_right(index[key],start)
    last=bisect_left(source.cues,end,key=lambda cue:cue.start_s+source.offset_s)
    return ((i,source.cues[i]) for i in range(first,last))

def caption_pool(job,start,end,original,*,index=None):
    options=job.get('subtitle_options',{});mode=options.get('mode','none');access=options.get('access','none')
    result=dict(mode=mode,access=access,cues=[],available=0,omitted=0)
    if mode=='none' or access=='none':return result
    scope=job.get('access_scope');bounds=(scope.start,scope.end) if scope is not None else (job['range']['from_s'],job['range']['to_s'])
    permitted={language(original)}|({'ru'} if mode=='original_target' else set());values=[]
    for source in job.get('subtitle_sources',()):
        if mode!='all' and language(source.language) not in permitted:continue
        for number,cue in _candidates(source,start,end,index):
            a,b=cue.start_s+source.offset_s,cue.end_s+source.offset_s
            if not a<end or not b>start:continue
            if access=='window' and not bounds[0]<=a<b<=bounds[1]+1e-8:continue
            extra={}
            if getattr(cue,'format',None):extra['format']=cue.format
            if getattr(cue,'annotations',None):
                metadata=copy.deepcopy(cue.annotations)
                for part in metadata.get('parts',[]):
                    if 'start_s' in part:part['start_s']+=source.offset_s
                extra['annotations']=metadata
                if metadata.get('kind'):extra['kind']=metadata['kind']
            values.append(dict(**extra,source_id='sub-'+source.source_id+':'+str(number),subtitle_source_id=source.source_id,
                language=source.language,start_s=a,end_s=b,text=cue.text,provider=source.provider,sha256=source.sha256))
    values.sort(key=lambda c:(0 if language(c['language'])==language(original) else 1 if language(c['language'])=='ru' else 2,c['start_s'],c['source_id']))
    result.update(available=len(values),cues=values)
    return result

def select_captions(pool,focus=None,*,original=None):
    """Apply the prompt budget only after choosing the utterance in this window."""
    result=dict(pool,cues=[],omitted=0)
    values=pool['cues']
    if focus is not None:
        left,right=focus['start_s'],focus['end_s']
        def priority(cue):
            overlap=cue['start_s']<right and cue['end_s']>left
            return (not overlap,max(0.,left-cue['end_s'],cue['start_s']-right))
        # Stable ordering keeps language preference among equally close cues.
        values=sorted(values,key=priority)
        if original and pool['mode']=='all':
            from engine.context.subtitles.multilingual import diverse
            values=diverse(values,focus,original)
    characters=0
    for cue in values:
        if len(result['cues'])>=48 or characters>=1500:break
        size=len(json.dumps({k:cue[k] for k in ('source_id','language','start_s','end_s','text','annotations','kind') if k in cue},ensure_ascii=False).encode())
        if characters+size>1500:continue
        characters+=size;result['cues'].append(cue)
    result['omitted']=result['available']-len(result['cues'])
    if focus is not None:
        result['cues'].sort(key=lambda cue:(cue['start_s'],cue['source_id']))
    return result

def context_for(job,start,end,original,*,focus=None):
    return select_captions(caption_pool(job,start,end,original),focus)

def for_translation(job,rows):
    if not rows:return dict(mode='none',access='none',cues=[],available=0,omitted=0)
    start=min(r['start'] for r in rows);end=max(r['end'] for r in rows)
    extra=job['context'].get('refinement_subtitles',[]);wanted={r['source_id'] for r in extra}
    left=min([start,*[r['start_s'] for r in extra]]);right=max([end,*[r['end_s'] for r in extra]])
    result=context_for(job,left,right,job['context']['language'])
    result['cues']=[c for c in result['cues'] if c['source_id'] in wanted or c['start_s']<end and c['end_s']>start]
    return result

def archive(value,save_text):
    result={k:value[k] for k in ('mode','access','provided','available','omitted') if k in value}
    result['cues']=[{k:c[k] for k in ('source_id','subtitle_source_id','language','start_s','end_s','provider','sha256','format','overlap_s','kind')+ (('text','annotations') if save_text else ()) if k in c} for c in value.get('cues',[])]
    return result
