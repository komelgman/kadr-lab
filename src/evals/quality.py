"""Paired outcomes for a single metric. Missing evidence never earns a win."""
from collections import Counter

EVALUATED = {'correct', 'incorrect'}
STATES = EVALUATED | {'missing', 'error', 'unassessed', 'excluded'}
TRIAL = dict(passed='correct', failed='incorrect', not_run='missing',
             error='error', needs_review='unassessed')


def summary(states):
    counts = Counter(states.values())
    if set(counts) - STATES:
        raise ValueError('Unknown quality status.')
    eligible = len(states) - counts['excluded']
    judged = counts['correct'] + counts['incorrect']
    return dict(total=len(states), eligible=eligible, judged=judged,
                coverage=judged / eligible if eligible else None,
                accuracy_among_judged=counts['correct'] / judged if judged else None,
                **{key: counts[key] for key in sorted(STATES)})


def paired(before, after, *, critical=(), compatible=True):
    """Use the same judged IDs on both sides and expose every coverage change."""
    result = dict(before=summary(before), after=summary(after), transitions={},
                  improvements=[], regressions=[], stable_correct=[], stable_incorrect=[],
                  lost_coverage=[], gained_coverage=[], mask_changed=[], new_errors=[], new_missing=[])
    for key in sorted(before.keys() & after.keys()):
        a, b = before[key], after[key]
        result['transitions'].setdefault(a + '->' + b, []).append(key)
        if (a == 'excluded') != (b == 'excluded'):
            result['mask_changed'].append(key)
            continue
        if a != b and b in ('error','missing'):
            result['new_errors' if b=='error' else 'new_missing'].append(key)
        if a in EVALUATED and b in EVALUATED:
            if a == b:
                bucket = 'stable_' + a
            else:
                bucket = 'improvements' if b == 'correct' else 'regressions'
            result[bucket].append(key)
        elif a in EVALUATED:
            result['lost_coverage'].append(key)
        elif b in EVALUATED:
            result['gained_coverage'].append(key)
    n = sum(len(result[k]) for k in ('stable_correct','stable_incorrect','improvements','regressions'))
    net = len(result['improvements']) - len(result['regressions'])
    valid = compatible and before.keys() == after.keys() and not result['mask_changed']
    losses = set(result['regressions'] + result['lost_coverage'] + result['new_errors'] + result['new_missing'])
    result.update(paired=n, delta_pp=100 * net / n if n and valid else None,
                  critical_losses=sorted(losses.intersection(critical)),
                  removed=sorted(before.keys() - after.keys()), added=sorted(after.keys() - before.keys()))
    return result
