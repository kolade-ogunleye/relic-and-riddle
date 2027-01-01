"""Editorial corrections and the geographic scope and period of quoted quantities."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from . import number_words


class Hold(NamedTuple):
    about: re.Pattern[str]
    says: tuple[re.Pattern[str], ...]
    why: str


@cache
def _holds() -> tuple[Hold, ...]:
    """The reviewed rules shipped with the code. Older entries apply only to daily text posts."""
    path = Path(__file__).resolve().parents[1] / "data" / "held_facts.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    return tuple(Hold(re.compile(row["about"], re.I), tuple(re.compile(x, re.I) for x in row["says"]), row["why"])
                 for row in rows if row.get("review"))


def context(record: dict[str, Any], texts: Iterable[str] = ()) -> str:
    identity = [str(record.get(key) or "") for key in ("id", "topic_id", "title")]
    statements = [str(f.get("statement") or "") for f in record.get("facts") or [] if isinstance(f, dict)]
    return unicodedata.normalize("NFC", " ".join([*identity, *statements, *texts]))


def applicable(subject: str) -> list[Hold]:
    return [rule for rule in _holds() if rule.about.search(subject)]


def held(text: str, rules: list[Hold]) -> str:
    if rules:
        line = " ".join(unicodedata.normalize("NFC", text).split())
        for rule in rules:
            if any(pattern.search(line) for pattern in rule.says):
                return rule.why
    return ""


_ANNUAL = re.compile(r"\b(?:annual(?:ly)?|yearly|(?:a|per|each|every)\s+year)\b|/yr\b", re.I)
_GROUP = re.compile(r"\b(?:combined|together|in all|collectively|across|between them)\b", re.I)
_AREAS = re.compile(r"\b(?:regions|provinces|districts|countries|territories|sites|mines|quarries)\b", re.I)
_MASS = re.compile(r"\b(?:tonnes?|tons?|pounds?|lbs?|kg|kilograms?|ounces?)\b", re.I)
_DIGITS = re.compile(r"(?<![\d.,])\b(\d+(?:[,\s]\d{3})*(?:\.\d+)?)\s*(" + _MASS.pattern + ")", re.I)


def _amounts(text: str) -> set[tuple[float, str]]:
    def unit(name: str) -> str:
        singular = name.lower().rstrip("s")
        return {"lb": "pound", "kg": "kilogram"}.get(singular, singular)

    # number_words handles scales and spelled-out quantities. It intentionally skips plain digits.
    digits = {(float(re.sub(r"[,\s]", "", n)), unit(u)) for n, u in _DIGITS.findall(text)}
    return digits | {(value, unit(n.after)) for n in number_words.said(text)
                     if _MASS.fullmatch(n.after) for value in n.readings}


def narrowed(text: str, quotes: list[str]) -> str:
    """Reject a narrower restatement of a combined annual mass. Match amount and unit in a single sentence.
    A separate direct estimate with the same figure can support it. Other facts still need normal verification."""
    if not _MASS.search(text) or not any(_ANNUAL.search(q) and _AREAS.search(q) for q in quotes):
        return ""
    sources = [s for q in quotes for s in re.split(r"(?<=[.!?])\s+|\n", q) if _MASS.search(s)]
    for amount in _amounts(text):
        matching = [s for s in sources if amount in _amounts(s)]
        if matching and all(_GROUP.search(s) and _AREAS.search(s) and _ANNUAL.search(s) for s in matching):
            if not (_GROUP.search(text) and _AREAS.search(text) and _ANNUAL.search(text)):
                return "The cited quantity is an annual estimate for multiple areas. Keep both limits or omit it."
    return ""


def filtered(sheet: dict[str, Any], topic: dict[str, Any]) -> dict[str, Any]:
    """Filter a cached copy without altering a signed input or its original evidence."""
    rules = applicable(context(topic) + " " + context(sheet))
    kept, dropped = [], []
    for fact in sheet.get("facts") or []:
        text = str(fact.get("statement") or "")
        why = held(text, rules) or held(str(fact.get("hedge") or ""), rules) or narrowed(
            text, [str(e.get("quote") or "") for e in fact.get("evidence") or [] if isinstance(e, dict)])
        if why:
            dropped.append({"id": fact["id"], "reason": why})
        else:
            kept.append(fact)
    return dict(sheet, facts=kept, dropped=[*(sheet.get("dropped") or []), *dropped]) if dropped else sheet
