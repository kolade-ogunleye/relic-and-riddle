"""
src/fb_text_post.py
===================
Facebook text posts (QF-151 round 1): formats F1 "The Detail" and F2 "Myth vs evidence", from a draft to a post.

The binding spec is decisions FB-TEXT-POSTS-SPEC-2026-12-05 (sections 1, 3, 4, 5) with POSTING-STRATEGY-2026-12-05
section 4 (Mon and Fri 09:00 US Eastern, from the previous day's run, at most one non-Reel Facebook feed post a day;
no share, follow or comment asks on Facebook).

  slots        each FB_TEXT_POST_DAYS weekday at FB_TEXT_POST_TIME (POST_TIMEZONE), its format named there; a weekday
               that is also a carousel day is not used, and a day already holding another non-Reel Facebook feed post
               (a text post or a photo card) is not booked: one a day
  selection    the run whose Reel posts the day before the slot gives the facts: F1 a spare verified, undisputed fact
               (one its Reel and carousel did not state) and, when there is one, a second for context; F2 a
               hedged, disputed or revision fact with one or two spare undisputed facts as the evidence. Never a fact
               the content ledger has on Facebook (content_ledger.unused_facts and its gate). Sheet order decides:
               deterministic, topic-agnostic
  copy         written by the script engine's writer from those facts only (_write), then held to the format's
               length and structure, the bait check (Facebook), the truth rules (every number whole from a chosen
               fact with its hedge, a disputed fact never stated without its hedge, a contested question never called
               settled), originality (no sentence of the run's Reel or carousel copy word for word, no
               caption another post on the page carried) and the two fact checks other copy passes
               (trace_check.check and evidence_check). A draft that fails twice is not offered: said once
  review       a Needs-you card with the post word for word, its facts and sources, format and slot; ✅ Approve &
               post asks once more and books it with a one-use confirmation bound to the exact text and slot
               (as control.promotion_consent); ✏️ Edit text takes the next message as the new text (checked again);
               ⏭ Skip sets it aside (↩️ Undo skip brings it back while its slot is ahead)
  booking      the draft is a scheduled_posts row (kind "fb_text", status "draft"); approval moves it to "pending"
               at its slot, recorded in the content ledger as booked; main._post_one_due posts it at its slot
  publish_post MetaPublisher.publish_text: Upload-Post upload_text to the Facebook Page, idempotency key per post
               and revision; a dry-run daemon records the envelope it would send (channel "upload-post:fb_text",
               "simulated") and sends nothing

No AI image ever: a text post carries no image. No hashtags, no link, at most one emoji (peers use none).
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import secrets
import time as _clock
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from collections.abc import Callable, Iterable
from typing import Any

from pydantic import BaseModel

from . import config, feed_switch, post_schedule

log = logging.getLogger(__name__)

KIND = "fb_text"
PLATFORM = "facebook"
CHANNEL = "upload-post:fb_text"
DRAFT, SKIPPED = "draft", "skipped"          # scheduled_posts statuses of a text post before it is booked
FEED_KINDS = ("fb_text", "fb_photo")         # non-Reel Facebook feed posts held to one a day (carousels by their days)
GALLERY = "fb_gallery"                       # an Instagram carousel's own Facebook post, later (src/fb_gallery.py)
LIVE = ("pending", "posting", "published", "unknown")
PLAN_AHEAD = timedelta(days=4)               # a slot's draft is made from when its run's Reel is booked, this far out
EDIT_OPEN_KEY = "fb_text_edit_open"          # {"post", "rev", "at"}: the post whose new text the next message is
EDIT_OPEN_SECONDS = 600
CONSENT_NS = "fbtext-consent"                # telegram_state namespace: one Approve & post confirmation, used once
CONSENT_SECONDS = 300
FIRST_LINE_MAX = 110                         # spec 4: the first line sits above any plausible fold
MAX_ATTEMPTS = 2                             # the writer's draft, then one revision with the problems found
# A sentence that cites no fact is a framing line: at most one in a post, chosen word for word from FRAMING_LINES
# (lander ruling 2026-12-06, review T3); the question follows question_problem's rules.
FRAMING_MAX = 1
EDIT_MARKER = re.compile(r"\[text post (\d+)@(\d+)\]")   # on the Edit text prompt; the new text replies to it


@dataclass(frozen=True)
class Format:
    code: str
    name: str
    min_words: int
    max_words: int


FORMATS = {"F1": Format("F1", "The Detail", 50, 110), "F2": Format("F2", "Myth vs evidence", 80, 150)}
PHOTO = Format("P1", "Photo fact card", 40, 90)   # the photo card's caption (QF-151 P1, src/fb_photo_card.py)
ALL_FORMATS = {**FORMATS, PHOTO.code: PHOTO}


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
def slot_days() -> dict[str, str]:
    """{weekday ("mon"): format code} from FB_TEXT_POST_DAYS, without the days a carousel goes to Facebook
    (post_schedule.carousel_platforms: one non-Reel Facebook feed post a day by construction; a day whose carousel
    posts to Instagram only is free) and without an unknown day or format (logged). No day at all while
    FB_TEXT_POST_TIME cannot be read (logged): a bad time never raises in every planning pass."""
    out: dict[str, str] = {}
    if _time() is None:
        log.warning("FB_TEXT_POST_TIME %r is not a time (HH:MM); no Facebook text post is planned.",
                    config.FB_TEXT_POST_TIME)
        return out
    for item in config.FB_TEXT_POST_DAYS:
        day, _, code = item.partition(":")
        day, code = day.strip()[:3], (code.strip().upper() or "F1")
        if day not in post_schedule.WEEKDAYS or code not in FORMATS:
            log.warning("FB_TEXT_POST_DAYS: %r is not a weekday:format (formats %s); it is not used.", item,
                        ", ".join(FORMATS))
            continue
        if "facebook" in post_schedule.carousel_platforms(day, True):   # the days they have while they are on
            log.warning("FB_TEXT_POST_DAYS: %s is a carousel day, and Facebook gets one non-Reel feed post a day; "
                        "no text post is booked on it.", day)
            continue
        out[day] = code
    return out


def _time() -> tuple[int, int] | None:
    found = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(config.FB_TEXT_POST_TIME or ""))
    if not found or int(found[1]) > 23 or int(found[2]) > 59:
        return None
    return int(found[1]), int(found[2])


def slot_on(day: date, db: Any = None) -> datetime | None:
    if post_schedule.WEEKDAYS[day.weekday()] not in slot_days():
        return None
    hour, minute = _time() or (0, 0)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=post_schedule.tz())


def format_for(slot: datetime) -> Format:
    return FORMATS[slot_days()[post_schedule.WEEKDAYS[slot.astimezone(post_schedule.tz()).weekday()]]]


def slots_between(start: datetime, end: datetime, db: Any = None,
                  on: Callable[[date], datetime | None] | None = None) -> list[datetime]:
    """The slots from `start` to `end`: the text post's, or those `on` gives a day (the photo card's)."""
    on = on or slot_on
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


def _in_feed(p: dict[str, Any]) -> bool:
    """A non-Reel Facebook feed post that has its day. A gallery has it once it goes out: until then it moves out of
    the way of a carousel, a text post or a photo card (fb_gallery.replan)."""
    return p["kind"] in FEED_KINDS or (p["kind"] == GALLERY and p["status"] != "pending")


def feed_day_taken(db: Any, day: date, exclude_id: int | None = None) -> str | None:
    """Why `day` already has its one non-Reel Facebook feed post (a booked or posted text post or photo card), or
    None."""
    from .posting_view import carousel_reach
    for p in db.list_scheduled_posts(LIVE):
        if (_in_feed(p) or p["kind"] == "carousel") and p["id"] != exclude_id and _day(p.get("due_at")) == day:
            if p["kind"] == "carousel" and carousel_reach(db, p):
                continue   # it went to Instagram alone
            what = "carousel" if p["kind"] == "carousel" else "Facebook feed post"
            return f"{db.run_label(p['run_id'])} has a {what} booked or posted that day"
    # a carousel posted that day under an older booking date (a retry) is that day's post too (round 3, R2-6)
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, created_at, response_payload_json FROM publications WHERE channel = ? "
                            "AND status = 'published'", ("upload-post:carousel",)).fetchall()
    for r in rows:
        try:
            platforms = json.loads(r["response_payload_json"] or "{}").get("platforms") or ["facebook"]
        except (ValueError, AttributeError):
            platforms = ["facebook"]
        if "facebook" in platforms and _day(r["created_at"]) == day:
            return f"{db.run_label(r['run_id'])} had a carousel posted that day"
    return None


def feed_post_on(db: Any, day: date) -> str | None:
    """Why a carousel's Facebook post may not go out on `day` (cand14 review S5, the carousel side of the one
    non-Reel Facebook feed post a day): a text post or photo card booked or posted that day, in words, or None."""
    for p in db.list_scheduled_posts(LIVE):
        if _in_feed(p) and _day(p.get("due_at")) == day:
            noun = "gallery" if p["kind"] == GALLERY else lane_of(p["kind"]).noun
            return f"{db.run_label(p['run_id'])} has a {noun} booked or posted that day"
    return None


def feed_days(db: Any) -> set[date]:
    """The days (POST_TIMEZONE) that hold a booked or posted text post or photo card (feed_post_on, for a plan), or a
    gallery that went out."""
    return {d for p in db.list_scheduled_posts(LIVE) if _in_feed(p) and (d := _day(p.get("due_at")))}


def source_run(db: Any, slot: datetime) -> str | None:
    """The run whose Reel is booked or posted on the day before `slot` (POST_TIMEZONE), the newest booking first."""
    before = slot.astimezone(post_schedule.tz()).date() - timedelta(days=1)
    reels = [p for p in db.list_scheduled_posts(LIVE) if p["kind"] == "reel" and _day(p.get("due_at")) == before]
    reels.sort(key=lambda p: p["id"], reverse=True)
    return reels[0]["run_id"] if reels else None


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
    words = _content_words(" ".join(run_texts(payload)))
    for f in sheet.get("facts") or []:
        for said in (f.get("statement"), f.get("hedge")):   # a fact said in its hedge's words is said too (T6)
            mine = _content_words(str(said or ""))
            if mine and len(mine & words) >= 2 / 3 * len(mine):
                ids.add(f.get("id"))
    return {i for i in ids if i}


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

    @property
    def facts(self) -> list[dict[str, Any]]:
        return [self.lead, *self.support]

    def sources(self, sheet: dict[str, Any]) -> list[str]:
        out: list[str] = []
        for f in self.facts:
            for name in source_names(f, sheet):
                if name not in out:
                    out.append(name)
        return out[:2]


def is_contested(fact: dict[str, Any]) -> bool:
    """A fact usable as F2's lead: one that records a belief, legend, theory or earlier view the evidence revised. A
    fact that is only disputed (a measurement the sources give differently) is not a myth (review T1)."""
    return bool(_REVISION.search(str(fact.get("statement") or "")))


RELATED_WORDS = 2   # content words an F2 evidence fact shares with its lead, beyond the words every fact shares


def related(lead: dict[str, Any], fact: dict[str, Any], sheet: dict[str, Any]) -> bool:
    """Whether `fact` is about what `lead` is about: they share RELATED_WORDS content words that are not common to
    most of the sheet's facts (the topic's own name is in every fact and relates nothing)."""
    facts = [f for f in sheet.get("facts") or [] if isinstance(f, dict)]
    counts: dict[str, int] = {}
    for f in facts:
        for w in _content_words(str(f.get("statement") or "")):
            counts[w] = counts.get(w, 0) + 1
    common = {w for w, n in counts.items() if n > max(2, len(facts) // 2)}
    shared = (_content_words(lead["statement"]) & _content_words(fact["statement"])) - common
    return len(shared) >= RELATED_WORDS


def select(db: Any, run: dict[str, Any], sheet: dict[str, Any], fmt: Format) -> Selection | None:
    """The facts a text post of `fmt` states, or None when the run's sheet has none that fit (the slot then has no
    post; spec F2 "Skip")."""
    from .content_ledger import unused_facts
    topic_id = run.get("topic_id") or (run.get("script_payload") or {}).get("topic_id") or ""
    used = run_used(run, sheet)
    fresh = [f for f in unused_facts(db, topic_id, PLATFORM, sheet=sheet, include_disputed=True)
             if f.get("id") not in used and source_names(f, sheet)]
    spare = [f for f in fresh if not f.get("disputed")]
    if fmt.code == "F1":
        if not spare:
            return None
        return Selection(fmt, run["run_id"], topic_id, spare[0], spare[1:2])
    for lead in (f for f in fresh if is_contested(f)):
        evidence = [f for f in spare if f is not lead and not is_contested(f) and related(lead, f, sheet)][:2]
        if evidence:
            return Selection(fmt, run["run_id"], topic_id, lead, evidence)
    return None


def skip_reason(fmt: Format) -> str:
    if fmt.code == "F2":
        return ("its run's fact sheet records no belief, legend or revised view (with a related spare fact as its "
                "evidence) not yet stated on Facebook")
    return "its run's fact sheet has no spare verified fact not yet stated on Facebook"


# ------------------------------------------------------------------ the copy
class _Sentence(BaseModel):
    text: str
    fact_ids: list[str] = []


class _Paragraph(BaseModel):
    sentences: list[_Sentence]


class TextPostDraft(BaseModel):
    paragraphs: list[_Paragraph]


WRITER_SYSTEM = """You write one Facebook text post for a history page from verified facts only. Plain paragraphs,
US English, no hashtags, no links, no emoji, no all capitals, at most one exclamation mark. Every sentence states only
what its cited facts state: copy every number whole, in its unit and with its hedge; a fact marked DISPUTED is stated
only with its hedge wording; never add a cause, name, date or number the facts do not give. Never reuse a sentence of
the video's script: write fresh from the facts. The first line states the concrete subject and the surprising part in
at most 110 characters and gives the fact away (never a teaser). Never write "you won't believe", "wait for it", "read
to the end" or any clickbait. Never ask readers to comment, like, react, share, tag, follow or vote, and never end with
"let us know" or "in the comments": at most one genuine question with no set answer, which stands on its own. Each
sentence lists the fact ids it states. Only two sentences may list none: the question, built only from words of the
facts (no name, no number, at most 20 words), and at most one framing line, which must be copied exactly from the
allowed framing lines given. Do not write a source line: it is added after your text."""

FORMAT_BRIEFS = {
    "F1": ("Format F1 \"The Detail\", {lo}-{hi} words: line 1 the claim (a specific, checkable claim from the LEAD "
           "fact); then 1-2 sentences of context (where and when) from the facts given; then the payoff (why it "
           "matters or what it changed) ONLY if a fact states it, else leave it out; optionally one genuine question."),
    "F2": ("Format F2 \"Myth vs evidence\", {lo}-{hi} words: line 1 says the belief, theory or earlier view the LEAD "
           "fact records, in the LEAD fact's own terms and as a belief (\"was once thought\", \"theories proposed\"), "
           "never as fact; claim no popular story, legend or myth the LEAD fact does not record; then what the "
           "sources show, from the EVIDENCE facts only, without saying they contradict anything the facts do not say "
           "they contradict; keep every hedge; optionally one genuine question. Never call a contested question "
           "settled, proven, solved, cracked or debunked yourself."),
    "P1": ("A photo fact card's caption, {lo}-{hi} words, \"The Detail\" structure: line 1 the claim (a specific, "
           "checkable claim from the LEAD fact) in words of its own, never the card's overlay line again; then 1-2 "
           "sentences of context (where and when) from the CONTEXT fact; then the payoff ONLY if a fact states it; "
           "optionally one genuine question."),
}


def _fact_lines(sel: Selection) -> str:
    lines = []
    for role, f in [("LEAD", sel.lead)] + [("EVIDENCE" if sel.format.code == "F2" else "CONTEXT", f)
                                         for f in sel.support]:
        hedge = f" DISPUTED: say it only as \"{f.get('hedge')}\"" if f.get("disputed") and f.get("hedge") else (
            " DISPUTED" if f.get("disputed") else "")
        lines.append(f"- [{f['id']}] {role}: {f['statement']}{hedge}")
    return "\n".join(lines)


def _prompt(sel: Selection, title: str, problems: list[str] | None = None) -> str:
    brief = FORMAT_BRIEFS[sel.format.code].format(lo=sel.format.min_words, hi=sel.format.max_words)
    lines = "\n".join(f"- {line}" for line in framing_lines(sel))
    out = (f"Subject: {title}\n{brief}\n\n<verified_facts>\n{_fact_lines(sel)}\n</verified_facts>\n\n"
           f"Allowed framing lines (at most one, word for word, or none):\n{lines}")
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
                              "trace_type": "rhetorical_framing" if text.endswith("?") and not s.fact_ids
                              else "domain_fact"})
    return "\n\n".join(paragraphs), trace


def source_line(names: Iterable[str]) -> str:
    return "Source: " + "; ".join(names)


def full_text(body: str, sources: list[str]) -> str:
    return f"{body.strip()}\n\n{source_line(sources)}"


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
    r"|estimated|disputed|debated|contested|uncertain|unclear|not\s+(?:known|certain|agreed)|unknown"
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


# The one framing line a post may carry is chosen from these, word for word (lander ruling 2026-12-06, review T3):
# free framing text could assert a claim no fact records.
FRAMING_LINES = {
    "F1": ("Here is what the record shows.", "Here is what the sources show."),
    "F2": ("Here is what the record shows.", "Here is what the sources show."),
    "P1": ("Here is what the record shows.", "Here is what the sources show."),
}
# Said only after a lead that records a refutation or a revision; after a legend, a theory or speculation it would
# assert a contradiction the facts do not record (round 3, R2-4).
CONTRAST_LINES = ("The record says otherwise.", "The sources tell a different story.")
_REFUTED = re.compile(r"\b(?:refut(?:ed|es|ation)|disprov(?:ed|en|es)?|overturn(?:ed|s|ing)?|debunked|revis(?:ed|ion)"
                      r"|misidentified|mistaken(?:ly)?|(?:initially|once|originally|formerly|previously|long)\s+"
                      r"(?:thought|believed|considered|assumed|identified|interpreted))\b", re.IGNORECASE)


def framing_lines(sel: Selection) -> tuple[str, ...]:
    """The framing lines this post may carry: its format's, and the contrast lines after a refuted or revised lead."""
    lines = FRAMING_LINES[sel.format.code]
    if sel.format.code == "F2" and _REFUTED.search(str(sel.lead.get("statement") or "")):
        lines = lines + CONTRAST_LINES
    return lines
