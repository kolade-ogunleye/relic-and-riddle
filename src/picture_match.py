"""The information used for a single picture-to-sentence decision."""

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import prompt_fence

DECISIONS = ("fits", "neutral", "against")

# The Met's catalogue reports an intact cat skeleton in 552443. In production
# #122 the wrapping stood in for a different museum's imitation. The outside
# looks plausible even to a model that correctly recognises a cat mummy.
# https://www.metmuseum.org/art/collection/search/552443
_MET_CAT = re.compile(r"^Title: [^\n]* \(The Met 552443\)$", re.I | re.M)
_MATERIAL = re.compile(r"^Description: (?:[^\n]*[,;]\s*)?animal remains\s*(?:[,;]|\.?$)", re.I | re.M)
_EMPTY_OBJECT = re.compile(
    r"^(?:one|an?|this|that|the)\s+(?:(?:cat[-\u2010\u2011 ]shaped|cat|pictured|wrapped)\s+){0,3}"
    r"(?:mummy|bundle|packet|specimen),?\s+(?:(?:shown|pictured)\s+here\s+)?"
    r"(?:(?:at|in|from)\s+(?:the\s+)?(?P<museum>(?:[\w’'-]+\s+){1,6}museum"
    r"(?:\s+of\s+(?:[\w’'-]+\s+){0,5}[\w’'-]+)?),?\s+)?"
    r"(?:(?:with|has|had|holds?|held|contains?|contained)\s+no\s+"
    r"(?:animal\s+material|(?:animal\s+)?remains|(?P<bones>bones?))|(?:is|was)\s+empty)"
    # A bare absence or the specific identification in #122. A longer phrase
    # like 'no bones missing' or 'empty of gold' needs the normal visual check.
    r"(?:\s+inside)?(?:,?\s+(?:has been|was)\s+called\s+an?\s+(?:elaborate\s+)?fake)?[.!]?$", re.I)


def _documented(museum: str, evidence: str, bones: bool) -> bool:
    """Read only the source record. The reviewer's visual guess cannot establish hidden contents."""
    title = next((s for s in evidence.splitlines() if s.startswith("Title: ")), "")
    description = next((s.removeprefix("Description: ") for s in evidence.splitlines()
                        if s.startswith("Description: ")), "")
    institution = " ".join(museum.split()).casefold()
    if not re.search(rf"\b{re.escape(institution)}\b", title, re.I) or re.search(
            r"\b(?:replica|copy|reproduction|unlike)\b", title, re.I):
        return False
    record = _EMPTY_OBJECT.fullmatch(description)
    if not record or (record["museum"] and record["museum"].casefold() != institution):
        return False
    if bones:
        return bool(record["bones"])
    return bool(re.search(r"\bno (?:animal (?:remains|material)|remains)\b", description, re.I))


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
        if match["museum"] and not _documented(match["museum"], evidence, bool(match["bones"])):
            return "The archive does not confirm the named museum and the contents of this object."
    return ""


def checked_fit(answer: dict[str, Any], line: str, evidence: str) -> dict[str, Any]:
    """Veto a specific object contradiction on both fresh and replayed looks.

    Keep the raw look in the cache. A claim about a sample does not identify
    this specimen, and animal material on its own is not proof of bones.
    """
    if not (reason := _specimen_conflict(line, evidence)):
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
