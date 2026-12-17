"""Apply a single grounded edit. A model can neither replace a phrase nor mute speech."""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

WORD = r"[^\W_]+(?:['’\-][^\W_]+)*"


class Edit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["keep", "replace"]
    original: str
    replacement: str


class Translation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    translation: str = Field(min_length=1, max_length=1000)


def words(text):
    text = unicodedata.normalize("NFC", text).casefold()
    text = re.sub(r"(?<!\w)[–—-](?!\d)", " ", text)
    text = re.sub(r"(?<!\w)[.,!?;:…。，！？、¿¡]+(?!\d)|[.,!?;:…。，！？、¿¡]+(?!\w)", " ", text)
    return text.split()


def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def tokens(text):
    return re.findall(WORD, unicodedata.normalize("NFKC", text).casefold().replace("’", "'"))


def apply(text, answer, original):
    edit = Edit.model_validate(answer)
    old, new = edit.original, edit.replacement
    if edit.action == "keep":
        if old or new:
            raise ValueError("Invalid keep response.")
        return text, "keep"
    if not all(re.fullmatch(WORD, w) for w in (old, new)):
        return text, "invalid_word"
    hits = [m for m in re.finditer(WORD, text) if m.group() == old]
    if len(hits) != 1 or tokens(old) == tokens(new):
        return text, "ambiguous_word"
    hit = hits[0]
    result = text[: hit.start()] + new + text[hit.end() :]
    candidate, cue = tokens(result), tokens(original)
    index = len(tokens(text[: hit.start()]))
    for i, word in enumerate(cue):
        if word != candidate[index]:
            continue
        for side in (-1, 1):
            if (
                0 <= index + side < len(candidate)
                and 0 <= i + side < len(cue)
                and candidate[index + side] == cue[i + side]
            ):
                return result, "confirmed_pair"
    return text, "unconfirmed_pair"
