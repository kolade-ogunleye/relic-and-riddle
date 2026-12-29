"""The topic bank's editorial policy (QF-73): sourced intake, hook and fact readiness, region balance, holds, and
spacing between editorially sensitive topics.

- Sources: every topic cites at least one public HTTPS page (sources_valid; syntax and host only, never fetched
  here: the fact gate still retrieves and checks every fact). A proposal or a Telegram Add without one is refused.
- Hook and facts: a topic's suggested hook is a writer seed. It is kept only when it passes QF-14's rule
  (script_engine.hook_problems, the same function the writer's opening is held to); a topic needs one concrete fact
  (a number, a scale or a contrast: script_engine.hook_signal's categories, no second word list) among its key facts
  so a compliant opening can be written. A missing concrete fact is said, never a block on intake
  (decisions/QF-73-ingest-hook-check.md).
- Sensitivity: a topic's "sensitivity" list gives the reasons for care (deaths, human remains, war, living sacred
  practice, animal harm); an empty list is an assessment of none. A sensitive topic is never published within
  config.SENSITIVE_TOPIC_GAP_DAYS audience-calendar days (config.POST_TIMEZONE) of another sensitive topic, counting
  every surface published (Reel, carousel), publications in flight or unconfirmed, and booked Reels. A
  waiting carousel is checked at its slot and waits for a later one (main._post_carousel_if_due). The check runs
  inside the caller's SQLite transaction (db.claim_publication, add/update_scheduled_post), so two runs cannot both
  pass it.
- Hold: a topic with a non-empty "hold" reason is not made until the reason is cleared from the bank.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import config, url_guard

# anniversaries: the anniversary calendar (src/anniversaries.py)
# commons_categories: the topic's own Commons categories, for a topic whose photo plan names none (photo_queries);
# asked_no_hold: why its set is never held for a picture of what it asks to see (asked_pictures): it cannot be shown
# free_photos: how many large, freely licensed files the fullest of them held when measured (the night's order)
EDITORIAL_KEYS = ("sources", "sensitivity", "region_group", "hold", "anniversaries", "season", "commons_categories",
                  "free_photos", "asked_no_hold", "traps", "record_stamp", "loaded_key_facts")
# traps: what is never said of the topic (topic_updates.traps_note); record_stamp: the version of a record changed by a
# file (topic_store.STAMP), loaded_key_facts: whether that change supplied the facts (topic_store.LOADED)
UNASSESSED = "Editorial sensitivity assessment pending"   # a topic nobody has assessed is treated as sensitive
UNCLASSIFIED = "unclassified"
VIRAL_TAG = "#reelsviral"
UNCONFIRMED = ("Another sensitive topic has a publication in flight or unconfirmed; reconcile it before a sensitive "
               "topic is published")
TOO_CLOSE = "Sensitive topics need a clear audience-calendar day between them"
# Receipts for work on a post that is already out; they carry their own date, which is no publication day.
UPKEEP_CHANNELS = ("facebook:cover", "facebook:captions", "youtube:thumbnail")


class SensitiveSpacingError(ValueError):
    """No slot can be given until another sensitive topic's publication is reconciled."""


def editorial(topic: dict[str, Any]) -> dict[str, Any]:
    """The editorial fields the bank entry has, as the database stores them (db._seed_topics_from_json)."""
    return {key: topic[key] for key in EDITORIAL_KEYS if key in topic}


def sources_valid(sources: Any) -> bool:
    """At least one source with a public HTTPS URL (url_guard.checked without resolving: no network here)."""
    return isinstance(sources, list) and any(
        isinstance(source, dict) and isinstance(source.get("url"), str)
        and url_guard.checked(source["url"], lambda _host: True, resolve=False)
        for source in sources)


def concrete_signal(fact: str) -> str | None:
    """The concrete signal ("number", "scale" or "contrast") anywhere in a fact, or None: QF-14's hook_signal over
    each run of words, so the categories are the writer rule's own."""
    from .script_engine import _spoken_words, hook_signal
    words = _spoken_words(str(fact or "").replace("?", ""))
    for start in range(len(words)):
        signal = hook_signal(" ".join(words[start:start + config.HOOK_SIGNAL_WITHIN]))
        if signal in ("number", "scale", "contrast"):
            return signal
    return None


def has_concrete_fact(topic: dict[str, Any]) -> bool:
    return any(concrete_signal(fact) for fact in topic.get("key_facts") or [])


