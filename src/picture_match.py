"""The information used for a single picture-to-sentence decision."""

import hashlib
import json
from pathlib import Path
from typing import Any

from . import prompt_fence

DECISIONS = ("fits", "neutral", "against")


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
