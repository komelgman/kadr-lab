"""Stable identifiers and speech language for the current audio track."""

import hashlib, re


def source_language(languages, track, detected, speech):
    """Pin the first known speech language per session track, including across seeks."""
    from engine.context.subtitles.context import language

    code = language((detected or "und").strip().lower()) or "und"
    if speech and code not in ("und", "unknown", "mul", "zxx"):
        return languages.setdefault(track, code)
    return languages.get(track, code)


def source_id(start_frame, local_id):
    if type(start_frame) is not int or start_frame < 0 or not isinstance(local_id, str) or not local_id:
        raise ValueError("Invalid source event identity.")
    suffix = (
        local_id
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", local_id)
        else hashlib.sha256(local_id.encode("utf-8")).hexdigest()
    )
    return f"{start_frame}-{suffix}"
