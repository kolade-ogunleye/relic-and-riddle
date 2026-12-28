"""
src/fb_text_supply.py
=====================
Which episode gives a Facebook text post or photo card its facts (operator, 2026-12-27: a post every day).

Every published episode's fact sheet gives facts, not only the one whose Reel went out the day before. One rule each:

  never twice     a fact the content ledger has on Facebook, one the topic's Reels or carousels said (their audits, else
                  their words) and one an earlier text post or photo card said in other words
                  (fb_text_post.select, `used`)
  rotation        no topic twice within TOPIC_DAYS among text posts and photo cards, whatever became of the draft; the
                  topics told least come first, of those the one told longest ago, then the newest episode
  care            a sensitive topic keeps the clear day of topic_policy; a topic on hold gives nothing
  what you skipped is not offered again for SKIPPED_DAYS
  dates           data/history_dates.json (src/history_dates.py), each on its own day in the audience's zone

`choose` gives one slot its facts, `week_dates` a week its dates; a week's slots are asked in the order of SCARCE, the
formats that find facts least often first (fb_text_post.plan_drafts). A slot nothing fits stays empty: it is never
filled with a weak post.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from . import fb_text_post as ft, history_dates, post_schedule

log = logging.getLogger(__name__)

TOPIC_DAYS = 7
SKIPPED_DAYS = 60
DATES_A_WEEK = 1            # the week's best date, on whatever day it falls (coordinator, 2026-12-27)
SCARCE = ("F5", "F2", "F4", "F3", "F1")   # the order a week's slots are given facts in
FALLBACK = "F1"             # what a day carries when its own format finds nothing: it fits every topic


@dataclass
class Episode:
    topic_id: str
    run: dict[str, Any]                      # its newest published run
    runs: list[dict[str, Any]] = field(default_factory=list)
    posted: str = ""


@dataclass
class Told:
    """One text post or photo card made so far, whatever became of it."""
    topic_id: str
    day: date | None
    status: str
    detail: dict[str, Any]


def episodes(db: Any) -> list[Episode]:
    """The published episodes, one a topic, the newest first (a documentary is not one)."""
    with db._conn() as conn:
        rows = conn.execute(
            "SELECT r.run_id, r.topic_id, COALESCE(MIN(p.created_at), r.updated_at) AS posted FROM runs r LEFT JOIN "
            "publications p ON p.run_id = r.run_id AND p.status = 'published' WHERE r.status = 'published' AND "
            "COALESCE(r.content_format, 'reel') = 'reel' GROUP BY r.run_id ORDER BY posted DESC, "
            "r.rowid DESC").fetchall()
    out: dict[str, Episode] = {}
    for r in rows:
        run = db.get_run(r["run_id"])
        if run:
            out.setdefault(r["topic_id"], Episode(r["topic_id"], run, [], r["posted"])).runs.append(run)
    return list(out.values())


def told(db: Any) -> list[Told]:
    with db._conn() as conn:
        rows = conn.execute("SELECT id FROM scheduled_posts WHERE kind IN (?, ?)", ft.FEED_KINDS).fetchall()
    out = []
    for r in rows:
        post = ft.get(db, r["id"], ft.KIND) or ft.get(db, r["id"], ft.PHOTO_LANE.kind)
        if post:
            d = post["detail"]
            out.append(Told(d.get("topic_id") or "", ft._day(d.get("slot") or post.get("due_at")), post["status"], d))
    return out


def _live(t: Told) -> bool:
    return t.status in (*ft.LIVE, ft.DRAFT, "simulated")


def rotation(db: Any, day: date, made: list[Told] | None = None) -> list[Episode]:
    """The episodes that may give `day` its facts, in the order they are asked."""
    made = told(db) if made is None else made
    near = {t.topic_id for t in made if t.day and abs((t.day - day).days) < TOPIC_DAYS}
    counts: dict[str, int] = {}
    last: dict[str, date] = {}
    for t in made:
        if _live(t) and t.day:
            counts[t.topic_id] = counts.get(t.topic_id, 0) + 1
            last[t.topic_id] = max(last.get(t.topic_id, date.min), t.day)
    order = [e for e in episodes(db) if e.topic_id not in near]
    return sorted(order, key=lambda e: (counts.get(e.topic_id, 0), last.get(e.topic_id, date.min)))


def used_ids(episode: Episode, sheet: dict[str, Any], made: list[Told], day: date) -> set[str]:
    """The fact ids of `sheet` this topic has told or you skipped: by its Reels and carousels, and by its earlier text
    posts and photo cards (their facts by their statement, and what their text says in other words)."""
    from .content_ledger import fact_hash
    used = {i for run in episode.runs for i in ft.run_used(run, sheet)}
    mine = [t for t in made if t.topic_id == episode.topic_id]
    skipped = {fact_hash(str(f.get("statement") or "")) for t in mine if t.detail.get("skipped_by") == "operator"
               and t.day and abs((day - t.day).days) < SKIPPED_DAYS for f in (t.detail.get("facts") or [])[:1]}
    said = [str(t.detail.get("text") or "") + " " + str(t.detail.get("overlay") or "") for t in mine if _live(t)]
    held = {fact_hash(str(f.get("statement") or "")) for t in mine if _live(t) for f in t.detail.get("facts") or []}
    for f in sheet.get("facts") or []:
        if fact_hash(str(f.get("statement") or "")) in skipped | held:
            used.add(f.get("id"))
    return used | ft.said_ids(sheet, said)


def sheet_of(topic_id: str) -> dict[str, Any]:
    from . import fact_sheet
    return fact_sheet.used_sheet(topic_id) or {}


def mark_care(db: Any, sel: ft.Selection) -> None:
    """Notes why a post of these facts needs care (the topic's own reasons and what the facts' words say), and whether
    its topic is a sensitive one."""
    from .topic_policy import care_words
    reasons = [str(r) for r in (db.get_topic_by_id(sel.topic_id) or {}).get("sensitivity") or []]
    sel.sensitive = bool(reasons)
    sel.care = list(dict.fromkeys(reasons + care_words(*(str(f.get("statement") or "") for f in sel.facts))))


def beside_sensitive(day: date, made: list[Told]) -> bool:
    """Whether another text post or photo card on a sensitive subject is planned or out too close to `day`: once out it
    would keep this one from posting (topic_policy.spacing_problem reads what is out, not what is planned)."""
    from . import config
    return any(t.detail.get("sensitive") and _live(t) and t.day and abs((t.day - day).days)
               <= config.SENSITIVE_TOPIC_GAP_DAYS for t in made)


def kept_off(db: Any, episode: Episode, slot: datetime, made: list[Told]) -> bool:
    """Whether this episode's topic may not be told at `slot`: it is on hold, or sensitive and too close to another."""
    if db.topic_problem(episode.topic_id, slot, run_id=episode.run["run_id"]):
        return True
    return bool((db.get_topic_by_id(episode.topic_id) or {}).get("sensitivity")) and beside_sensitive(
        slot.astimezone(post_schedule.tz()).date(), made)


