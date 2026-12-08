"""Provider contract and response validation, independent of Anki and Qt."""

import json
import re
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Word:
    id: int
    text: str
    line: tuple[int, int, int]
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class AnalysisRequest:
    png: bytes
    width: int
    height: int
    words: tuple[Word, ...]
    instructions: str


class Provider(Protocol):
    def analyze(self, request: AnalysisRequest) -> str:
        """Return JSON containing concepts and suggested corrections."""


def validate_response(raw: str, words: tuple[Word, ...]) -> dict:
    """Accept bounded plain-text fields and masks referencing real OCR words."""
    if not isinstance(raw, str) or len(raw) > 100_000:
        raise ValueError("Invalid provider response size")
    response = json.loads(raw)
    _keys(response, {"concepts", "corrections"})
    by_id = {word.id: word for word in words}
    used = set()
    concepts = []
    for concept in _items(response["concepts"], 24):
        _keys(concept, {"label", "word_ids", "pearl", "trap", "comparison", "mnemonic"})
        ids = _items(concept["word_ids"], 48)
        if not ids or any(type(i) is not int or i not in by_id for i in ids):
            raise ValueError("Invalid OCR word reference")
        if len(ids) != len(set(ids)) or used.intersection(ids):
            raise ValueError("An OCR word belongs to more than one mask")
        used.update(ids)
        concepts.append({
            "label": _text(concept["label"], 120),
            "pearl": _text(concept["pearl"], 180, optional=True),
            "trap": _text(concept["trap"], 180, optional=True),
            "comparison": _text(concept["comparison"], 180, optional=True),
            "mnemonic": _text(concept["mnemonic"], 180, optional=True),
            "masks": [
                {key: getattr(by_id[i], key) for key in ("left", "top", "width", "height")}
                for i in ids
            ],
        })
    corrections = []
    for correction in _items(response["corrections"], 12):
        _keys(correction, {"original", "correction"})
        corrections.append({
            "original": _text(correction["original"], 250),
            "correction": _text(correction["correction"], 250),
        })
    return {"concepts": concepts, "corrections": corrections}


def _keys(obj, keys):
    if not isinstance(obj, dict) or obj.keys() != keys:
        raise ValueError("Unexpected provider response fields")


def _items(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("Invalid provider response list")
    return value


def _text(value, limit, *, optional=False):
    if not isinstance(value, str) or len(value) > limit or not (optional or value.strip()):
        raise ValueError("Invalid provider response text")
    return value.strip()


def _token(text):
    return re.sub(r"^\W+|\W+$", "", text.casefold())


class MockProvider:
    """Deterministic local demonstration with one known medical fixture."""

    def analyze(self, request: AnalysisRequest) -> str:
        lines = {}
        occurrences = {}
        for word in request.words:
            lines.setdefault(word.line, []).append(word)
            occurrences.setdefault(_token(word.text), []).append(word.id)

        concepts = []
        corrections = []
        used = set()
        for line in lines.values():
            line.sort(key=lambda word: word.left)
            tokens = [_token(word.text) for word in line]
            fixture = tokens == ["insulin", "raises", "blood", "glucose"]
            # Leave a prompt visible and avoid masking function words.
            answer = tokens[1] if fixture else tokens[-1]
            ids = occurrences[answer]
            if len(tokens) < 2 or len(answer) < 4 or len(ids) > 48 or answer in used:
                continue
            used.add(answer)
            concepts.append({
                "label": "Review the slide’s verb" if fixture else f"Recall \"{answer}\"",
                "word_ids": ids,
                "pearl": "Insulin recruits GLUT4 in skeletal muscle and adipose tissue." if fixture else "",
                "trap": "Glucagon raises blood glucose." if fixture else "",
                "comparison": "",
                "mnemonic": "",
            })
            if fixture:
                corrections.append({
                    "original": "Insulin raises blood glucose",
                    "correction": "Insulin lowers blood glucose.",
                })
            if len(concepts) == 8:
                break
        return json.dumps({"concepts": concepts, "corrections": corrections})


PROVIDERS = {"mock": MockProvider}