QUESTION_WORDS = 20
# Short words a question may use whatever the facts say: grammar, never content.
SHORT_WORDS = {"a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "or", "and", "is", "was", "are", "it",
               "its", "you", "do", "did", "does", "be", "as", "so", "if", "we", "us", "our", "who", "how", "why", "can",
               "has", "had", "not", "no", "any", "all", "than", "then", "too", "out", "up", "off", "via", "per", "one",
               "own", "way", "yes", "i", "me", "my", "am", "were", "ever", "now", "more", "most", "into", "with",
               # common asking verbs (round 4): "Which of these would you most want to see for yourself?"
               "see", "go", "get", "try", "say", "ask", "know", "find", "visit", "make", "take", "think", "would",
               "could", "should", "want", "these", "yourself"}
# Words a question may use beyond the chosen facts' own words: how a question is asked, never what it claims.
QUESTION_FRAME = {"what", "which", "would", "could", "should", "will", "your", "yours", "yourself", "think", "trust",
                  "believe", "matter", "matters", "more", "most", "rather", "choose", "want", "know", "make", "does",
                  "ever", "still", "whose", "feel", "like", "visit", "first", "today", "stand", "there", "these",
                  "those", "this", "that", "have", "been", "being", "they", "their", "them", "were", "when", "where",
                  "why", "how", "story", "stories", "record", "records", "sources", "evidence", "side", "find",
                  "hardest", "harder", "easier", "surprising", "surprises", "surprise", "questions", "question",
                  "answer", "answers", "explain", "explains", "imagine", "seeing", "people", "anyone", "someone"}


