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
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

EDIT_REFUSED_FILE = "edit_refused.json"
CLAIM_ROOM = 200   # characters of a refused claim said in a list; a longer one ends with "…", never cut silently
WHY_ROOM = 210     # characters of the reason
CARD_CLAIM_ROOM = 130   # characters of the refused sentence said above the card's buttons
REPLY_ROOM = 3500  # the reply's list within Telegram's 4,096 characters, with room for its first line


def clip(text: str, limit: int) -> str:
    """`text` on one line within `limit` characters, cut between words and marked "…" when cut."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    head = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit - 1]
    return head.rstrip(",;:") + "…"


# A joined emoji (person + ZWJ + sheaf) and a flag spelled in tag characters hold their hidden characters by design.
_JOINED = re.compile("(?<=[\U0001f000-\U0001faff\u2190-\u2bff\ufe0f])\u200d(?=[\U0001f000-\U0001faff\u2190-\u2bff])"
                     "|(?<=\U0001f3f4)[\U000e0020-\U000e007f]+")
# Accents on one Latin letter, and on another script's (pointed Hebrew, Hindi), past which a word is not what it reads
MARKS, MARKS_ELSEWHERE = 2, 4
# Part of the spelling between the letters of many scripts; and beside right-to-left letters
_JOINERS, _DIRECTIONS = "\u200c\u200d", "\u200e\u200f"


def _spelled(c: str) -> bool:
    """A letter or a mark of a script other than Latin."""
    return unicodedata.category(c)[0] in "LM" and not unicodedata.name(c, "").startswith(("LATIN", "COMBINING"))


def unreadable(text: str) -> str:
    """Why `text` may not be used as typed, in plain words, or "" (rc90): a hidden or control character (Unicode Cc and
    Cf) makes a drawn or posted line read otherwise than the checks read it ("U+202E 12" shows "21"), and a pasted
    text can carry one unseen; so does a letter under a pile of accents. Allowed: a line break, a tab, an accent, a
    joined emoji, and what a script is written with (a joiner or non-joiner between its letters, a direction mark in
    right-to-left text). Never dropped in silence: the words left might not be the ones meant."""
    text = unicodedata.normalize("NFC", _JOINED.sub("", str(text or "")))
    right_to_left = any(unicodedata.bidirectional(c) in ("R", "AL") and unicodedata.category(c)[0] == "L" for c in text)
    marks, most = 0, MARKS
    for i, c in enumerate(text):
        kind = unicodedata.category(c)
        near = " ".join("".join(x for x in text[max(0, i - 24):i] if unicodedata.category(x)[0] in "LMNZ").split()[-3:])
        where = f" after “{near}”" if near else " at its start"
        # (after a virama a joiner may end the word: Malayalam's final consonants)
        written = (c in _JOINERS and i > 0 and _spelled(text[i - 1]) and (
                       _spelled(text[i + 1:i + 2] or " ") or unicodedata.combining(text[i - 1]) == 9)
                   or c in _DIRECTIONS and right_to_left)
        if kind in ("Cc", "Cf") and c not in "\n\r\t" and not written:
            return (f"it has a hidden character (U+{ord(c):04X}){where}; copied text can carry one, so type that part "
                    "again by hand")
        if kind in ("Mn", "Me"):
            marks += 1
            if marks > most:
                return f"it has a letter with more than {most} accents{where}; type that part again by hand"
        else:
            marks, most = 0, MARKS_ELSEWHERE if _spelled(c) else MARKS
    return ""


# What a checker's verdict means, in words to act on (rc97); its own note follows.
_VERDICTS = {
    "untraced": "no fact on the sheet says this",
    "contradicts": "a fact on the sheet says otherwise",
    "overstated": "the facts are less sure of this than the sentence",
    "unsupported": "the sources do not say this",
    "contradicted": "the sources say otherwise",
}
_WHOLE = {
    "number check": "Take the figure out, or use the one the facts give.",
    "headline gate": "Say it as the facts do, or leave it out.",
    "untraced: Empirical claim requires valid fact identifiers.": _VERDICTS["untraced"],
    "unsupported: Empirical claim requires valid evidence quote identifiers.": _VERDICTS["unsupported"],
}
_DISPUTED = re.compile(r"^disputed reading: it states .+?'s reading as settled, but \S+ gives another "
                       r"\(\"(?P<other>.*)\"\); say it as one reading", re.DOTALL)
# A fact's number on the sheet and a quote's in the prompt: names only the checkers use.
_FACT_ID = r"\b[Ff]act[ _-]?\d{1,3}\b"   # "fact_4", "Fact 12"
_SHORT_ID = r"(?<![\w-])[{}]\d{{1,3}}\b"   # "F9": an id only where the sheet writes them so, or is not known
_QUOTE_ID = r"\b[Qq]uotes?(?: ids?)?:? ?[#\[(]?\d{1,3}(?:(?:, ?(?:and )?| and |\], ?\[)\d{1,3})*[\])]?"


def plain_reason(why: str, facts: Any = None) -> str:
    """_reason, ended with a full stop: a reason that ended on a quoted fact was read as part of the sentence quoted
    before it (card_notice), and its "Why:" was lost."""
    said = _reason(why, facts).rstrip()
    return said if not said or said[-1] in ".!?…" else said + "."


def _reason(why: str, facts: Any) -> str:
    """Why a claim was refused, in plain words (rc97): a disputed reading with what the other fact says and how to say
    it, a verdict as what it means. A fact is said by its words, never by its id on the sheet (`facts`: its facts)."""
    why = " ".join(str(why or "").split())
    if why in _WHOLE:
        return _WHOLE[why]
    if m := _DISPUTED.match(why):
        return (f"this is disputed; another fact says “{clip(m['other'], 80)}” Say it as one view "
                "(“thought to be …”, “one view is …”) or leave it out.")
    verdict, _, note = why.partition(":")
    if verdict in _VERDICTS:
        note = note.strip()
        why = f"{_VERDICTS[verdict]}: {note}" if note else _VERDICTS[verdict]
    said = {str(f.get("id")): str(f.get("statement") or "") for f in facts or [] if isinstance(f, dict) and f.get("id")}
    short = "".join(sorted({i[0] for i in said if re.fullmatch(r"[Ff]\d{1,3}", i)})) if said else "Ff"
    ids = "|".join([rf"(?<![\w-]){re.escape(i)}(?![\w-])" for i in sorted(said, key=len, reverse=True)] + [_FACT_ID]
                   + ([_SHORT_ID.format(short)] if short else []))
    why = re.sub(rf"\s*[\[(](?:facts? )?(?:{ids})(?:(?:, | and |; )(?:{ids}))*[\])]", "", why)   # only a reference
    named: set[str] = set()

    def words(m: re.Match[str]) -> str:
        known = m.group("id")
        if not said.get(known) or named:   # one fact in its words; a second would push the reason off the card
            return "another fact" if named else "a fact"
        named.add(known)
        return f"the fact “{clip(said[known], 80).rstrip('.')}”"
    why = re.sub(rf"(?:\b(?:the )?facts? )?(?P<id>{ids})", words, why)
    return re.sub(_QUOTE_ID, "a source", why)


def claims(findings: Any, facts: Any = None) -> list[dict[str, str]]:
    """The refused claims as {"claim", "where", "why"}, readable ones only, each reason in plain words."""
    out = []
    for f in findings or []:
        if isinstance(f, dict) and str(f.get("claim") or "").strip():
            out.append({"claim": str(f["claim"]), "where": str(f.get("where") or ""),
                        "why": plain_reason(f.get("why") or "", facts)})
    return out


def line(claim: dict[str, str]) -> str:
    """One refused claim in plain words: “claim” (where): why; a reason with no words to quote: where: why."""
    if claim.get("claim") == claim.get("where"):
        return f"{claim['where']}: {clip(claim.get('why') or '', WHY_ROOM)}"
    where = f" ({claim['where']})" if claim.get("where") else ""
    why = f": {clip(claim['why'], WHY_ROOM)}" if claim.get("why") else ""
    return f"“{clip(claim['claim'], CLAIM_ROOM)}”{where}{why}"


def headline(names: str, count: int) -> str:
    """The reply's first line, whole in itself (the review panel says the first claim under it: card_notice)."""
    return f"❌ Not changed: the new {names} failed the fact check ({count} claim{'s' if count != 1 else ''} refused)."


