"""Joining adjacent speech fragments when diarization is incomplete."""

import re

from engine.context.subtitles.context import language

from .scene import code


def normalize(text):
    """Match raw caption fragments by letters and numbers, ignoring combining marks."""
    return "".join(c for c in text.casefold() if c.isalnum())


def lines(text, lang):
    """A physical wrap may continue a line, a new turn never does."""
    group = []
    for raw in text.splitlines():
        line = raw.strip(" \t\u200e\u200f\u202a\u202b\u202c\ufeff")
        if group and not _wrap(group, line, lang):
            yield " ".join(group)
            group = []
        if line:
            group.append(line)
    if group:
        yield " ".join(group)


def _wrap(group, line, lang):
    prev = group[-1]
    if (
        not line
        or len(group) >= 4
        or sum(map(len, group)) + len(line) > 160
        or prev.casefold() == line.casefold()
        or (prev.isupper() and line.isupper())
        or re.match(r"^[-–—―•#♪♫(\[【（«“¿¡…]|^.{1,22}[:：]\s*", line)
        or re.match(r"^(?:[-–—]\s*)?[\[(（【]", prev)
        or re.search(r'[】\]）]$|[.?!。！？…:：;；♪♫#؟۔]["»”’\')]*$', prev)
    ):
        return False
    return line[0].islower() or prev.endswith(("、", "，", "،", ",")) or lang in ("ko", "zh", "ar", "th")


def single_turn(cue):
    parts = (cue.get("annotations") or {}).get("parts", [])
    return len({part.get("speaker") for part in parts}) <= 1


def originals(cycle):
    lang = language(cycle.data["language"])
    return [
        c
        for c in cycle.data["subtitles"]
        if code(c) == lang
        and single_turn(c)
        and lang not in ("und", "unknown")
        and c.get("kind") not in ("sound", "music", "annotation")
    ]


def possible(cycle):
    target = cycle.data["target"]
    left = normalize(target["text"])
    return bool(left) and any(
        c["start_s"] < target["end_s"]
        and c["end_s"] > target["end_s"]
        and any(left in normalize(line)[:-1] for line in lines(c["text"], code(c)))
        for c in originals(cycle)
    )


def linked(cycle, left, right):
    x, y = normalize(left["text"]), normalize(right["text"])
    if not x or not y:
        return False
    hits = 0
    for cue in originals(cycle):
        if cue["start_s"] >= left["end_s"] or cue["end_s"] <= right["start_s"]:
            continue
        hits += sum(x + y in normalize(line) for line in lines(cue["text"], code(cue)))
    return hits == 1


def accept(cycle, row, event):
    if event.get("overlap") or event["start_s"] < row["end_s"]:
        return False
    prev = row["fragments"][-1]
    voice = event.get("speaker_id")
    if row["speaker_id"] and voice and row["speaker_id"] != voice:
        return False
    if prev["speaker_id"] and voice:
        return cycle.cut
    if not prev["speaker_id"] and not voice:
        return False
    return linked(cycle, prev, event)
