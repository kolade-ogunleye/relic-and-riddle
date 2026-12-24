"""
src/edit_refusal.py
===================
An Edit text the fact check refused, kept with its run and said whole (rc87).

Production, 2026-12-21: the refusal of an edited caption was said cut at 500 characters (and the review panel's notice
at 300), so only the first of its three refused claims was ever shown, and none was kept. Every refused claim is now
said, each one short and whole, and the list is kept beside the run (EDIT_REFUSED_FILE) for the review it was made
on, so the review's Posts page lists them again when it is opened later.
"""

from __future__ import annotations

import html
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

EDIT_REFUSED_FILE = "edit_refused.json"
CLAIM_ROOM = 200   # characters of a refused claim said in a list; a longer one ends with "…", never cut silently
WHY_ROOM = 160     # characters of the checker's reason
REPLY_ROOM = 3500  # the reply's list within Telegram's 4,096 characters, with room for its first line


def clip(text: str, limit: int) -> str:
    """`text` on one line within `limit` characters, cut between words and marked "…" when cut."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    head = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit - 1]
    return head.rstrip(",;:") + "…"


def claims(findings: Any) -> list[dict[str, str]]:
    """The refused claims as {"claim", "where", "why"}, readable ones only."""
    out = []
    for f in findings or []:
        if isinstance(f, dict) and str(f.get("claim") or "").strip():
            out.append({"claim": str(f["claim"]), "where": str(f.get("where") or ""), "why": str(f.get("why") or "")})
    return out


def line(claim: dict[str, str]) -> str:
    """One refused claim in plain words: “claim” (where): why; a reason with no words to quote: where: why."""
    if claim.get("claim") == claim.get("where"):
        return f"{claim['where']}: {clip(claim.get('why') or '', WHY_ROOM)}"
    where = f" ({claim['where']})" if claim.get("where") else ""
    why = f": {clip(claim['why'], WHY_ROOM)}" if claim.get("why") else ""
    return f"“{clip(claim['claim'], CLAIM_ROOM)}”{where}{why}"


def headline(names: str, count: int, drawn: bool = False) -> str:
    """The reply's first line, whole in itself (the review panel shows only it, and lists the claims on Posts).
    `drawn`: refused by the Story's drawing rules (src/story_edit.py), before any fact check."""
    if drawn:
        return f"❌ Not changed: the new {names} cannot go on the Story ({count} reason{'s' if count != 1 else ''})."
    return f"❌ Not changed: the new {names} failed the fact check ({count} claim{'s' if count != 1 else ''} refused)."


def reply(names: str, found: list[dict[str, str]], room: int = REPLY_ROOM, drawn: bool = False) -> str:
    """The refusal as the chat says it (HTML): its first line, then each refused claim whole and short; past `room`
    the rest are counted, never cut mid-claim, and said to be kept with the run."""
    lines: list[str] = []
    used = 0
    for n, claim in enumerate(found):
        said = "• " + html.escape(line(claim))
        if lines and used + len(said) + 1 > room:
            more = len(found) - n
            lines.append(f"…and {more} more: all {len(found)} are kept with the run, and the review's Posts page "
                         "lists every one.")
            break
        lines.append(said)
        used += len(said) + 1
    return "\n".join([headline(names, len(found), drawn)] + lines)


def save(run_dir: Path, revision: Any, fields: list[str], found: list[dict[str, str]], summary: str,
         drawn: bool = False) -> None:
    """Kept beside the run, for the review revision it was made on (a later edit's revision does not show it)."""
    from .atomic_files import write_json
    try:
        write_json(Path(run_dir) / EDIT_REFUSED_FILE,
                   {"revision": revision, "fields": list(fields), "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "claims": found, "summary": str(summary), **({"drawn": True} if drawn else {})})
    except OSError as e:   # the reply still says every claim
        log.warning("The refused edit's claims were not kept with the run: %s", e)


def load(run: dict[str, Any] | None, revision: Any) -> dict[str, Any] | None:
    """The refused edit kept with `run` for review revision `revision`, or None."""
    try:
        path = Path((run or {}).get("master_video_path") or "").parent / EDIT_REFUSED_FILE
        if not (run or {}).get("master_video_path") or not path.is_file():
            return None
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(rec, dict) or rec.get("revision") != revision or not claims(rec.get("claims")):
        return None
    return rec


def blocks(rec: dict[str, Any]) -> list[str]:
    """The review's Posts page blocks for a kept refusal (HTML): what was refused, then one block a claim."""
    found = claims(rec.get("claims"))
    fields = " and ".join(str(f).replace("_", " ") for f in rec.get("fields") or []) or "text"
    if rec.get("drawn"):
        head = (f"❌ <b>Edit not applied</b> · {len(found)} reason{'s' if len(found) != 1 else ''}\n"
                f"The new {html.escape(fields)} cannot go on the Story; nothing was changed.")
        return [head] + ["• " + html.escape(line(c)) for c in found]
    head = (f"❌ <b>Edit not applied</b> · {len(found)} claim{'s' if len(found) != 1 else ''} refused\n"
            f"The new {html.escape(fields)} failed the fact check; the copy below is unchanged.")
    return [head] + ["• " + html.escape(line(c)) for c in found]
