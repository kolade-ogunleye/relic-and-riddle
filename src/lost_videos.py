"""Lost videos (rc103, approved by the operator 2026-12-28): why finished attempts did not become a video that was
approved, in six short lines on /digest and in one silent message after a release.

AN ATTEMPT is one row of `runs` that came to an end. A resumed or repaired run keeps its row, so it counts once, as it
ended last; every new version is a run, and an attempt, of its own.
  approved  you approved it, whatever posting did with it afterwards.
  lost      you sent it back (New version, Regenerate) or rejected it; or it stopped before its review; or its approval
            was refused by the checks; or its approved booking was replaced by a new version.
  left out  nobody has judged it: being made, waiting for you or for research, closed undecided, cancelled. A day the
            daily run rested has no run. A test (approved or blocked by the auto-approve flag) and a documentary
            (it stands or falls with its Reel and its facts, by rules of its own) are left out too.

A lost attempt has ONE cause, by the first of these that applies:
  1. the reason you tapped: CHIPS. It is never overruled by the words beside it.
  2. your words, when you tapped Other or only typed: what you ask for first (`from_words`). What you want kept is
     skipped.
  3. the message it stopped with (`from_error`).
  4. "other". An attempt with no reason on record is one of these and the line says so; it is never guessed from the
     run's warnings, which do not tell lost videos from approved ones (checked on production, 2026-12-28).

BETTER or WORSE is said only when Fisher's exact test, two-sided, on lost and approved of the last WINDOW attempts
against the WINDOW before, gives less than ALPHA. One test, on the total: never one for each cause."""
from __future__ import annotations

import html
import json
import logging
import re
from math import comb
from typing import Any

from . import sentence_ends

log = logging.getLogger(__name__)

WINDOW = 20
ALPHA = 0.05
NEW_FROM = WINDOW // 2   # the message comes again once so many of the last WINDOW were not in the one before
RELEASE = "lost_videos:release"   # setting: a release was installed and its message is still to come
SAID = "lost_videos:said"         # setting: the attempts the last message counted

PICTURES, STORY, FACTS, OTHER = "pictures", "story", "facts", "other"
CAUSES = {PICTURES: "🖼 Pictures", STORY: "📖 Story", FACTS: "🔎 Facts", OTHER: "❔ Other"}
CHIPS = {"pictures": PICTURES, "facts": FACTS, "hook": STORY, "pacing": STORY, "cover": STORY,   # improve.REASONS
         "voice": OTHER, "sound": OTHER}
TEST_DECIDERS = ("auto-approve-flag", "rehearsal")
TEST_BLOCKED = "not approved (auto-approve flag)"
ENDED = ("approved", "scheduled", "published", "simulated", "failed", "timed_out", "regenerate", "rejected")

# What your words are about: the group whose word stands first in the first sentence that holds any of them.
WORDS = {
    PICTURES: r"pictures?|photos?|photographs?|images?|maps?|graphics?|diagrams?|drawings?|drawn|visuals?|frames?|"
              r"cropp?(?:ed)?|blur\w*|contrast|overlap\w*|obscur\w*",
    STORY: r"story|script|hook|narration|ending|closing|riddle|thread|pace|pacing|boring|repeat\w*|sentences?|title|"
           r"cover|(?:open|start|begin|end)(?:s|ing)? (?:with|on|by)|tell it|in the order|say\b.{0,60}\bonce|"
           r"too (?:long|short|slow|fast)",
    FACTS: r"facts?|factual\w*|true|untrue|false|incorrect|inaccurate|misleading|claims?|sources?|not correct|"
           r"wrong (?:year|date|number|name|person|place)|(?:year|date|number|name|place) (?:is|was) wrong",
    OTHER: r"voice|voiceover|pronounc\w*|music|sounds?|too (?:loud|quiet)",
}
_KEPT = re.compile(r"\W*(?:keep|everything|all the rest|the rest|nothing else|leave the rest)\b", re.IGNORECASE)
# What the bot wrote for you when a booking was replaced (main.prepare_new_version): read as an error, not as words
_FROM_THE_BOT = re.compile(r"(?:Blocked at its posting slot|Held before posting): ")

# What a run stopped with. A failed script says why in "(last: ...)": without a word of facts it is the story's.
ERRORS = {
    PICTURES: r"MissingAssetsError|approved photos|photo coverage|visual_checks|images? .{0,60}not reviewed",
    FACTS: r"fact[ -]?check\w*|fact verification|evidence (?:check|re-check|verification)|untrace\w*|FactStarved\w*|"
           r"OffSubjectSheet\w*|verified facts|fact sheet",
    STORY: r"voiceover is [\d.]+ ?s|hard ceiling",
}
_SCRIPT = re.compile(r"script writer .{0,200}?failed its checks \(last: (.*)", re.IGNORECASE | re.DOTALL)


def _first(groups: dict[str, str], text: str) -> str | None:
    """The group whose word comes first in `text`."""
    found = [(m.start(), cause) for cause, words in groups.items()
             if (m := re.search(rf"\b(?:{words})\b", text, re.IGNORECASE | re.DOTALL))]
    return min(found)[1] if found else None


_BREAK = re.compile(r"(?<=[.!?])\s+|\n+")


def from_words(text: str) -> str | None:
    for sentence in sentence_ends.split(text, _BREAK):
        if not _KEPT.match(sentence) and (cause := _first(WORDS, sentence)):
            return cause
    return None


def from_error(error: str) -> str | None:
    if script := _SCRIPT.search(error):
        return _first({FACTS: ERRORS[FACTS]}, script[1]) or STORY
    return _first(ERRORS, error)


