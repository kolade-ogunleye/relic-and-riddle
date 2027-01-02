"""The information used for a single picture-to-sentence decision."""

import hashlib
import json
import re
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from . import prompt_fence

DECISIONS = ("fits", "neutral", "against")

# The Met's catalogue reports an intact cat skeleton in 552443. In production
# #122 the wrapping stood in for a different museum's imitation. The outside
# looks plausible even to a model that correctly recognises a cat mummy.
# https://www.metmuseum.org/art/collection/search/552443
_MET_CAT = re.compile(r"^Title: [^\n]* \(The Met 552443\)$", re.I | re.M)
_MATERIAL = re.compile(r"^Description: (?:[^\n]*[,;]\s*)?animal remains\s*(?:[,;]|\.?$)", re.I | re.M)
_CAT = r"cat(?:[-\u2010\u2011 ]shaped)?"
_EMPTY_OBJECT = re.compile(
    rf"^(?:one|an?|this|that|the)\s+(?:(?:(?P<cat>{_CAT})|pictured|wrapped)\s+){{0,3}}"
    r"(?P<object>mummy|bundle|packet|specimen),?\s+(?:(?:shown|pictured)\s+here\s+)?"
    r"(?:(?:at|in|from)\s+(?:the\s+)?(?P<museum>(?:[\w’'-]+\s+){0,6}museum"
    r"(?:\s+of\s+(?:[\w’'-]+\s+){0,5}[\w’'-]+)?),?\s+)?"
    r"(?:(?:with|has|had|holds?|held|contains?|contained)\s+no\s+"
    r"(?:(?P<material>animal\s+material)|(?:animal\s+)?remains|(?P<bones>bones?))|(?:is|was)\s+(?P<empty>empty))"
    # A bare absence or the specific identification in #122. A longer phrase
    # like 'no bones missing' or 'empty of gold' needs the normal visual check.
    r"(?:\s+inside)?(?:,?\s+(?:has been|was)\s+called\s+an?\s+(?:elaborate\s+)?fake)?[.!]?$", re.I)


def _documented(claim: re.Match[str], evidence: str) -> bool:
    """Read only the source record. The reviewer's visual guess cannot establish hidden contents."""
    title = next((s for s in evidence.splitlines() if s.startswith("Title: ")), "")
    description = next((s.removeprefix("Description: ") for s in evidence.splitlines()
                        if s.startswith("Description: ")), "")
    institution = " ".join(claim["museum"].split()).casefold()
    subject = (rf"{_CAT} " if claim["cat"] else "") + claim["object"]
    # Match a positive collection attribution for this subject, never a mention in prose.
    collection = rf"(?:the )?{re.escape(institution)}"
    if institution == "museum" or not re.fullmatch(
            rf"Title: (?:Wrapped )?{subject}(?:, {collection}| \({collection}(?: [\w.-]*\d[\w.-]*)?\))",
            title, re.I):
        return False
    record = _EMPTY_OBJECT.fullmatch(description)
    if not record or not description.casefold().startswith("this ") or (
            record["object"].casefold() != claim["object"].casefold() or
            (record["museum"] and record["museum"].casefold() != institution)):
        return False
    # Empty, no remains, no animal material and no bones are four distinct findings.
    return all(bool(claim[k]) == bool(record[k]) for k in ("bones", "material", "empty"))


def _specimen_conflict(line: str, evidence: str) -> str:
    if not re.search(r"\b(?:mummy|bundle|packet|specimen)\b", line, re.I):
        return ""
    from .trace_check import sentences

    for sentence in sentences(line):
        match = _EMPTY_OBJECT.fullmatch(sentence.strip())
        if not match:
            continue
        if _MET_CAT.search(evidence):
            return "The Met 552443 contains animal remains (a cat skeleton)."
        if not match["bones"] and _MATERIAL.search(evidence):
            return "The archive lists animal remains among the materials of this object."
        if match["museum"] and not _documented(match, evidence):
            return "The archive does not confirm the named museum and the contents of this object."
    return ""


class _Coast(NamedTuple):
    name: str
    subject: re.Pattern[str]
    land_claim: re.Pattern[str]
    island_record: re.Pattern[str]


