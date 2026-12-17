"""Use a bounded prefix of an already recognized successor, without moving speech."""
from engine.media.buffers import join

MAX_EXTRA_S = 1.25


def near_boundary(selected, right):
    return any(r.get('translation') and r['target']['end_s'] > right - MAX_EXTRA_S
               for r in selected)


def extend(group, later, rate):
    """Transfer observed pause frames once. Retain each window's own trace and evidence."""
    last = group[-1]
    at = round(last['end'] * rate)
    if round(later['start'] * rate) != at:
        raise ValueError('Несмежные окна звука.')
    until = min(at + round(MAX_EXTRA_S * rate), round(later['first_voice'] * rate),
                round(later['end'] * rate) - 1)
    if until <= at:
        return group
    count = until - at
    extended = dict(last, end=until/rate)
    for key in ('original', 'vocals'):
        extended[key] = join([last[key], later[key][:count]])
        later[key] = later[key][count:]
    later['start'] = until/rate
    return [*group[:-1], extended]