def framing_problem(sentence: str, sel: Selection) -> str:
    """Why an uncited statement is not an allowed framing line, or "": only framing_lines(sel), word for word."""
    return "" if _norm(sentence) in {_norm(x) for x in framing_lines(sel)} else "not one of the allowed framing lines"


def question_problem(sentence: str, sel: Selection) -> str:
    """Why the uncited question cannot stand, or "" (review T3): at most QUESTION_WORDS words, no digit, figure or
    name after its first word, and every content word taken from the chosen facts (or QUESTION_FRAME)."""
    from . import figures
    if words(sentence) > QUESTION_WORDS:
        return f"over {QUESTION_WORDS} words"
    if re.search(r"\d", sentence) or figures.parse(sentence) or _spelled(sentence):
        return "it has a number or date"
    tokens = re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", sentence)
    if any(t[0].isupper() for t in tokens[1:]):
        return "it has a name"
    fact_text = " ".join(f"{f['statement']} {f.get('hedge') or ''}" for f in sel.facts)
    allowed = set(_WORD.findall(fact_text.lower()))
    stems = {w[:5] for w in allowed if len(w) > 3}
    mine = set(_WORD.findall(sentence.lower()))   # every word, short ones too ("did a god die", round 3 R2-3)
    foreign = sorted(w for w in mine - allowed - QUESTION_FRAME - SHORT_WORDS - _STOP
                     if not (len(w) > 3 and w[:5] in stems))
    return f"its words {', '.join(foreign[:4])} are not in the chosen facts" if foreign else ""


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
    """The format, bait, truth and originality rules a text post's body is held to (spec 4, F1, F2). `trace`: the
    writer's sentence trace (None for an operator's edit: the fact checks judge it whole)."""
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
        if (fmt.code == "F2" or said) and SETTLED.search(sentence):
            problems.append(f"\"{sentence}\" calls a contested question settled")
    if trace is not None:
        framing = [t for t in trace if not t.get("fact_ids") and not t["sentence"].endswith("?")]
        if len(framing) > FRAMING_MAX:
            problems.append(f"{len(framing)} sentences cite no fact; at most {FRAMING_MAX} framing line may")
        for t in trace:
            ids = set(t.get("fact_ids") or [])
            if not ids and not t["sentence"].endswith("?") and framing_problem(t["sentence"], sel):
                problems.append(f"\"{t['sentence']}\" cites no fact ({framing_problem(t['sentence'], sel)})")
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