def _names(values: list[str]) -> str:
    """Only literal catalogue names. Guessing a byline can swallow a negation."""
    return "(?:" + "|".join(map(re.escape, values)) + ")"


def _coast(row: dict[str, Any]) -> _Coast:
    """A historic chart can illustrate the mistake that a later map corrected."""
    subject = re.escape(row["subject"])
    place = _names(row["place_names"])
    byline = _names(row["bylines"])
    land = re.compile(
        rf"(?:his|her|the|this|that|{re.escape(row['land_map_author'])}['’]s) "
        r"(?:\d{4} )?(?:map|chart|drawing)"
        r"(?:, (?:published|printed|drawn) in \d{4},)? (?:showed|shows|proved|proves) "
        rf"(?:the coast (?:connected|joined)|(?:the disputed territory|{place}) "
        r"(?:(?:was|is|as) a peninsula|connected to the mainland))"
        r"(?:, correcting (?:earlier|global) maps)?[.!]?", re.I)
    island = re.compile(
        rf"(?:close-up view of )?(?:{byline}['’]s )?"
        r"(?:(?:historic|late|early|manuscript|sea|terrestrial|[0-9]{4}|\d{1,2}th-century) ){0,4}"
        rf"(?:map|globe|chart)(?: of {_names(row['map_titles'])})?"
        rf"(?: by {byline})? (?:showing|depicting|shows|depicts) "
        rf"(?:{_names(row['other_places'])} and )?(?:the Island of {subject}|"
        rf"{place} (?:represented )?as an island"
        rf"(?: separated (?:from the mainland|by the {re.escape(row['water'])}))?)\.?", re.I)
    return _Coast(row["subject"], re.compile(rf"\b{subject}\b", re.I), land, island)


@cache
def _coasts() -> tuple[_Coast, ...]:
    path = Path(__file__).resolve().parents[1] / "data" / "map_depictions.json"
    return tuple(_coast(row) for row in json.loads(path.read_text(encoding="utf-8")))


_MIXED_MAP = re.compile(
    r"\b(?:compar\w*|inset|maps|globes|charts|panels|"
    r"peninsul\w*|connect\w*|join\w*|overland|land (?:bridge|link|route|passage)|"
    r"neither|unlike|rather|multiple|different)\b", re.I)
_OTHER_ACCOUNT = re.compile(
    r"\b(?:coast\w*|mainland|isthmus|attach\w*|depict\w*|"
    r"show(?:s|ing)?|represent(?:s|ed|ing)?|correct\w*|not|never|no island)\b", re.I)


def _map_conflict(line: str, evidence: str, subject: str) -> str:
    if not re.search(r"\b(?:map|chart|drawing)\b", line, re.I):
        return ""
    coast = next((c for c in _coasts() if c.subject.search(subject)), None)
    if not coast or not coast.land_claim.fullmatch(" ".join(line.split())):
        return ""
    # Only an explicit depiction can veto a look. A generic map title or
    # comparison sheet can cover multiple editions with opposite coastlines.
    if _MIXED_MAP.search(evidence):
        return ""
    direct = False
    for field in evidence.splitlines():
        name, _, description = field.partition(": ")
        if name not in ("Description", "Photo review"):
            continue
        if coast.island_record.fullmatch(description):
            direct = True
        elif _OTHER_ACCOUNT.search(description):
            # Another description of the geography needs a human or model
            # comparison. Do not privilege whichever field we saw first.
            return ""
    if not direct:
        return ""
    return f"This record describes {coast.name} as an island. The line requires a map showing a land connection."


class _Monument(NamedTuple):
    name: str
    names: re.Pattern[str]
    reference: re.Pattern[str]
    other_objects: frozenset[str]


def _monument(row: dict[str, Any]) -> _Monument:
    names = re.compile(rf"\b{_names([row['monument'], *row['aliases']])}\b", re.I)
    # A second object can be introduced by a different location, as in
    # "the statue in New York". Qualify local references from the record.
    reference = re.compile(
        rf"\b(?:the|this|that|these|those) (?:{_names(row['modifiers'])} )*{_names(row['nouns'])}\b"
        rf"(?: (?:in|at) {_names(row['places'])}\b|"
        r"(?!,? (?:(?:now|currently|today|still) )?"
        r"(?:in|from|at|by|held|kept|housed|of|displayed|exhibited|on display|on loan|on view) ))", re.I)
    return _Monument(row["monument"], names, reference, frozenset(row["other_objects"]))


