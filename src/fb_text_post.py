"""
src/fb_text_post.py
===================
Facebook text posts, from a draft to a post (QF-151; daily since rc100, operator 2026-12-27).

The specs are decisions FB-TEXT-POSTS-SPEC-2026-12-05 and POSTING-STRATEGY-2026-12-05 with the operator's answers of
27 December: a text post or a photo card every day, dates of history, every post keeps its reader to the last line,
a little feeling and humour.

  formats      F1 "The Detail", F2 "Myth vs evidence", F3 "A story with a turn", F4 "Your call", F5 "Today in history"
  slots        the weekdays and formats of your plan (feed_switch.text_days) at FB_TEXT_POST_TIME (POST_TIMEZONE), or
               earlier where the day's photo grid needs it (slot_at). One text post or photo card a day. From Tuesday to
               Thursday (GRID_DAYS) a carousel's photo grid may go to Facebook the same day, GRID_APART from it; on
               other days a Facebook carousel day holds no text post. A date takes any day's place. A daily post gives
               way to every Reel and carousel and moves none
  selection    src/fb_text_supply.py: every published episode's sheet gives facts, the topics in turn; `select` takes
               what a format needs. Never a fact the content ledger has on Facebook
  copy         written by the script engine's writer from those facts only (_write), then held to the format's length
               and structure, the bait check (Facebook), the truth rules (every number whole from a chosen fact with its
               hedge, a disputed fact never stated without it, an open question never called settled), originality, the
               ledger, the two fact checks other copy passes (trace_check.check and evidence_check) and the second
               reader (src/feed_reader.py). At most two lines cite no fact: one of feeling or light humour and the
               closing question. One rewrite for the rules and one for the reader, then the draft is not offered
  review       the week on one screen (src/fb_text_week.py), or a single post's card: its text word for word, each fact
               with its sources, its format and slot. ✅ Approve & post asks once more and books it with a one-use
               confirmation bound to the exact text and slot; ✏️ Edit text takes the next message as the new text
               (checked again); ⏭ Skip sets it aside (↩️ Undo skip brings it back while its slot is ahead)
  booking      the draft is a scheduled_posts row (kind "fb_text", status "draft"); approval moves it to "pending" at
               its slot, recorded in the content ledger as booked; main._post_one_due posts it at its slot, if it still
               is the text and slot you approved
  publish_post MetaPublisher.publish_text: Upload-Post upload_text to the Facebook Page, idempotency key per post and
               revision; a dry-run daemon records the envelope it would send and sends nothing

No AI image ever: a text post carries no image. No hashtags, no link, at most one emoji.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import secrets
import threading
import time as _clock
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from pydantic import BaseModel

from . import config, feed_budget, feed_faults, feed_switch, post_schedule
from .feed_budget import Unfinished

log = logging.getLogger(__name__)

KIND = "fb_text"
PLATFORM = "facebook"
CHANNEL = "upload-post:fb_text"
DRAFT, SKIPPED = "draft", "skipped"          # scheduled_posts statuses of a text post before it is booked
EVERY = ("draft", "skipped", "expired", "pending", "posting", "published", "unknown", "failed", "cancelled",
         "simulated", "blocked")                 # every state such a row can have
EXPIRED = "expired"                          # not approved before its slot
FEED_KINDS = ("fb_text", "fb_photo")         # non-Reel Facebook feed posts held to one a day (carousels by their days)
GALLERY = "fb_gallery"                       # an Instagram carousel's own Facebook post, later (src/fb_gallery.py)
LIVE = ("pending", "posting", "published", "unknown")
GRID_DAYS = ("tue", "wed", "thu")            # a carousel's photo grid may share the Page's day with a text post
GRID_APART = timedelta(hours=4)
EARLIEST, LATEST = time(7), time(21)         # no text post outside these hours of the audience's day
TRIES = 3                                    # a day's drafts, of different topics, before it stays empty
EDIT_OPEN_KEY = "fb_text_edit_open"          # {"post", "rev", "at"}: the post whose new text the next message is
EDIT_OPEN_SECONDS = 600
CONSENT_NS = "fbtext-consent"                # telegram_state namespace: one Approve & post confirmation, used once
CONSENT_SECONDS = 300
FIRST_LINE_MAX = 110                         # spec 4: the first line sits above any plausible fold
FREE_LINES = 2                               # lines that cite no fact: one of feeling, and the closing question
FREE_WORDS = 30
EDIT_MARKER = re.compile(r"\[text post (\d+)@(\d+)\]")   # on the Edit text prompt; the new text replies to it


@dataclass(frozen=True)
class Format:
    code: str
    name: str
    min_words: int
    max_words: int


FORMATS = {"F1": Format("F1", "The Detail", 50, 110), "F2": Format("F2", "Myth vs evidence", 80, 150),
           "F3": Format("F3", "A story with a turn", 100, 180), "F4": Format("F4", "Your call", 60, 120),
           "F5": Format("F5", "Today in history", 60, 140)}
PHOTO = Format("P1", "Photo fact card", 40, 90)   # the photo card's caption (QF-151 P1, src/fb_photo_card.py)
# A fact our Reel told in words the evidence no longer bears out, corrected openly: only where its entry in
# data/feed_facts.json says "correction" (fb_text_supply.correction). No plan can ask for it.
CORRECTION = Format("F6", "A correction", 50, 120)
ALL_FORMATS = {**FORMATS, CORRECTION.code: CORRECTION, PHOTO.code: PHOTO}


@dataclass(frozen=True)
class Lane:
    """A non-Reel Facebook feed post kind reviewed, booked and posted through this module's machinery: the text post
    (here) and the photo fact card (src/fb_photo_card.py). `hooks` names the module giving the kind's own card,
    slot_for, content_sha, plan_for and confirm_body; `cb` the callback prefix of its buttons."""
    kind: str
    cb: str
    item: str
    consent_ns: str
    noun: str
    icon: str
    hooks: str
    actions: tuple[str, ...]


TEXT_LANE = Lane(KIND, "fbt", "fbtext", CONSENT_NS, "text post", "📝", __name__,
                 ("", "ask", "go", "edit", "skip", "undo", "ok", "no"))
PHOTO_LANE = Lane("fb_photo", "fbp", "fbphoto", "fbphoto-consent", "photo card", "🏞", "src.fb_photo_card",
                  ("", "ask", "go", "skip", "undo", "ok", "no"))
LANES = {TEXT_LANE.kind: TEXT_LANE, PHOTO_LANE.kind: PHOTO_LANE}


def lane_of(kind: str) -> Lane:
    return LANES.get(kind, TEXT_LANE)


def _hooks(lane: Lane):
    import importlib
    return importlib.import_module(lane.hooks)


# ------------------------------------------------------------------ slots
def slot_days(db: Any = None) -> dict[str, str]:
    """{weekday ("mon"): format code} of your plan (feed_switch.text_days), without the days outside GRID_DAYS a
    carousel goes to Facebook (post_schedule.carousel_platforms; a day whose carousel posts to Instagram only is free)
    and without an unknown day or format (logged). No day at all while FB_TEXT_POST_TIME cannot be read (logged): a bad
    time never raises in every planning pass."""
    out: dict[str, str] = {}
    if _time() is None:
        log.warning("FB_TEXT_POST_TIME %r is not a time (HH:MM); no Facebook text post is planned.",
                    config.FB_TEXT_POST_TIME)
        return out
    for item in feed_switch.text_days(db):
        day, _, code = item.partition(":")
        day, code = day.strip()[:3], (code.strip().upper() or "F1")
        if day not in post_schedule.WEEKDAYS or code not in FORMATS:
            log.warning("FB_TEXT_POST_DAYS: %r is not a weekday:format (formats %s); it is not used.", item,
                        ", ".join(FORMATS))
            continue
        # the days they have while they are on
        if day not in GRID_DAYS and "facebook" in post_schedule.carousel_platforms(day, True):
            log.warning("FB_TEXT_POST_DAYS: %s is a carousel day on Facebook, which then gets no other post (only from "
                        "Tuesday to Thursday may both go out); no text post is booked on it.", day)
            continue
        out[day] = code
    return out


def _time() -> tuple[int, int] | None:
    found = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(config.FB_TEXT_POST_TIME or ""))
    if not found or int(found[1]) > 23 or int(found[2]) > 59:
        return None
    return int(found[1]), int(found[2])


def slot_on(day: date, db: Any = None) -> datetime | None:
    if post_schedule.WEEKDAYS[day.weekday()] not in slot_days(db):
        return None
    return slot_at(day, db)


def slot_at(day: date, db: Any = None) -> datetime | None:
    """The text post's time on `day`, whatever its weekday (a date takes any day's place): the setting's, or on a day
    whose photo grid goes to Facebook less than GRID_APART from that, the time GRID_APART before the grid (12:00:
    08:00), or after it when that would be before EARLIEST. The grid keeps its slot."""
    at = _time()
    if not at:
        return None
    usual = datetime(day.year, day.month, day.day, *at, tzinfo=post_schedule.tz())
    grid = _grid_at(day, db)
    if grid is None or abs(grid - usual) >= GRID_APART:
        return usual
    before, after = grid - GRID_APART, grid + GRID_APART
    if before.date() == day and before.time() >= EARLIEST:
        return before
    return after if after.date() == day and after.time() <= LATEST else usual


def _grid_at(day: date, db: Any) -> datetime | None:
    """The slot of the carousel that goes to Facebook on `day`, on a day it may share with a text post."""
    name = post_schedule.WEEKDAYS[day.weekday()]
    if name not in GRID_DAYS or "facebook" not in post_schedule.carousel_platforms(name, True):
        return None
    from .cadence import carousel_slots
    return next(iter(carousel_slots(db)(day)), None) if db is not None else post_schedule.carousel_time(day)


def format_for(slot: datetime, db: Any = None) -> Format:
    return FORMATS[slot_days(db)[post_schedule.WEEKDAYS[slot.astimezone(post_schedule.tz()).weekday()]]]


def slots_between(start: datetime, end: datetime, db: Any = None,
                  on: Callable[[date], datetime | None] | None = None) -> list[datetime]:
    """The slots from `start` to `end`: the text post's, or those `on` gives a day (the photo card's)."""
    on = on or (lambda day: slot_on(day, db))
    out, day = [], start.astimezone(post_schedule.tz()).date()
    while True:
        slot = on(day)
        if slot and slot > end:
            break
        if slot and slot >= start:
            out.append(slot)
        if datetime.combine(day, datetime.min.time(), post_schedule.tz()) > end:
            break
        day += timedelta(days=1)
    return out


def _day(iso: Any) -> date | None:
    try:
        moment = post_schedule.booking_time(iso)
    except ValueError:
        return None
    return moment.astimezone(post_schedule.tz()).date() if moment else None


def shares_the_day(day: date, a: datetime | None, b: datetime | None) -> bool:
    """Whether a photo grid (a carousel, a gallery) and a text post or photo card may both go to Facebook on `day`: from
    Tuesday to Thursday, GRID_APART from each other."""
    return bool(post_schedule.WEEKDAYS[day.weekday()] in GRID_DAYS and a and b and abs(a - b) >= GRID_APART)


def _in_feed(p: dict[str, Any]) -> bool:
    """A non-Reel Facebook feed post that has its day. A gallery has it once it goes out: until then it moves out of
    the way of a carousel, a text post or a photo card (fb_gallery.replan)."""
    return p["kind"] in FEED_KINDS or (p["kind"] == GALLERY and p["status"] != "pending")


def feed_day_taken(db: Any, day: date, exclude_id: int | Iterable[int] | None = None, at: datetime | None = None,
                   grid: bool = False, now: datetime | None = None) -> str | None:
    """Why no text post or photo card (`grid`: no photo grid) may go to Facebook on `day` at `at`, or None: another of
    its kind is booked or posted then, or one of the other kind that may not share the day (shares_the_day). A text post
    or photo card gives way to a waiting carousel the plan sends to Facebook then; never the other way round."""
    from .posting_view import carousel_reach
    own = {exclude_id} if isinstance(exclude_id, int) else set(exclude_id or ())
    for p in db.list_scheduled_posts(LIVE):
        if (_in_feed(p) or p["kind"] == "carousel") and p["id"] not in own and _day(p.get("due_at")) == day:
            if p["kind"] == "carousel" and carousel_reach(db, p):
                continue   # it went to Instagram alone
            if (p["kind"] in FEED_KINDS) == grid and shares_the_day(day, at, post_schedule._parse(p.get("due_at"))):
                continue   # words and a grid, far enough from each other
            what = "carousel" if p["kind"] == "carousel" else "Facebook feed post"
            return f"{post_label(db, p)} has a {what} booked or posted that day"
    # a carousel posted that day under an older booking date (a retry) is that day's post too (round 3, R2-6)
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, created_at, response_payload_json FROM publications WHERE channel = ? "
                            "AND status = 'published'", ("upload-post:carousel",)).fetchall()
    for r in rows:
        try:
            platforms = json.loads(r["response_payload_json"] or "{}").get("platforms") or ["facebook"]
        except (ValueError, AttributeError):
            platforms = ["facebook"]
        if "facebook" in platforms and _day(r["created_at"]) == day and (grid or not shares_the_day(
                day, at, post_schedule._parse(r["created_at"]))):
            return f"{db.run_label(r['run_id'])} had a carousel posted that day"
    if not grid:
        for run_id, slot in carousels_ahead(db, now):
            if slot.astimezone(post_schedule.tz()).date() != day or carousel_reach(db, slot=slot):
                continue
            if not shares_the_day(day, at, slot):
                return f"{db.run_label(run_id)} has its carousel's slot that day"
    return None


def carousels_ahead(db: Any, now: datetime | None = None) -> list[tuple[str, datetime]]:
    """(the run, its slot) of each waiting carousel, where the plan puts it when no text post or photo card counts."""
    from .posting_view import carousel_outlook
    runs = {p["id"]: p["run_id"] for p in db.list_scheduled_posts(("waiting",))}
    return [(runs[pid], slot) for pid, slot in carousel_outlook(db, now, feed_rule=False)["plan"].items()
            if pid in runs] if runs else []


def feed_moments(db: Any) -> list[tuple[datetime, dict[str, Any]]]:
    """(when, the post) of each text post, photo card and gallery that went out: what a photo grid keeps off. One that
    only waits for its slot gives way to the grid (feed_day_taken) and moves none."""
    return [(at, p) for p in db.list_scheduled_posts(LIVE) if p["status"] != "pending" and _in_feed(p)
            and (at := post_schedule._parse(p.get("due_at")))]


def grid_kept_off(slot: datetime, moments: Iterable[tuple[datetime, dict[str, Any]]]) -> dict[str, Any] | None:
    """The post that keeps a carousel's photo grid off Facebook at `slot`, or None: a text post or photo card that may
    not share the day, or a gallery (never two grids a day)."""
    day = slot.astimezone(post_schedule.tz()).date()
    return next((p for at, p in moments if at.astimezone(post_schedule.tz()).date() == day
                 and (p["kind"] == GALLERY or not shares_the_day(day, slot, at))), None)


def feed_post_on(db: Any, at: datetime) -> str | None:
    """Why a carousel's Facebook post may not go out at `at` (cand14 review S5), in words, or None."""
    held = grid_kept_off(at, feed_moments(db))
    if held is None:
        return None
    noun = "gallery" if held["kind"] == GALLERY else lane_of(held["kind"]).noun
    return f"{post_label(db, held)} has a {noun} posted that day"


