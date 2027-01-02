"""Editorial corrections and the geographic scope and period of quoted quantities."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from . import number_words, sentence_ends


@cache
def _non_site_topics() -> frozenset[str]:
    """Reviewed stories for which the topic bank's reference point cannot locate the subject."""
    path = Path(__file__).resolve().parents[1] / "data" / "non_site_topics.json"
    return frozenset(json.loads(path.read_text(encoding="utf-8")))


def spans_sites(topic: dict[str, Any] | None) -> bool:
    """A country can still be stated when supported. No one site represents the whole story."""
    record = topic or {}
    topic_id = record.get("id") or record.get("topic_id")
    return bool(topic_id) and str(topic_id) in _non_site_topics()


class ClausePattern(NamedTuple):
    """A question or attribution can qualify only the clause containing the claim."""

    claim: re.Pattern[str]
    qualifier: re.Pattern[str]
    boundary: re.Pattern[str]

    def search(self, text: str) -> re.Match[str] | None:
        for sentence in sentence_ends.split(text):
            for clause in self.boundary.split(sentence):
                if "?" in clause or self.qualifier.search(clause):
                    continue
                if match := self.claim.search(clause):
                    return match
        return None


ClaimPattern = re.Pattern[str] | ClausePattern


class Hold(NamedTuple):
    about: re.Pattern[str]
    says: tuple[ClaimPattern, ...]
    why: str


def claim_patterns(row: dict[str, Any]) -> list[ClaimPattern]:
    """Use the same rule for the fact sheet, review and daily copy. A hedge only qualifies its own sentence.
    Unqualified assertions can follow a slide heading or a second sentence in one stored fact.
    Existing rules without this option still match across the whole statement.
    """
    if "clause_qualifier" in row:
        for key in ("clause_qualifier", "clause_break"):
            if not isinstance(row[key], str) or not row[key].strip():
                raise ValueError(f"Empty {key}")
        hedge = re.compile(row["clause_qualifier"], re.I)
        boundary = re.compile(row["clause_break"], re.I)
        return [ClausePattern(re.compile(pattern, re.I), hedge, boundary) for pattern in row["says"]]
    prefix = ""
    if "sentence_qualifier" in row:
        qualifier = row["sentence_qualifier"]
        if not isinstance(qualifier, str) or not qualifier.strip():
            raise ValueError("Empty sentence qualifier")
        # A qualification in a slide heading or its body matters. A later clause's question,
        # estimate or attribution does not reach back across a semicolon or a colon.
        unqualified = rf"(?![^.!?;:]*(?:\?|{qualifier}))"
        prefix = rf"(?:^|(?<=[.!?;]))\s*{unqualified}(?:[^.!?;:]{{1,120}}:\s+{unqualified})?"
    return [re.compile(prefix + pattern, re.I) for pattern in row["says"]]


@cache
def _holds() -> tuple[Hold, ...]:
    """The reviewed rules shipped with the code. Older entries apply only to daily text posts."""
    path = Path(__file__).resolve().parents[1] / "data" / "held_facts.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    return tuple(Hold(re.compile(row["about"], re.I), tuple(claim_patterns(row)), row["why"])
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


_SENTENCE_END = re.compile(r"""[.!?…]+["'”’)\]]*\s*""")
_ANNUAL = re.compile(r"\b(?:annual(?:ly)?|yearly|(?:a|per|each|every)\s+year)\b|/yr\b", re.I)
_GROUP = re.compile(r"\b(?:combined|together|in all|collectively|across|between them)\b", re.I)
_AREAS = re.compile(r"\b(?:regions|provinces|districts|countries|territories|sites|mines|quarries)\b", re.I)
_MASS = re.compile(r"\b(?:tonnes?|tons?|pounds?|lbs?|kg|kilograms?|ounces?)\b", re.I)
_DIGITS = re.compile(r"(?<![\d.,])\b(\d+(?:[,\s]\d{3})*(?:\.\d+)?)\s*(" + _MASS.pattern + ")", re.I)
_SEPARATE = re.compile(r"\b(?:each(?!\s+year\b)|(?:per|every) (?:region|province|district|country|site|mine|quarry)|"
                       r"apiece)\b", re.I)
_CLAUSE_BREAK = re.compile(r"\b(?:and|but|then|which|before|after|than|compared|versus|unlike|whereas|"
                           r"rather|twice|less|more|exceeding|surpassing)\b|;", re.I)


def _group(text: str) -> tuple[str, float | None] | None:
    """Bind the group word to the areas and the quantity, not to a second action or destination."""
    areas = _AREAS.search(text)
    if not areas or not _ANNUAL.search(text) or not _GROUP.search(text) or _SEPARATE.search(text):
        return None
    mass = _MASS.search(text)
    if mass and areas.end() < mass.start():
        # A bound immediately before a number is part of the quantity ("more than 32 tonnes").
        lead = re.sub(r"\b(?:no )?(?:more|less|fewer) than (?=\d)", "", text[areas.end():mass.start()], flags=re.I)
        if _CLAUSE_BREAK.search(lead):
            return None
    if mass and mass.end() < areas.start():
        # A following destination or comparison does not identify who produced the amount.
        tail = " ".join(_ANNUAL.sub("", text[mass.end():areas.start()]).strip(" ,").split())
        if not re.fullmatch(r"(?:of [a-z-]+(?: [a-z-]+)? )?(?:(?:combined|in total)\s+)?(?:across|from|for|in|by)\s+"
                            r"(?:(?:the|all)\s+)?(?:\d+|[a-z-]+)", tail, re.I):
            return None
    before = text[:areas.start()].strip()
    digits = re.search(r"\b(\d+)$", before)
    n = next((w.readings[0] for w in number_words.said(text) if w.after.casefold() == areas[0].casefold()), None)
    return areas[0].casefold(), float(digits[1]) if digits else n


