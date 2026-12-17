"""Show each regression; a stable mean cannot hide a newly failing case."""
from evals.reporting import index
from evals.quality import TRIAL, paired
from evals.scoring import summarize


def compare(baseline,candidate):
    before=index(baseline);after=index(candidate);reasons=[]
    for key in ('mode','model','grader'):
        if baseline.get(key)!=candidate.get(key):reasons.append(key+'_changed')
    if not baseline.get('grader') and not candidate.get('grader'):
        reasons.append('grader_unknown')
    same_execution=not reasons
    old,new=set(before),set(after)
    if old!=new:reasons.append('case_or_repeat_set_changed')
    incompatible=[];unchanged=[]
    initial,final,fields_a,fields_b={},{},{},{}
    for key in sorted(old&new):
        a,b=before[key],after[key];label=f'{key[0]}#{key[1]}'
        if a['revision']!=b['revision'] or a['suite']!=b['suite'] or a['fingerprints']!=b['fingerprints']:
            incompatible.append(label);continue
        if not same_execution:continue
        initial[label]=TRIAL[a['status']]
        final[label]=TRIAL[b['status']]
        if a['status']==b['status']:unchanged.append(label)
        previous={c['name']:c for c in a.get('checks',[])};current={c['name']:c for c in b.get('checks',[])}
        for name in previous.keys() | current.keys():
            fields_a[label+':'+name]=TRIAL[previous.get(name,{}).get('status','not_run')]
            fields_b[label+':'+name]=TRIAL[current.get(name,{}).get('status','not_run')]
    if incompatible:reasons.append('case_conditions_or_reference_changed')
    quality=paired(initial,final,compatible=not reasons)
    fields=paired(fields_a,fields_b,compatible=not reasons)
    return dict(version='intelligence-eval-comparison/1',comparable=not reasons,reasons=reasons,
        added=[f'{a}#{b}' for a,b in sorted(new-old)],removed=[f'{a}#{b}' for a,b in sorted(old-new)],
        incompatible=incompatible,quality=quality,check_quality=fields,unchanged=unchanged,
        regressions=quality['regressions'],improvements=quality['improvements'],
        lost_coverage=quality['lost_coverage'],gained_coverage=quality['gained_coverage'],
        check_regressions=fields['regressions'],check_improvements=fields['improvements'],
        before=summarize(list(before.values())),after=summarize(list(after.values())),
        source_change=dict(before=baseline.get('provenance'),after=candidate.get('provenance')))
