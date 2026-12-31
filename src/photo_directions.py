"""Tie an explicit operator choice to the original photo bytes and one complete sentence.

Upload directions live in the topic's host-side credits. A regeneration note belongs
only to that decision. Never reread a picture number when a worker restarts.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from . import picture_set
from .asset_names import topic_dir_of
from .credits import load_credits, rights_gap, sha256_file

Row = dict[str, Any]
FIELD = "photo_directions"
SENT = "sent_for"
HELP = 'To choose a photo, put Use photo 3 for “the complete sentence” on its own line.'
STALE = "Your chosen picture or sentence changed. Check Pictures and send the choice again."
# Only a single quotation can label a photo. The next quoted clause can be a wording veto.
_LABEL = r'(?:“((?:[^“”\r\n]|“[^“”\r\n]*”)+)”|"([^"\r\n]+)")'
_REQUEST = re.compile(
    r"(?:please\s+)?(?:(?:use|put|show|choose|place|pin)\s+)?(?:photo(?:graph)?|picture|image)\s*#?(\d{1,4})"
    r"\s+(?:for|on|with|during)\s+(?:the\s+)?(?:(?:line|sentence)\s+)?"
    + _LABEL + r"\s*[.!]?", re.I,
)
_UPLOAD = re.compile(r"(\S+)\s+for\s+" + _LABEL, re.I)


def words(value: Any) -> str:
    """Keep punctuation and case, including negations, dates, decimals and quoted speech."""
    if not isinstance(value, str) or not value.strip() or len(value) > 900 or "\x00" in value:
        raise ValueError("Give one complete sentence of up to 900 characters.")
    return " ".join(value.split())


def upload_target(ref: str) -> tuple[str, str]:
    """The regular upload and an explicit gap upload use the same rights wizard."""
    m = _UPLOAD.fullmatch(ref.strip())
    if m:
        return m[1], words(m[2] or m[3])
    if re.match(r"\S+\s+for\b", ref.strip(), re.I):
        raise ValueError('Use /photos upload followed by the topic number and for “the complete sentence”.')
    return ref, ""


def _digest(folder: Path, path: Path) -> str:
    """Hash the reviewed file itself. The saved record contains no filesystem path."""
    if (path.parent != folder or path.is_symlink() or path.resolve().parent != folder.resolve()
            or path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")):
        raise ValueError(STALE)
    digest = sha256_file(path)
    if not digest:
        raise ValueError(STALE)
    return digest


def request(folder: Path, path: Path, line: str) -> Row:
    return {"topic": folder.name, "sentence": words(line), "sha256": _digest(folder, path)}


def attach(credits: Row, folder: Path, path: Path, line: str) -> None:
    """Save with the upload in one write. A later upload for a sentence replaces the previous direction."""
    new = request(folder, path, line)
    old = credits.get(SENT, [])
    if not isinstance(old, list) or not all(isinstance(x, dict) for x in old):
        raise ValueError(STALE)
    credits[SENT] = [r for r in old if r.get("sentence") != new["sentence"]
                     and r.get("sha256") != new["sha256"]] + [new]


def _usable(folder: Path, data: Row) -> dict[int, tuple[Path, str]]:
    """Respect the existing sheet numbers. Missing legacy stamps and conflicting stamps are different cases."""
    if not picture_set.approved(data):
        return {}
    out = {}
    photos = picture_set.pictures(folder, data)
    names = Counter(photo.path.name.casefold() for photo in photos)
    for photo in photos:
        if names[photo.path.name.casefold()] != 1 or photo.state != "used" or rights_gap(photo.row):
            continue
        digest = _digest(folder, photo.path)
        vision = photo.row.get("vision_review") or {}
        stamps = (photo.row.get("source_sha256"), photo.row.get("sha256"), vision.get("sha256"))
        if all(stamp is None or stamp == digest for stamp in stamps):
            out[photo.number] = (photo.path, digest)
    return out


def _orders(text: str) -> list[tuple[int, str]]:
    return [(int(m[1]), words(m[2] or m[3])) for part in text.splitlines() if (m := _REQUEST.fullmatch(part.strip()))]


def without_orders(text: str) -> str:
    """The sentence a photo accompanies is a label, even when it quotes an instruction."""
    if not any(_REQUEST.fullmatch(s.strip()) for s in text.splitlines()):
        return text
    return "\n".join(s for s in text.splitlines() if not _REQUEST.fullmatch(s.strip())).strip()


def extend(topic_id: str, text: str, previous: Row) -> str:
    """Adding words cannot revive an unverified old choice. A replacement is its own request."""
    old = str(previous.get("text") or "")
    if old and (text == old or text.startswith(old + "\n")):
        return capture(topic_id, text, previous)
    return capture(topic_id, text)


def capture(topic_id: str, text: str, previous: Row | None = None) -> str:
    """Resolve only new numbers. All previous orders must have a unique, matching receipt."""
    try:
        orders = _orders(text)
        if not orders:
            return ""
        folder = topic_dir_of(topic_id)
        if not folder:
            raise ValueError(STALE)
        choices = _usable(folder, load_credits(folder))
        previous = previous or {}
        saved = previous.get(FIELD)
        old = list(dict.fromkeys(_orders(str(previous.get("text") or ""))))
        prev = json.loads(saved) if saved else []
        if not isinstance(prev, list) or len(prev) != len(old):
            raise ValueError(STALE)
        for (number, line), row in zip(old, prev, strict=True):
            if (not isinstance(row, dict) or row.get("topic") != topic_id or row.get("sentence") != line
                    or type(row.get("number")) is not int or row["number"] != number
                    or not re.fullmatch("[0-9a-f]{64}", str(row.get("sha256") or ""))):
                raise ValueError(STALE)
        result: list[Row] = []
        for n, sentence in orders:
            prior = next((r for r in prev if isinstance(r, dict) and r.get("number") == n
                          and r.get("sentence") == sentence and r.get("topic") == topic_id), None)
            entry = prior or {"topic": topic_id, "sentence": sentence, "sha256": choices[n][1], "number": n}
            if entry in result:
                continue
            if any(r["sha256"] == entry["sha256"] or r["sentence"] == sentence for r in result):
                raise ValueError(STALE)
            result.append(entry)
        return json.dumps(result)
    except (OSError, ValueError, TypeError, IndexError, KeyError, RecursionError):
        # Keep the request, never silently substitute another picture on a retry.
        return json.dumps({"problem": STALE})


def selected(topic_id: str, sentences: list[str], feedback: Row) -> dict[str, Path]:
    """Explicit directions must still name a usable photo. Do not transfer them to rewritten words."""
    folder = topic_dir_of(topic_id)
    saved = feedback.get(FIELD)
    orders = _orders(str(feedback.get("text") or ""))
    if not saved and orders:
        # Older feedback with no snapshot must never bind a possibly reordered sheet.
        raise ValueError(STALE)
    if not folder:
        if saved is not None:
            raise ValueError(STALE)
        return {}
    data = load_credits(folder)
    uploads = data.get(SENT, [])
    notes = json.loads(saved) if isinstance(saved, str) and saved else []
    if (not isinstance(uploads, list) or not isinstance(notes, list) or saved is not None and not notes
            or not all(isinstance(r, dict) for r in uploads + notes)):
        raise ValueError(STALE)
    if notes and "text" in feedback:
        if any(type(r.get("number")) is not int or not isinstance(r.get("sentence"), str) for r in notes):
            raise ValueError(STALE)
        if set(orders) != {(r["number"], r["sentence"]) for r in notes}:
            raise ValueError(STALE)
    if not uploads and not notes:
        return {}
    targets = [" ".join(s.split()) for s in sentences]
    overrides = {words(r.get("sentence")) for r in notes}
    current = [r for r in uploads if words(r.get("sentence")) in targets
               and r["sentence"] not in overrides] + notes
    if not current:
        return {}
    eligible = dict(_usable(folder, data).values())
    result: dict[str, Path] = {}
    for record in current:
        line = words(record.get("sentence"))
        if (record.get("topic") != topic_id or targets.count(line) != 1 or line in result
                or not re.fullmatch("[0-9a-f]{64}", str(record.get("sha256") or ""))):
            raise ValueError(STALE)
        matches = [p for p, digest in eligible.items() if digest == record["sha256"]]
        if len(matches) != 1 or matches[0] in result.values():
            raise ValueError(STALE)
        result[line] = matches[0]
    return result
