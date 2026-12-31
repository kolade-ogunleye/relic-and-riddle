"""Carry /render N note ... to one worker and keep it with that run on resume.

The launcher gets an opaque reference. Metadata, command options and later
renders of the same topic must never inherit the operator's words.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from typing import Any

from . import telegram_state

PENDING = "render-note"
SAVED = "first_render_note:"
HOURS = 24
USAGE = "Name a queued topic and give the note at the end, e.g. /render 3 note Say where the stone came from."
_MARKER = re.compile(r"(?<!\S)note(?=[:\s]|$):?\s*", re.I)
_VISUAL = re.compile(r"\b(?:show (?!that\b)|no (?:people|black bars|picture|map|shadow)|"
                     r"(?:use|put|choose|avoid|replace|remove|keep|start|end|open|zoom|crop|"
                     r"pan|switch|hold|cut|place|change|do not show|don't show)\b.*?"
                     r"\b(?:pictures?|photos?|photographs?|images?|maps?|shot|clip|footage|diagram|caption box|"
                     r"graphics?|drawing|illustration|frame|background|shadows?|silhouette|crop)\b)", re.I | re.S)


def split(words: str) -> tuple[str, str | None]:
    """Only the first standalone marker is syntax. Everything after it is the operator's note."""
    marker = _MARKER.search(words)
    if marker is None:
        return words, None
    return words[:marker.start()].strip(), words[marker.end():].strip()


def stage(db: Any, topic_id: str, text: str) -> str:
    """A single-use handoff. The worker validates the topic before consuming the reference."""
    if not topic_id or not text.strip():
        raise ValueError(USAGE)
    telegram_state.initialize(db)
    key = secrets.token_hex(16)
    from .photo_directions import FIELD, capture
    held: dict[str, Any] = {"topic": topic_id, "text": text, "expires": time.time() + HOURS * 3600}
    if choices := capture(topic_id, text):
        held[FIELD] = choices
    telegram_state.put(db, PENDING, key, held)
    return key


def discard(db: Any, key: str) -> None:
    telegram_state.drop(db, PENDING, key)


def consume(db: Any, topic_id: str, key: str) -> dict[str, Any] | None:
    """A missing, expired, malformed, mismatched or already used request must never start an unqualified run."""
    if not topic_id or not re.fullmatch(r"[0-9a-f]{32}", key):
        return None
    telegram_state.initialize(db)
    held = telegram_state.get_record(db, PENDING, key)
    if not held or held.get("topic") != topic_id or telegram_state.take(db, PENDING, key) != held:
        return None
    text, until = held.get("text"), held.get("expires")
    if not (isinstance(until, (int, float)) and time.time() < until <= time.time() + HOURS * 3600):
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    # A picture-only request should not invalidate the take. Any spoken direction in a mixed note is also
    # checked by note_check.concerns_words, whatever heading the note has.
    from .photo_directions import FIELD
    reason = "pictures" if FIELD in held or _VISUAL.search(text) else "facts"
    return {"first_topic": topic_id, "reason": reason, "text": text,
            **({FIELD: held[FIELD]} if FIELD in held else {})}


def _saved(note: dict[str, Any]) -> dict[str, Any]:
    from .photo_directions import FIELD
    return {k: note[k] for k in ("first_topic", "reason", "text", FIELD) if k in note}


def settings(run_id: str, topic_id: str, feedback: dict[str, Any] | None) -> dict[str, str]:
    """Save the note in the same transaction as its run, never under another topic's id."""
    if not feedback or "first_topic" not in feedback:
        return {}
    if feedback["first_topic"] != topic_id or feedback.get("from_run"):
        raise ValueError("This render note is for a different topic.")
    return {SAVED + run_id: json.dumps(_saved(feedback))}


def for_run(db: Any, run_id: str) -> dict[str, Any] | None:
    saved = db.get_setting(SAVED + run_id)
    if saved is None:
        return None
    try:
        held = json.loads(saved)
    except (TypeError, ValueError):
        held = None
    if (not isinstance(held, dict) or held.get("reason") not in ("pictures", "facts")
            or not isinstance(held.get("text"), str) or not held["text"].strip() or not held.get("first_topic")
            or held["first_topic"] != (db.get_run(run_id) or {}).get("topic_id")):
        raise ValueError("Cannot verify the original render note. Check this run before resuming.")
    return _saved(held)