def posted_text_problems(text: str) -> list[str]:
    """The full text as posted, its source line included, holds no link or web address (spec 4; round 6, S1)."""
    found = _LINK.search(text or "")
    return [f"a link or web address in the posted text ({found.group(0)})"] if found else []


def fact_check(body: str, trace: list[dict[str, Any]] | None, sheet: dict[str, Any],
               writers: list[str] | None = None) -> list[str]:
    """The checks other copy passes (main._verify_final_copy): the trace check against the fact sheet, then the
    evidence re-check against the quotes. A check that cannot give a pass is a problem: fail closed. `writers`: the
    models that wrote it, none of which gives the second check."""
    from . import trace_check
    payload: dict[str, Any] = {"caption": body}
    if writers:
        payload["llm_models"] = {"writer": list(dict.fromkeys(writers))}
    if trace:
        payload["sentence_trace"] = trace
    passed, _, _, notes = trace_check.check(payload, sheet)
    if not passed:
        return [f"fact check: {notes}"]
    status, _, _, notes = trace_check.evidence_check(payload, sheet)
    if status != "pass":
        return [f"evidence check: {notes}"]
    return []


def ledger_plan(sel: Selection, text: str, post_key: str):
    from .content_ledger import PostPlan
    return PostPlan(topic_id=sel.topic_id, kind=KIND, platforms=[PLATFORM], run_id=sel.run_id,
                    facts=[f["statement"] for f in sel.facts], caption=text, post_key=post_key)


