"""Does a tender fit a user's filter? Pure functions, no I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from tenderbot.models import Tender
from tenderbot.regions import canonical_region

_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'", "`": "'", "‘": "'", "´": "'"})
_WORD = re.compile(r"[\w']+")
# Shorter tokens ("б/в" -> "б", "в") must match a whole word, or they would match half the text.
_PREFIX_MIN_LEN = 3


@dataclass(frozen=True)
class Filter:
    """What a user is looking for.

    Keywords and ДК021 codes are alternatives: a tender fits when it matches either.
    Regions and the budget narrow the result down; an empty value means "any".
    """

    keywords: tuple[str, ...] = ()
    minus_words: tuple[str, ...] = ()
    cpv_prefixes: tuple[str, ...] = ()
    regions: tuple[str, ...] = ()
    min_amount: float | None = None
    max_amount: float | None = None


def normalize(text: str) -> str:
    return " ".join(text.translate(_APOSTROPHES).lower().split())


def words(text: str) -> list[str]:
    return _WORD.findall(normalize(text))


def _token_hits(token: str, text_words: list[str]) -> bool:
    if len(token) < _PREFIX_MIN_LEN:
        return token in text_words
    return any(w.startswith(token) for w in text_words)


def phrase_matches(phrase: str, text_words: list[str]) -> bool:
    """Every word of the phrase starts some word of the text ("ноутбук" finds "ноутбуків")."""
    tokens = words(phrase)
    return bool(tokens) and all(_token_hits(t, text_words) for t in tokens)


def cpv_prefix(code: str) -> str | None:
    """'30230000-0' -> '3023', '302' -> '302'. None if it is not a ДК021 code."""
    digits = code.strip().split("-")[0].replace(" ", "")
    if not digits.isdigit() or not 2 <= len(digits) <= 8:
        return None
    return digits.rstrip("0") or digits[:2]


def cpv_matches(prefixes: tuple[str, ...], codes: tuple[str, ...]) -> bool:
    plain = [c.split("-")[0] for c in codes]
    return any(code.startswith(p) for p in prefixes for code in plain)


def matches(tender: Tender, f: Filter, *, now: datetime | None = None) -> bool:
    if now is not None and tender.end_date is not None and tender.end_date <= now:
        return False

    text_words = [w for text in tender.search_texts() for w in words(text)]
    if any(phrase_matches(m, text_words) for m in f.minus_words):
        return False

    if f.keywords or f.cpv_prefixes:
        by_keyword = any(phrase_matches(k, text_words) for k in f.keywords)
        by_cpv = cpv_matches(f.cpv_prefixes, tender.cpv_codes)
        if not (by_keyword or by_cpv):
            return False

    if f.regions:
        wanted = {canonical_region(r) or r for r in f.regions}
        if not wanted & tender.regions:
            return False

    if f.min_amount is not None or f.max_amount is not None:
        if tender.amount is None:
            return False
        if f.min_amount is not None and tender.amount < f.min_amount:
            return False
        if f.max_amount is not None and tender.amount > f.max_amount:
            return False

    return True


# Parsing what a user types in the bot.

_SPLIT = re.compile(r"[,;\n]+")
_AMOUNT = re.compile(r"(\d[\d  ]*(?:[.,]\d+)?)\s*(млн|тис)?")
_MULTIPLIER = {"млн": 1_000_000, "тис": 1_000}


def parse_list(text: str) -> tuple[str, ...]:
    """'ноутбук, комп'ютер; принтер' -> ('ноутбук', "комп'ютер", 'принтер'), deduplicated."""
    items = (normalize(part) for part in _SPLIT.split(text))
    return tuple(dict.fromkeys(i for i in items if i))


def parse_cpv(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (valid prefixes, rejected inputs)."""
    good: list[str] = []
    bad: list[str] = []
    for raw in re.split(r"[,;\s]+", text.strip()):
        if not raw:
            continue
        prefix = cpv_prefix(raw)
        (good if prefix else bad).append(prefix or raw)
    return tuple(dict.fromkeys(good)), tuple(bad)


def parse_budget(text: str) -> tuple[float | None, float | None]:
    """'100000-500000', '100 000 – 500 000', 'від 50 тис', 'до 1,5 млн' -> (min, max).

    A single number means "from". Raises ValueError when no number can be read or min > max.
    """
    t = normalize(text)
    numbers = [
        float(num.replace(" ", "").replace(" ", "").replace(",", ".")) * _MULTIPLIER.get(m, 1)
        for num, m in _AMOUNT.findall(t)
    ]
    if not numbers:
        raise ValueError("no number")
    if t.startswith("до"):
        return None, numbers[0]
    if len(numbers) == 1:
        return numbers[0], None
    low, high = numbers[0], numbers[1]
    if low > high:
        raise ValueError("min > max")
    return low, high
