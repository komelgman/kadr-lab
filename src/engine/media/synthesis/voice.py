"""Resolve the single approved synthetic voice without modifying the bank."""
import hashlib
import json
from pathlib import Path


def voice_reference(bank, voice_id="voxcpm-neutral", expected_sha=None):
    if bank is None: raise ValueError("Банк голосов не настроен. Проверьте параметр voice_bank в engine-runtime.json.")
    bank=Path(bank).resolve()
    manifest=json.loads((bank/"voices.json").read_text(encoding="utf-8"))
    item=next((v for v in manifest["voices"] if v["id"]==voice_id and v.get("active",True)),None)
    if item is None: raise ValueError("Выбранный диктор отсутствует в действующем банке.")
    path=(bank/item["reference_file"]).resolve()
    if not path.is_relative_to(bank) or not path.is_file() or path.stat().st_size>32*1024*1024:
        raise ValueError("Недоступен референс выбранного диктора.")
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    if digest!=item["reference_sha256"]: raise ValueError("Референс голоса изменился. Проверьте банк голосов.")
    if expected_sha is not None and digest!=expected_sha:
        raise ValueError("Референс изменился после начала сеанса. Начните обработку заново.")
    return dict(voice_id=voice_id,name=item["name"],reference=path,reference_sha256=digest,seed=42)