def ledger_problems(db: Any, sel: Selection, text: str, post_key: str) -> list[str]:
    from .content_ledger import check
    verdict = check(db, ledger_plan(sel, text, post_key), label=getattr(db, "run_label", None))
    return list(verdict.reasons)


def write_copy(db: Any, sel: Selection, sheet: dict[str, Any], run: dict[str, Any], post_key: str
               ) -> tuple[str | None, list[dict[str, Any]], list[str]]:
    """(the post's full text, its trace, []) once a draft passes every rule and both fact checks, else (None, trace,
    the last draft's problems). The writer gets one revision with the problems found."""
    from .llm import watch_served
    payload = run.get("script_payload") or {}
    title = str(payload.get("title") or run.get("topic_id") or "")
    problems: list[str] = []
    trace: list[dict[str, Any]] = []
    for _ in range(MAX_ATTEMPTS):
        with watch_served() as wrote:
            body, trace = assemble(_write(WRITER_SYSTEM, _prompt(sel, title, problems)))
        text = full_text(body, sel.sources(sheet))
        problems = (copy_problems(body, trace, sel, sheet, payload) or posted_text_problems(text)
                    or ledger_problems(db, sel, text, post_key))
        if not problems:
            problems = fact_check(body, trace, sheet, *([wrote] if wrote else []))
        if not problems:
            return text, trace, []
    return None, trace, problems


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


