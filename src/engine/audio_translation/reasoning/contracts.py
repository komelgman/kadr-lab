"""Whitelist fields when reading archived reasoning traces."""

BUDGETS = dict(
    max_context_reads=1,
    max_audio_retries=1,
    max_translation_retries=2,
    time_budget_s=60,
    max_audio_seconds=8,
)


def archive_summary(value):
    import re

    result = {}
    if value.get("status") in (
        "finished",
        "no_question",
        "action_budget",
        "tool_budget",
        "time_budget",
        "invalid_decision",
    ):
        result["status"] = value["status"]
    if value.get("deadline_mode") in ("wall_time", "playback", "scenario"):
        result["deadline_mode"] = value["deadline_mode"]
    for key in ("actions", "reason_calls", "reserve_ms", "remaining_ms"):
        if type(value.get(key)) is int and value[key] >= 0:
            result[key] = value[key]
    if isinstance(value.get("schema_sha256"), str) and re.fullmatch(
        "[a-f0-9]{64}", value["schema_sha256"]
    ):
        result["schema_sha256"] = value["schema_sha256"]
    result["budgets"] = {
        k: v
        for k, v in value.get("budgets", {}).items()
        if k in (*BUDGETS, "max_actions", "max_reason_calls") and type(v) is int
    }
    result["steps"] = []
    for row in value.get("steps", []):
        item = {k: row[k] for k in ("action", "utterance_id", "status", "reason_code") if k in row}
        if item.get("action") not in ("context", "audio", "translate") or item.get("status") not in (
            "available",
            "unavailable",
            "failed",
            "refused",
        ):
            continue
        if item.get("reason_code") not in (
            None,
            "tool_budget",
            "time_budget",
            "tool_failed",
            "no_new_evidence",
        ):
            item.pop("reason_code", None)
        for key in ("duration_ms", "remaining_ms", "estimate_ms", "batch"):
            if type(row.get(key)) is int and row[key] >= 0:
                item[key] = row[key]
        for key in ("automatic", "input_changed", "parallel", "started"):
            if type(row.get(key)) is bool:
                item[key] = row[key]
        result["steps"].append(item)
    result["choices"] = []
    for choice in value.get("choices", []):
        if not isinstance(choice, dict):
            continue
        if choice.get("action") not in ("read", "finish", "unknown") or choice.get("status") not in (
            "accepted",
            "rejected",
            "finished",
        ):
            continue
        item = {k: choice[k] for k in ("action", "status", "utterance_id") if k in choice}
        item["tools"] = [a for a in choice.get("tools", [])[:2] if a in ("context", "audio")]
        if type(choice.get("batch")) is int and choice["batch"] >= 0:
            item["batch"] = choice["batch"]
        result["choices"].append(item)
    return result


def published_summary(value, mapping):
    result = archive_summary(value)
    for step in result["steps"]:
        step["utterance_id"] = mapping.get(step.get("utterance_id"), step.get("utterance_id"))
    for choice in result["choices"]:
        choice["utterance_id"] = mapping.get(choice.get("utterance_id"), choice.get("utterance_id"))
    return result
