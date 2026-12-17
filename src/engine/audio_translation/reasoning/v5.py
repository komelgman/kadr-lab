"""Keep supported voice evidence within the current dialogue."""

import copy

MEMORY_ROWS = 12


def voice_hint(row):
    analysis = row.get("source_analysis") or {}
    score = analysis.get("acoustic_score")
    gender = row.get("acoustic_class")
    if (
        row.get("speaker_id")
        and row.get("overlap") is False
        and gender in ("male", "female")
        and analysis.get("availability") == "available"
        and analysis.get("basis") == "original_audio"
        and type(score) in (int, float)
        and 0.9 <= score <= 1
    ):
        return dict(gender=gender, score=round(score, 3))


def inherit_voice(event, observations, language):
    """Never carry a listener or a referent to another line by position alone."""
    if not event.get("speaker_id") or event.get("overlap"):
        return {}
    visible = {row["source_id"]: row for row in observations}
    candidates = []
    for row in observations:
        value = row.get("_voice_fact")
        if (
            row.get("speaker_id") != event["speaker_id"]
            or row.get("_language") != language
            or not value
            or not value.get("evidence")
        ):
            continue
        if all(
            p["source_id"] in visible
            and visible[p["source_id"]].get("speaker_id") == event["speaker_id"]
            and p["quote"] in visible[p["source_id"]]["text"]
            for p in value["evidence"]
        ):
            candidates.append(value)
    if len({item["value"] for item in candidates}) == 1:
        return dict(speaker_gender=copy.deepcopy(candidates[-1]))
    return {}


def scene_context(event, observations, language):
    recent = sorted(observations, key=lambda row: row["end_s"])[-MEMORY_ROWS:]
    facts = inherit_voice(event, recent, language)
    public = [{k: v for k, v in row.items() if k not in ("_voice_fact", "_language")} for row in recent]
    return public, facts


def voice_label(index):
    """Short session-scoped labels, including AA and beyond for large casts."""
    label = ""
    while True:
        index, digit = divmod(index, 26)
        label = chr(65 + digit) + label
        if not index:
            return label
        index -= 1
