"""Six independent counters, with a frozen temporal and identity protocol."""
from collections import Counter, defaultdict
from lab.features.evaluation.dataset import packed, sha256, number


FIELDS={
    'speaker':('SPK-01','speaker_id','speaker_id'),
    'speaker_gender':('ROLE-04','speaker_grammatical_gender','grammatical_gender'),
    'addressee':('ROLE-01','addressee_id','addressee_id'),
    'addressee_gender':('ROLE-05','addressee_grammatical_gender','addressee_grammatical_gender')}
PROTOCOL=dict(version='kadr-six-metrics/1',intervals='half_open_local_video_seconds',
    match='intersection >= half the shorter interval; final stable IDs, last snapshot occurrence',
    reference_overlap='exclude positive overlap of reference utterances before reading hypotheses',
    anonymous_ids='one maximum-total-overlap one-to-one assignment shared by speaker and addressee; lexical ties',
    split_conflicts='any issued known value counts as answered; conflicting known values are incorrect',
    asr_miss='target_action ready, translate_and_voice, exact_boundary, complete nonoverlapping reference; no final ASR text',
    controls='non_speech and ready target_action and published skip_entire_window_allowed; exclude any reference or speech/singing event within guard',
    control_guard_s=.6,control_overlap='merge overlapping controls, retain all source IDs',
    no_quality_thresholds=True,gender='male/female only, independent of identity')
PROTOCOL={**PROTOCOL,'sha256':sha256(packed(PROTOCOL).encode())}


def interval(row):return row['start_seconds'],row['end_seconds']


def overlap(a,b):return max(0,min(a[1],b[1])-max(a[0],b[0]))


def matches(a,b):
    return overlap(a,b)>0 and overlap(a,b)+1e-9>=.5*min(a[1]-a[0],b[1]-b[0])


def known(value):
    return isinstance(value,str) and value.strip().lower() not in ('','unknown','unspecified','not_required_or_unspecified','unresolved','none','null')


def maximum_mapping(weights):
    """Hungarian assignment; dummy rows/columns preserve one-to-one unknowns in O(n³)."""
    predicted=sorted({p for p,g in weights});gold=sorted({g for p,g in weights});n=max(len(predicted),len(gold))
    if not n:return {}
    costs=[[-weights.get((predicted[i],gold[j]),0) if i<len(predicted) and j<len(gold) else 0
            for j in range(n)] for i in range(n)]
    u=[0.]*(n+1);v=[0.]*(n+1);p=[0]*(n+1);way=[0]*(n+1)
    for i in range(1,n+1):
        p[0]=i;j0=0;minimum=[float('inf')]*(n+1);used=[False]*(n+1)
        while True:
            used[j0]=True;i0=p[j0];delta=float('inf');j1=0
            for j in range(1,n+1):
                if used[j]:continue
                cur=costs[i0-1][j-1]-u[i0]-v[j]
                if cur<minimum[j]-1e-12:minimum[j]=cur;way[j]=j0
                if minimum[j]<delta-1e-12:delta=minimum[j];j1=j
            for j in range(n+1):
                if used[j]:u[p[j]]+=delta;v[j]-=delta
                else:minimum[j]-=delta
            j0=j1
            if p[j0]==0:break
        while True:
            j1=way[j0];p[j0]=p[j1];j0=j1
            if j0==0:break
    return {predicted[p[j]-1]:gold[j-1] for j in range(1,n+1)
            if 0<p[j]<=len(predicted) and j<=len(gold) and weights.get((predicted[p[j]-1],gold[j-1]),0)>0}


def final_rows(rows):
    final={}
    for row in rows:
        uid=row.get('utterance_id');start=row.get('start_s');end=row.get('end_s')
        if not isinstance(uid,str) or not uid or not number(start) or not number(end) or start<0 or end<=start:
            raise ValueError('Некорректная окончательная реплика сеанса.')
        value=row.get('asr_has_text')
        if type(value) is not bool:
            text=row.get('original_text')
            if not isinstance(text,str) or row.get('text_availability')=='not_recorded':
                raise ValueError('В сеансе не сохранён признак наличия ASR-текста.')
            value=bool(text.strip())
        final[uid]={**row,'asr_has_text':value}
    return sorted(final.values(),key=lambda r:(r['start_s'],r['end_s'],r['utterance_id']))


def check(expected,actual,status,reason=None):
    result=dict(expected=expected,actual=actual,status=status)
    if reason:result['reason']=reason
    return result


def summarize(cases,key,metric_id,participant):
    eligible=answered=correct=errors=0;excluded=Counter()
    for case in cases:
        value=case['checks'].get(key)
        if value is None:continue
        status=value['status']
        if status=='excluded':excluded[value['reason']]+=1;continue
        eligible+=1
        if participant:
            if status!='unknown':answered+=1
            if status=='correct':correct+=1
        elif status=='incorrect':errors+=1
    numerator=correct if participant else errors;denominator=answered if participant else eligible
    result=dict(metric_id=metric_id,numerator=numerator,denominator=denominator,
                value=numerator/denominator if denominator else None,eligible=eligible,excluded=dict(excluded))
    if participant:result.update(answered=answered,coverage=answered/eligible if eligible else None,
                                 coverage_numerator=answered,coverage_denominator=eligible)
    return result