@cache
def _monuments() -> tuple[_Monument, ...]:
    path = Path(__file__).resolve().parents[1] / "data" / "monument_records.json"
    return tuple(_monument(row) for row in json.loads(path.read_text(encoding="utf-8")))


_COMPARISON = re.compile(
    r"\b(?:unlike|like|alongside|another|other|different|separate|compar\w*|contrast\w*|"
    r"differ(?:s|ed|ing)? from|similar to|same (?:ruler|person|subject|sitter))\b", re.I)


def _monument_conflict(line: str, evidence: str, subject: str) -> str:
    # A shared sitter does not identify the stone. Only a known catalogue
    # number on the object itself can contradict the visual identification.
    title = re.search(r"^Title: [^\n]+ \(([^()\n]+)\)$", evidence, re.M)
    if not title:
        return ""
    words = " ".join(line.split())
    # A comparison may be illustrating the second sculpture, even if it
    # explicitly names the first. Keep the normal visual judgment for it.
    if _COMPARISON.search(words):
        return ""
    for item in _monuments():
        if title[1] not in item.other_objects or not item.names.search(subject):
            continue
        if item.reference.search(words) or item.names.search(words):
            return f"{title[1]} identifies a different sculpture from the {item.name}."
    return ""


def checked_fit(answer: dict[str, Any], line: str, evidence: str, subject: str = "") -> dict[str, Any]:
    """Veto a specific object contradiction on both fresh and replayed looks.

    Keep the raw look in the cache. A claim about a sample does not identify
    this specimen, and animal material on its own is not proof of bones.
    """
    if not (reason := _specimen_conflict(line, evidence) or _map_conflict(line, evidence, subject)
            or _monument_conflict(line, evidence, subject)):
        return answer
    # A crop marked off-topic excludes the whole source on later lines.
    # Keep that independent judgement, including any genuine off-topic refusal.
    result = {**answer, "line": "against", "fits": False, "reason": reason}
    if "grade" in answer:
        result["grade"] = ""
    return result


def _words(value: Any, limit: int) -> str:
    return prompt_fence.plain_caption(" ".join(value.split()), limit) if isinstance(value, str) else ""


def describe(row: dict[str, Any]) -> str:
    """Keep the archive and visible details separate. A long description must not bury a date in the review."""
    review = row.get("vision_review")
    reason = review.get("reason") if isinstance(review, dict) else row.get("reason")
    fields = [("Title", row.get("title"), 150), ("Description", row.get("description") or row.get("caption"), 280),
              ("Date", row.get("date"), 72), ("Year", str(row.get("year") or ""), 16),
              ("Photo review", reason, 300)]
    return "\n".join(f"{label}: {words}" for label, value, limit in fields if (words := _words(value, limit)))


def record(path: Path) -> str | None:
    """Text for the actual source. No credit means no textual evidence. A damaged lineage means no decision."""
    from . import credits, lineage

    try:
        chain = lineage.source_chain(path)
        files = [Path(path)] + [Path(row["path"]) for row in chain if row.get("kind") != "lineage"]
        for source in files:
            rows = [entry for entry in credits.pool_images(source.parent / "credits.json")
                    if entry.get("file") == source.name]
            if not rows:
                continue
            if len(rows) != 1:
                return None
            sha = rows[0].get("sha256")
            if sha and sha != credits.sha256_file(source):
                return None
            return describe(rows[0])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return ""


def key(version: int, digest: str, line: str, subject: str, evidence: str, view: str, context: str = "") -> str:
    """A cached answer is valid only for the same frame, complete narration, topic, record and question."""
    fields = [version, digest, " ".join(line.split()), subject, evidence, view, context]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def decision(look: dict[str, Any], *, detail: bool = False) -> str | None:
    if (look.get("checked") is not True or look.get("invalid")
            or type(look.get("shows")) is not bool or type(look.get("burned_in_text")) is not bool):
        return None
    if detail and (type(look.get("cut_off")) is not bool or type(look.get("something_to_see")) is not bool):
        return None
    answer = look.get("line")
    answer = answer.strip().lower() if isinstance(answer, str) else ""
    return answer if answer in DECISIONS else None