def choose(db: Any, slot: datetime, fmt: ft.Format, made: list[Told] | None = None
           ) -> tuple[ft.Selection, dict[str, Any], dict[str, Any]] | None:
    """(the facts, their run, their sheet) of the first episode in the rotation whose sheet has what `fmt` needs, or
    None."""
    day = slot.astimezone(post_schedule.tz()).date()
    made = told(db) if made is None else made
    for e in rotation(db, day, made):
        sheet = sheet_of(e.topic_id)
        if not sheet.get("facts") or kept_off(db, e, slot, made):
            continue
        sel = ft.select(db, e.run, sheet, fmt, used=used_ids(e, sheet, made, day))
        if sel:
            mark_care(db, sel)
            return sel, e.run, sheet
    return None


# ------------------------------------------------------------------ dates
def _date_told(db: Any, entry: dict[str, Any], day: date, made: list[Told]) -> bool:
    """Whether this date was told within two years, or its subject within SUBJECT_DAYS, or an episode on the subject
    goes or went out within EPISODE_DAYS."""
    for t in made:
        if not t.day or not (_live(t) or t.detail.get("skipped_by") == "operator"):
            continue
        gap = abs((day - t.day).days)
        if t.detail.get("run_id") == history_dates.key(entry) and gap < history_dates.AGAIN_AFTER_DAYS:
            return True
        if t.detail.get("subject") and gap < history_dates.SUBJECT_DAYS and history_dates.same_subject(
                entry, t.detail["subject"]):
            return True
    return any(history_dates.same_subject(entry, topic) for topic, at in _episode_days(db)
               if abs((day - at).days) < history_dates.EPISODE_DAYS)