def post_label(db: Any, post: dict[str, Any]) -> str:
    """What a post is about, for the screens: its episode, or its date in history."""
    from . import history_dates
    return history_dates.label(post["run_id"]) or db.run_label(post["run_id"])


# ------------------------------------------------------------------ selection
# A fact that records a belief, a legend or an earlier view the evidence revised: F2's only possible lead (review T1:
# a disputed measurement is not a myth). Topic-agnostic phrasing only.
_REVISION = re.compile(
    r"\b(?:overturn(?:ed|s|ing)?|long(?:-|\s)?(?:held|standing)|previously\s+(?:thought|believed|assumed|considered)"
    r"|(?:once|initially|originally|formerly|first)\s+(?:thought|believed|considered|assumed|identified|interpreted)"
    r"|long\s+(?:thought|believed|assumed)|contrary\s+to|disprov(?:ed|en|es)?|refut(?:ed|es|ation)|debunked"
    r"|fringe|theor(?:y|ies)|assum(?:ed|ption)|misconceptions?|misidentified|mistaken(?:ly)?|revis(?:ed|ion)"
    r"|myths?|mythical|legends?|legendary|folklore|popular(?:ly)?\s+(?:belief|believed|said|thought)"
    r"|traditionally\s+(?:said|believed|held)|(?:is|was|were|are)\s+said\s+to|according\s+to\s+(?:legend|tradition)"
    r"|speculat(?:ed|ion|ions))\b", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "and", "that", "with", "from", "this", "were", "was", "which", "into", "their", "have", "had", "been",
         "its", "for", "are", "about", "than", "they", "them", "over", "more", "some", "when", "where", "there", "also"}
# A source record's title names its publisher before its own words ("<publisher>: <page>", "<publisher> - <page>",
# "<kind of work> (<journal>): <title>"); a label that only says what kind of work it is names no publisher.
_LABEL = re.compile(r"^(?P<label>[^:]{2,80}?)(?::\s|\s[-–—]\s)")
_JOURNAL = re.compile(r"\(([^()]{2,80})\)\s*$")
_WORK_KIND = re.compile(r"\b(?:work|article|paper|chapter|book|thesis|report|preprint|study|journal|dataset)s?\b",
                        re.IGNORECASE)