def score(release,clip_id,scene,rows):
    start,end=scene;gold=[r for r in release.reference if r['clip_id']==clip_id]
    selected=[r for r in gold if overlap(interval(r),scene)>0]
    ambiguous={r['id'] for r in selected if any(q['id']!=r['id'] and overlap(interval(r),interval(q))>0 for q in gold)}
    hypotheses=final_rows(rows)
    if any(r['start_s']<start-.001 or r['end_s']>end+.001 for r in hypotheses):
        raise ValueError('Реплики выходят за границы сцены опыта.')
    links={r['id']:[h for h in hypotheses if matches(interval(r),(h['start_s'],h['end_s']))] for r in selected}

    def reason(r,field):
        if r['start_seconds']<start or r['end_seconds']>end:return 'scene_boundary'
        if r['id'] in ambiguous:return 'ambiguous_reference_overlap'
        if (r.get('evaluation_masks') or {}).get(field) is not True:return 'mask_not_admitted'
        expected=r.get(FIELDS[field][1])
        if field.endswith('gender') and expected not in ('male','female'):return 'gender_not_applicable'
        if not field.endswith('gender') and not known(expected):return 'reference_unknown'
        return None

    weights=defaultdict(float)
    for r in selected:
        for field in ('speaker','addressee'):
            if reason(r,field):continue
            for h in links[r['id']]:
                predicted=h.get(FIELDS[field][2])
                if known(predicted):weights[(predicted,r[FIELDS[field][1]])]+=overlap(interval(r),(h['start_s'],h['end_s']))
    mapping=maximum_mapping(weights);cases=[];diagnostics=[]
    for r in selected:
        matched=links[r['id']];checks={}
        for field,(_,reference_field,output_field) in FIELDS.items():
            excluded=reason(r,field);expected=r.get(reference_field)
            actual=sorted({h[output_field] for h in matched if known(h.get(output_field))})
            if excluded:checks[field]=check(None,None,'excluded',excluded)
            elif not actual:checks[field]=check(expected,None,'unknown')
            elif len(actual)>1:checks[field]=check(expected,actual,'conflicting')
            else:
                value=actual[0]
                accepted=(r.get('accepted_speaker_ids') or [expected]) if field=='speaker' else [expected]
                correct=value==expected if field.endswith('gender') else mapping.get(value) in accepted
                checks[field]=check(expected,value,'correct' if correct else 'incorrect')
        action=release.annotations[r['id']].get('metrics',{}).get('target_action',{}).get('status')
        excluded=('scene_boundary' if r['start_seconds']<start or r['end_seconds']>end else
                  'ambiguous_reference_overlap' if r['id'] in ambiguous else
                  'not_target_speech' if r.get('expected_action')!='translate_and_voice' else
                  'target_action_not_ready' if action!='ready' else
                  'mask_not_admitted' if (r.get('evaluation_masks') or {}).get('exact_boundary') is not True else
                  'clip_edge_truncated' if r.get('clip_edge_truncated') else None)
        present=any(h['asr_has_text'] for h in matched)
        checks['asr_miss']=check(True,None,'excluded',excluded) if excluded else check(True,present,'correct' if present else 'incorrect')
        cases.append(dict(reference_id=r['id'],kind='utterance',start_s=r['start_seconds'],end_s=r['end_seconds'],
                          utterance_ids=[h['utterance_id'] for h in matched],checks=checks))
        positions=[h['decision_position_s'] for h in matched if number(h.get('decision_position_s'))]
        first=min(positions) if positions else None
        diagnostics.append(dict(reference_id=r['id'],first_decision_position_s=first,
            first_answer_after_reference_end=first>r['end_seconds'] if first is not None else None,
            deliveries=[{k:h[k] for k in ('utterance_id','available_until_s','decision_position_s','synthesis_ready_position_s','published_position_s') if k in h} for h in matched]))

    events=[r for r in release.events if r['clip_id']==clip_id]
    forbidden=[interval(r) for r in gold]+[interval(e) for e in events
        if ('speech' in e.get('kind','') and e['kind']!='non_speech') or 'singing' in e.get('kind','')]
    controls=[];control_exclusions=Counter()
    for e in events:
        bounds=interval(e)
        if overlap(bounds,scene)<=0:continue
        annotation=release.annotations.get(e['id'],{})
        action=annotation.get('expected',{}).get('action',{})
        if e.get('kind')!='non_speech':why='not_no_words_control'
        elif bounds[0]<start or bounds[1]>end:why='scene_boundary'
        elif annotation.get('metrics',{}).get('target_action',{}).get('status')!='ready':why='target_action_not_ready'
        elif action.get('skip_entire_window_allowed') is not True:why='speech_in_event_window'
        elif any(overlap(bounds,(a-.6,b+.6))>0 for a,b in forbidden):why='speech_or_singing_nearby'
        else:why=None
        if why:control_exclusions[why]+=1
        else:controls.append([bounds[0],bounds[1],[e['id']]])
    merged=[]
    for a,b,ids in sorted(controls):
        if merged and a<merged[-1][1]:merged[-1][1]=max(b,merged[-1][1]);merged[-1][2]+=ids
        else:merged.append([a,b,ids])
    for a,b,ids in merged:
        matched=[h for h in hypotheses if matches((a,b),(h['start_s'],h['end_s']))]
        present=any(h['asr_has_text'] for h in matched)
        cases.append(dict(reference_id=ids[0],reference_ids=ids,kind='control',start_s=a,end_s=b,
                          utterance_ids=[h['utterance_id'] for h in matched],checks={
                              'asr_hallucination':check(False,present,'incorrect' if present else 'correct')}))
    metrics={key:summarize(cases,key,values[0],True) for key,values in FIELDS.items()}
    metrics['asr_miss']=summarize(cases,'asr_miss','ASR-07',False)
    metrics['asr_hallucination']=summarize(cases,'asr_hallucination','ASR-08',False)
    metrics['asr_hallucination']['excluded']=dict(control_exclusions)
    metrics['asr_hallucination']['control_seconds']=sum(b-a for a,b,_ in merged)
    return dict(metrics=metrics,cases=cases,speaker_mapping=mapping,delivery_diagnostics=diagnostics)