def _episode_days(db: Any) -> list[tuple[str, date]]:
    """(the topic's id and title, the day) of every Reel, carousel, text post and photo card booked or posted."""
    out = []
    for p in db.list_scheduled_posts((*ft.LIVE, ft.DRAFT)):
        day = ft._day(p.get("due_at"))
        topic_id = (p.get("detail") or {}).get("topic_id") or (db.get_run(p["run_id"]) or {}).get("topic_id")
        if day and topic_id and topic_id != history_dates.TOPIC:
            out.append((f"{topic_id} {(db.get_topic_by_id(topic_id) or {}).get('title') or ''}", day))
    return out


def date_for(db: Any, day: date, slot: datetime, made: list[Told], fit: str = "") -> dict[str, Any] | None:
    """The date the calendar offers for `day` (of this `fit` only, when given), or None."""
    for entry in history_dates.on_day(day):
        if fit and entry["fit"] != fit:
            continue
        if _date_told(db, entry, day, made) or (entry["sensitivity"] and (spaced(db, slot) or beside_sensitive(
                day, made))):
            continue
        return entry
    return None


def spaced(db: Any, slot: datetime) -> str:
    """Why a sensitive date may not go out at `slot`: another sensitive topic is too close (topic_policy)."""
    from .topic_policy import spacing_problem
    with db._conn() as conn:
        return spacing_problem(conn, history_dates.TOPIC, slot, sensitive=True)


def date_selection(entry: dict[str, Any]) -> tuple[ft.Selection, dict[str, Any], dict[str, Any]]:
    from .topic_policy import care_words
    sheet = history_dates.sheet(entry)
    run_id = history_dates.key(entry)
    sel = ft.Selection(ft.FORMATS["F5"], run_id, history_dates.TOPIC, sheet["facts"][0], sheet["facts"][1:])
    sel.care = list(dict.fromkeys([*entry["sensitivity"], *care_words(*(f["statement"] for f in sheet["facts"]))]))
    sel.entry, sel.sensitive = entry, bool(entry["sensitivity"])
    run = {"run_id": run_id, "topic_id": history_dates.TOPIC, "script_payload": {
        "title": history_dates.label(run_id), "topic_id": history_dates.TOPIC}}
    return sel, run, sheet


# ------------------------------------------------------------------ a slot, a week
def week_dates(db: Any, days: list[date], made: list[Told]) -> dict[date, dict[str, Any]]:
    """{day: the date told on it} for one week's `days`: a date takes any day's place, DATES_A_WEEK at most with those
    the week already has: the round anniversaries first, then the earliest. A date that only fits the page
    loosely ("other") is told only in a week without any other date, and then one."""
    left = DATES_A_WEEK - sum(t.detail.get("format") == "F5" and t.day in days for t in made if _live(t))
    out: dict[date, dict[str, Any]] = {}
    for fit in history_dates.FITS:
        if fit != "core" and (out or left < DATES_A_WEEK):
            break
        found = []
        for day in days:
            slot = ft.slot_at(day)
            entry = date_for(db, day, slot, made, fit) if slot else None
            if entry:
                found.append((not history_dates.is_round(entry, day), day, entry))
        for _, day, entry in sorted(found, key=lambda f: f[:2]):
            if len(out) < (left if fit == "core" else 1) and not any(
                    history_dates.same_subject(entry, e["subject"]) for e in out.values()):
                out[day] = entry
    return out


Offer = tuple["ft.Selection", dict[str, Any], dict[str, Any], str]


def offer(db: Any, slot: datetime, code: str, made: list[Told], entry: dict[str, Any] | None = None) -> Offer | None:
    """What a slot carries: (facts, run, sheet, a note when it is not the day's own format). `entry`: the date told on
    it (week_dates)."""
    if entry:
        return (*date_selection(entry), "")
    found = choose(db, slot, ft.FORMATS[code], made) if code != "F5" else None
    if found:
        return (*found, "")
    if code == FALLBACK:
        return None
    found = choose(db, slot, ft.FORMATS[FALLBACK], made)
    return (*found, f"{ft.skip_reason(ft.FORMATS[code])}, so this day carries {ft.FORMATS[FALLBACK].name}") \
        if found else None