def _for_slot(db: Any, slot: datetime, kind: str = KIND) -> dict[str, Any] | None:
    """The post of `kind` made for this slot, whatever its status (one that could not be written is kept as skipped,
    with its reason), so a slot is drafted once."""
    iso = slot.astimezone(UTC).isoformat()
    with db._conn() as conn:
        row = conn.execute("SELECT id FROM scheduled_posts WHERE kind = ? AND json_extract(detail_json, '$.slot') = ?",
                           (kind, iso)).fetchone()
    return get(db, row["id"], kind) if row else None


def _selection(detail: dict[str, Any]) -> Selection:
    return Selection(ALL_FORMATS[detail["format"]], detail["run_id"], detail["topic_id"], detail["facts"][0],
                     detail["facts"][1:])


def text_sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def make_draft(db: Any, slot: datetime, run_id: str, sheet: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Drafts the text post of `slot` from `run_id`'s facts: the scheduled_posts row (status "draft" when written,
    "skipped" with its reason when nothing fits or the copy failed), or None when the slot already has one."""
    if _for_slot(db, slot):
        return None
    run = db.get_run(run_id) or {}
    fmt = format_for(slot)
    if sheet is None:
        from . import fact_sheet
        sheet = fact_sheet.used_sheet(run.get("topic_id") or "") or {}   # its on-subject facts (L2)
    detail: dict[str, Any] = {"slot": slot.astimezone(UTC).isoformat(), "format": fmt.code,
                              "run_id": run_id, "topic_id": run.get("topic_id") or "", "revision": 1,
                              "made_at": datetime.now(UTC).isoformat()}
    sel = select(db, run, sheet, fmt) if run and sheet.get("facts") else None
    if sel is None and fmt.code == "F2" and run and sheet.get("facts"):
        # lander ruling (round 3, R2-1): no F2 fits, so the slot takes an F1, recorded and shown as F1 (the A/B data
        # reads the format the post really has)
        sel = select(db, run, sheet, FORMATS["F1"])
        if sel is not None:
            detail.update(format="F1", format_note=f"{skip_reason(fmt)}, so this {fmt.code} slot carries an F1")
            fmt = FORMATS["F1"]
    post_id = db.add_scheduled_post(run_id, KIND, detail["slot"], [], status=DRAFT if sel else SKIPPED)
    if sel is None:
        detail["reason"] = skip_reason(fmt) if sheet.get("facts") else "its run's fact sheet cannot be read"
        db.update_scheduled_post(post_id, SKIPPED, detail=detail)
        return get(db, post_id)
    detail["facts"] = [{k: f.get(k) for k in ("id", "statement", "hedge", "disputed", "evidence")} for f in sel.facts]
    detail["sources"] = sel.sources(sheet)
    try:
        text, trace, problems = write_copy(db, sel, sheet, run, f"fbtext:{post_id}")
    except Exception:
        # the writer or a checker could not run (a quota, the network): the slot is not drafted, so the next
        # planning pass tries it again
        with db._conn() as conn:
            conn.execute("DELETE FROM scheduled_posts WHERE id = ? AND status = ?", (post_id, DRAFT))
        raise
    if text is None:
        detail.update(reason="the writer's drafts failed the checks", problems=problems[:8])
        db.update_scheduled_post(post_id, SKIPPED, detail=detail)
        return get(db, post_id)
    detail.update(text=text, trace=trace, checked=True)
    db.update_scheduled_post(post_id, DRAFT, detail=detail)
    return get(db, post_id)


def enabled(db: Any) -> bool:
    return feed_switch.on(db, feed_switch.TEXT)


def plan_drafts(db: Any, now: datetime | None = None, say: Callable[..., Any] | None = None,
                lane: Lane = TEXT_LANE) -> list[int]:
    """Drafts each coming slot's post of `lane` (within PLAN_AHEAD) whose source run is known, and puts each on a
    Needs-you card (`say`: notifications.say's sender). Returns the drafts made. A slot is drafted once."""
    h = _hooks(lane)
    if not h.enabled(db):
        return []
    now = now or datetime.now(UTC)
    made = []
    for slot in h.slots_between(now + post_schedule.LEAD, now + PLAN_AHEAD, db):
        if not h.enabled(db):   # switched off while this pass was writing: no further draft
            break
        if _for_slot(db, slot, lane.kind) or feed_day_taken(db, slot.astimezone(post_schedule.tz()).date()):
            continue
        run_id = source_run(db, slot)
        if not run_id:
            continue
        try:
            post = h.make_draft(db, slot, run_id)
        except Exception as e:   # noqa: BLE001 - one slot's failure never stops the daemon; tried again next pass
            log.exception("Facebook %s for %s could not be drafted.", lane.noun, slot.isoformat())
            if say:
                from .control import clip_words
                _say(say, f"⚠️ <b>Facebook {lane.noun} not drafted</b> for {html.escape(post_schedule.fmt(slot))}: "
                          f"{html.escape(clip_words(str(e), 200))}. It is tried again at the next pass; The week shows "
                          "the week.", section="needs", key=f"{lane.item}-slot:{slot.date().isoformat()}", replace=True,
                     buttons=[[{"text": "🗓 The week", "callback_data": "cslots:"}]],
                     slot=slot.timestamp())   # L1: it holds up this slot, and Needs you orders it by the slot
            continue
        if post is None:
            continue
        made.append(post["id"])
        from . import notifications   # P-03: this slot's earlier "not drafted" item is answered by its draft
        notifications.resolve(db, f"{lane.item}-slot:{slot.date().isoformat()}")
        if say:
            text, buttons = h.card(db, post)
            _say(say, text, section="needs", key=item_key(post["id"], lane), run=run_id, replace=True,
                 buttons=buttons)
    return made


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
                "cancelled": "cancelled", "simulated": "dry run: recorded, not sent"}


