"""Validate the observations available to a single utterance."""

import copy, math


def prepare(value):
    if not isinstance(value, dict) or set(value) != {
        "language",
        "target",
        "subtitles",
        "observations",
        "facts",
    }:
        raise ValueError("Invalid contextual translation input.")
    result = copy.deepcopy(value)
    target = result["target"]
    language = result["language"]
    if not isinstance(language, str) or not language.strip() or not isinstance(target, dict):
        raise ValueError("Invalid target language or row.")
    if (
        type(target.get("id")) is not int
        or target["id"] < 0
        or not isinstance(target.get("source_id"), str)
        or not target["source_id"]
    ):
        raise ValueError("Invalid target identity.")
    if not isinstance(target.get("text"), str) or not target["text"].strip():
        raise ValueError("Target text is missing.")
    if (
        type(target.get("confirmed", False)) is not bool
        or type(target.get("uncertain", False)) is not bool
    ):
        raise ValueError("Invalid target confidence flags.")
    start, end = target.get("start_s"), target.get("end_s")
    if (
        any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end))
        or start < 0
        or end <= start
    ):
        raise ValueError("Invalid target interval.")
    if not all(isinstance(result[k], list) for k in ("subtitles", "observations")) or not isinstance(
        result["facts"], dict
    ):
        raise ValueError("Invalid context.")
    sources = {}

    def remember(row):
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("source_id"), str)
            or not row["source_id"]
            or not isinstance(row.get("text"), str)
        ):
            raise ValueError("Context needs source IDs and original text.")
        sid = row["source_id"]
        old = sources.get(sid)
        if old is not None and old != row["text"]:
            raise ValueError("A source ID refers to different texts.")
        sources[sid] = row["text"]

    remember(target)
    for row in [*target.get("fragments", []), *result["subtitles"], *result["observations"]]:
        remember(row)

    def validate_evidence(item):
        if isinstance(item, dict):
            if (
                "value" in item
                and item["value"] not in (None, "unknown", "not_applicable")
                and not item.get("evidence")
            ):
                raise ValueError("A known fact needs available evidence.")
            if "evidence" in item:
                if not isinstance(item["evidence"], list):
                    raise ValueError("Invalid fact evidence.")
                for proof in item["evidence"]:
                    if (
                        not isinstance(proof, dict)
                        or not isinstance(proof.get("quote"), str)
                        or not proof["quote"].strip()
                        or proof.get("source_id") not in sources
                        or proof["quote"] not in sources[proof["source_id"]]
                    ):
                        raise ValueError("Fact evidence is not in the available source.")
            for child in item.values():
                validate_evidence(child)
        elif isinstance(item, list):
            for child in item:
                validate_evidence(child)

    validate_evidence(result["facts"])
    return result