def hook_passes(hook: str) -> bool:
    from .script_engine import hook_problems
    return bool((hook or "").strip()) and not hook_problems(hook)


def readiness(topic: dict[str, Any]) -> dict[str, Any]:
    """{"hook_passes", "concrete_fact", "note"}: what a proposal card or an Add reply says before the topic is made;
    the note is "" when both hold."""
    hook_ok, fact_ok = hook_passes(topic.get("hook", "")), has_concrete_fact(topic)
    notes = []
    if not hook_ok:
        notes.append("its suggested hook does not pass the opening rule, so the writer gets none")
    if not fact_ok:
        notes.append("no concrete fact (a number, a scale or a contrast) yet: its first run relies on research to "
                     "find one")
    return {"hook_passes": hook_ok, "concrete_fact": fact_ok, "note": "; ".join(notes)}


# A hedge a fact gives its number ("nearly 80 hectares", "some 400 km2") or its claim ("reportedly", "is disputed"):
# a hook drawn from that fact keeps one, so a writer seed never states more than the fact it came from.
_NUMBER_HEDGE = (r"nearly|almost|some|about|around|approximately|roughly|circa|c\.|over|more than|up to|at least|"
                 r"under|fewer than|less than|an estimated|estimated|perhaps|possibly|probably")
_HEDGED_NUMBER = re.compile(rf"\b(?:{_NUMBER_HEDGE})\s+[$£€]?(\d[\d,.]*\d|\d)", re.IGNORECASE)
_NUMBER = re.compile(r"\d[\d,.]*\d|\d")
_CLAIM_HEDGE = re.compile(r"\b(?:reportedly|allegedly|said to|claimed|claims|disputed|believed|thought to|"
                          r"may have|might have|according to|legend)\b", re.IGNORECASE)
_SHARED_MIN = 2   # content words a hook shares with a claim-hedged fact before it is taken as drawn from it


_FUNCTION_WORDS = frozenset((
    "the", "and", "for", "was", "were", "are", "its", "but", "not", "has", "had", "have", "did", "does", "why", "how",
    "who", "what", "when", "where", "which", "that", "this", "with", "from", "into", "their", "they", "them", "there",
    "than", "then"))


def _content_words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", text.lower())) - _FUNCTION_WORDS


def hook_hedge_problems(topic: dict[str, Any]) -> list[str]:
    """Where the topic's hook drops a hedge its key facts keep (QF-73 review 3): a number every fact giving it
    hedges ("nearly 80") stated bare, or a claim a fact reports ("reportedly implanted in a cat") stated as fact."""
    hook, facts = str(topic.get("hook") or ""), [str(f) for f in topic.get("key_facts") or []]
    problems = []
    hook_hedged = {n.replace(",", "") for n in _HEDGED_NUMBER.findall(hook)}
    for number in sorted({n.replace(",", "") for n in _NUMBER.findall(hook)} - hook_hedged):
        giving = [f for f in facts if number in {n.replace(",", "") for n in _NUMBER.findall(f)}]
        if giving and all(number in {n.replace(",", "") for n in _HEDGED_NUMBER.findall(f)} for f in giving):
            problems.append(f"the hook states {number} without the hedge its key fact gives it")
    if not _CLAIM_HEDGE.search(hook):
        for fact in facts:
            if _CLAIM_HEDGE.search(fact) and len(_content_words(hook) & _content_words(fact)) >= _SHARED_MIN:
                problems.append(f"the hook states as fact what a key fact reports: '{fact[:80]}'")
    return problems


def intake_problems(topic: dict[str, Any]) -> list[str]:
    """Why a topic cannot join the bank (a proposal's Add): it cites no public source."""
    return [] if sources_valid(topic.get("sources")) else ["at least one public HTTPS source is required"]


def picture_problems(entry: dict[str, Any]) -> list[str]:
    """What is wrong with an entry's optional commons_categories and free_photos."""
    names, free = entry.get("commons_categories", []), entry.get("free_photos", 0)
    no_hold = entry.get("asked_no_hold", "a reason")
    return (["asked_no_hold must be a reason"] if not isinstance(no_hold, str) or not no_hold.strip() else []) + (
        ["commons_categories must be a list of names without \"Category:\""] if not isinstance(names, list) or any(
        not isinstance(n, str) or not n.strip() or n.startswith("Category:") or set(n) & set("|#[]{}<>")
        for n in names) else []) + (
        ["free_photos must be a count"] if type(free) is not int or free < 0 else [])


