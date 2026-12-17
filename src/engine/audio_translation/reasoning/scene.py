"""Render the permitted scene once. Only Reason sees subsequent captions."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass

from engine.context.subtitles.context import language
from engine.context.subtitles.multilingual import signals

from .prompts import HEADER
from .v5 import voice_label

NAMES = {
    "en": "английский",
    "ru": "русский",
    "fr": "французский",
    "ko": "корейский",
    "ja": "японский",
    "es": "испанский",
    "de": "немецкий",
    "pl": "польский",
    "it": "итальянский",
    "zh": "китайский",
    "pt": "португальский",
}
ENGLISH = {
    "en": "English",
    "ru": "Russian",
    "fr": "French",
    "ko": "Korean",
    "ja": "Japanese",
    "es": "Spanish",
    "de": "German",
    "pl": "Polish",
    "it": "Italian",
    "zh": "Chinese",
    "pt": "Portuguese",
}
GENDER = {"male": "мужской", "female": "женский"}


def code(cue):
    return language(cue.get("language") or "und")


def _text_key(text):
    return re.sub(r"[^\w]+", "", text.casefold())


def _match(cues, target, original):
    left, right = target["start_s"], target["end_s"]

    def score(c):
        return (min(right, c["end_s"]) - max(left, c["start_s"])) / max(
            0.001, right - left, c["end_s"] - c["start_s"]
        )

    cue = max(cues, key=score)
    if score(cue) <= 0:
        return None
    if original:
        parts = re.split(r"\n|(?:^|\s)[-–—]\s+", cue["text"])
        for part in parts:
            if _text_key(part) and _text_key(part) == _text_key(target["text"]):
                return dict(cue, text=part.strip())
    if score(cue) >= 0.35:
        return dict(cue, text=" ".join(cue["text"].split()))
    return None


def _languages(captions, original, known):
    base = [lang for lang in dict.fromkeys((original, "ru")) if lang in captions]
    covered = {"speaker_gender"} if known else set()

    def clues(lang):
        cue = captions[lang]
        if cue.get("kind") in ("sound", "music", "annotation"):
            return set()
        return {key for key, _, _ in signals(cue)}

    for lang in base:
        covered.update(clues(lang))
    extra = ["en", "pl", "es"] if original in ("ja", "ko", "zh", "und") else ["pl", "en", "es"]
    choices = [lang for lang in extra + ["de", "fr", "it"] if lang in captions and lang not in base]
    best = max(choices, key=lambda lang: len(clues(lang) - covered), default=None)
    if best and clues(best) - covered:
        base.append(best)
    return base


def _window(data, original, known):
    target = data["target"]
    tracks = defaultdict(list)
    for cue in sorted(data["subtitles"], key=lambda c: c["start_s"]):
        tracks[code(cue)].append(cue)
    current = {lang: c for lang, track in tracks.items() if (c := _match(track, target, lang == original))}
    selected = {k: current[k] for k in _languages(current, original, known)}
    later = [[], []]
    end = target["end_s"]
    for lang in dict.fromkeys([*selected, original, "ru"]):
        cue = selected.get(lang)
        track = tracks[lang]
        if cue:
            i = next(i for i, c in enumerate(track) if c["source_id"] == cue["source_id"])
            track = [
                c for c in track[i + 1 :] if c.get("subtitle_source_id") == cue.get("subtitle_source_id")
            ]
        else:
            track = [c for c in track if c["start_s"] >= end]
        for n, c in enumerate(track[:2]):
            if c["start_s"] < end - 0.15 or c["end_s"] > end + 15:
                break
            later[n].append(f"[{lang}] " + " ".join(c["text"].split()))
    return selected, later


@dataclass(frozen=True)
class Scene:
    context: str
    reason: str
    local_reason: str
    original: str
    captions: dict
    voices: bool
    history: bool


def build(data, voice_labels=None, *, cut=False):
    original = language(data["language"])
    target = data["target"]
    labels = {}
    votes = defaultdict(set)

    def speaker(row):
        sid = row.get("speaker_id")
        if not sid or row.get("overlap"):
            return "?"
        label = (voice_labels or {}).get(sid) or labels.setdefault(sid, voice_label(len(labels)))
        hint = row.get("voice_hint") or {}
        if hint.get("gender") in GENDER and 0.9 <= hint.get("score", 0) <= 1:
            votes[label].add(hint["gender"])
        return label

    rows = sorted(
        (r for r in data["observations"] if r["end_s"] <= target["start_s"]), key=lambda r: r["end_s"]
    )[-12:]
    history = [(speaker(row), row["text"]) for row in rows]
    label = speaker(target)
    voices = {key: next(iter(v)) if len(v) == 1 else "unknown" for key, v in sorted(votes.items())}
    captions, later = _window(data, original, voices.get(label) in GENDER)
    dialogue = [f"{k}: {v}" for k, v in history]
    def local_voice(key):
        return "<unknown>" if key == "?" else key

    local = []
    if not cut:
        local.append(f"Язык исходной речи — {NAMES.get(original, original)}.")
    local.append("История диалога:")
    local.extend(f"{local_voice(k)}: {v}" for k, v in history)
    local.append(f"Текущая реплика: {local_voice(label)}: " + target["text"])
    subtitles = " | ".join(f"[{k}] " + c["text"] for k, c in captions.items())
    parts = [HEADER]
    if not cut:
        parts.append(f"Primary language of the source audio: {ENGLISH.get(original, original)} ({original}).")
    parts.extend(
        ["Dialogue: " + json.dumps(dialogue, ensure_ascii=False), f"ASR TARGET: {label}: " + target["text"]]
    )
    context = ["Язык оригинала — " + NAMES.get(original, original) + "."]
    if label != "?":
        context.append("Текущую фразу произносит участник " + label + ".")
    if captions:
        parts.append("Subtitle: " + subtitles)
        local.append("Субтитры этой реплики: " + subtitles)
    if voices:
        local.append(
            "Пол по голосу, для остальных неизвестен: "
            + ", ".join(f"{k}: {GENDER.get(v, 'неизвестен')}" for k, v in voices.items())
        )
        parts.append(
            "Voice hints (acoustic gender by voice, unlisted = unknown): "
            + ", ".join(f"{k}: {v}" for k, v in voices.items())
        )
        context.append(
            "Признаки голосов по звуку. "
            + ", ".join(k + " — " + GENDER.get(v, "неизвестен") for k, v in voices.items())
            + "."
        )
    for i, lines in enumerate(later, 1):
        if lines:
            local.append(f"Следующий субтитр {i} (только контекст, голос неизвестен): " + " | ".join(lines))
            parts.append(
                f"Next subtitle +{i} (context only, not target; voice unknown): " + " | ".join(lines)
            )
    if history:
        context.append("Ранее в этой сцене:")
        context.extend(
            (k + " — " if k != "?" else "— ") + json.dumps(v, ensure_ascii=False) for k, v in history
        )
    if captions:
        context.append("Субтитры текущей фразы:")
        context.extend(
            NAMES.get(k, k) + " — " + json.dumps(v["text"], ensure_ascii=False) for k, v in captions.items()
        )
    local.append("")
    if cut:
        local.append("Фраза: " + target["text"])
    else:
        local.extend(["Субтитры к текущей речи: " + subtitles, "Распознано: " + target["text"]])
    return Scene(
        "\n".join(context),
        "\n".join(parts),
        "\n".join(local),
        captions.get(original, {}).get("text", ""),
        captions,
        bool(voices),
        bool(history),
    )


def caption_window(pool, target, original):
    """V5 charges only spoken text to the prompt. Preserve metadata for diagnostics."""
    from engine.context.subtitles.context import select_captions

    if original is None:
        return select_captions(pool, target)["cues"]
    left, right = target["start_s"], target["end_s"]
    current = []
    upcoming = defaultdict(list)
    for cue in pool["cues"]:
        if cue["end_s"] <= left or cue["start_s"] > right + 15:
            continue
        if cue["start_s"] < right:
            current.append(cue)
        elif cue["end_s"] <= right + 15:
            track = upcoming[cue.get("subtitle_source_id", code(cue))]
            if len(track) < 2:
                track.append(cue)
    return current + [cue for track in upcoming.values() for cue in track]