def _amounts(text: str) -> set[tuple[float, str]]:
    def unit(name: str) -> str:
        singular = name.lower().rstrip("s")
        return {"lb": "pound", "kg": "kilogram"}.get(singular, singular)

    # number_words handles scales and spelled-out quantities. It intentionally skips plain digits.
    text = re.sub(r"\bmetric\s+tons?\b", "tonnes", text, flags=re.I)
    digits = {(float(re.sub(r"[,\s]", "", n)), unit(u)) for n, u in _DIGITS.findall(text)}
    return digits | {(value, unit(n.after)) for n in number_words.said(text)
                     if _MASS.fullmatch(n.after) for value in n.readings}


def _wording(text: str) -> str:
    """Compare direct support with equivalent year markers, retaining the subject and action."""
    words = " ".join(_ANNUAL.sub("annually", text.casefold().strip(" .")).split())
    return re.sub(r"^(?:the|a|an) ", "", words)


def _continues(previous: str, line: str) -> bool:
    """Numbers introducing a subject start a claim. Numbers introducing a mass continue it."""
    if _MASS.match(line) or _AREAS.match(line) or _ANNUAL.match(line):
        return True
    if re.match(r"(?:metric|hundred|thousand|million|billion|year|across|from|of|for|in|by|together|combined)\b",
                line, re.I):
        return True
    measure = re.sub(r"\bmetric\s+tons?\b", "tonnes", line, flags=re.I)
    if line[0].isdigit():
        return bool(_DIGITS.match(measure) or re.fullmatch(r"[\d,.\s]+", line))
    for n in number_words.said(measure):
        if measure.casefold().startswith(n.words.casefold()):
            return not n.after or bool(_MASS.fullmatch(n.after))
    if re.match(r"(?:one|a|an|the)\b", line, re.I):
        return False
    return line[0].islower() or bool(_GROUP.fullmatch(previous.split()[-1]))


def _claims(text: str) -> list[str]:
    """Use the same boundaries for quoted evidence, draft facts and public text.

    A wrapped number, unit or time phrase belongs to the line before it. A fresh subject
    on its own line must not borrow a group or reporting period from the line above.
    """
    parts: list[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if parts and _continues(parts[-1], line):
            parts[-1] += " " + line
        else:
            parts.append(line)
    return [s for part in parts for s in sentence_ends.split_after(part, _SENTENCE_END) if _MASS.search(s)]


def narrowed(text: str, quotes: list[str]) -> str:
    """Reject a narrower restatement of a combined annual mass. Match amount and unit in a single sentence.
    A separate direct estimate with the same figure can support it. Other facts still need normal verification."""
    return next((why for _, why in narrowed_claims(text, quotes)), "")


def narrowed_claims(text: str, quotes: list[str]) -> list[tuple[str, str]]:
    """Retain the actual offending sentences for an edit refusal, including late ones in a long caption."""
    if not _MASS.search(text) or not any(_ANNUAL.search(q) and _AREAS.search(q) for q in quotes):
        return []
    sources = [s for q in quotes for s in _claims(q)]
    return [(claim, why) for claim in _claims(text) if (why := _unsupported(claim, sources))]


def _unsupported(text: str, sources: list[str]) -> str:
    for amount in _amounts(text):
        matching = [s for s in sources if amount in _amounts(s)]
        groups = {scope for s in matching if (scope := _group(s))}
        if not groups or _group(text) in groups:
            continue
        # A second quote about a different object with the same weight does not support this claim.
        if not any(_wording(text) == _wording(s) for s in matching):
            return "The cited quantity is an annual estimate for multiple areas. Keep both limits or omit it."
    return ""


def filtered(sheet: dict[str, Any], topic: dict[str, Any]) -> dict[str, Any]:
    """Filter a cached copy without altering a signed input or its original evidence."""
    subject = context(topic) + " " + context(sheet)
    rules = applicable(subject)
    kept, dropped = [], []
    excluded = list(sheet.get("_held_quotes") or [])
    for fact in sheet.get("facts") or []:
        text = str(fact.get("statement") or "")
        quotes = [str(e.get("quote") or "") for e in fact.get("evidence") or [] if isinstance(e, dict)]
        why = held(text, rules) or held(str(fact.get("hedge") or ""), rules) or narrowed(text, quotes)
        if why:
            dropped.append({"id": fact["id"], "reason": why})
            excluded.extend(quotes)
        else:
            kept.append(fact)
    if not dropped:
        return sheet
    # Rejected evidence is visible only to deterministic screening of retained text. It cannot support a claim.
    aliases = [m[0] for rule in rules if (m := rule.about.search(subject))]
    return dict(sheet, facts=kept, dropped=[*(sheet.get("dropped") or []), *dropped],
                _held_quotes=excluded, _held_subject=" ".join(aliases))