def banned_hashtags(tags: Any) -> list[str]:
    """The hashtags of a topic that the bank never carries (lint_bank); a file sent to the bot is held to the same."""
    return [str(tag) for tag in tags or [] if str(tag).casefold() == VIRAL_TAG]


def lint_bank(bank: dict[str, Any]) -> list[str]:
    """Every problem of the committed bank (scripts/lint_topic_bank.py, CI): a topic without a source, a hook that
    fails QF-14's rule or drops a hedge its key facts keep, no concrete fact, no region group or sensitivity
    assessment, the viral hashtag, a malformed anniversary, a duplicate id, a region group above
    config.TOPIC_REGION_MAX_SHARE, or a wrong total."""
    from .script_engine import hook_problems
    topics = bank.get("topics") or []
    problems: list[str] = []
    regions: Counter = Counter()
    seen: set = set()
    for topic in topics:
        tid = topic.get("id") or "missing-id"
        if tid in seen:
            problems.append(f"{tid}: duplicate id")
        seen.add(tid)
        problems += [f"{tid}: {p}" for p in intake_problems(topic)]
        problems += [f"{tid}: {p}" for p in hook_problems(topic.get("hook") or "")]
        problems += [f"{tid}: {p}" for p in hook_hedge_problems(topic)]
        if not has_concrete_fact(topic):
            problems.append(f"{tid}: no key fact carries a number, a scale or a contrast")
        region = topic.get("region_group")
        if not isinstance(region, str) or not region.strip() or region == UNCLASSIFIED:
            problems.append(f"{tid}: region_group is required")
        else:
            regions[region] += 1
        sensitivity = topic.get("sensitivity")
        if not isinstance(sensitivity, list) or not all(isinstance(s, str) and s.strip() for s in sensitivity) \
                or UNASSESSED in sensitivity:
            problems.append(f"{tid}: sensitivity must be an assessed list of reasons ([] for none)")
        if not isinstance(topic.get("hold", ""), str):
            problems.append(f"{tid}: hold must be a reason")
        if banned_hashtags(topic.get("hashtags")):
            problems.append(f"{tid}: remove the #ReelsViral hashtag")
        dates = topic.get("anniversaries", [])
        if not isinstance(dates, list):
            problems.append(f"{tid}: anniversaries must be a list")
        else:
            from .anniversaries import record_problems
            problems += [f"{tid}: anniversary {i + 1}: {p}" for i, record in enumerate(dates)
                         for p in record_problems(record)]
        problems += [f"{tid}: {p}" for p in picture_problems(topic)]
        if "season" in topic:
            from .anniversaries import season_problems
            problems += [f"{tid}: {p}" for p in season_problems(topic["season"])]
    for region, count in sorted(regions.items()):
        if count > len(topics) * config.TOPIC_REGION_MAX_SHARE:
            problems.append(f"{region}: {count} of {len(topics)} topics exceeds "
                            f"{config.TOPIC_REGION_MAX_SHARE:.0%} of the bank")
    for tid, by in ((bank.get("assessments") or {}).get("topics") or {}).items():
        if tid in seen:
            problems.append(f"{tid}: an assessment is for a host's own topic, this one ships with its own")
        if not (isinstance(by, dict) and str(by.get("region_group") or "").strip() and str(by.get("why") or "").strip()
                and isinstance(by.get("sensitivity"), list) and UNASSESSED not in by["sensitivity"]):
            problems.append(f"{tid}: an assessment names a region, the reasons for care ([] for none) and why")
        problems += [f"{tid}: {p}" for p in picture_problems(by if isinstance(by, dict) else {})]
    if not topics or bank.get("total") != len(topics):
        problems.append("topic total is missing or inconsistent")
    return problems


# Words a story about deaths or remains is told with (rc93): an idea that uses one is sensitive whatever a model said.
# Bones and mummies of animals and a skull in a painting are not meant, so these count only as human ones.
_CARE = {
    "deaths": re.compile(
        r"\b(?:massacre\w*|mass (?:killing|murder|grave)s?|slaughter\w*|genocid\w*|severed|behead\w*|decapitat\w*|"
        r"lynch\w*|murder\w*|rape[ds]?|raping|human sacrifices?|(?:was|were|been|be) (?:executed|hanged|killed)|"
        r"execution of|killed (?:about |over |nearly |more than |hundreds|thousands|\d))", re.IGNORECASE),
    "human remains": re.compile(
        r"\b(?:severed heads?|corpses?|human (?:remains|bones?|skulls?|skeletons?|heads?|mumm\w+)|"
        r"mass graves?)\b", re.IGNORECASE),
}


