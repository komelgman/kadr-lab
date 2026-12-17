"""Closed assertions score controlled cases, not general translation quality."""
import re,unicodedata
from collections import Counter,defaultdict


def normalized(text):
    text=unicodedata.normalize('NFKC',text).casefold().replace('−','-')
    return ' '.join(re.findall(r'[+-]?\d+(?:[.,]\d+)*|\w+',text))


def equivalent(actual, expected):
    """Preserve numeric comparisons without treating booleans as numbers."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is bool and type(expected) is bool and actual == expected
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(equivalent(actual[k], v) for k, v in expected.items())
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(equivalent(a, b) for a, b in zip(actual, expected))
    return actual == expected


def grade(case,actual):
    if case.reference_status!='verified':return 'needs_review',[]
    checks=[]
    for expected in case.expected:
        value=actual;found=True
        try:
            for part in expected.path:value=value[part]
        except (KeyError,IndexError,TypeError):value=None;found=False
        operator=expected.operator;status='failed'
        if found:
            if operator=='equals':status='passed' if equivalent(value,expected.value) else 'failed'
            elif operator=='one_of':status='passed' if any(equivalent(value,option) for option in expected.value) else 'failed'
            elif operator=='present':status='passed' if bool(value.strip() if isinstance(value,str) else value)==expected.value else 'failed'
            elif operator=='evidence':
                valid=isinstance(value,list) and any(isinstance(p,dict) and p.get('source_id') in expected.value['source_ids'] and
                    isinstance(p.get('quote'),str) and any(' '+normalized(cue)+' ' in ' '+normalized(p['quote'])+' ' for cue in expected.value['cues']) for p in value)
                status='passed' if valid else 'failed'
            elif isinstance(value,str):
                text=normalized(value)
                status='passed' if text in [normalized(v) for v in expected.value] else 'failed' if text in [normalized(v) for v in expected.wrong] else 'needs_review'
        checks.append(dict(name=expected.name,path=expected.path,operator=operator,expected=expected.value,
                           actual=value,status=status,metric=expected.metric))
    return ('failed' if any(c['status']=='failed' for c in checks) else
            'needs_review' if any(c['status']=='needs_review' for c in checks) else 'passed'),checks


def summarize(rows):
    suites=defaultdict(list)
    for row in rows:suites[row['suite']].append(row)
    result={}
    for suite,values in suites.items():
        eligible=[r for r in values if r['reference_status']=='verified'];counts=Counter(r['status'] for r in values)
        scored=Counter(r['status'] for r in eligible)
        fields=[]
        for row in eligible:
            actual={c['name']:c for c in row.get('checks',[])}
            for reference in row.get('expected',row.get('checks',[])):
                if reference.get('metric')!='field':continue
                observed=actual.get(reference['name'],{})
                fields.append(dict(expected=reference.get('value',reference.get('expected')),actual=observed.get('actual'),status=observed.get('status','not_run')))
        known=[c for c in fields if c['expected'] not in (None,'unknown','not_applicable')]
        answered=[c for c in known if c['actual'] not in (None,'unknown','not_applicable')]
        result[suite]=dict(planned=len(values),eligible=len(eligible),disputed=len(values)-len(eligible),
            executed=sum(r['status'] not in ('not_run',) for r in values),
            **{s:counts[s] for s in ('passed','failed','error','needs_review','not_run')},
            pass_rate=scored['passed']/len(eligible) if eligible and any(r['status']!='not_run' for r in eligible) else None,
            judgement_coverage=(scored['passed']+scored['failed'])/len(eligible) if eligible else None,
            model_quality_trials=sum(r.get('measurement_kind')=='model_quality' for r in values),
            field_accuracy=sum(c['status']=='passed' for c in fields)/len(fields) if fields else None,
            answer_coverage=len(answered)/len(known) if known else None,
            accuracy_among_answers=sum(c['status']=='passed' for c in answered)/len(answered) if answered else None)
    return result
