"""Provider contract and response validation, independent of Anki and Qt."""

from dataclasses import dataclass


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