def care_words(*texts: str) -> list[str]:
    """The reasons for care these texts give by their words."""
    said = " ".join(str(t or "") for t in texts)
    return [reason for reason, words in _CARE.items() if words.search(said)]


def sensitivity_note(topic: dict[str, Any]) -> str:
    """The review card's chip: "Sensitive topic · <reasons>", or "" for a topic assessed as not sensitive."""
    reasons = [str(r) for r in topic.get("sensitivity") or []]
    return "Sensitive topic · " + "; ".join(reasons) if reasons else ""


def _day(value: Any) -> date:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        raise ValueError("Sensitive-topic spacing needs a time with its timezone")
    from zoneinfo import ZoneInfo
    return moment.astimezone(ZoneInfo(config.POST_TIMEZONE)).date()


def _sensitive(editorial_json: str | None) -> bool:
    return bool(json.loads(editorial_json or "{}").get("sensitivity"))


DAILY_CHANNELS = ("upload-post:fb_text", "upload-post:fb_photo")   # the Facebook text post, the photo card


_OPEN_RETRY = "p.channel = 'reel-retry' AND p.status = 'unknown'"


def _said(row: Any) -> dict[str, Any]:
    try:
        said = json.loads(row["response_payload_json"] or "{}")
    except (TypeError, ValueError):
        return {}
    return said if isinstance(said, dict) else {}


def _answers(row: Any, said: dict[str, Any]) -> bool:
    """Whether a receipt was written when an upload's outcome became known (your answer, a later look at its status, an
    answer taken back), so its own date is that day's and not the post's. A retry is a post of its own."""
    return (row["channel"] == "manual-confirmation" or bool(said.get("answered") or said.get("undid"))
            or bool(said.get("confirmed_by")) and said["confirmed_by"] != "retry")


def _posted_on(conn: Any, run_id: str, daily: bool = False) -> list[str]:
    """When the audience was shown the run: each published or uncertain receipt's date, upkeep left out, and the
    Facebook text posts and photo cards too unless `daily` (spacing_problem's). An answer about an earlier upload has
    that upload's date, from the attempt's own receipt: the same request when it names one, else the uncertain
    attempts of the same surface (rc100: confirming an old sensitive upload today refused tomorrow's sensitive Reel).
    Its own day counts where no such receipt is found, a named request with none included, and beside
    the attempt's where you say a Short is on YouTube: you may have posted it by hand since."""
    rows = [(row, _said(row)) for row in conn.execute(
        "SELECT id, channel, status, response_payload_json, created_at FROM publications WHERE run_id = ? ORDER BY id",
        (run_id,)).fetchall() if row["channel"] not in UPKEEP_CHANNELS
        and (daily or row["channel"] not in DAILY_CHANNELS)]
    dates: list[str] = []
    for n, (row, said) in enumerate(rows):
        if row["status"] not in ("published", "unknown"):
            continue
        if not _answers(row, said):
            dates.append(row["created_at"])
            continue
        short = row["channel"] == "youtube-shorts"
        tried = [(r, s) for r, s in rows[:n] if r["status"] in ("unknown", "failed") and not _answers(r, s)
                 and (r["channel"] == "youtube-shorts" if short else
                      ":" not in r["channel"] and r["channel"] != "youtube-shorts")]
        named = said.get("request_id")
        known = [r for r, s in tried if (s.get("request_id") == named if named else r["status"] == "unknown")]
        by_hand = short and said.get("confirmed_by") == "operator"
        dates += ([str(said["attempted_at"])] if said.get("attempted_at") else
                  [r["created_at"] for r in known] + ([row["created_at"]] if by_hand or not known else []))
    return dates