def cause_of(reason: str, text: str, error: str) -> tuple[str, str]:
    """(the one cause of a lost attempt, what it was read from: "tapped", "words", "stopped" or "" for no reason)."""
    if reason in CHIPS:
        return CHIPS[reason], "tapped"
    text = text.strip()
    if text:
        by_bot = _FROM_THE_BOT.match(text)
        return (from_error(text) if by_bot else from_words(text)) or OTHER, "stopped" if by_bot else "words"
    if error.strip():
        return from_error(error) or OTHER, "stopped"
    return OTHER, ""


def _is_lost(run: dict[str, Any]) -> bool | None:
    """Whether the attempt was lost; None: it is no attempt, or nobody has judged it."""
    status, decision, by = run["status"], run["decision"], run["decided_by"] or ""
    error = run["error"] or ""
    if (status not in ENDED or run["content_format"] == "deep_dive" or by in TEST_DECIDERS or by == "system"
            or TEST_BLOCKED in error):
        return None
    if status in ("regenerate", "rejected"):
        return True
    if status in ("failed", "timed_out"):   # an approved video whose upload failed was approved all the same
        return decision != "approved" or error.startswith("Approved, then refused")
    return False


def attempts(db) -> list[dict[str, Any]]:
    """Every attempt that ended, the latest first: run_id, at (when it was decided, else when it was begun), lost,
    cause, read (`cause_of`)."""
    with db._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT r.run_id, r.status, r.error, r.content_format, r.created_at, a.decision, a.decided_by, "
            "a.decision_timestamp, s.value AS said FROM runs r LEFT JOIN approvals a ON a.run_id = r.run_id "
            "LEFT JOIN settings s ON s.key = 'decision_reason:' || r.run_id").fetchall()]
    out = []
    for r in rows:
        if (lost := _is_lost(r)) is None:
            continue
        one = {"run_id": r["run_id"], "at": r["decision_timestamp"] or r["created_at"], "lost": lost}
        if lost:
            said = _json(r["said"], {})
            one["cause"], one["read"] = cause_of(str(said.get("reason") or ""), str(said.get("text") or ""),
                                                 r["error"] or "")
        out.append(one)
    return sorted(out, key=lambda a: (a["at"], a["run_id"]), reverse=True)


def _json(raw: str | None, kind: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except ValueError:
        return kind
    return value if isinstance(value, type(kind)) else kind


def fisher(lost: int, n: int, lost_before: int, n_before: int) -> float:
    """Fisher's exact test, two-sided: how often chance alone gives a split at least as uneven as this one."""
    every, total = lost + lost_before, n + n_before
    ways = [comb(n, k) * comb(n_before, every - k) for k in range(max(0, every - n_before), min(n, every) + 1)]
    seen = comb(n, lost) * comb(n_before, lost_before)
    return sum(w for w in ways if w <= seen) / comb(total, every)


def verdict(last: list[dict[str, Any]], before: list[dict[str, Any]]) -> str:
    now, then = (sum(a["lost"] for a in part) for part in (last, before))
    if fisher(now, len(last), then, len(before)) >= ALPHA:
        return "no clear change"
    return ("better" if now < then else "worse") + ", by more than chance"


def _days(part: list[dict[str, Any]]) -> str:
    from .local_time import local, strftime
    first, last = (strftime(local(part[i]["at"]), "%d %b").lstrip("0") for i in (-1, 0))
    return last if first == last else f"{first} to {last}"


def block(db, ended: list[dict[str, Any]] | None = None) -> str:
    """The overview: six lines at most (HTML)."""
    ended = attempts(db) if ended is None else ended
    last, before = ended[:WINDOW], ended[WINDOW:2 * WINDOW]
    if not last:
        return "<b>Lost videos</b>\nNot enough videos yet: none is finished."
    lost = [a for a in last if a["lost"]]
    count = f"{len(lost)} of the last {len(last)} were lost (sent back or stopped)"
    if len(before) < WINDOW:
        count += f". Not enough videos yet to compare: {len(ended)} of {2 * WINDOW}."
    else:
        count += f", {sum(a['lost'] for a in before)} of the {WINDOW} before: {verdict(last, before)}."
    lines = [f"<b>Lost videos</b> · {_days(last)}", count]
    for cause, name in CAUSES.items():
        mine = [a for a in lost if a["cause"] == cause]
        if not mine:
            continue
        line = f"{name}: {len(mine)}, such as {html.escape(db.run_name(mine[0]['run_id']))}"
        if unknown := sum(not a["read"] for a in mine):
            line += f" ({'no reason' if unknown == len(mine) else f'{unknown} with no reason'} on record)"
        lines.append(line)
    return "\n".join(lines)


def released(db, tag: str) -> None:
    """A release was installed: its message is to come (`tend`)."""
    db.set_setting(RELEASE, tag)


def tend(db, notify) -> bool:
    """The one message after a release: silent, in the place of the one before, nothing to tap. It waits until both
    halves of the comparison are full and NEW_FROM of the last WINDOW are new; a newer release meanwhile changes
    nothing. Whether it was sent."""
    if not db.get_setting(RELEASE):
        return False
    ended = attempts(db)
    counted = [a["run_id"] for a in ended[:WINDOW]]
    if len(ended) < 2 * WINDOW or len(set(counted) - set(_json(db.get_setting(SAID), []))) < NEW_FROM:
        return False
    from . import notifications
    notifications.say(notify, block(db, ended), group="info", key="lost-videos", silent=True, replace=True)
    db.set_setting(SAID, json.dumps(counted))
    db.set_setting(RELEASE, "")
    return True
