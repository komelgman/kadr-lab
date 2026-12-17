"""Fit speech forward only. ASR marks the source speech, not the end of the pause."""
def placement(row, start, frames, following, samples, rate):
    left = max(0, round((row['start_s'] - start) * rate))
    limit = min(frames, round((following - start) * rate))
    if limit <= left:
        raise ValueError("Нет свободного интервала для русской реплики.")
    # Keep the original voice ducked for its full duration. Leave the rest of the gap intact.
    right = min(limit, max(round((row['end_s'] - start) * rate), left + samples))
    return left, right, max(1., samples / (limit - left))


def following_boundary(rows,index,end):
    """Keep source overlaps, but extend a translation only into unoccupied silence."""
    stop=rows[index]['end_s']
    following=rows[index+1]['start_s'] if index+1<len(rows) else end
    if following<stop or any(previous['end_s']>stop for previous in rows[:index]):
        return min(end,stop)
    return following