def reply(names: str, found: list[dict[str, str]], room: int = REPLY_ROOM) -> str:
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
    return "\n".join([headline(names, len(found))] + lines)


# A claim with its surface ends at that; one without, at its last quotation mark.
_SAID_LINE = (re.compile(r"^“(?P<claim>.*?)” \([^()]*\): (?P<why>.*)$", re.DOTALL),
              re.compile(r"^“(?P<claim>.*)”(?: \([^()]*\))?(?:: (?P<why>.*))?$", re.DOTALL))


def card_notice(said: str) -> str:
    """What stands above the review's buttons, from a reply in plain text (rc97: the card said only that a claim was
    refused): its first line, then the first refused sentence and why, short, and where the others stand. A reply that
    lists no claim: its own words."""
    first, *listed = (said or "").split("\n• ")
    first = clip(first, 300)
    if not listed:
        return first
    one = listed[0].split("\n…and ", 1)[0]
    m = _SAID_LINE[0].match(one) or _SAID_LINE[1].match(one)
    out = [first, f"“{clip(m['claim'], CARD_CLAIM_ROOM)}”" if m else clip(one, CARD_CLAIM_ROOM + WHY_ROOM)]
    if m and m["why"]:
        out.append(f"Why: {clip(m['why'], WHY_ROOM)}")
    if len(listed) > 1 or "\n…and " in said:
        out.append("The others stand under Posts.")
    return "\n".join(out)


def save(run_dir: Path, revision: Any, fields: list[str], found: list[dict[str, str]], summary: str) -> None:
    """Kept beside the run, for the review revision it was made on (a later edit's revision does not show it)."""
    from .atomic_files import write_json
    try:
        write_json(Path(run_dir) / EDIT_REFUSED_FILE,
                   {"revision": revision, "fields": list(fields), "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "claims": found, "summary": str(summary)})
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
    return None if rec.get("drawn") else rec   # rc90's refusals of an edit of the Story pictures, no longer made


def blocks(rec: dict[str, Any]) -> list[str]:
    """The review's Posts page blocks for a kept refusal (HTML): what was refused, then one block a claim."""
    found = claims(rec.get("claims"))
    fields = " and ".join(str(f).replace("_", " ") for f in rec.get("fields") or []) or "text"
    head = (f"❌ <b>Edit not applied</b> · {len(found)} claim{'s' if len(found) != 1 else ''} refused\n"
            f"The new {html.escape(fields)} failed the fact check; the copy below is unchanged.")
    return [head] + ["• " + html.escape(line(c)) for c in found]