def _content_words(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if len(w) > 3 and w not in _STOP}


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [x for v in value.values() for x in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [x for v in value for x in _strings(v)]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [f"{value:g}"]
    return []


ON_SCREEN_KEYS = ("stat_cards", "photo_labels", "scale_fact", "timeline", "poll", "picture_lines", "share_line",
                  "hook_sentence", "payoff_sentence", "closing_sentence", "thumbnail", "route", "cross_section")


def run_texts(payload: dict[str, Any]) -> list[str]:
    """What the run's Reel and carousel say: the narration, the captions, the first comment, the slides and
    what its graphics draw on screen (stat cards, photo labels, the scale fact, the timeline, the poll...)."""
    out = [str(payload.get(k) or "") for k in ("narration_script", "caption", "carousel_caption", "first_comment",
                                               "title")]
    out += [" ".join(_strings(payload.get(k))) for k in ON_SCREEN_KEYS if payload.get(k)]
    for c in payload.get("carousel_slides") or []:
        if isinstance(c, dict):
            out.append(f"{c.get('heading') or ''}. {c.get('body') or ''}")
    return [t for t in out if t.strip()]


def run_used(run: dict[str, Any], sheet: dict[str, Any]) -> set[str]:
    """The fact ids the run's Reel and carousel state: from its final fact audit or sentence trace
    (content_ledger.run_facts), else, for a run without them, by word overlap with what it says (a fact two thirds of
    whose content words the run's copy says is counted as used: an over-count, so a spare fact is never one it used)."""
    from .content_ledger import run_facts
    payload = run.get("script_payload") or {}
    stated = {s for kind in run_facts(payload, sheet, run.get("created_at")).values() for s in kind}
    ids = {f.get("id") for f in sheet.get("facts") or [] if str(f.get("statement") or "") in stated}
    return {i for i in ids if i} | said_ids(sheet, run_texts(payload))


def said_ids(sheet: dict[str, Any], texts: Iterable[str]) -> set[str]:
    """The facts two thirds of whose content words `texts` say."""
    heard, ids = _content_words(" ".join(texts)), set()
    for f in sheet.get("facts") or []:
        for said in (f.get("statement"), f.get("hedge")):   # a fact said in its hedge's words is said too (T6)
            mine = _content_words(str(said or ""))
            if f.get("id") and mine and len(mine & heard) >= 2 / 3 * len(mine):
                ids.add(f["id"])
    return ids


def publisher(title: str, url: str = "") -> str:
    """The publisher a source record names (the fact sheet's own record: its title), or "" when it names none. Never a
    name written in code (lander ruling 2026-12-06, qf126) and never an address (corrected ruling: a host is an
    address; spec 4): "<publisher>: <page>" and "<publisher> - <page>" give the publisher, "<kind of work>
    (<journal>): <title>" gives the journal; a label that only says what kind of work it is ("Scholarly work: ..."), a
    title with no label, or anything shaped like an address names none."""
    found = _LABEL.match(str(title or "").strip())
    if not found:
        return ""
    label = found["label"].strip()
    journal = _JOURNAL.search(label)
    name = journal.group(1).strip() if journal else ("" if _WORK_KIND.search(label) else label)
    return "" if not name or _LINK.search(name) or re.search(r"\w\.\w", name) or "/" in name else name


def source_names(fact: dict[str, Any], sheet: dict[str, Any]) -> list[str]:
    """The named sources of a fact's evidence, at most two: each evidence address's publisher from the fact sheet's
    source record for it (`publisher`). A source whose record names no publisher is left out (a fact with none is not
    used); the post names its sources in plain text, never an address (a link would change the post type; spec 4)."""
    titles = {str(s.get("url") or ""): str(s.get("title") or "")
              for s in sheet.get("sources") or [] if isinstance(s, dict)}
    out: list[str] = []
    for e in fact.get("evidence") or []:
        url = str(e.get("url") or "")
        name = publisher(titles.get(url, ""), url)
        if name and name not in out:
            out.append(name)
    return out[:2]


@dataclass
class Selection:
    format: Format
    run_id: str
    topic_id: str
    lead: dict[str, Any]
    support: list[dict[str, Any]] = field(default_factory=list)
    care: list[str] = field(default_factory=list)      # why it needs care: no humour then
    sensitive: bool = False                            # it keeps a clear day from other sensitive subjects
    entry: dict[str, Any] | None = None                # F5: its calendar entry (src/history_dates.py)

    @property
    def facts(self) -> list[dict[str, Any]]:
        return [self.lead, *self.support]

    def sources(self, sheet: dict[str, Any]) -> list[str]:
        out: list[str] = list((self.entry or {}).get("source_names") or [])
        for f in self.facts:
            for name in source_names(f, sheet):
                if name not in out:
                    out.append(name)
        return out[:2]


def well_sourced(fact: dict[str, Any]) -> bool:
    """Whether a fact may lead a post: one tier-1 source or two independent sites carry it (fact_sheet), as each fact of
    a date in history has. What only one page says may give its context."""
    from .fact_sheet import FETCH_WIKIPEDIA_CITED, corroborating_sites, quote_tier
    evidence = [e for e in fact.get("evidence") or [] if e.get("url")]
    return len(corroborating_sites(evidence)) >= 2 or any(
        quote_tier(e) == 1 and e.get("fetch") != FETCH_WIKIPEDIA_CITED for e in evidence)


def is_contested(fact: dict[str, Any]) -> bool:
    """A fact usable as F2's lead: one that records a belief, legend, theory or earlier view the evidence revised. A
    fact that is only disputed (a measurement the sources give differently) is not a myth (review T1)."""
    return bool(_REVISION.search(str(fact.get("statement") or "")))


RELATED_WORDS = 2   # content words an F2 evidence fact shares with its lead, beyond the words every fact shares


def related(lead: dict[str, Any], fact: dict[str, Any], sheet: dict[str, Any], least: int = RELATED_WORDS) -> bool:
    """Whether `fact` is about what `lead` is about: they share `least` content words that are not common to
    most of the sheet's facts (the topic's own name is in every fact and relates nothing)."""
    facts = [f for f in sheet.get("facts") or [] if isinstance(f, dict)]
    counts: dict[str, int] = {}
    for f in facts:
        for w in _content_words(str(f.get("statement") or "")):
            counts[w] = counts.get(w, 0) + 1
    common = {w for w, n in counts.items() if n > max(2, len(facts) // 2)}
    shared = (_content_words(lead["statement"]) & _content_words(fact["statement"])) - common
    return len(shared) >= least


# A fact that says what or where a thing is, who keeps it or which list it is on: true, and never a post's opening.
_FLAT = re.compile(
    r"\b(?:is|are|was|were|sits)\s+(?:\w+\s+){0,2}(?:located|situated|housed|preserved|kept)\b"
    r"|\binscribed\b.{0,80}\blist\b|\bworld\s+heritage\b|\boccurred\s+near\b", re.IGNORECASE)
_PLAIN = re.compile(r"^(?:[^\s,]+\s+){1,8}?(?:is|are|forms?|features?|lies?|sits?|stands?)\s", re.IGNORECASE)
# What makes a fact one to open with: a superlative, an accident, a thing that turned out otherwise
_STRIKING = re.compile(
    r"\b(?:oldest|earliest|largest|biggest|longest|deepest|first|last|only|unlike|still|surviv\w*|single|entire(?:ly)?"
    r"|by\s+hand|by\s+accident|accident\w*|never|without|lost|secret|unknown|unidentified|astonish\w*)\b",
    re.IGNORECASE)
# Something turned: what a story's middle needs. Topic-agnostic phrasing only.
_TURN = re.compile(
    r"\b(?:by\s+accident|accidental(?:ly)?|unexpected(?:ly)?|abandon\w*|destroy\w*|shatter\w*|collaps\w*|ceased"
    r"|disappear\w*|vanish\w*|rediscover\w*|without\s+success|failed|disprov\w*|overturn\w*|mislabel\w*|no\s+longer"
    r"|incinerated|ends\s+in|broke\s+through|threaten\w*|conceal\w*|loot\w*|uncovered|recovered|reconstruct\w*"
    r"|restor(?:ed|ation)|repaired|rebuilt|unfinished|defeated|attempted|flooding|stolen|robbed|forgotten)\b",
    re.IGNORECASE)
# A question the record itself leaves open, on what something was for, what it means or how it was done: people can
# weigh that. A measurement or a date the sources give differently is not one.
_OPEN = re.compile(
    r"\b(?:debate[sd]?|whether(?!\s+or\s+not)|speculat\w*|theor(?:y|ies)|hypothes\w*|interpreted\s+as|unidentified"
    r"|undeciphered|(?:not|never)\s+(?:been\s+)?(?:established|explained|identified|deciphered)|without\s+success"
    r"|may\s+(?:have|derive|date)|might\s+have|possibly|likely|probably|perhaps|suggest(?:s|ed)?|attributed\s+to"
    r"|proposed\s+(?:origin|explanation|reason))\b", re.IGNORECASE)
_ANSWERED = re.compile(r"\bestablished\s+for\s+certain\b|\bproved\b|\bproven\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(?:1[0-9]{3}|20\d\d|\d{1,4}\s*(?:BCE?|AD|CE)|AD\s*\d{1,4})\b|\bcentury\b", re.IGNORECASE)


def is_flat(fact: dict[str, Any]) -> bool:
    said = str(fact.get("statement") or "")
    return bool(_FLAT.search(said) or _PLAIN.match(said) and not (re.search(r"\d", said) or _STRIKING.search(said)))


def is_open(fact: dict[str, Any]) -> bool:
    """A fact usable as F4's lead: it records a question still open that a reader can weigh, never one the evidence
    settled."""
    said = str(fact.get("statement") or "")
    return bool(_OPEN.search(said)) and not (_REFUTED.search(said) or _ANSWERED.search(said))


def _year(fact: dict[str, Any]) -> float:
    """The year a fact is set in, for its place in a story: the first it names (BC below zero), a century as its
    start; one without a time comes first."""
    said = str(fact.get("statement") or "")
    found = re.search(r"\b(\d{1,4})\s*BCE?\b", said)
    if found:
        return -float(found[1])
    found = re.search(r"\bAD\s*(\d{1,4})\b|\b(\d{1,4})\s*(?:AD|CE)\b|\b(1[0-9]{3}|20\d\d)\b", said)
    if found:
        return float(next(g for g in found.groups() if g))
    centuries = _centuries(said)
    return (centuries[0] - 1) * 100.0 if centuries else -99999.0


def _story(fresh: list[dict[str, Any]], sheet: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Three facts of one story: a scene, the turn, what came of it. The turn's fact is undisputed and says that
    something turned, one of the others is about what it is about and the third about one of the two; at least one names
    its time."""
    good = [f for f in fresh if not is_flat(f)]
    for turn in (f for f in good if not f.get("disputed") and _TURN.search(str(f["statement"]))):
        near = sorted((f for f in good if f is not turn and related(turn, f, sheet, 1)),
                      key=lambda f: (not related(turn, f, sheet), bool(f.get("disputed")), good.index(f)))
        if not near:
            continue
        other = next((f for f in [*near[1:], *good] if f is not turn and f is not near[0] and (
            related(turn, f, sheet, 1) or related(near[0], f, sheet, 1))), None)
        if other is None:
            continue
        scene, outcome = sorted((near[0], other), key=_year)
        if well_sourced(scene) and any(_YEAR.search(str(f["statement"])) for f in (scene, turn, outcome)):
            return [scene, turn, outcome]
    return None


def fresh_facts(db: Any, topic_id: str, sheet: dict[str, Any], used: set[str], named: bool = True
                ) -> list[dict[str, Any]]:
    """The sheet's facts a post may still tell: none the content ledger has on Facebook, none of `used`, each with a
    source to name. What `select` chooses from, and what the test drafts count when a day has nothing (`named` False:
    those without a source to name too)."""
    from .content_ledger import unused_facts
    return [f for f in unused_facts(db, topic_id, PLATFORM, sheet=sheet, include_disputed=True)
            if f.get("id") not in used and (not named or source_names(f, sheet))]


def select(db: Any, run: dict[str, Any], sheet: dict[str, Any], fmt: Format, used: set[str] | None = None
           ) -> Selection | None:
    """The facts a text post of `fmt` states, or None when the sheet has none that fit. `used`: the facts that were told
    already (fb_text_supply.used_ids; without it those the run's own Reel and carousel state). Sheet order decides:
    deterministic, topic-agnostic."""
    topic_id = run.get("topic_id") or (run.get("script_payload") or {}).get("topic_id") or ""
    fresh = fresh_facts(db, topic_id, sheet, run_used(run, sheet) if used is None else used)
    spare = [f for f in fresh if not f.get("disputed")]

    def made(lead: dict[str, Any], support: list[dict[str, Any]]) -> Selection:
        return Selection(fmt, run["run_id"], topic_id, lead, support)
    if fmt.code == "F1":
        leads = [f for f in spare if not is_flat(f) and well_sourced(f)]
        if not leads:
            return None
        lead = min(leads, key=lambda f: (
            is_contested(f) or is_open(f), not _STRIKING.search(str(f["statement"]))))   # F2 and F4 live on the others
        # its context: what is about the same thing, and first a fact that could not open a post of its own (where the
        # thing is, or a figure said with its hedge)
        rest = sorted((f for f in fresh if f is not lead and not is_contested(f) and not is_open(f)), key=lambda f: (
            not related(lead, f, sheet), not (is_flat(f) or f.get("disputed"))))
        return made(lead, rest[:1])
    if fmt.code == "F3":
        story = _story(fresh, sheet)
        return made(story[0], story[1:]) if story else None
    if fmt.code == "F4":
        for lead in sorted((f for f in fresh if is_open(f) and well_sourced(f)), key=lambda f: not re.search(
                r"\bdebate|\bwhether\b", str(f["statement"]))):
            evidence = [f for f in spare if f is not lead and not is_flat(f) and related(lead, f, sheet, 1)]
            if evidence:
                return made(lead, evidence[:2])
        return None
    for lead in (f for f in fresh if is_contested(f) and well_sourced(f)):
        evidence = [f for f in spare if f is not lead and not is_contested(f) and related(lead, f, sheet)][:2]
        if evidence:
            return made(lead, evidence)
    return None


_NEEDS = {
    "F1": "no episode has a spare verified fact not yet told on Facebook",
    "F2": "no episode has a belief, legend or revised view with its evidence, not yet told on Facebook",
    "F3": "no episode has three spare facts that make one story with a turn",
    "F4": "no episode has an open question with evidence a reader can weigh",
    "F5": "the calendar has no checked date for this day",
}


def skip_reason(fmt: Format) -> str:
    return _NEEDS[fmt.code]


# ------------------------------------------------------------------ the copy
class _Sentence(BaseModel):
    text: str
    fact_ids: list[str] = []


class _Paragraph(BaseModel):
    sentences: list[_Sentence]


class TextPostDraft(BaseModel):
    paragraphs: list[_Paragraph]


def _examples() -> tuple[str, ...]:
    """The posts the operator approved in tone (data/feed_examples.json): they show the writer style, never facts."""
    try:
        return tuple(json.loads((config.DATA_DIR / "feed_examples.json").read_text(encoding="utf-8"))["examples"])
    except (OSError, ValueError, KeyError) as e:   # read at import: the screens must open without them
        log.error("data/feed_examples.json cannot be read (%s): the writer gets no example.", e)
        return ()


EXAMPLES = _examples()
EXAMPLE_SHARE = 0.25     # of a draft's three-word runs an example may have: more is a copy

WRITER_SYSTEM = """You write one Facebook post for a history page. You love these stories and tell them to a friend:
warm, plain, human US English. Never an encyclopedia, never a school essay ("This remarkable structure...", "It is
believed that..."), never a slogan.

HOW IT READS
- Line 1 stands alone, at most 110 characters: a concrete, true, surprising thing from the facts that leaves one honest
  question open in the reader's mind. The post then answers it, or says plainly that nobody knows.
- Every line after it gives something new. Short sentences. Build up: the last fact is the best one.
- After the last fact, one line of feeling or light humour that states nothing: what it is like to picture this, a smile
  at a very human detail. It holds no fact, name, number, date or cause.
- The last line is one genuine question that people really answer differently, from their own judgement. Never one with
  a known answer, never a quiz, never "What do you think?".
- Short paragraphs with an empty line between them. At most one emoji, better none.

WHAT IS TRUE
- Every sentence states only what its cited facts state, and lists their ids. Copy every number whole, in its unit, with
  its hedge. A fact marked DISPUTED is said only with its hedge. Never add a cause, a name, a date, a number or a "so"
  the facts do not give, and never make a fact bigger, surer or more precise than it is. Add no colour of your own: no
  hurry, mood, gesture or thought, no place somebody stood, no likeness to a thing at home ("in a hurry", "where they
  stood", "like the one on your table"). "Most of" stays "most of".
- A legend, a belief or a theory is told as one in the very sentence that tells it ("Legend says ..."), wherever it
  stands in the post.
- At most two lines cite no fact: the line of feeling, and the question.
- Hold nothing back: whatever you tease, you tell. Never write "you won't believe", "wait for it", "read to the end".
- Never ask readers to comment, like, react, share, tag, follow or vote, and never write "let us know" or "in the
  comments". No hashtags, no links, no words in capitals, at most one exclamation mark.
- Never reuse a sentence of the video's script.
- When the post NEEDS CARE there is no line of feeling or humour at all: every sentence but the question cites a fact,
  and the question is plain and respectful. Never joke about deaths, disasters, war, illness, sacrifice, human remains,
  a faith or a people.
- Do not write a source line: it is added after your text.

Two posts in the right tone. They show STYLE only: never copy their words, their jokes or their facts.

<example>
""" + "\n</example>\n\n<example>\n".join(EXAMPLES) + "\n</example>"

FORMAT_BRIEFS = {
    "F1": ("\"The Detail\", {lo}-{hi} words: one small true thing and why it stays with you. Line 1 comes from the "
           "LEAD fact; the CONTEXT fact places it. Say why it matters only if a fact does."),
    "F2": ("\"Myth vs evidence\", {lo}-{hi} words: line 1 itself says that it is a legend, a belief or an earlier "
           "view (\"Legend says ...\", \"... was once thought ...\"); it says the belief, theory or earlier view the "
           "LEAD fact records, as a belief, never as fact, and claims no popular story the LEAD does not record; then "
           "what the sources show, from the EVIDENCE facts only, without saying they contradict what the facts do not "
           "say they contradict. Never call an open question settled, proven or solved yourself."),
    "F3": ("\"A story with a turn\", {lo}-{hi} words: a scene, then the moment it changes (the TURN fact), then what "
           "came of it. Tell the three facts in the order they happened, one small step a sentence, so that the turn "
           "is felt. Say nothing that links them if the facts do not. Invent no feelings, weather, words or thoughts "
           "for the people in it."),
    "F4": ("\"Your call\", {lo}-{hi} words: a real question the record leaves open. Say what is open (LEAD) and give "
           "each side its evidence (EVIDENCE), fairly. Say plainly that it is not settled; never pretend to have the "
           "answer. The last line puts the choice to the reader: a real question between the sides."),
    "F5": ("\"Today in history\", {lo}-{hi} words: line 1 is the EVENT with its year (\"On this day in <year>\", or "
           "the date and the year); then the SUPPORT facts; then the LAST fact, the best one."),
    "P1": ("A photo card's caption, {lo}-{hi} words: line 1 begins with the surprise of the LEAD fact itself, the "
           "unexpected thing first and never the place, the date or the name; in words of its own, never the "
           "card's overlay line again; then the CONTEXT fact. Say why it matters only if a fact does."),
}
FORMAT_BRIEFS["F6"] = (
    "\"A correction\", {lo}-{hi} words: we told this fact wrongly, or it is out of date, and say so openly and calmly. "
    "Line 1 says what we said (\"We said ...\", the OLD fact); then what is known now (the NEW fact) and since when, "
    "if it says so. No excuse, no drama, no praise of ourselves.")
ROLES = {"F6": ("NEW", "OLD"), "F2": ("LEAD", "EVIDENCE"), "F3": ("STORY", "TURN", "STORY"), "F4": ("LEAD", "EVIDENCE")}
CALENDAR_WORDS = {"julian": "by the calendar of the time", "julian-converted": "by today's calendar"}


def _roles(sel: Selection) -> list[str]:
    n = len(sel.facts)
    if sel.format.code == "F5":
        return ["EVENT", *["SUPPORT"] * (n - 2), "LAST"][:n]
    named = ROLES.get(sel.format.code, ("LEAD", "CONTEXT"))
    return [named[min(i, len(named) - 1)] for i in range(n)]


def _fact_lines(sel: Selection) -> str:
    lines = []
    for role, f in zip(_roles(sel), sel.facts, strict=True):
        hedge = f" DISPUTED: say it only as \"{f.get('hedge')}\"" if f.get("disputed") and f.get("hedge") else (
            " DISPUTED" if f.get("disputed") else "")
        lines.append(f"- [{f['id']}] {role}: {f['statement']}{hedge}")
    return "\n".join(lines)


def _prompt(sel: Selection, title: str, problems: list[str] | None = None) -> str:
    brief = FORMAT_BRIEFS[sel.format.code].format(lo=sel.format.min_words, hi=sel.format.max_words)
    out = f"Subject: {title}\nFormat: {brief}\n\n<verified_facts>\n{_fact_lines(sel)}\n</verified_facts>"
    if sel.care:
        out += (f"\n\nTHIS POST NEEDS CARE ({'; '.join(sel.care)}): plain and respectful, no humour, and no line "
                "without a fact but the question.")
    old = CALENDAR_WORDS.get((sel.entry or {}).get("calendar") or "")
    if old:
        out += f"\n\nThe day is one of an old calendar: write \"{old}\" beside it."
    rules = [*((sel.entry or {}).get("wording") or []), *(
        f"Write \"{x}\", word for word." for x in (sel.entry or {}).get("must_say") or [])]
    if rules:
        out += "\n\nHOW IT MUST BE WORDED:\n- " + "\n- ".join(rules)
    if problems:
        out += ("\n\nYour last draft was refused for these reasons; write it again without them:\n- "
                + "\n- ".join(problems))
    return out


def _write(system: str, prompt: str, schema: type[BaseModel] = TextPostDraft, label: str = "fb_text_post") -> Any:
    """The writer: the script engine's (the free writer under SCRIPT_ENGINE=free, else Claude), labelled in usage."""
    from .llm import task
    from .script_engine import _structured
    with task(label):
        return _structured(system, prompt, schema, effort="low", max_tokens=2000)


def assemble(draft: TextPostDraft) -> tuple[str, list[dict[str, Any]]]:
    """(the body as posted, without its source line; the sentence trace)."""
    paragraphs, trace = [], []
    for p in draft.paragraphs:
        sentences = [" ".join(s.text.split()) for s in p.sentences if s.text.strip()]
        if sentences:
            paragraphs.append(" ".join(sentences))
        for s in p.sentences:
            if s.text.strip():
                text = " ".join(s.text.split())
                trace.append({"sentence": text, "fact_ids": list(s.fact_ids),
                              "trace_type": "domain_fact" if s.fact_ids else "rhetorical_framing"})
    return "\n\n".join(paragraphs), trace


def source_line(names: Iterable[str]) -> str:
    return "Source: " + "; ".join(names)


def full_text(body: str, sources: list[str]) -> str:
    return f"{body.strip()}\n\n{source_line(sources)}" if sources else body.strip()


def body_of(text: str) -> str:
    """The post's text without its source line (the last line, when it is one)."""
    lines = text.rstrip().split("\n")
    if lines and lines[-1].startswith("Source: "):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def words(text: str) -> int:
    return len(re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", text))


# A sentence ends at . ! ? (not a decimal point: "23.5 by 16.2" is one sentence; review T6)
_SENTENCE = re.compile(r"(?:[^.!?]|\.(?=\d))+(?:[.!?]+[\"'”’)]*|$)")
# What makes a disputed fact's sentence hedged (review T2): that fact's own hedge words, or a real dispute marker. A
# plain approximator ("about", "approximately", "up to") is not a hedge: many disputed statements already carry one.
DISPUTE_MARKERS = re.compile(
    r"\b(?:by\s+one\s+(?:estimate|account|count|measure)|by\s+some\s+(?:estimates|accounts)|according\s+to"
    r"|some\s+(?:sources|accounts|estimates|scholars|researchers|historians)|other\s+(?:sources|accounts|estimates)"
    r"|sources\s+(?:differ|vary|disagree)|estimates\s+(?:differ|vary|range)|accounts\s+(?:differ|vary)"
    r"|estimated|disputed|debate[sd]?|contested|uncertain|unclear|not\s+(?:known|certain|agreed|settled)|unsettled"
    r"|unknown|no\s*(?:one|body)\s+knows"
    r"|(?:is|are|was|were)\s+(?:thought|believed|said|reported|claimed)|reportedly|propos(?:ed|al|als|e)"
    r"|range[sd]?\s+from|ranging\s+from|var(?:y|ies|ied)|though\s+other|while\s+other)\b", re.IGNORECASE)
APPROXIMATORS = {"about", "around", "approximately", "roughly", "nearly", "almost", "some", "over", "more", "less",
                 "least", "than", "under", "upto", "between", "estimate", "estimated", "fact", "facts"}
SETTLED = re.compile(
    r"\b(?:prov(?:ed|en|es)|proof|settled|settles|definitive(?:ly)?|conclusive(?:ly)?|debunk(?:ed|s)?|solved"
    r"|once\s+and\s+for\s+all|beyond\s+(?:doubt|question)|no\s+doubt|certainly|undeniabl[ey]|myth\s+busted"
    r"|the\s+truth\s+is|in\s+fact,?\s+it\s+was|we\s+(?:now\s+)?know|now\s+we\s+know|case\s+closed|established"
    r"|cracked|confirmed|it\s+is\s+clear|it'?s\s+clear|clearly|the\s+answer\s+is|finally\s+(?:explained|answered)"
    r"|refut(?:ed|es)|no\s+longer\s+a\s+mystery|mystery\s+(?:is\s+)?(?:over|solved))\b", re.IGNORECASE)
# "It is not settled", "nobody has proven it": the opposite of calling it so
_NOT_SO = re.compile(r"\b(?:not|never|no\s*(?:one|body)|yet\s+to\s+be|\w+n['’]t)\b(?:\s+\w+){0,3}\s+(?:settled|proven"
                     r"|proved|solved|established|confirmed|cracked|known?)\b", re.IGNORECASE)


def calls_settled(sentence: str) -> bool:
    return bool(SETTLED.search(_NOT_SO.sub(" ", sentence)))


_EMOJI = re.compile("[☀-➿\U0001F300-\U0001FAFF]")
_LINK = re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(?:com|org|net|gov|edu|io|co)\b", re.IGNORECASE)


def _norm(text: str) -> str:
    return " ".join(_WORD.findall((text or "").lower()))


def hedge_words(fact: dict[str, Any]) -> set[str]:
    """A disputed fact's own hedge, as content words its statement does not have (approximators left out)."""
    return _content_words(fact.get("hedge") or "") - _content_words(fact.get("statement") or "") - APPROXIMATORS


def states(sentence: str, fact: dict[str, Any], sel: Selection) -> bool:
    """Whether `sentence` states `fact` whatever it cites: two of the fact's own content words (none of the other chosen
    facts has them), or a number only this fact gives."""
    from . import fact_sheet
    others = [f for f in sel.facts if f is not fact]
    theirs = {w for f in others for w in _content_words(f"{f['statement']} {f.get('hedge') or ''}")}
    own = _content_words(fact["statement"]) - theirs
    numbers = set(fact_sheet.numbers_in(fact["statement"])) - {
        n for f in others for n in fact_sheet.numbers_in(f"{f['statement']} {f.get('hedge') or ''}")}
    return len(own & _content_words(sentence)) >= 2 or bool(numbers & set(fact_sheet.numbers_in(sentence)))


HEDGE_PHRASE = 2   # of the fact's own hedge words, in the governing clause: one stray word is not its hedge
LEAD_WORDS = 4     # a leading hedge clause is just its marker ("By one estimate", "According to some sources")
# Where a sentence's clauses meet. A contrast joiner ("though", "while"...) attaches a hedge to the clause before it;
# ", and", "but", ";", ":" and a dash start a claim of their own, so a hedge before them never reaches past them
# (rounds 3 and 4, R2-2). ", and" is matched before the bare comma.
_CLAUSE_JOIN = re.compile(r"\s*(,\s*and\b|,|;|:|—|–|\bbut\b|\bthough\b|\balthough\b|\bwhile\b|\bwhereas\b)\s*",
                          re.IGNORECASE)
_CONTRAST = ("though", "although", "while", "whereas")


def _clauses(sentence: str) -> list[tuple[str, str]]:
    """[(the joiner before it, "" for the first, ", and" read as "and"; the clause)] of a sentence."""
    parts = _CLAUSE_JOIN.split(sentence)
    out = [("", parts[0])]
    for i in range(1, len(parts) - 1, 2):
        joiner = parts[i].lower()
        out.append(("and" if joiner.startswith(",") and joiner.endswith("and") else joiner, parts[i + 1]))
    return [(j, c) for j, c in out if c.strip() or j]


def _hedges(clause: str, fact: dict[str, Any]) -> bool:
    return bool(DISPUTE_MARKERS.search(clause)) or len(hedge_words(fact) & _content_words(clause)) >= HEDGE_PHRASE


def _says(clause: str, fact: dict[str, Any]) -> bool:
    from . import fact_sheet
    own = _content_words(fact["statement"])
    numbers = set(fact_sheet.numbers_in(fact["statement"]))
    return len(own & _content_words(clause)) >= 2 or bool(numbers & set(fact_sheet.numbers_in(clause)))


def _lead(clause: str, fact: dict[str, Any]) -> bool:
    """A leading hedge clause: the marker alone (at most LEAD_WORDS words, starting with it, no claim of its own)."""
    text = clause.strip()
    return words(text) <= LEAD_WORDS and not _says(text, fact) and bool(DISPUTE_MARKERS.match(text))


def hedged(sentence: str, fact: dict[str, Any]) -> bool:
    """Whether `sentence` says the disputed `fact` with its hedge (review T2, rounds 3 and 4): a dispute marker or the
    fact's own hedge phrase (HEDGE_PHRASE of its hedge words) that governs each clause stating it:
    - in that clause, or in a comma-joined clause of the same claim before it ("By one estimate X is 9 m, comprising
      18 rooms": the comprising clause continues the hedged claim);
    - in a leading clause that is just the marker ("By one estimate, <claim>": _lead);
    - in a contrast clause right after it ("<claim>, though satellite observations describe ...").
    A clause that states something else ("Much here is unknown, <bare claim>"), ", and", "but", ";", ":" or a dash
    ("<hedged claim>, and <bare claim>") ends a hedge's reach. A sentence none of whose clauses says the fact in its
    words (it cites the fact) is read whole."""
    clauses = _clauses(sentence)
    claims = {i for i, (_, c) in enumerate(clauses) if _says(c, fact)}
    if not claims:
        return _hedges(sentence, fact)
    scope = False
    for i, (joiner, clause) in enumerate(clauses):
        if joiner not in ("", ","):
            scope = False   # ", and", "but", ";", ":", a dash or a contrast clause: a new claim
        if _lead(clause, fact):
            scope = True    # covers the claim that follows it
            continue
        after = i + 1 < len(clauses) and clauses[i + 1][0] in _CONTRAST and _hedges(clauses[i + 1][1], fact)
        if i in claims:
            covered = scope or _hedges(clause, fact) or after
            if not covered:
                return False
            scope = True    # its comma-joined continuation is the same, hedged claim
        else:
            scope = False   # a clause of its own ("Much here is unknown"): a hedge in it reaches no claim
    return True


# Said only of a lead the evidence refuted or revised: never an open question (F4).
_REFUTED = re.compile(r"\b(?:refut(?:ed|es|ation)|disprov(?:ed|en|es)?|overturn(?:ed|s|ing)?|debunked|revis(?:ed|ion)"
                      r"|misidentified|mistaken(?:ly)?|mislabell?ed|(?:initially|once|originally|formerly|previously"
                      r"|long)\s+(?:thought|believed|considered|assumed|identified|interpreted))\b", re.IGNORECASE)
QUESTION_WORDS = 24
_CAUSE = re.compile(r"\b(?:because|since\s+then|therefore|thus|hence|caused?|causing|due\s+to|led\s+to|thanks\s+to"
                    r"|resulted?\s+in|as\s+a\s+result|that(?:\s+is|['’]s)\s+why)\b", re.IGNORECASE)
_WHY = re.compile(r"^\W*why\s+(?:did|do|does|was|were|is|are|had|has|have)\b", re.IGNORECASE)   # takes a claim as given


def _capitals(sentence: str) -> list[str]:
    tokens = re.findall(r"[^\W\d_]+", re.sub(r"['’]\w+", "", sentence))
    return [t for t in tokens[1:] if t[0].isupper() and t != "I"]


class BotFault(RuntimeError):
    """A check of the bot's own could not run: no model's silence, and no fault of the text."""


def why_not_written(error: BaseException) -> str:
    """Why a draft was not finished, for the week's screen: a model that did not answer, or the bot itself."""
    from .fb_photo_card import VisionUnavailable
    from .feed_reader import ReaderUnavailable
    from .gemini import GeminiError
    from .groq import GroqError
    from .llm import LLMError
    cause = error.__cause__ if isinstance(error, Unfinished) and error.__cause__ else error
    away = (LLMError, GeminiError, GroqError, ReaderUnavailable, VisionUnavailable, CheckUnavailable, OSError)
    return NOT_YET if isinstance(cause, away) else BROKEN


def _strangers(sentence: str, known: str) -> list[str]:
    """The names in a line that the facts (`known`) do not have. Its first word has a capital anyway, so the tagger says
    whether it names someone ("Pliny would have loved it", "Vikings knew the feeling")."""
    from .narrative_payoff import names_first
    try:
        opens = names_first(sentence)
    except Exception as e:
        raise BotFault(f"the check for names could not run ({type(e).__name__}: {e})") from e
    have = {t.lower() for t in re.findall(r"[^\W\d_]+", known)}
    first = next(iter(re.findall(r"[^\W\d_]+", re.sub(r"['’]\w+", "", sentence))), "")
    return [t for t in [*([first] if first and opens else []), *_capitals(sentence)]
            if t.lower() not in have]


def _known(sel: Selection | None) -> str:
    return " ".join(f"{f['statement']} {f.get('hedge') or ''}" for f in sel.facts) if sel else ""


def _claims(sentence: str) -> str:
    """The number or date in a line that cites no fact, said as a problem, or ""."""
    from . import figures
    small = [m for m in _SMALL_COUNT.finditer(sentence) if m[2].lower() not in _NOT_NOUNS]
    return "it has a number or date" if re.search(r"\d", sentence) or figures.parse(sentence) or _spelled(
        sentence) or small else ""


def free_line_problem(sentence: str, sel: Selection | None = None) -> str:
    """Why a statement that cites no fact cannot be the line of feeling, or "" (operator, 2026-12-27: it states no fact,
    name the facts of `sel` do not have, number, date or cause; the second reader confirms it: src/feed_reader.py)."""
    if words(sentence) > FREE_WORDS:
        return f"it is over {FREE_WORDS} words"
    if found := _CAUSE.search(sentence):
        return f"it gives a cause ({found[0]})"
    if calls_settled(sentence):
        return "it calls something settled"
    names = _strangers(sentence, _known(sel))
    return _claims(sentence) or (f"it has a name the facts do not have ({names[0]})" if names else "")


def question_problem(sentence: str, sel: Selection) -> str:
    """Why the question cannot stand, or "": it asks and claims nothing (no number, no name the facts do not have, no
    "why did ..." that takes something as given)."""
    if words(sentence) > QUESTION_WORDS:
        return f"over {QUESTION_WORDS} words"
    if _WHY.search(sentence):
        return "it takes something as given (why did ...)"
    names = _strangers(sentence, _known(sel))
    return _claims(sentence) or (f"it has a name the facts do not have ({names[0]})" if names else "")


_SMALL = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}
_SMALL_COUNT = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten)\s+([a-z]+)\b", re.IGNORECASE)
_NOT_NOUNS = {"of", "or", "and", "to", "in", "on", "at", "by", "for", "times", "more", "less", "than", "the", "a",
              "is", "was", "were", "are", "who", "which", "that", "had", "have", "did", "could", "would", "will",
              "may", "might", "each", "apart", "together", "ago", "later", "earlier"}
_CENTURY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\s+century\b|\b([a-z]+(?:-[a-z]+)?)\s+century\b", re.IGNORECASE)


def _spelled(text: str) -> list[float]:
    """Numbers written in words above ten (small counts like "one" or "two" read as prose), and centuries."""
    from .script_engine import spelled_numbers
    return [n for n in spelled_numbers(text) if n > 10] + [float(c) for c in _centuries(text)]


def _centuries(text: str) -> list[int]:
    from .script_engine import spelled_numbers
    out = []
    for m in _CENTURY.finditer(text or ""):
        if m[1]:
            out.append(int(m[1]))
        else:
            got = spelled_numbers(m[2].replace("-", " "))
            if got:
                out.append(int(sum(got)) if len(got) > 1 else int(got[0]))
    return out


def copy_problems(body: str, trace: list[dict[str, Any]] | None, sel: Selection, sheet: dict[str, Any],
                  run_payload: dict[str, Any]) -> list[str]:
    """The format, bait, truth and originality rules a post's body is held to. `trace`: the writer's sentence trace
    (None for an operator's edit: the fact checks judge it whole, and its shape is the operator's)."""
    from . import bait_check, fact_sheet, figures
    from .figure_gate import figure_faults
    fmt, problems = sel.format, []
    n = words(body)
    if not fmt.min_words <= n <= fmt.max_words:
        problems.append(f"{n} words; {fmt.code} \"{fmt.name}\" runs {fmt.min_words}-{fmt.max_words}")
    first = body.strip().split("\n", 1)[0]
    lead = _SENTENCE.match(first)
    first_sentence = (lead.group(0) if lead else first).strip()
    if len(first_sentence) > FIRST_LINE_MAX:
        problems.append(f"the first line is {len(first_sentence)} characters; at most {FIRST_LINE_MAX} sit above "
                        "the fold")
    if "#" in body:
        problems.append("a hashtag (text posts carry none)")
    if _LINK.search(body):
        problems.append("a link or web address (sources are named in plain text)")
    if len(_EMOJI.findall(body)) > 1:
        problems.append("more than one emoji")
    if body.count("!") > 1:
        problems.append("more than one exclamation mark")
    if body.count("?") > 1:
        problems.append("more than one question (one genuine question at most)")
    bait = bait_check.bait_phrases(body, platform=PLATFORM)
    if bait:
        problems.append("engagement bait or clickbait: " + ", ".join(bait))
    chosen = {f["id"]: f for f in sel.facts}
    signed_text = " ".join(f"{f['statement']} {f.get('hedge') or ''}" for f in sel.facts)
    supported = fact_sheet.numbers_in(signed_text) + _spelled(signed_text)
    for number in fact_sheet.numbers_in(body):
        if not fact_sheet._number_supported(number, supported):
            problems.append(f"{number:g} is not in the chosen facts")
    from .script_engine import spelled_numbers
    for number in (n for n in spelled_numbers(body) if n > 10):   # numbers in words (review T4)
        if not fact_sheet._number_supported(number, supported):
            problems.append(f"{number:g} (in words) is not in the chosen facts")
    small = supported + [float(n) for n in spelled_numbers(signed_text)]
    for m in _SMALL_COUNT.finditer(body):   # "three workers": a count, held like a figure (round 3, R2-5)
        value = float(_SMALL[m[1].lower()])
        if m[2].lower() not in _NOT_NOUNS and not m[2].lower().endswith("ly") and not any(
                abs(value - n) < 1e-9 for n in small):
            problems.append(f"\"{m[0]}\": {value:g} is not in the chosen facts")
    years = [y for y in fact_sheet.numbers_in(signed_text) if 100 <= y <= 2100]
    for century in _centuries(body):
        if century not in _centuries(signed_text) and not any(int((y - 1) // 100) + 1 == century for y in years):
            problems.append(f"the {century}th century is not in the chosen facts")
    signed = [g for f in sel.facts for t in (f["statement"], f.get("hedge") or "") for g in figures.parse(t) if t]
    problems += [f"figure: {x}" for x in figure_faults(body, signed)]
    disputed = [f for f in sel.facts if f.get("disputed")]
    for sentence in (s.group(0).strip() for s in _SENTENCE.finditer(body.replace("\n", " "))):
        if not sentence:
            continue
        said = [f for f in disputed if states(sentence, f, sel)]
        for f in said:
            if not hedged(sentence, f):
                problems.append(f"\"{sentence}\" states disputed {f['id']} without its hedge")
        if (fmt.code in ("F2", "F4") or said) and calls_settled(sentence):
            problems.append(f"\"{sentence}\" calls a contested question settled")
    if fmt.code == "F2" and not _TOLD_AS_BELIEF.search(first_sentence):
        problems.append("line 1 must say that this is a legend, a belief or an earlier view, never state it as fact")
    cites = [(t["sentence"], set(t.get("fact_ids") or [])) for t in trace or []]
    problems += unmarked_beliefs(cites if trace is not None else [
        (s.group(0).strip(), set()) for s in _SENTENCE.finditer(body.replace("\n", " "))], sel)
    if (fmt is CORRECTION) != bool(_WE_SAID.search(body)):
        problems.append("a correction must say openly what we said (\"We said ...\")" if fmt is CORRECTION else
                        "it says that we said something: only a correction does")
    if fmt.code == "F4" and not (DISPUTE_MARKERS.search(body) or _NOT_SETTLED.search(body)):
        problems.append("it does not say that the question is still open")
    if sel.entry:
        problems += date_problems(body, sel.entry)
        cited = {i for t in trace for i in t.get("fact_ids") or []} if trace is not None else said_ids(
            {"facts": sel.facts}, [body])
        problems += [f"it leaves out {i}, which this date's post must tell: {chosen[i]['statement']}"
                     for i in sel.entry.get("must") or [] if i in chosen and i not in cited]
    from .content_ledger import caption_similarity, normalize_caption
    if any(caption_similarity(normalize_caption(body), normalize_caption(x)) > EXAMPLE_SHARE for x in EXAMPLES):
        problems.append("it copies the example posts: they show the tone only")
    if trace is not None:
        free = [t["sentence"] for t in trace if not t.get("fact_ids")]
        if sel.care and any(not x.endswith("?") for x in free):
            problems.append(f"it needs care ({'; '.join(sel.care)}): only the question may cite no fact")
        if len(free) > FREE_LINES or sum(not x.endswith("?") for x in free) > 1:
            problems.append(f"{len(free)} lines cite no fact; at most one line of feeling and the question may")
        if len(first) > FIRST_LINE_MAX:
            problems.append(f"line 1 must stand alone, in at most {FIRST_LINE_MAX} characters")
        if not body.rstrip().endswith("?"):
            problems.append("it does not end with a question")
        if trace and not trace[0].get("fact_ids"):
            problems.append("line 1 cites no fact")
        for t in trace:
            ids = set(t.get("fact_ids") or [])
            if not ids and not t["sentence"].endswith("?") and (why := free_line_problem(
                    t["sentence"], sel)):
                problems.append(f"\"{t['sentence']}\" cites no fact, and {why}")
            elif ids - set(chosen):
                problems.append(f"\"{t['sentence']}\" cites {', '.join(sorted(ids - set(chosen)))}, not a chosen fact")
            for fid in ids & set(chosen):
                f = chosen[fid]
                if f.get("disputed") and not hedged(t["sentence"], f):
                    problems.append(f"\"{t['sentence']}\" states disputed {fid} without its hedge")
    for sentence in (s.group(0).strip() for s in _SENTENCE.finditer(body.replace("\n", " "))):
        if sentence.endswith("?") and question_problem(sentence, sel):   # cited or not, a question asks, never claims
            problems.append(f"\"{sentence}\" cannot be the question ({question_problem(sentence, sel)})")
    reused = {_norm(s.group(0)) for t in run_texts(run_payload) for s in _SENTENCE.finditer(t.replace("\n", " "))}
    reused = {s for s in reused if len(s.split()) >= 6}
    for sentence in (s.group(0) for s in _SENTENCE.finditer(body.replace("\n", " "))):
        if _norm(sentence) in reused:
            problems.append(f"\"{sentence.strip()}\" repeats the run's own copy word for word")
    return list(dict.fromkeys(problems))


# What tells the reader that a statement is a story or a view, not a fact: a word that means only that ("legend",
# "theory"), or an everyday one ("idea", "story", "claim", "thought") where it can mean nothing else.
_TOLD_AS_BELIEF = re.compile(
    r"\b(?:legends?|legendary|myths?|mythical|folklore|folk\s*tales?|fables?|rumou?rs?|rumou?red|superstitions?"
    r"|theor(?:y|ies)|beliefs?|misconceptions?|supposedly|allegedly|reputedly|reportedly|traditionally\s+\w+ed"
    r"|(?:old|older|local|popular|common|famous|ancient|another|long-held|early)\s+(?:stor(?:y|ies)|tales?|ideas?|views?"
    r"|traditions?|claims?)"
    r"|(?:the|one|a|some)\s+(?:stor(?:y|ies)|tales?|traditions?|claims?|ideas?)\s+(?:says?|said|goes|went|has\s+it|holds?"
    r"|held|that|puts?|tells?\s+of)"
    r"|(?:stor(?:y|ies)|traditions?)\s+(?:says?|has\s+it|holds?|tells?\s+of)|according\s+to\s+(?:\w+\s+)?traditions?"
    r"|(?:is|are|was|were|been)\s+(?:\w+\s+)?(?:thought|believed|assumed|supposed|presumed|said\s+(?:to|that)"
    r"|claimed\s+(?:to|that)|taken\s+for|mistaken\s+for)"
    r"|(?:once|long|widely|initially|originally|first|formerly|previously|wrongly)\s+(?:thought|believed|assumed"
    r"|considered|identified|interpreted|described|taken\s+for|mistaken\s+for)"
    r"|(?:people|some|many|they|locals|villagers|scholars|historians|experts|archaeologists|visitors|travell?ers|sailors"
    r"|everyone)\s+(?:\w+\s+)?(?:say|said\s+(?:that|it|the|a)|believed?\s+(?:that|it|the|a|this)|thought\s+(?:that|it|the|a|this)"
    r"|assumed|claim(?:ed)?\s+that))\b", re.IGNORECASE)


def unmarked_beliefs(sentences: list[tuple[str, set[str]]], sel: Selection) -> list[str]:
    """The chosen facts that record a legend, a belief or a theory and are first told without saying so, in any format.
    `sentences`: each with the ids it cites; one that cites none counts for the facts its words state."""
    out = []
    for f in sel.facts:
        if not _TOLD_AS_BELIEF.search(str(f["statement"])):
            continue
        first = next((s for s, ids in sentences if not s.endswith("?") and (f["id"] in ids if ids else states(
            s, f, sel))), "")
        if first and not (_TOLD_AS_BELIEF.search(first) or DISPUTE_MARKERS.search(first)):
            out.append(f"\"{first}\" tells a legend or a belief ({f['id']}) as a fact: that sentence must say so")
    return out


_WE_SAID = re.compile(r"\b(?:we|our\s+(?:video|reel|post|episode))\s+(?:\w+\s+)?(?:said|told|gave|got|called|wrote)\b"
                      r"|\bwe\s+were\s+wrong\b", re.IGNORECASE)
_NOT_SETTLED = re.compile(
    r"\b(?:no\s*(?:one|body)\s+(?:\w+\s+)?knows?|not\s+settled|unsettled|still\s+open|open\s+question"
    r"|never\s+(?:been\s+)?(?:settled|explained|identified|deciphered|answered)|no\s+agreement|disagree"
    r"|argu(?:e|ed|ing)|unidentified|ha(?:s|ve)\s+not\s+(?:been\s+)?\w+)\b", re.IGNORECASE)


def date_problems(body: str, entry: dict[str, Any]) -> list[str]:
    """A date's post states its year, and an old calendar's day says so."""
    out = [] if re.search(rf"\b{entry['year']}\b", body) else [f"it does not name the year {entry['year']}"]
    said = CALENDAR_WORDS.get(entry["calendar"])
    if said and said not in body.lower().replace("’", "'"):
        out.append(f"the day is one of an old calendar: it must say \"{said}\"")
    out += [f"it must say \"{x}\"" for x in entry.get("must_say") or [] if x.lower() not in body.lower()]
    return out


def posted_text_problems(text: str) -> list[str]:
    """The full text as posted, its source line included, holds no link or web address (spec 4; round 6, S1)."""
    found = _LINK.search(text or "")
    return [f"a link or web address in the posted text ({found.group(0)})"] if found else []


def fact_check(body: str, trace: list[dict[str, Any]] | None, sheet: dict[str, Any], quoted: bool = True,
               done: set[str] | None = None, writers: list[str] | None = None) -> list[str]:
    """The checks other copy passes (main._verify_final_copy): the trace check against the fact sheet, then the
    evidence re-check against the quotes. A check that cannot give a pass is a problem: fail closed. `quoted` False: a
    date of the calendar holds no quotes; its facts passed their own independent check (history_dates.check_problem).
    `done`: the checks this very text has passed; they are not asked again, and one that passes is added. A check no
    model answered raises (an outage is not the text's fault). `writers`: the models that wrote it, none of which
    gives the second check."""
    done = set() if done is None else done
    from . import trace_check
    payload: dict[str, Any] = {"caption": body}
    if writers:
        payload["llm_models"] = {"writer": list(dict.fromkeys(writers))}
    if trace:
        payload["sentence_trace"] = trace
    if "trace" not in done:
        _between.get()()
        passed, _, _, notes = trace_check.check(payload, sheet)
        if not passed:
            return [f"fact check: {notes}"]
        done.add("trace")
    if not quoted or "evidence" in done:
        return []
    _between.get()()
    status, _, _, notes = trace_check.evidence_check(payload, sheet)
    if status == "unavailable":
        raise CheckUnavailable(notes)
    if status != "pass":
        return [f"evidence check: {notes}"]
    done.add("evidence")
    return []


class CheckUnavailable(RuntimeError):
    """No model gave the evidence check a verdict."""


def ledger_plan(sel: Selection, text: str, post_key: str):
    from .content_ledger import PostPlan
    from .history_dates import AGAIN_AFTER_DAYS
    return PostPlan(topic_id=sel.topic_id, kind=KIND, platforms=[PLATFORM], run_id=sel.run_id,
                    facts=[f["statement"] for f in sel.facts], caption=text, post_key=post_key,
                    fact_days=AGAIN_AFTER_DAYS if sel.format.code == "F5" else None)


def ledger_problems(db: Any, sel: Selection, text: str, post_key: str) -> list[str]:
    from .content_ledger import check
    verdict = check(db, ledger_plan(sel, text, post_key), label=getattr(db, "run_label", None))
    return list(verdict.reasons)


def second_read(body: str, trace: list[dict[str, Any]], sel: Selection, wrote: list[str] | None = None
                ) -> tuple[list[str], dict[str, Any]]:
    """(why the second reader does not pass the draft, its scores)."""
    from . import feed_reader
    free = [t["sentence"] for t in trace if not t.get("fact_ids")]
    by: list[str] = []
    report = feed_reader.read(body, sel.facts, free, sel.format.name, sel.care,
                              (sel.entry or {}).get("wording") or [], wrote or [], by)
    scores = feed_reader.record(report)
    if by:   # which model read it, and whether it also wrote it (a test draft's card says both: fb_text_trial)
        from .llm import same_model
        scores.update(by=by[-1], own=same_model(wrote or [], by))
    return feed_reader.problems(report, free, sel.care), scores


Checked = tuple[list[str], str, list[dict[str, Any]]]   # (problems, body, trace)
# Check between the writer, both fact checks and the reader. Only a test job installs a listener.
_between: ContextVar[Callable[[], None]] = ContextVar("fb_text_post_between", default=lambda: None)


@contextmanager
def heard_between(listen: Callable[[], None]) -> Iterator[None]:
    """Inside it, and in this thread alone, `listen` is called between the steps of a draft (`written`): it may raise
    to stop the writing there. For the test drafts' job (src/fb_text_trial.py); no post is written inside it."""
    token = _between.set(listen)
    try:
        yield
    finally:
        _between.reset(token)


def written(sel: Selection, ask: Callable[[list[str]], Any], check: Callable[[Any, set[str]], Checked],
            schema: type[BaseModel], held: dict[str, Any] | None = None, wrote: list[str] | None = None
            ) -> tuple[Any, list[dict[str, Any]], list[str], dict[str, Any]]:
    """(the draft that passed or None, its trace, the last problems, the second reader's scores). `ask` has the writer
    write (given the problems of its last try), `check` holds it to the rules and the fact checks (given those it has
    passed). One rewrite for those, one for the second reader. When a model does not answer, Unfinished carries the
    draft, which `held` brings back: only the missing check is asked then. `wrote`: filled with the models that wrote
    the draft in hand, for its second check; it is kept with the draft."""
    from .llm import watch_served
    from .operator_jobs import JobCancelled
    held = held or {}
    problems: list[str] = []
    scores: dict[str, Any] = {}
    left = dict(held.get("left") or {"rules": 1, "reader": 1})
    draft = schema.model_validate(held["draft"]) if held.get("draft") else None
    done: set[str] = set(held.get("done") or [])
    wrote = [] if wrote is None else wrote
    wrote[:] = held.get("writers") or []

    def kept(e: Exception) -> Unfinished:
        if draft is None:
            raise e
        return Unfinished(e, {"draft": draft.model_dump(), "done": sorted(done), "left": left, "writers": list(wrote)})
    while True:
        if draft is None:
            _between.get()()
            with watch_served() as served:
                draft, done = ask(problems), set()
            wrote[:] = served
        by = "rules"
        try:
            problems, body, trace = check(draft, done)
        except JobCancelled:
            raise
        except Exception as e:
            raise kept(e) from e
        if not problems:
            by = "reader"
            _between.get()()
            try:
                problems, scores = second_read(body, trace, sel, wrote)
            except JobCancelled:
                raise
            except Exception as e:
                raise kept(e) from e
        if not problems:
            return draft, trace, [], scores
        if not left[by]:
            return None, trace, problems, scores
        left[by] -= 1
        draft = None


# What write_copy holds a draft to, in its order, as the test drafts name it (src/fb_text_trial.py): a check added to
# write_copy is named here. A date's facts were checked against two sites before (history_dates): no EVIDENCE check.
EVIDENCE = "the evidence check against its sources' quotes"
CHECKS = ("the rules of its format, the bait check, the truth rules and originality", "no link in the posted text",
          "no fact or caption another post has", "the fact check against its fact sheet", EVIDENCE,
          "the second reader")


def write_copy(db: Any, sel: Selection, sheet: dict[str, Any], run: dict[str, Any], post_key: str,
               held: dict[str, Any] | None = None
               ) -> tuple[str | None, list[dict[str, Any]], list[str], dict[str, Any]]:
    """(the post's full text, its trace, [], the second reader's scores) once a draft passes every rule, both fact
    checks and the second reader; else (None, trace, the last draft's problems, scores)."""
    payload = run.get("script_payload") or {}
    title = str(payload.get("title") or run.get("topic_id") or "")
    wrote: list[str] = []

    def check(draft: TextPostDraft, done: set[str]) -> Checked:
        body, trace = assemble(draft)
        text = full_text(body, sel.sources(sheet))
        problems = (copy_problems(body, trace, sel, sheet, payload) or posted_text_problems(text)
                    or ledger_problems(db, sel, text, post_key))
        return (problems or fact_check(body, trace, sheet, quoted=not sel.entry, done=done, writers=wrote), body,
                trace)
    draft, trace, problems, scores = written(
        sel, lambda found: _write(WRITER_SYSTEM, _prompt(sel, title, found)), check, TextPostDraft, held, wrote)
    return full_text(assemble(draft)[0], sel.sources(sheet)) if draft else None, trace, problems, scores


# ------------------------------------------------------------------ drafts
def _detail(post: dict[str, Any]) -> dict[str, Any]:
    return dict(post.get("detail") or {})


def get(db: Any, post_id: int | str, kind: str = KIND) -> dict[str, Any] | None:
    try:
        wanted = int(post_id)
    except (TypeError, ValueError):
        return None
    with db._conn() as conn:
        row = conn.execute("SELECT * FROM scheduled_posts WHERE id = ? AND kind = ?", (wanted, kind)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["files"] = json.loads(d.pop("files_json") or "[]")
    d["detail"] = json.loads(d.pop("detail_json") or "{}")
    return d


def _of_the_day(db: Any, slot: datetime, kind: str) -> list[Any]:
    """The posts of `kind` made or booked for the day of `slot`, at whatever time: its slot may have moved since."""
    day = slot.astimezone(post_schedule.tz()).date()
    with db._conn() as conn:
        rows = conn.execute("SELECT id, status, due_at, json_extract(detail_json, '$.slot') AS slot, json_extract("
                            "detail_json, '$.skipped_by') AS by FROM scheduled_posts WHERE kind = ? AND "
                            "json_valid(detail_json)", (kind,)).fetchall()
    return [r for r in rows if day in (_day(r["slot"]), _day(r["due_at"]) if r["status"] != DRAFT else None)]


def _for_slot(db: Any, slot: datetime, kind: str = KIND) -> dict[str, Any] | None:
    """The post of `kind` made for this day, whatever its status (one that could not be written is kept as skipped, with
    its reason), so a day is drafted once. Of several (one you took another for), the one that stands."""
    rows = _of_the_day(db, slot, kind)
    if not rows:
        return None
    return get(db, max(rows, key=lambda r: (r["status"] in LIVE, r["status"] == DRAFT, r["id"]))["id"], kind)


def feed_rows(db: Any, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
    """The text posts and photo cards in these states; a row that cannot be read is left out and said (feed_faults), as
    is one whose record is no record."""
    marks = ", ".join("?" * len(statuses))
    with db._conn() as conn:
        rows = conn.execute(f"SELECT id, kind FROM scheduled_posts WHERE kind IN (?, ?) AND status IN ({marks}) "
                            "ORDER BY COALESCE(due_at, '9999'), id", (*FEED_KINDS, *statuses)).fetchall()
    out = []
    for r in rows:
        try:
            post = get(db, r["id"], r["kind"])
            if post is not None and not isinstance(post["detail"], dict):
                raise ValueError("its record is not a record")
        except Exception as e:   # noqa: BLE001 - one bad row costs itself
            feed_faults.note(f"the saved {lane_of(r['kind']).noun} {r['id']}", e)
            continue
        if post is not None:
            out.append(post)
    return out


def slot_open(db: Any, slot: datetime, kind: str = KIND) -> bool:
    """Whether the slot's day may still be drafted: nothing was written for it, or only drafts that failed the checks,
    fewer than TRIES of them. One you skipped or cancelled, or that stands, closes the day, also when its time moved."""
    rows = _of_the_day(db, slot, kind)
    return len(rows) < TRIES and all(r["status"] == SKIPPED and not r["by"] for r in rows)


def _selection(detail: dict[str, Any]) -> Selection:
    return Selection(ALL_FORMATS[detail["format"]], detail["run_id"], detail["topic_id"], detail["facts"][0],
                     detail["facts"][1:], care=list(detail.get("care") or []),
                     sensitive=bool(detail.get("sensitive")), entry=detail.get("entry"))


def text_sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


KEPT_OF_A_FACT = ("id", "statement", "hedge", "disputed", "evidence")
KEPT_OF_A_DATE = ("year", "month_day", "calendar", "subject", "check", "source_names", "sources", "wording", "must",
                  "must_say", "recheck")


def make_draft(db: Any, slot: datetime, offer: Any, replaces: int | None = None) -> dict[str, Any] | None:
    """Drafts the text post of `slot` from what fb_text_supply.offer gave it (its facts, run and sheet, and a note): the
    scheduled_posts row (status "draft" when written, "skipped" with its reason when the copy failed), or None when the
    slot is closed (slot_open). `replaces`: the post it is offered instead of (Swap)."""
    if replaces is None and not slot_open(db, slot):
        return None
    sel, run, sheet, note = offer
    name = feed_budget.what(KIND, slot, replaces)
    detail: dict[str, Any] = {"slot": slot.astimezone(UTC).isoformat(), "format": sel.format.code,
                              "run_id": sel.run_id, "topic_id": sel.topic_id, "revision": 1,
                              "made_at": datetime.now(UTC).isoformat(), "care": sel.care, "sensitive": sel.sensitive,
                              "facts": [{k: f.get(k) for k in KEPT_OF_A_FACT} for f in sel.facts],
                              "sources": sel.sources(sheet)}
    if note:
        detail["format_note"] = note
    if sel.entry:
        detail.update(subject=sel.entry["subject"], sensitivity=sel.entry["sensitivity"],
                      entry={k: sel.entry.get(k) for k in KEPT_OF_A_DATE})
    if replaces is not None:
        detail["replaces"] = replaces
    post_id = db.add_scheduled_post(sel.run_id, KIND, detail["slot"], [], status=DRAFT)
    try:
        text, trace, problems, scores = write_copy(db, sel, sheet, run, f"fbtext:{post_id}",
                                                   feed_budget.take(db, name, offer))
    except Exception as e:
        # the writer or a checker could not run (a quota, the network): the slot is not drafted, so a later pass tries
        # it again, with what was written so far
        feed_budget.keep(db, name, offer, getattr(e, "state", None))
        with db._conn() as conn:
            conn.execute("DELETE FROM scheduled_posts WHERE id = ? AND status = ?", (post_id, DRAFT))
        raise
    if text is None:
        detail.update(reason="the writer's drafts failed the checks", problems=problems[:8], reader=scores)
        db.update_scheduled_post(post_id, SKIPPED, detail=detail)
        return get(db, post_id)
    body = body_of(text)
    detail.update(text=text, trace=trace, checked=True, reader=scores, hook=body.split("\n", 1)[0], words=words(body))
    db.update_scheduled_post(post_id, DRAFT, detail=detail)
    return get(db, post_id)


def make_other(db: Any, post: dict[str, Any]) -> dict[str, Any] | None:
    """Another post for the day of `post` (Swap): of its own format from another episode, else what fits; when nothing
    does, a date the calendar has for the day. None when that finds nothing either."""
    from . import fb_text_supply as supply
    slot = post_schedule.booking_time(post["detail"].get("slot") or post.get("due_at"))
    if slot is None:
        return None
    if begun := feed_budget.kept(db, feed_budget.what(KIND, slot, stands_for(post))):
        return make_draft(db, slot, begun[0], replaces=stands_for(post))
    made, code = supply.told(db), post["detail"].get("format") or "F1"
    entry = supply.date_for(db, slot.astimezone(post_schedule.tz()).date(), slot, made)
    offer = supply.offer(db, slot, code if code in FORMATS else "F1", made, entry if code == "F5" else None)
    if offer is None and entry:
        offer = supply.offer(db, slot, "F5", made, entry)
    return make_draft(db, slot, offer, replaces=stands_for(post)) if offer else None


def enabled(db: Any) -> bool:
    return feed_switch.on(db, feed_switch.TEXT)


def may_write(db: Any, lane: Lane, now: datetime) -> str:
    """Why nothing may be written for this lane now, or "": it is off, the bot is paused, or the week's limit is
    reached. Asked before each draft."""
    from .control import is_paused
    if not _hooks(lane).enabled(db):
        return f"{lane.noun}s are off"
    return "the bot is paused" if is_paused(db) else feed_budget.braked(db, now)


_planning = threading.Lock()   # whoever writes drafts, one at a time: the two lanes' passes and the swaps


def drop_unwritten(db: Any) -> None:
    """Removes the drafts without a text. Only a process that stopped while it wrote one leaves such a row, and it would
    fill its day in silence. Called with `_planning` held: nobody is writing one now."""
    with db._conn() as conn:
        gone = conn.execute("DELETE FROM scheduled_posts WHERE kind IN (?, ?) AND status = ? AND (detail_json IS NULL "
                            "OR json_valid(detail_json) AND COALESCE(json_extract(detail_json, '$.text'), '') = '')",
                            (*FEED_KINDS, DRAFT)).rowcount
    if gone:
        log.warning("%s Facebook draft(s) without a text, left by a process that stopped, removed.", gone)


def day_drafted(db: Any, day: date) -> bool:
    """Whether a draft of either lane waits for `day`: the day has its post."""
    return any(_day(p["detail"].get("slot") or p.get("due_at")) == day for p in feed_rows(db, (DRAFT,)))


def open_days(db: Any, now: datetime, end: datetime) -> list[date]:
    """The days from now to `end` that have no post yet and may still get one."""
    first, last = (t.astimezone(post_schedule.tz()).date() for t in (now, end))
    return [d for n in range((last - first).days + 1) if (at := slot_at(d := first + timedelta(days=n), db))
            and now + post_schedule.LEAD <= at <= end and slot_open(db, at) and not day_drafted(db, d)
            and not feed_day_taken(db, d, at=at, now=now)]


def offers(db: Any, now: datetime, end: datetime) -> list[tuple[datetime, Any]]:
    """[(slot, what it carries or None)] for each such day, planned together (fb_text_supply.plan)."""
    from . import fb_text_supply as supply
    days = open_days(db, now, end)
    begun = {d: held[0] for d in days if (at := slot_at(d, db)) and (held := feed_budget.kept(
        db, feed_budget.what(KIND, at)))}     # what an outage left half checked keeps its day
    made = [*supply.told(db), *(supply.virtual(o, at) for d, o in begun.items() if (at := slot_at(d, db)))]
    return sorted([*supply.plan(db, [d for d in days if d not in begun], made),
                   *((at, o) for d, o in begun.items() if (at := slot_at(d, db)))], key=lambda x: x[0])


def another(db: Any, slot: datetime, failed: Any, later: list[Any]) -> Any:
    """What the day carries after the draft of `failed` did not pass the checks: another topic, of the same format where
    one fits. `later`: what the days still to be written carry (fb_text_supply.Told), so that none of it is taken."""
    from . import fb_text_supply as supply
    code = failed[0].format.code
    return supply.offer(db, slot, code if code in FORMATS and code != "F5" else FALLBACK, [*supply.told(db), *later])


FALLBACK = "F1"   # what a day carries when its own format finds nothing: it fits every topic


def plan_drafts(db: Any, now: datetime | None = None, say: Callable[..., Any] | None = None,
                lane: Lane = TEXT_LANE) -> list[int]:
    """Drafts each coming slot's post of `lane` up to the end of the days on offer (fb_text_week.week_end: on Sunday the
    whole next week) and puts them before you (fb_text_week.offer). Returns the drafts made. A slot is drafted once;
    when a draft fails the checks, up to TRIES - 1 other topics are tried; one nothing fits stays empty, and that is
    said once."""
    h = _hooks(lane)
    from . import fb_text_supply as supply, fb_text_week as week
    now = now or datetime.now(UTC)
    week.expire(db, now)
    if not h.enabled(db):
        note_pass(db, lane, now, f"{lane.noun}s are off")
        return []
    made: list[int] = []
    why: dict[datetime, str] = {}   # each slot this pass leaves without a draft, and the reason (note_pass)
    with _planning:
        drop_unwritten(db)
        held = ""
        try:
            held = may_write(db, lane, now)
            planned = [] if held else list(h.offers(db, now, week.week_end(now)))
        except Exception as e:   # noqa: BLE001 - what is written is still put before you, and the next pass plans again
            feed_faults.note("the plan of the week", e)
            planned, held = [], BROKEN
            for slot in _slots_of(h, db, now, week.week_end(now)):
                week.note_empty(db, slot, BROKEN)
        for n, (slot, offer) in enumerate(planned):
            name = feed_budget.what(lane.kind, slot)
            for _ in range(TRIES):
                held_up = may_write(db, lane, now)
                if held_up:   # switched off, paused, or the week's limit reached while this pass was writing
                    why[slot] = held_up
                    if feed_budget.braked(db, now):
                        week.note_empty(db, slot, held_up, keep=True)
                    break
                if offer is None:
                    why.setdefault(slot, "nothing left fits")
                    week.note_empty(db, slot, "nothing left fits", keep=True)
                    break
                if feed_budget.waits(db, name, now):
                    why[slot] = f"{NOT_YET} lately, and it is asked again later"
                    break
                try:
                    with feed_budget.metered(db, now):
                        post = h.make_draft(db, slot, offer)
                except Exception as e:   # noqa: BLE001 - one slot's failure never stops the daemon: a later pass
                    log.exception("Facebook %s for %s could not be drafted.", lane.noun, slot.isoformat())
                    feed_budget.failed(db, name, now)
                    why[slot] = why_not_written(e)
                    week.note_empty(db, slot, why[slot])
                    break
                if post is None:
                    why.setdefault(slot, "its day was closed meanwhile")
                    break
                made.append(post["id"])
                if post["status"] == DRAFT:
                    why.pop(slot, None)
                    week.clear_empty(db, slot)
                    break
                why[slot] = str(post["detail"].get("reason") or "it could not be written")
                week.note_empty(db, slot, why[slot])
                try:
                    offer = h.another(db, slot, offer, [supply.virtual(o, s) for s, o in planned[n + 1:] if o])
                except Exception as e:   # noqa: BLE001 - this day waits for the next pass, the others go on
                    feed_faults.note("another topic for a day", e)
                    why[slot] = BROKEN
                    week.note_empty(db, slot, BROKEN)
                    break
        if say:
            week.offer(db, say, now, made)
        feed_faults.tell(db, say, now)
        note_pass(db, lane, now, held, len(planned), why)
    return made


NO_DAY = "no day left this week is free for one"


def note_pass(db: Any, lane: Lane, now: datetime, held: str = "", looked: int = 0,
              why: dict[datetime, str] | None = None) -> None:
    """A planning pass's one line in the log (the slots looked at, the drafts written, why each other slot has none)
    and its time for the screens (feed_switch.beat). `held`: why it looked at no slot at all. Never stops a pass."""
    try:
        why, held = why or {}, held or ("" if looked else NO_DAY)
        zone = post_schedule.tz()
        left = "; ".join(f"{s.astimezone(zone).date().isoformat()}: {w}" for s, w in sorted(why.items()))
        log.info("Facebook %s plan: %s slot(s) looked at, %s draft(s) written%s.", lane.noun, looked,
                 looked - len(why), f". No draft for {left}" if left else f", because {held}" if held else "")
        feed_switch.beat(db, feed_switch.TEXT if lane is TEXT_LANE else feed_switch.PHOTO, now,
                         held if held in (NO_DAY, BROKEN) else "")
    except Exception as e:  # noqa: BLE001 - a line in the log
        log.debug("The planning pass was not noted: %s", e)


def not_planned(db: Any, lane: Lane, now: datetime | None = None) -> None:
    """A pass the daemon does not begin (the kind is off, the bot is paused) says so in the log and keeps its time."""
    try:
        now = now or datetime.now(UTC)
        note_pass(db, lane, now, may_write(db, lane, now) or "it was held back a moment ago")
    except Exception as e:  # noqa: BLE001 - a line in the log
        log.debug("The planning pass was not noted: %s", e)


def daemon_pass(db: Any, lane: Lane, plan: Callable[[], Any], now: datetime | None = None) -> None:
    """The daemon's planning job of `lane`: `plan` while the kind is on and the bot is not paused. A pass that does not
    begin, and one that raises before it could note itself, still leave their line in the log and their time: the
    screens then say that the last pass stopped on an error, not that the first one is still to come. Never raises."""
    from .control import is_paused
    try:
        if not feed_switch.on(db, feed_switch.TEXT if lane is TEXT_LANE else feed_switch.PHOTO) or is_paused(db):
            not_planned(db, lane, now)
            return
        plan()
    except Exception as e:  # noqa: BLE001 - said in the log; the next pass tries again
        log.exception("Facebook %ss could not be planned: %s", lane.noun, e)
        note_pass(db, lane, now or datetime.now(UTC), BROKEN)


def _slots_of(h: Any, db: Any, now: datetime, end: datetime) -> list[datetime]:
    """The lane's slots up to `end` whose day has no post."""
    try:
        return [s for s in h.slots_between(now + post_schedule.LEAD, end, db) if not day_drafted(
            db, s.astimezone(post_schedule.tz()).date())]
    except Exception as e:   # noqa: BLE001 - it only names the days
        feed_faults.note("the days of the week", e)
        return []


NOT_YET = "the AI service did not answer"
BROKEN = "of an error in the bot (its log has it)"


def _say(say: Callable[..., Any], text: str, **item: Any) -> None:
    from . import notifications
    if item.get("section") == "needs" and not item.get("group"):
        item["group"] = "needs"
    notifications.say(say, text, **item)


def item_key(post_id: int, lane: Lane = TEXT_LANE) -> str:
    return f"{lane.item}:{post_id}"


def stays(db: Any, run_id: str) -> tuple[str, list[dict[str, str]]]:
    """(a sentence, its Cancel buttons) for a run's booked Facebook text posts and photo cards, said wherever the run's
    Reel is cancelled or remade (review C2): each is its own approved post and stays booked unless you cancel it too."""
    pending = db.list_scheduled_posts(("pending",), run_id=run_id)
    said, buttons = [], []
    for lane in LANES.values():   # the text post, then the photo card (QF-151 P1): each its own approved post
        booked = [p for p in pending if p["kind"] == lane.kind]
        if not booked:
            continue
        when = ", ".join(post_schedule.fmt(t) for t in (post_schedule._parse(p["due_at"]) for p in booked) if t)
        said.append(f"Its Facebook {lane.noun} ({when}) stays booked: it is its own approved post. ⏹ Cancel "
                    f"{lane.noun} cancels it too.")
        buttons += [{"text": f"⏹ Cancel {lane.noun}", "callback_data": f"cancelask:{p['id']}"} for p in booked]
    return " ".join(said), buttons


# ------------------------------------------------------------------ the card
STATUS_WORDS = {DRAFT: "waiting for your review", SKIPPED: "skipped", "pending": "booked", "posting": "posting now",
                "published": "posted", "unknown": "outcome unknown: check the Page", "failed": "not posted",
                "cancelled": "cancelled", "simulated": "dry run: recorded, not sent",
                EXPIRED: "not posted: its time passed"}


def _block(text: str, expandable: bool = False) -> str:
    return ("<blockquote expandable>" if expandable else "<blockquote>") + html.escape(text) + "</blockquote>"


def slot_for(db: Any, post: dict[str, Any], now: datetime | None = None) -> datetime | None:
    """The slot a draft books: its own while it is ahead and its day is free, else the next free slot of the same
    format (an F2 waits for the next F2 day; lander ruling 2026-12-06); a date's post has its own day alone. The card
    and the confirmation name it."""
    now = now or datetime.now(UTC)
    own = post_schedule.booking_time(post["detail"].get("slot") or post.get("due_at"))
    code = post["detail"].get("format")
    later = [] if code == "F5" else [
        s for s in slots_between(now + post_schedule.LEAD, now + timedelta(days=28), db)
        if format_for(s, db).code == code]
    for slot in ([own] if own else []) + later:
        if slot >= now + post_schedule.LEAD and not feed_day_taken(
                db, slot.astimezone(post_schedule.tz()).date(), exclude_id=itself(post), at=slot):
            return slot
    return None


def stands_for(post: dict[str, Any]) -> int:
    """The post another one written for this one's day takes the place of: the one this one was offered instead of (a
    booked one stays booked until one of them is approved), else this one."""
    return post["detail"].get("replaces") or post["id"] if post["status"] == DRAFT else post["id"]


def itself(post: dict[str, Any]) -> list[int]:
    """The post and the one it takes the place of: neither takes its own day."""
    return [post["id"], *([post["detail"]["replaces"]] if post["detail"].get("replaces") else [])]


def fact_lines(detail: dict[str, Any]) -> list[str]:
    """Each fact with the pages it rests on, so that you see what the post says and why it may."""
    lines, entry = [], detail.get("entry") or {}
    for f in detail.get("facts") or []:
        hedge = f" (disputed: said as “{html.escape(f.get('hedge') or '')}”)" if f.get("disputed") else ""
        urls = list(dict.fromkeys(str(e["url"]) for e in f.get("evidence") or [] if e.get("url")))[:3 if entry else 2]
        lines += ["", f"<b>Fact {html.escape(str(f.get('id')))}</b>{hedge}", html.escape(f.get("statement") or "")]
        if urls:
            lines.append("Evidence: " + " · ".join(html.escape(u) for u in urls))
    if entry:
        check = entry.get("check") or {}
        lines += ["", f"Fact-checked on {html.escape(str(check.get('date') or '?'))}: the day and each fact on two "
                      "sites."]
        lines += [f"Wording: {html.escape(w)}" for w in entry.get("wording") or []]
        if entry.get("recheck"):
            lines.append(f"🔎 <b>Look this up again before the day:</b> {html.escape(entry['recheck'])}")
        if entry.get("calendar") in CALENDAR_WORDS:
            lines.append(f"The day is given {CALENDAR_WORDS[entry['calendar']]}.")
    return lines


def read_lines(d: dict[str, Any]) -> list[str]:
    """What the second reader found, why the day carries another format, and what needs care."""
    from .feed_reader import words as reader_words
    out = ["✏️ Your own words: not read again."] if d.get("edited") else [
        html.escape(reader_words(d["reader"]))] if d.get("reader") else []
    out += [html.escape(d["format_note"][:1].upper() + d["format_note"][1:]) + "."] if d.get("format_note") else []
    return out + (["⚠️ Needs care: " + html.escape("; ".join(d["care"]))] if d.get("care") else [])


def card(db: Any, post: dict[str, Any], note: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    """The text post's review card: the post word for word, its facts and sources, its format and slot."""
    from .telegram_ui import button
    d = _detail(post)
    fmt = ALL_FORMATS.get(d.get("format") or "F1", FORMATS["F1"])
    status = post.get("status") or DRAFT
    lines = [f"📝 <b>Facebook text post</b> · {fmt.code} {html.escape(fmt.name)}",
             html.escape(post_label(db, post))]
    if note:
        lines += ["", note]
    slot = slot_for(db, post) if status == DRAFT else post_schedule.booking_time(post.get("due_at"))
    lines.append(f"🗓 <b>Slot:</b> {html.escape(post_schedule.fmt(slot)) if slot else 'no free slot ahead'}"
                 + (f" · {STATUS_WORDS.get(status, status)}" if status != DRAFT else ""))
    if d.get("text"):
        lines += ["", "<b>The post, word for word</b>", _block(d["text"], expandable=True),
                  f"{words(body_of(d['text']))} words ({fmt.min_words}-{fmt.max_words}) · bait check passed · "
                  "fact checks passed"]
        lines += read_lines(d)
    lines += fact_lines(d)
    if d.get("sources"):
        lines.append("Named in the post: " + html.escape("; ".join(d["sources"])))
    if status == SKIPPED and d.get("reason"):
        lines += ["", f"⏭ Not offered: {html.escape(d['reason'])}"]
        lines += [f"• {html.escape(p)}" for p in (d.get("problems") or [])[:4]]
    if d.get("dry_run_note") and status in ("pending", "simulated"):
        lines += ["", html.escape(d["dry_run_note"])]
    rows: list[list[dict[str, str]]] = []
    pid = post["id"]
    if status == DRAFT and d.get("text"):
        rows.append([button("✅ Approve & post", f"fbtask:{pid}")])
        rows.append([button("✏️ Edit text", f"fbtedit:{pid}"), button("⏭ Skip", f"fbtskip:{pid}")])
    elif status == SKIPPED and d.get("text") and d.get("skipped_by") == "operator" and slot_for(db, post):
        rows.append([button("↩️ Undo skip", f"fbtundo:{pid}")])
    elif status == "pending":   # an approved post can still be withdrawn before its slot (review C1)
        rows.append([button("⏹ Cancel text post", f"cancelask:{pid}")])
    elif status == "unknown":   # its upload never answered: you say whether it is on the Page (review C4)
        lines += ["", "Its upload never answered. Check the Facebook Page, then say whether it is there."]
        rows.append([button("✅ It posted", f"fbtok:{pid}"), button("✖ It didn't post", f"fbtno:{pid}")])
    return "\n".join(lines), rows


# ------------------------------------------------------------------ consent
def content_sha(post: dict[str, Any]) -> str:
    """What a text post's confirmation is bound to besides its slot: its text."""
    return text_sha(_detail(post).get("text") or "")


def plan_for(detail: dict[str, Any], post_id: int):
    """The text post's content-ledger plan (its facts and text)."""
    return ledger_plan(_selection(detail), detail["text"], f"fbtext:{post_id}")


def confirm_body(db: Any, post: dict[str, Any], mode: str = "") -> str:
    """What the Approve & post confirmation shows of a text post: the text, word for word."""
    return f"word for word as shown:{mode}\n" + _block(post["detail"]["text"])


def _binding(db: Any, post: dict[str, Any], lane: Lane = TEXT_LANE) -> dict[str, Any] | None:
    h = _hooks(lane)
    slot = h.slot_for(db, post)
    d = _detail(post)
    if slot is None or not d.get("text"):
        return None
    return {"post": post["id"], "rev": d.get("revision"), "text": h.content_sha(post),
            "slot": slot.astimezone(UTC).isoformat()}


def booking_problem(db: Any, post: dict[str, Any]) -> str:
    """Why a draft may not be booked for its slot, or "": the lane's own last check (the photo card's photo: round 6,
    N4), and a sensitive subject too close to another one (topic_policy)."""
    h = _hooks(lane_of(post["kind"]))
    refuse, slot = getattr(h, "refuse_booking", None), h.slot_for(db, post)
    return (refuse(db, post) if refuse else "") or (spacing_problem(db, post, slot) if slot else "")


def spacing_problem(db: Any, post: dict[str, Any], slot: datetime, now: datetime | None = None) -> str:
    """Why this post's subject may not go out at `slot`: it is sensitive, and another sensitive one is too close."""
    from .fb_text_supply import spaced
    d = post["detail"]
    return spaced(db, slot, d.get("topic_id") or "", post["run_id"], now) if d.get("sensitive") else ""


def slot_problem(db: Any, post: dict[str, Any], due: datetime, now: datetime) -> str:
    """Why a booked one may not go out now, or "": its day has another post, a carousel takes it, or its sensitive
    subject is too close to another. Asked again right before the upload, for the moment it really goes out."""
    at = max(due, now)
    return feed_day_taken(db, due.astimezone(post_schedule.tz()).date(), exclude_id=post["id"], at=at,
                          now=now) or spacing_problem(db, post, due, now)


def book(db: Any, post: dict[str, Any], held: dict[str, Any], lane: Lane, dry_run: bool) -> bool:
    """Books an approved draft for the slot its confirmation named, and cancels the booked one it takes the place of.
    False when it was decided meanwhile, or that one is already going out: nothing changed then."""
    from . import notifications
    from .content_ledger import record_booked
    detail = dict(post["detail"], approved_at=datetime.now(UTC).isoformat(), approved_rev=held["rev"],
                  approved=held["text"], approved_slot=held["slot"])
    if dry_run:
        detail["dry_run_note"] = "Dry-run daemon: at its slot the request is recorded, not sent."
    if not db.update_scheduled_post(post["id"], "pending", due_at=held["slot"], detail=detail, expect=DRAFT):
        return False
    old = next((p for p in db.list_scheduled_posts(LIVE) if p["id"] == detail.get("replaces")), None)
    if old and not db.update_scheduled_post(old["id"], "cancelled", expect="pending", detail=dict(
            old["detail"], reason="you approved another post for its day")):
        db.update_scheduled_post(post["id"], DRAFT, detail=post["detail"], expect="pending")
        return False
    record_booked(db, _hooks(lane).plan_for(detail, post["id"]), post["id"])
    notifications.close_key(db, item_key(post["id"], lane))
    return True


def consent(db: Any, post: dict[str, Any], lane: Lane | None = None) -> str | None:
    """A one-use Approve & post confirmation for this draft's content and slot as they are now, for CONSENT_SECONDS."""
    from .telegram_state import initialize, put
    lane = lane or lane_of(post.get("kind") or KIND)
    initialize(db)
    binding = _binding(db, post, lane)
    if binding is None:
        return None
    token = secrets.token_urlsafe(6)
    put(db, lane.consent_ns, token, {**binding, "until": _clock.time() + CONSENT_SECONDS})
    return token


def consume(db: Any, post_id: int, token: str, lane: Lane = TEXT_LANE) -> tuple[str | None, dict[str, Any] | None]:
    """Uses the confirmation up in one statement (two taps never both book) and returns (why it no longer stands,
    None) or (None, its binding)."""
    from .telegram_state import initialize
    initialize(db)
    with db._conn() as conn:
        row = conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=? RETURNING value",
                           (lane.consent_ns, token)).fetchone() if token else None
    try:
        held = json.loads(row[0]) if row else None
    except ValueError:
        held = None
    if not isinstance(held, dict) or held.get("post") != post_id:
        return "This confirmation was already used or is no longer valid.", None
    if _clock.time() >= float(held.get("until") or 0):
        return "This confirmation expired.", None
    post = get(db, post_id, lane.kind)
    current = _binding(db, post, lane) if post and post["status"] == DRAFT else None
    if current is None or any(held.get(k) != current.get(k) for k in current):
        what = "text" if lane is TEXT_LANE else "card"
        return f"The {what}, its slot or its status changed since you confirmed.", None
    return None, held


# ------------------------------------------------------------------ the operator's actions
def _commands() -> dict[str, tuple[Lane, str]]:
    out = {lane.cb + action: (lane, action) for lane in LANES.values() for action in lane.actions}
    out["fbtextset"] = (TEXT_LANE, "set")
    return out


ACTIONS = _commands()
COMMANDS = tuple(ACTIONS)


def _settle_week(db: Any) -> None:
    from .fb_text_week import settle
    settle(db)


def reopen_item(db: Any, post: dict[str, Any], lane: Lane | None = None) -> None:
    """Puts the draft's Needs-you item back (review C3: drafts are listed nowhere else)."""
    from . import notifications
    from .notifications import actions_from
    lane = lane or lane_of(post.get("kind") or KIND)
    text, rows = _hooks(lane).card(db, post)
    notifications.post(db, notifications.NEEDS, item_key(post["id"], lane),
                       f"{lane.icon} Facebook {lane.noun} to review",
                       html.escape(post_label(db, post)), actions=actions_from(rows), replace=True,
                       **({"run": post["run_id"]} if db.get_run(post["run_id"]) else {}))


def _back(db: Any, post: dict[str, Any] | None) -> list[list[dict[str, str]]]:
    from .telegram_ui import HOME
    if post is None:
        return [[{"text": "🗓 Posting", "callback_data": "cposts:"}], [HOME]]
    week = {"text": "📝 Facebook week", "callback_data": "v2.week:"}
    if not db.get_run(post["run_id"]):   # a date in history: it belongs to no episode
        return [[week], [HOME]]
    return [[week, {"text": "🗓 Episode", "callback_data": f"cpost:{db.run_key(post['run_id'])}"}], [HOME]]


def handle(db: Any, command: str, args: str, dry_run: bool | None = None,
           send_photo: Callable[..., Any] | None = None) -> tuple[str, list] | str:
    """A text post's or photo card's buttons, and the text post's typed edit (control.make_command_handler delegates
    COMMANDS here). `send_photo`: the bot's (path, caption, buttons) sender, for a photo card's own screen."""
    from . import notifications
    from .posting_view import POSTS_ONLY_PROMOTED_KEY
    from .telegram_ui import HOME, button
    lane, action = ACTIONS.get(command, (TEXT_LANE, "?"))
    h = _hooks(lane)
    if dry_run is None:   # the posting process's mode, as it recorded it (main.record_posting_mode)
        dry_run = db.get_setting(POSTS_ONLY_PROMOTED_KEY) == "true"
    ref, _, rest = args.strip().partition(":") if action != "set" else args.strip().partition(" ")
    if action == "set":
        ref, _, rev = ref.partition("@")
    post = get(db, ref, lane.kind)
    if post is None:
        return f"{lane.icon} That {lane.noun} no longer exists.", _back(db, None)
    pid, cb = post["id"], lane.cb
    if action == "":
        if lane is TEXT_LANE and (open_edit(db) or "").partition("@")[0] == str(pid):   # back closes its Edit text
            db.set_setting(EDIT_OPEN_KEY, "")
        shown = getattr(h, "screen", None)
        if shown is not None and send_photo is not None and shown(db, post, send_photo, _back(db, post)):
            return ""
        text, rows = h.card(db, post)
        return text, rows + _back(db, post)
    if post["status"] != DRAFT and action in ("ask", "go", "edit", "skip", "set"):
        # a second tap of an old button: nothing is done again, and the card says where it stands
        state = STATUS_WORDS.get(post["status"], post["status"])
        text, rows = h.card(db, post, note=f"Nothing changed: this {lane.noun} is {state}.")
        return text, rows + _back(db, post)
    if action == "ask":
        token = consent(db, post, lane)
        slot = h.slot_for(db, post)
        if not token or slot is None:
            text, rows = h.card(db, post, note=f"⚠️ It cannot be booked: no free {lane.noun} slot is ahead. Tap ⏭ "
                                                "Skip.")
            return text, rows + _back(db, post)
        mode = (" This daemon is in dry-run mode: at its slot the request is recorded, not sent."
                if dry_run else "")
        return (f"{lane.icon} <b>Post this on Facebook?</b>\n\n{html.escape(post_label(db, post))}\n\n"
                f"It will be booked for {html.escape(post_schedule.fmt(slot))} and posted to the Facebook Page then, "
                + h.confirm_body(db, post, mode),
                [[button("✅ Yes, post it", f"{cb}go:{pid}:{token}")], [button("← Back to the post", f"{cb}:{pid}")],
                 [HOME]])
    if action == "go":
        stale, held = consume(db, pid, rest, lane)
        if stale or held is None:
            why = stale or "This confirmation is no longer valid."
            text, rows = h.card(db, post, note=f"{lane.icon} Not booked. {html.escape(why)} Tap ✅ Approve & post "
                                                "to confirm it as it is now.")
            return text, rows + _back(db, post)
        why = booking_problem(db, post)
        if why:
            text, rows = h.card(db, post, note=f"{lane.icon} Not booked: {html.escape(why)}")
            return text, rows + _back(db, post)
        if not book(db, post, held, lane, bool(dry_run)):
            fresh = get(db, pid, lane.kind) or post
            text, rows = h.card(db, fresh, note="Nothing changed: it was decided meanwhile.")
            return text, rows + _back(db, fresh)
        _settle_week(db)
        return _card_now(db, pid, "✅ <b>Approved · booked</b>", lane)
    if action == "skip":
        detail = dict(post["detail"], skipped_by="operator", reason="you skipped it")
        if not db.update_scheduled_post(pid, SKIPPED, detail=detail, expect=DRAFT):
            fresh = get(db, pid, lane.kind) or post
            text, rows = h.card(db, fresh, note="Nothing changed: it was decided meanwhile.")
            return text, rows + _back(db, fresh)
        notifications.close_key(db, item_key(pid, lane))
        _settle_week(db)
        return _card_now(db, pid, "⏭ Skipped. Nothing will post in its slot.", lane)
    if action == "undo":
        if post["status"] != SKIPPED or post["detail"].get("skipped_by") != "operator" or not h.slot_for(db, post):
            text, rows = h.card(db, post, note=f"Nothing changed: only a {lane.noun} you skipped, with a slot still "
                                                "ahead, can be brought back.")
            return text, rows + _back(db, post)
        detail = {k: v for k, v in post["detail"].items() if k not in ("skipped_by", "reason")}
        if not db.update_scheduled_post(pid, DRAFT, detail=detail, expect=SKIPPED):
            fresh = get(db, pid, lane.kind) or post
            text, rows = h.card(db, fresh, note="Nothing changed: it was decided meanwhile.")
            return text, rows + _back(db, fresh)
        fresh = get(db, pid, lane.kind)
        if fresh is None:
            return f"{lane.icon} That {lane.noun} no longer exists.", _back(db, None)
        reopen_item(db, fresh, lane)
        text, rows = h.card(db, fresh, note="↩️ Back for your review.")
        return text, rows + _back(db, fresh)
    if action == "edit" and lane is TEXT_LANE:
        db.set_setting(EDIT_OPEN_KEY, json.dumps({"post": pid, "rev": post["detail"].get("revision"),
                                                  "at": _clock.time()}))
        return (f"✏️ <b>Edit text</b> · {html.escape(post_label(db, post))}\n\n"
                f"Reply to this message with the new text of the post, within 10 minutes [text post {pid}@"
                f"{post['detail'].get('revision')}]. The source line is added "
                "for you. It is checked again (length, bait, figures and both fact checks) before it can be posted. "
                "The current text:\n" + _block(body_of(post["detail"]["text"])),
                [[button("← Back to the post", f"fbt:{pid}")], [HOME]])
    if action == "set" and lane is TEXT_LANE:
        return set_text(db, post, rev, rest)
    if action in ("ok", "no"):
        return reconcile(db, post, posted=action == "ok", lane=lane)
    return f"{lane.icon} Unknown {lane.noun} action.", _back(db, post)


def _card_now(db: Any, post_id: int | str, note: str, lane: Lane | None = None) -> tuple[str, list]:
    """The post's card as it now stands after an action, with `note`; a row removed meanwhile says so."""
    lane = lane or TEXT_LANE
    fresh = get(db, post_id, lane.kind)
    if fresh is None:
        return f"{lane.icon} That {lane.noun} no longer exists.", _back(db, None)
    text, rows = _hooks(lane).card(db, fresh, note=note)
    return text, rows + _back(db, fresh)


def reconcile(db: Any, post: dict[str, Any], posted: bool, lane: Lane | None = None) -> tuple[str, list]:
    """The operator's answer for a post whose upload never answered (review C4): it posted (published, its facts,
    caption and photo held for good) or it did not (failed, free again). Once only: a second tap changes nothing."""
    lane = lane or lane_of(post.get("kind") or KIND)
    h = _hooks(lane)
    if post["status"] != "unknown":
        state = STATUS_WORDS.get(post["status"], post["status"])
        text, rows = h.card(db, post, note=f"Nothing changed: this {lane.noun} is {state}.")
        return text, rows + _back(db, post)
    detail = dict(post["detail"], confirmed_by="operator", confirmed_at=datetime.now(UTC).isoformat())
    if not db.update_scheduled_post(post["id"], "published" if posted else "failed", detail=detail, expect="unknown"):
        fresh = get(db, post["id"], lane.kind) or post
        text, rows = h.card(db, fresh, note="Nothing changed: it was settled meanwhile.")
        return text, rows + _back(db, fresh)
    if posted:
        from .content_ledger import record
        record(db, h.plan_for(detail, post["id"]), "published")
    from . import notifications
    notifications.close_key(db, f"post-failed:{post['id']}")
    return _card_now(db, post["id"], "✅ Recorded as posted." if posted else "Recorded as not posted; its facts "
                                                                          "are free for another post.", lane)


def open_edit(db: Any, reply: dict[str, Any] | None = None) -> str | None:
    """The "<post>@<revision>" a message edits: only a reply to the Edit text prompt of that post and revision (its
    EDIT_MARKER), while that prompt is open (EDIT_OPEN_SECONDS); never any other message (lander ruling 2026-12-06, as
    QF-165's typed-reply binding). Without `reply`: the open prompt's, for its own screens."""
    try:
        opened = json.loads(db.get_setting(EDIT_OPEN_KEY) or "{}")
    except ValueError:
        return None
    if not opened.get("post") or _clock.time() - float(opened.get("at") or 0) > EDIT_OPEN_SECONDS:
        return None
    key = f"{opened['post']}@{opened.get('rev')}"
    if reply is None:
        return key
    marker = EDIT_MARKER.search(str(reply.get("text") or reply.get("caption") or ""))
    return key if marker and f"{marker[1]}@{marker[2]}" == key else None


def set_text(db: Any, post: dict[str, Any], rev: str, new_body: str) -> tuple[str, list]:
    """The operator's new text: held to every rule and both fact checks, then the draft's text (a new revision, so an
    earlier confirmation no longer stands)."""
    db.set_setting(EDIT_OPEN_KEY, "")
    d = post["detail"]
    if str(d.get("revision")) != str(rev):
        text, rows = card(db, post, note="Nothing changed: the post changed since you opened Edit text. "
                                         "Tap ✏️ Edit text again.")
        return text, rows + _back(db, post)
    body = body_of(new_body.strip())
    sel = _selection(d)
    run = db.get_run(post["run_id"]) or {}
    from .fb_text_supply import sheet_of
    # a date's sheet is its own facts, an episode's its on-subject ones (L2)
    sheet = {"topic_id": d["topic_id"], "facts": d["facts"], "sources": []} if sel.entry else (
        sheet_of(d.get("topic_id") or ""))
    if sel.format is CORRECTION:   # what our video said is a fact of this post alone
        sheet = {**sheet, "facts": [*sheet["facts"], *sel.support]}
    text = full_text(body, d.get("sources") or sel.sources(sheet))
    problems = copy_problems(body, None, sel, sheet, run.get("script_payload") or {}) or \
        posted_text_problems(text) or ledger_problems(db, sel, text, f"fbtext:{post['id']}")
    if not problems and not sheet.get("facts"):
        problems = ["its fact sheet cannot be read"]
    if not problems:
        try:
            with feed_budget.metered(db, datetime.now(UTC)):
                problems = fact_check(body, None, sheet, quoted=not sel.entry)
        except Exception:   # noqa: BLE001 - an outage: the text is not taken unchecked, and the post stays as it was
            log.exception("Facebook text post %s: your text could not be checked.", post["id"])
            problems = ["the fact check did not answer; try again in a while"]
    if problems:
        old, rows = card(db, post, note="⚠️ <b>Your text was not taken</b>, the post is unchanged:\n"
                                        + "\n".join(f"• {html.escape(p)}" for p in problems[:6])
                                        + "\nTap ✏️ Edit text to try again.")
        return old, rows + _back(db, post)
    detail = dict(d, text=text, trace=None, revision=int(d.get("revision") or 1) + 1, edited=True,
                  hook=body.split("\n", 1)[0], words=words(body))
    if not db.update_scheduled_post(post["id"], DRAFT, detail=detail, expect=DRAFT):
        fresh = get(db, post["id"]) or post
        text, rows = card(db, fresh, note="Nothing changed: it was decided meanwhile.")
        return text, rows + _back(db, fresh)
    return _card_now(db, post["id"], "✏️ Your text is in, checked. Tap ✅ Approve & post to book it.")


# ------------------------------------------------------------------ posting
def idempotency_key(post: dict[str, Any]) -> str:
    """fbtext-<id>-r<revision>-<sha8 of the text>: a database reset that reuses row ids never reuses a key (C5)."""
    d = post["detail"]
    return f"fbtext-{post['id']}-r{d.get('revision') or 1}-{text_sha(d.get('text') or '')[:8]}"


def not_as_approved(post: dict[str, Any], content: str) -> str:
    """Why a booked post is not what you approved, or "": its text (or card) or its slot changed since."""
    d = post["detail"]
    if d.get("approved") and d["approved"] != content:
        return "its text changed since you approved it, so it was held and not posted"
    if d.get("approved_slot") and post_schedule._parse(d["approved_slot"]) != post_schedule._parse(post.get("due_at")):
        return "its slot changed since you approved it, so it was held and not posted"
    return ""


def publish_post(db: Any, publisher: Any, post: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    """Posts a booked text post (its slot has come) through `publisher` (MetaPublisher.publish_text) and records the
    receipt and, once published, the content ledger. Returns the publisher's result."""
    d = post["detail"]
    changed = not_as_approved(post, text_sha(d.get("text") or ""))
    if changed:
        db.record_publication(d.get("topic_id") or "", post["run_id"], CHANNEL, "failed", {"error": changed})
        return {"status": "failed", "error": changed}
    key = idempotency_key(post)
    res = publisher.publish_text(post["run_id"], d.get("topic_id") or "", d["text"], key, dry_run=dry_run)
    if res.get("status") == "published":
        from .content_ledger import record
        try:
            record(db, ledger_plan(_selection(d), d["text"], f"fbtext:{post['id']}"), "published")
        except Exception:   # noqa: BLE001 - a post that went out is never reported failed for its record
            log.exception("Content ledger: the Facebook text post %s posted but could not be recorded.", post["id"])
    return res