def spacing_problem(conn: Any, topic_id: str, at: Any = None, *, run_id: str = "", sensitive: bool | None = None,
                    daily: bool = False) -> str:
    """Why the topic cannot be published on `at`'s audience day (now by default): "" unless it is sensitive and
    another sensitive topic is published, publishing, unconfirmed or booked within SENSITIVE_TOPIC_GAP_DAYS of it.
    Runs of the same topic (a regeneration, a documentary) never space each other. Uses the caller's connection.
    `sensitive`: said by the caller for a post that is no topic's (a date in history: src/history_dates.py).
    `daily`: asked for a Facebook text post, photo card or later gallery, which keeps off the other text posts and photo
    cards too. For a Reel or carousel those do not count: a daily post never moves one."""
    row = conn.execute("SELECT editorial_json FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not (sensitive if sensitive is not None else row and _sensitive(row[0])):
        return ""
    day, gap = _day(at or datetime.now(UTC)), config.SENSITIVE_TOPIC_GAP_DAYS
    # A publication counts once any platform published it, even when its run later failed.
    for other in conn.execute(
            "SELECT r.run_id, r.status, r.updated_at, t.editorial_json FROM runs r JOIN topics t ON t.id = r.topic_id "
            "WHERE r.run_id <> ? AND r.topic_id <> ? AND (r.status IN ('published', 'publishing', 'publish_unknown') "
            f"OR EXISTS (SELECT 1 FROM publications p WHERE p.run_id = r.run_id AND {_OPEN_RETRY}) "
            "OR EXISTS (SELECT 1 FROM publications p WHERE p.run_id = r.run_id AND p.status = 'published'))",
            (run_id, topic_id)).fetchall():
        if not _sensitive(other[3]):
            continue
        if other[1] in ("publishing", "publish_unknown"):
            return UNCONFIRMED
        # rc100: a retry of a Reel that had failed was sent and nobody knows whether it is out
        if other[1] != "published" and conn.execute(
                f"SELECT 1 FROM publications p WHERE p.run_id = ? AND {_OPEN_RETRY}", (other[0],)).fetchone():
            return UNCONFIRMED
        # Every surface the audience saw it on: the Reel and its carousel each record a publication
        # (an uncertain one counts on the day it was tried); a run with none yet counts on its last update.
        # Work on a post already out (its cover, its captions) shows the audience nothing new: never a day.
        if any(abs((day - _day(when)).days) <= gap for when in _posted_on(conn, other[0], daily) or [other[2]]):
            return TOO_CLOSE
    # rc100: a sensitive date in history that went out as a text post belongs to no run
    for date_post in conn.execute(
            "SELECT due_at FROM scheduled_posts WHERE kind = 'fb_text' AND status IN ('posting', 'published', "
            "'unknown') AND json_array_length(detail_json, '$.sensitivity') > 0 AND run_id <> ?", (run_id,)).fetchall(
            ) if daily else ():
        try:
            if abs((day - _day(date_post[0])).days) <= gap:
                return TOO_CLOSE
        except (ValueError, OverflowError, TypeError):
            continue
    for booked in conn.execute(
            "SELECT p.due_at, p.status, t.editorial_json FROM scheduled_posts p JOIN runs r ON r.run_id = p.run_id "
            "JOIN topics t ON t.id = r.topic_id WHERE p.run_id <> ? AND r.topic_id <> ? AND p.kind = 'reel' "
            "AND p.status IN ('pending', 'waiting', 'unknown')", (run_id, topic_id)).fetchall():
        if not _sensitive(booked[2]):
            continue
        if booked[1] == "unknown" or not booked[0]:
            return UNCONFIRMED
        try:
            booked_day = _day(booked[0])
        except (ValueError, OverflowError):
            return UNCONFIRMED  # An unreadable booking cannot establish safe spacing for another topic.
        if abs((day - booked_day).days) <= gap:
            return TOO_CLOSE
    return ""


def topic_problem(conn: Any, topic_id: str, at: Any = None, *, run_id: str = "", spacing_only: bool = False,
                  daily: bool = False) -> str:
    """The topic's hold reason (unless `spacing_only`), else its spacing_problem, else ""."""
    if not spacing_only:
        row = conn.execute("SELECT editorial_json FROM topics WHERE id = ?", (topic_id,)).fetchone()
        hold = json.loads((row and row[0]) or "{}").get("hold") if row else ""
        if hold:
            return f"On hold: {hold}"
    return spacing_problem(conn, topic_id, at, run_id=run_id, daily=daily)


def anniversary_slot(topic: dict[str, Any] | None, now: datetime, taken_days: Any) -> datetime | None:
    """The slot of the topic's own verified anniversary day (anniversaries.booking_day) when that day is free and its
    slot still ahead: the slot next_safe_slot tries first; else None."""
    from .anniversaries import booking_day
    from .post_schedule import free_slot
    day = booking_day(topic, now)
    return free_slot(day, now, taken_days) if day else None


def next_safe_slot(db: Any, topic_id: str, now: datetime, taken_days: Any, *, run_id: str = "") -> datetime:
    """post_schedule.next_reel_slot, moved on day by day until the topic's spacing allows it. Raises
    SensitiveSpacingError while another sensitive publication is unconfirmed (no day is safe until it is known).
    A topic whose own verified anniversary is today or within ANNIVERSARY_LEAD_MAX_DAYS books that day's slot when it
    is free, still ahead and allowed by the spacing (the anniversary calendar); otherwise the first safe slot."""
    from .post_schedule import next_reel_slot
    taken_days = set(taken_days)
    topic = db.get_topic_by_id(topic_id) if topic_id and hasattr(db, "get_topic_by_id") else None
    first = anniversary_slot(topic, now, taken_days)
    if first is not None:
        problem = db.topic_problem(topic_id, first, run_id=run_id, spacing_only=True)
        if problem == UNCONFIRMED:
            raise SensitiveSpacingError(problem)
        if not problem:
            return first
    cursor = now
    for _ in range(400):
        slot = next_reel_slot(cursor, taken_days)
        problem = db.topic_problem(topic_id, slot, run_id=run_id, spacing_only=True)
        if not problem:
            return slot
        if problem == UNCONFIRMED:
            raise SensitiveSpacingError(problem)
        cursor = slot + timedelta(minutes=1)
    raise SensitiveSpacingError("No posting day keeps sensitive topics apart; check the booked Reels")


def regions_beside(conn: Any, now: datetime | None = None) -> set[str]:
    """The regions (casefolded) of the Reels that post just before and just after the slot a run picked now would
    take: the next Reel is of another one when it can be. Without a booking, the Reel made last. A region nobody
    classified is no region."""
    from . import cadence
    from .post_schedule import _parse, next_reel_slot
    from .publishable import promised
    now = now or datetime.now(UTC)
    rows = [dict(r) for r in conn.execute(
        "SELECT p.kind, p.due_at, p.status, t.editorial_json FROM scheduled_posts p JOIN runs r ON r.run_id = p.run_id "
        "JOIN topics t ON t.id = r.topic_id WHERE p.kind = 'reel' AND p.status IN ('pending', 'published')").fetchall()]
    timed = sorted(((at, r["editorial_json"]) for r in rows if (at := _parse(r["due_at"]))), key=lambda x: x[0])
    if timed:
        slot = next_reel_slot(now, cadence.taken(conn, [r for r in rows if r["status"] == "pending"] + promised(conn)))
        beside = [e for at, e in timed if at < slot][-1:] + [e for at, e in timed if at > slot][:1]
    else:
        beside = [r[0] for r in conn.execute(
            "SELECT t.editorial_json FROM runs r JOIN topics t ON t.id = r.topic_id WHERE r.status IN ('producing', "
            "'pending_approval', 'approved', 'scheduled', 'publishing', 'publish_unknown', 'published') "
            "ORDER BY r.rowid DESC LIMIT 1").fetchall()]
    regions = {str(json.loads(e or "{}").get("region_group") or "").casefold() for e in beside}
    return regions - {"", UNCLASSIFIED}


def selection_problem(conn: Any, topic: dict[str, Any], now: datetime | None = None) -> str:
    """Why production should not pick the topic now: its hold reason, else its spacing on the day a run picked now
    would post (r4 fixes C, production 2026-12-19: Amber Room was passed over for a sensitive Reel booked on TODAY's
    audience day, while its own Reel could only take the next free slot three days on, which the rule allows). With
    scheduled posting that day is the slot the booking gives first (anniversary_slot, then post_schedule.
    next_reel_slot over the booked Reels, as next_safe_slot starts); posting at once, it is now. Advisory only: the
    booking checks the spacing again in its own transaction (db.add_scheduled_post). Uses the caller's connection."""
    now = now or datetime.now(UTC)
    if not config.POST_SCHEDULING:
        return topic_problem(conn, topic["id"], now)
    from . import cadence
    from .post_schedule import next_reel_slot
    from .publishable import promised
    booked = conn.execute("SELECT kind, due_at, detail_json FROM scheduled_posts WHERE status = 'pending'").fetchall()
    taken = cadence.taken(conn, [{"kind": r[0], "due_at": r[1], "detail": json.loads(r[2] or "{}")} for r in booked]
                          + promised(conn), topic["id"])
    first = anniversary_slot(topic, now, taken)
    if first is not None and not topic_problem(conn, topic["id"], first):
        return ""
    return topic_problem(conn, topic["id"], next_reel_slot(now, taken))
