"""Turn one completed source cycle into the public utterance contract."""

import copy


def remember_source(known, result):
    """Keep ASR as the quotable source. A revision is a separate, revocable hint."""
    target = result["target"]
    source = result.get("source") or {}
    if source.get("text") is None:
        return
    row = dict(
        source_id=target["source_id"],
        text=target["text"],
        speaker_id=target.get("speaker_id"),
        start_s=target["start_s"],
        end_s=target["end_s"],
    )
    if (
        source.get("status") == "reconciled"
        and source.get("uncertain") is False
        and source["text"] != target["text"]
        and result.get("working_scope")
    ):
        row.update(
            working_text=source["text"],
            working_basis=source["basis"],
            _working_scope=result["working_scope"],
        )
    if (
        result.get("version") == "5"
        and not source.get("uncertain")
        and source.get("text") == target["text"]
    ):
        row["_language"] = result["language"]
        if result.get("facts", {}).get("speaker_gender"):
            row["_voice_fact"] = copy.deepcopy(result["facts"]["speaker_gender"])
    if result.get("version") == "5" and target.get("voice_hint"):
        row["voice_hint"] = copy.deepcopy(target["voice_hint"])
    known[row["source_id"]] = row


def materialize(result, source_rows):
    source = result.get("source") or {}
    target = result["target"]
    ids = source.get("source_ids", [])
    if not ids or ids[0] not in source_rows:
        raise ValueError("Не найдены исходные фрагменты реплики.")
    row = copy.deepcopy(source_rows[ids[0]])
    uid = target["utterance_id"]
    review = result.get("review") or {}
    row.update(
        utterance_id=uid,
        start_s=target["start_s"],
        end_s=target["end_s"],
        original_text=target["text"],
        verified_text=source.get("text"),
        translation_initial=result.get("translation_initial"),
        translation_ru=result.get("translation"),
        speaker_id=target.get("speaker_id"),
        status="translated" if result.get("translation") else "skipped",
        translation_check=dict(
            status=review.get("status", "not_reviewed"),
            method=review.get("method","disabled"),
            reason=review.get("reason", "Проверка не выполнялась."),
        ),
        react_v5=dict(
            status=result["status"],
            source_ids=copy.deepcopy(ids),
            uncertain=source.get("uncertain", True),
            steps=copy.deepcopy(result.get("events", [])),
        ),
        clips=[],
    )
    row["react_v5"]["language"] = result.get("language")
    if result.get("subtitle_context") is not None:
        row["subtitle_context"] = copy.deepcopy(result["subtitle_context"])
    facts = result.get("facts", {})
    for name, key in [
        ("speaker_gender", "grammatical_gender"),
        ("addressee_id", "addressee_id"),
        ("addressee_gender", "addressee_grammatical_gender"),
    ]:
        if name in facts:
            row[key] = facts[name]["value"]
    row["react_v5"]["fact_fields"] = sorted(facts)
    if facts.get("addressee_candidates"):
        row.pop("addressee_id", None)
        row.pop("addressee_grammatical_gender", None)
        row["react_v5"]["addressee_candidates"] = [c["id"] for c in facts["addressee_candidates"]]
    if facts.get("referents"):
        row["react_v5"]["referents"] = [
            dict(mention=r["mention"], gender=r["gender"]["value"]) for r in facts["referents"]
        ]
    if row.get("source_analysis") and "speaker_gender" in facts:
        row["source_analysis"] = dict(row["source_analysis"], grammar_basis="dialogue_evidence")
    return row