def _block(text: str, expandable: bool = False) -> str:
    return ("<blockquote expandable>" if expandable else "<blockquote>") + html.escape(text) + "</blockquote>"


def slot_for(db: Any, post: dict[str, Any], now: datetime | None = None) -> datetime | None:
    """The slot a draft books: its own while it is ahead and its day is free, else the next free slot of the same
    format (an F2 waits for the next F2 day: a different format's day would break the A/B design; lander ruling
    2026-12-06). The card and the confirmation name it."""
    now = now or datetime.now(UTC)
    own = post_schedule.booking_time(post["detail"].get("slot") or post.get("due_at"))
    code = post["detail"].get("format")
    later = [s for s in slots_between(now + post_schedule.LEAD, now + timedelta(days=28)) if format_for(s).code == code]
    candidates = ([own] if own else []) + later
    for slot in candidates:
        if slot >= now + post_schedule.LEAD and not feed_day_taken(db, slot.astimezone(post_schedule.tz()).date(),
                                                                   exclude_id=post["id"]):
            return slot
    return None


def card(db: Any, post: dict[str, Any], note: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    """The text post's review card: the post word for word, its facts and sources, its format and slot."""
    from .telegram_ui import button
    d = _detail(post)
    fmt = FORMATS.get(d.get("format") or "F1", FORMATS["F1"])
    status = post.get("status") or DRAFT
    lines = [f"📝 <b>Facebook text post</b> · {fmt.code} {html.escape(fmt.name)}",
             html.escape(db.run_label(post["run_id"]))]
    if note:
        lines += ["", note]
    slot = slot_for(db, post) if status == DRAFT else post_schedule.booking_time(post.get("due_at"))
    lines.append(f"🗓 <b>Slot:</b> {html.escape(post_schedule.fmt(slot)) if slot else 'no free slot ahead'}"
                 + (f" · {STATUS_WORDS.get(status, status)}" if status != DRAFT else ""))
    if d.get("text"):
        lines += ["", "<b>The post, word for word</b>", _block(d["text"], expandable=True),
                  f"{words(body_of(d['text']))} words ({fmt.min_words}-{fmt.max_words}) · bait check passed · "
                  "fact checks passed"]
    for f in d.get("facts") or []:
        hedge = f" (disputed: said as “{html.escape(f.get('hedge') or '')}”)" if f.get("disputed") else ""
        urls = [str(e.get("url") or "") for e in f.get("evidence") or [] if e.get("url")][:2]
        lines += ["", f"<b>Fact {html.escape(str(f.get('id')))}</b>{hedge}", html.escape(f.get("statement") or "")]
        if urls:
            lines.append("Evidence: " + " · ".join(html.escape(u) for u in urls))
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


def reopen_item(db: Any, post: dict[str, Any], lane: Lane | None = None) -> None:
    """Puts the draft's Needs-you item back (review C3: drafts are listed nowhere else)."""
    from . import notifications
    from .notifications import actions_from
    lane = lane or lane_of(post.get("kind") or KIND)
    text, rows = _hooks(lane).card(db, post)
    notifications.post(db, notifications.NEEDS, item_key(post["id"], lane),
                       f"{lane.icon} Facebook {lane.noun} to review",
                       html.escape(db.run_label(post["run_id"])), actions=actions_from(rows), run=post["run_id"],
                       replace=True)


def _back(db: Any, post: dict[str, Any] | None) -> list[list[dict[str, str]]]:
    from .telegram_ui import HOME
    if post is None:
        return [[{"text": "🗓 Posting", "callback_data": "cposts:"}], [HOME]]
    return [[{"text": "🗓 Episode", "callback_data": f"cpost:{db.run_key(post['run_id'])}"}], [HOME]]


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
        return (f"{lane.icon} <b>Post this on Facebook?</b>\n\n{html.escape(db.run_label(post['run_id']))}\n\n"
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
        refuse = getattr(h, "refuse_booking", None)   # a lane's own last check (the photo card's photo: round 6, N4)
        why = refuse(db, post) if refuse else ""
        if why:
            text, rows = h.card(db, post, note=f"{lane.icon} Not booked: {html.escape(why)}")
            return text, rows + _back(db, post)
        detail = dict(post["detail"], approved_at=datetime.now(UTC).isoformat(), approved_rev=held["rev"])
        if dry_run:
            detail["dry_run_note"] = "Dry-run daemon: at its slot the request is recorded, not sent."
        if not db.update_scheduled_post(pid, "pending", due_at=held["slot"], detail=detail, expect=DRAFT):
            fresh = get(db, pid, lane.kind) or post
            text, rows = h.card(db, fresh, note="Nothing changed: it was decided meanwhile.")
            return text, rows + _back(db, fresh)
        from .content_ledger import record_booked
        record_booked(db, h.plan_for(detail, pid), pid)
        notifications.close_key(db, item_key(pid, lane))
        return _card_now(db, pid, "✅ <b>Approved · booked</b>", lane)
    if action == "skip":
        detail = dict(post["detail"], skipped_by="operator", reason="you skipped it")
        if not db.update_scheduled_post(pid, SKIPPED, detail=detail, expect=DRAFT):
            fresh = get(db, pid, lane.kind) or post
            text, rows = h.card(db, fresh, note="Nothing changed: it was decided meanwhile.")
            return text, rows + _back(db, fresh)
        notifications.close_key(db, item_key(pid, lane))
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
        return (f"✏️ <b>Edit text</b> · {html.escape(db.run_label(post['run_id']))}\n\n"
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
    from . import fact_sheet
    sheet = fact_sheet.used_sheet(d.get("topic_id") or "") or {}   # its on-subject facts (L2)
    text = full_text(body, d.get("sources") or sel.sources(sheet))
    problems = copy_problems(body, None, sel, sheet, run.get("script_payload") or {}) or \
        posted_text_problems(text) or ledger_problems(db, sel, text, f"fbtext:{post['id']}")
    if not problems:
        problems = fact_check(body, None, sheet) if sheet.get("facts") else ["its fact sheet cannot be read"]
    if problems:
        old, rows = card(db, post, note="⚠️ <b>Your text was not taken</b>, the post is unchanged:\n"
                                        + "\n".join(f"• {html.escape(p)}" for p in problems[:6])
                                        + "\nTap ✏️ Edit text to try again.")
        return old, rows + _back(db, post)
    detail = dict(d, text=text, trace=None, revision=int(d.get("revision") or 1) + 1, edited=True)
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


def publish_post(db: Any, publisher: Any, post: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    """Posts a booked text post (its slot has come) through `publisher` (MetaPublisher.publish_text) and records the
    receipt and, once published, the content ledger. Returns the publisher's result."""
    d = post["detail"]
    key = idempotency_key(post)
    res = publisher.publish_text(post["run_id"], d.get("topic_id") or "", d["text"], key, dry_run=dry_run)
    if res.get("status") == "published":
        from .content_ledger import record
        try:
            record(db, ledger_plan(_selection(d), d["text"], f"fbtext:{post['id']}"), "published")
        except Exception:   # noqa: BLE001 - a post that went out is never reported failed for its record
            log.exception("Content ledger: the Facebook text post %s posted but could not be recorded.", post["id"])
    return res
