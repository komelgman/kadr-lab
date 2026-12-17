"""Score anonymous speaker tracks. This is not a frame-level DER."""
from itertools import combinations

def dominant(frames):
    counts = frames.sum(axis=0)
    if not counts.any() or (counts == counts.max()).sum() != 1:
        return None
    return int(counts.argmax())


def alignment(truth, found):
    """One assignment per clip, never per window. Ignore unobserved speakers."""
    import numpy as np
    from scipy.optimize import linear_sum_assignment
    users = sorted(set(truth))
    slots = sorted(set(found) - {None})
    votes = np.zeros((len(users), len(slots)), dtype=int)
    for user, slot in zip(truth, found, strict=True):
        if slot is not None:
            votes[users.index(user), slots.index(slot)] += 1
    rows, cols = linear_sum_assignment(votes, maximize=True)
    return {slots[j]: users[i] for i, j in zip(rows, cols) if votes[i, j]}


def pair_errors(truth, found):
    """Count errors among pairs with two assigned IDs, separately from misses."""
    result = dict(same=0, split=0, different=0, merged=0)
    for (a, x), (b, y) in combinations(zip(truth, found, strict=True), 2):
        if x is None or y is None:
            continue
        if a == b:
            result['same'] += 1
            result['split'] += int(x != y)
        else:
            result['different'] += 1
            result['merged'] += int(x == y)
    return result
