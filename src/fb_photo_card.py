"""
src/fb_photo_card.py
====================
The Facebook photo fact card (QF-151 P1): one licensed real photograph with one fact drawn on it, a caption, from a
draft to a post. The binding spec is decisions FB-TEXT-POSTS-SPEC-2026-12-05 section 4 "P1" with
POSTING-STRATEGY-2026-12-05 section 4 (Saturday and Sunday at the Reel's other time; at most one non-Reel Facebook feed
post a day, carousels counted).

It is a lane of src/fb_text_post.py (fb_text_post.PHOTO_LANE): the selection of spare facts, the copy rules and both
fact checks, the content ledger's gate, the Needs-you card's decisions (one-use Approve & post bound to the exact
card, caption and slot; Skip and Undo skip; It posted / It didn't post), the slot rules, the posting claim and the
receipts are that module's. What is the card's own:

  episode      any published one whose sheet and photographs give a card, the topics in turn (src/fb_text_supply.py)
  slots        each FB_PHOTO_CARD_DAYS weekday (default Saturday and Sunday) at the Reel's other time (as a carousel
               day: post_schedule.carousel_time's rule); a weekday that is also a carousel day or a text post day is
               not used, and a day already holding a non-Reel Facebook feed post is not booked
  photo        one photograph from assets/<topic>/credits.json that the vision review marked "shows topic" (usable,
               safe, kept), on disk, traced to a credited real photo (ai_label.trace: never an AI still), whose
               credit is complete (credit_complete: its page and licence address), that is not the run's Reel cover or a
               carousel card photo, and that the content ledger's photo gate has not seen on another post. A topic
               with fewer than MIN_PHOTOS such photos gets no card (the text lane is separate). The photo is the one
               whose own record (title, description, categories, the vision review's reason) shares the most words
               with the fact: it shows the fact's subject
  fact         a spare verified, undisputed fact the run's Reel and carousel did not state and no post on the
               Page stated (fb_text_post's selection; never a belief or legend: a photo shows no myth), with a
               second spare fact as its context
  copy         the writer gives the overlay (one sentence of at most OVERLAY_WORDS words, number-led only with a
               figure the fact signs) and a 40-90 word caption in F1 structure that never repeats the overlay word
               for word; the overlay is held to the figure gate as drawn, the caption to every text post rule; both
               go through the two fact checks together
  card         drawn by the carousel's immersive slide (multi_format, the system's photo zone, ink ground and type
               roles: Facebook's copy, the subject in the kicker), the photo's credit set at its foot
               (multi_format.frame_credit: its lines and licence string; a CC BY-SA photo makes a CC BY-SA card), its
               contrast measured on the saved JPEG as delivered (still_layout: every line at its
               gate, or the card is not offered); its AI label is ai_label.assess_photos' (a real photo: none)
  publish_post MetaPublisher.publish_photos(kind "fb_photo", Facebook only): Upload-Post upload_photos with its
               idempotency key per post, revision and content; a dry-run daemon records the request, sends nothing
"""
from __future__ import annotations

import hashlib
import html
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from . import config, fb_text_post as ft, feed_budget, feed_faults, feed_switch, post_schedule

log = logging.getLogger(__name__)

KIND = "fb_photo"
CHANNEL = "upload-post:fb_photo"
LANE = ft.PHOTO_LANE
FORMAT = ft.PHOTO
OVERLAY_WORDS = 20      # spec P1: one fact line of at most 20 words
MIN_PHOTOS = 2          # spec P1 "Skip": a topic with fewer fitting photos gets no card
SUBJECT_WORDS = 2       # words of the fact a photo's record must name (one a word of the fact's own subject)
SUBJECT_LOOKS = 2       # vision looks per draft: the chosen photo, and on a "no" the next-ranked one (ruling F2)
CARD_DIR = "fb_photo"
PLATFORM = "facebook"


def enabled(db: Any) -> bool:
    return feed_switch.on(db, feed_switch.PHOTO)


# ------------------------------------------------------------------ slots
def slot_days(db: Any = None) -> list[str]:
    """The weekdays from FB_PHOTO_CARD_DAYS, without a day a carousel goes to Facebook
    (post_schedule.carousel_platforms) or a text post day (one non-Reel Facebook feed post a day, by construction)
    and without an unknown day (logged). `db`: where the text posts' switch is kept (feed_switch.on)."""
    taken = {d for d in post_schedule.WEEKDAYS if "facebook" in post_schedule.carousel_platforms(d, True)}
    taken |= set(ft.slot_days(db)) if feed_switch.on(db, feed_switch.TEXT) else set()
    out = []
    for item in config.FB_PHOTO_CARD_DAYS:
        day = item.strip()[:3]
        if day not in post_schedule.WEEKDAYS:
            log.warning("FB_PHOTO_CARD_DAYS: %r is not a weekday; it is not used.", item)
        elif day in taken:
            log.warning("FB_PHOTO_CARD_DAYS: %s already has a carousel or a text post, and Facebook gets one non-Reel "
                        "feed post a day; no photo card is booked on it.", day)
        elif day not in out:
            out.append(day)
    return out


def slot_on(day: date, db: Any = None) -> datetime | None:
    """The card's slot on `day`: the Reel's other time that day (the carousel's rule), on a card day."""
    if post_schedule.WEEKDAYS[day.weekday()] not in slot_days(db):
        return None
    times = post_schedule._times()
    return datetime.combine(day, times[(day.toordinal() + 1) % len(times)] if times else time(12), post_schedule.tz())


def slots_between(start: datetime, end: datetime, db: Any = None) -> list[datetime]:
    return ft.slots_between(start, end, on=lambda day: slot_on(day, db))


def slot_for(db: Any, post: dict[str, Any], now: datetime | None = None) -> datetime | None:
    """The slot a draft books: its own while it is ahead and its day is free, else the next free card slot."""
    now = now or datetime.now(UTC)
    own = post_schedule.booking_time(post["detail"].get("slot") or post.get("due_at"))
    later = slots_between(now + post_schedule.LEAD, now + timedelta(days=28), db)
    for slot in ([own] if own else []) + later:
        if slot >= now + post_schedule.LEAD and not ft.feed_day_taken(
                db, slot.astimezone(post_schedule.tz()).date(), exclude_id=ft.itself(post), at=slot):
            return slot
    return None


# ------------------------------------------------------------------ the photo
def _run_dir(run: dict[str, Any]) -> Path:
    if run.get("master_video_path"):
        return Path(run["master_video_path"]).parent
    return Path(config.OUTPUT_DIR) / str(run.get("run_id") or "")


def photo_words(entry: dict[str, Any]) -> set[str]:
    """What a photo's own record says it shows: its title, description, categories and the vision review's reason."""
    title = re.sub(r"^File:|\.[a-z]{3,4}$", "", str(entry.get("title") or ""), flags=re.IGNORECASE)
    review = entry.get("vision_review") or {}
    categories = " ".join(map(str, entry.get("categories") or []))
    text = " ".join([title, str(entry.get("description") or "")[:600], categories,
                     str(review.get("reason") or "")])
    return ft._content_words(text)


def _reviewed_real(entry: dict[str, Any], folder: Path) -> Path | None:
    """The photo's path when the vision review kept it as showing the topic and it traces to a credited real photo."""
    from .ai_label import trace
    review = entry.get("vision_review") or {}
    if str(review.get("shows_topic") or "").lower() != "yes" or any(review.get(k) is False
                                                                    for k in ("usable", "safe", "kept")):
        return None
    path = folder / str(entry.get("file") or "")
    if not entry.get("file") or not path.is_file():
        return None
    verdict, _ = trace(path)
    return path if verdict == "real" else None


def fitting_photos(db: Any, run: dict[str, Any], topic_id: str) -> tuple[list[dict[str, Any]], list[str]]:
    """([{"path", "entry", "words"}], why each other reviewed photo was left out): the photos a card may show."""
    from . import content_ledger
    from .credits import pool_images, rights_gap
    from .image_review import rights_held_text
    from .run_cost import run_context
    folder = Path(config.ASSETS_DIR) / topic_id
    run_dir = _run_dir(run)
    # the Reel cover's hero and the photos the run's carousel draws (round 4, ruling F6: an undrawn carousel reserves
    # nothing; its deck avoids the card's photo itself: carousel_lazy.draw's in_use guard)
    own = [p for p in [content_ledger.hero_photo(run_dir)] + content_ledger.carousel_photos(run_dir) if p]
    own_index = content_ledger._photo_index([{"detail": sig, "item_hash": sig["source_sha256"]}
                                             for sig in map(content_ledger.photo_signature, own) if sig])
    out, left = [], []
    for entry in pool_images(folder / "credits.json"):
        path = _reviewed_real(entry, folder)
        if path is None:
            continue
        sig = content_ledger.photo_signature(path)
        if sig and content_ledger._photo_hit(sig, own_index):
            left.append(f"{path.name}: the run's Reel cover or carousel shows it")
            continue
        used = content_ledger.photo_in_use(db, path, run.get("run_id") or "", kind=KIND)
        if used:
            left.append(f"{path.name}: {used}")
            continue
        if not credit_complete(path):
            left.append(f"{path.name}: its credit has no page or licence address to give")
            continue
        with run_context(run.get("run_id")):   # the rule a video's own photos are counted by, as it stands in this run
            gap = rights_gap(entry)
        if gap:
            left.append(f"{path.name}: {rights_held_text({gap: 1})}")
            continue
        out.append({"path": str(path), "entry": entry, "words": photo_words(entry)})
    return out, left


def credit_complete(photo: Path) -> bool:
    """Whether a photo whose licence asks for a credit has its page and its licence address to give (round 4, ruling
    F4). Whether it sets whole on the card is not asked: a card that cannot carry it on the image carries it as the
    caption's first lines."""
    from .multi_format import frame_credit
    credit = frame_credit(photo)
    return not credit["required"] or bool(credit["source"] and credit["license_url"])


# Words that never name what a photo shows (round 4, ruling F2): time and sequence, connectives, quantities
SUBJECT_STOP = frozenset({
    "until", "since", "after", "before", "during", "between", "around", "within", "without", "through", "throughout",
    "century", "centuries", "year", "years", "decade", "decades", "millennium", "period", "time", "times", "date",
    "dates", "dated", "first", "second", "third", "later", "early", "earlier", "late", "latest", "then", "when",
    "while", "which", "what", "these", "those", "there", "here", "also", "still", "only", "many", "much", "most",
    "more", "less", "each", "both", "other", "others", "such", "into", "onto", "upon", "toward", "towards", "across",
    "being", "were", "have", "having", "been", "would", "could", "should", "might", "made", "make", "used", "using",
    "number", "numbers", "several", "some", "approximately", "roughly", "nearly", "almost", "about", "known",
    "called", "named", "like", "however", "because", "although", "though", "whose", "where", "whom", "thus",
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november",
    "december", "thousand", "million", "hundred", "metres", "meters", "feet", "kilometres", "kilometers", "miles"})


def subject_words(text: str) -> set[str]:
    """A text's words that can name a subject: its content words without numbers, dates or SUBJECT_STOP."""
    return {w for w in ft._content_words(text) if not any(c.isdigit() for c in w) and w not in SUBJECT_STOP}


def common_words(sheet: dict[str, Any], topic_id: str = "") -> set[str]:
    """Words that name the topic rather than a fact's own subject: those in most of the sheet's facts (as
    fb_text_post.related counts them) and those of the topic's id. A photo sharing only these shows the topic, not
    the fact."""
    facts = [f for f in sheet.get("facts") or [] if isinstance(f, dict)]
    counts: dict[str, int] = {}
    for f in facts:
        for w in ft._content_words(str(f.get("statement") or "")):
            counts[w] = counts.get(w, 0) + 1
    return {w for w, n in counts.items() if n > max(2, len(facts) // 2)} | ft._content_words(topic_id.replace("_", " "))


def ranked_photos(fact: dict[str, Any], photos: list[dict[str, Any]], common: set[str] | frozenset = frozenset()
                  ) -> list[dict[str, Any]]:
    """The photos that may show the fact's subject, best first: at least SUBJECT_WORDS of the fact's subject words
    (subject_words: never a date, a number or a connective) in the photo's record (title, description, categories,
    the vision review's reason), one of them not one of the topic's `common` words; ranked by such words, then by all
    shared words, then the pool's order (its relevance)."""
    mine = subject_words(str(fact.get("statement") or ""))
    scored = [(len((mine & p["words"]) - common), len(mine & p["words"]), -i, p) for i, p in enumerate(photos)]
    return [s[3] for s in sorted(scored, key=lambda s: s[:3], reverse=True) if s[0] >= 1 and s[1] >= SUBJECT_WORDS]


def best_photo(fact: dict[str, Any], photos: list[dict[str, Any]], common: set[str] | frozenset = frozenset()
               ) -> dict[str, Any] | None:
    found = ranked_photos(fact, photos, common)
    return found[0] if found else None


class VisionUnavailable(RuntimeError):
    """Neither model gave the subject check a verdict: the slot is not drafted and the next pass tries again (round
    4, ruling F3), as when the writer cannot run."""


class SubjectVerdict(BaseModel):
    subject: str = ""                             # the fact's subject, named first (round 6, N2)
    shows: Literal["yes", "no", "uncertain"]
    reason: str


# A claim put forward rather than shown (round 6, S2: the photo card's own check; the text lane's F2 leads are
# fb_text_post.is_contested, unchanged): a proposed origin, a possibility, a suggestion, an etymology
_TENTATIVE = re.compile(
    r"\b(?:propos(?:ed|al|als|es)|may\s+(?:derive|have\s+derived|come|have\s+been|be)|might|possibl[ey]|perhaps"
    r"|suggest(?:ed|s|ion|ions)?|(?:is|are|was|were)\s+(?:thought|believed|said)\s+to|etymolog(?:y|ies|ical)"
    r"|hypothes(?:is|es|ized|ised)|theor(?:y|ies|ized|ised))\b", re.IGNORECASE)


def is_tentative(fact: dict[str, Any]) -> bool:
    """Whether a fact is a claim put forward rather than a visible fact: never a photo card's lead (a contested fact
    included: a belief, a legend or a revised view is never what a photo shows)."""
    return ft.is_contested(fact) or bool(_TENTATIVE.search(str(fact.get("statement") or "")))


SUBJECT_SYSTEM = """You check one photograph for a fact-checked history page before a fact is drawn on it. First
name the fact's own subject in a few words ("subject"): the specific thing the fact is about, not the topic or site
in general (for "brine was harvested at the surface until the 13th century" it is "surface brine harvesting", not
"the salt mine"). Then say whether the photograph VISIBLY shows that subject: the place, structure, object, document
or people the fact is about. "yes" only when that subject is in the pixels and can be identified as it; "no" when
the photograph shows something else (another part of the site, a different object, a general view where the subject
cannot be made out); "uncertain" when its identity cannot be established from the pixels and the caption. The
caption tells you what the archive says the photo is; judge what you see. Be strict: a wrong picture is worse than
no card."""


def confirm_subject(photo: dict[str, Any], fact: dict[str, Any]) -> tuple[bool, str]:
    """The vision look at the one chosen photo (round 2 ruling; image_review's call pattern: the free models, the
    archive caption inside the call's fence): (True, why) only on a "yes"; a "no" or "uncertain" is (False, why).
    No verdict from either model raises VisionUnavailable (the slot is tried again, never skipped for it)."""
    from pydantic import ValidationError

    from . import commons, free_llm, prompt_fence
    from .llm import LLMError, image_block, task, verdict_reason
    mark = prompt_fence.new_token()
    caption = prompt_fence.safe_caption(commons.caption(photo["entry"]))
    content: list[dict] = [
        {"type": "text", "text": f"Fact: {fact['statement']}" + chr(10) * 2 + prompt_fence.fence_note(mark)
                                 + chr(10) * 2 + f'Photo: <caption fence="{mark}">{caption}</caption fence="{mark}">'},
        image_block(Path(photo["path"]), 768),
        {"type": "text", "text": "Return one verdict: does this photograph visibly show the subject of the fact?"}]
    for role in ("checker", "writer"):
        try:
            with task("fb_photo_card_subject"):
                verdict = free_llm.call(SUBJECT_SYSTEM, content, SubjectVerdict, role=role, task_class="light",
                                        effort="medium", max_tokens=600)
            prompt_fence.check_reply(verdict, mark)
        except (LLMError, OSError, ValidationError) as e:
            log.warning("Photo card subject check on the %s model failed (%s).", role, e)
            continue
        why = verdict_reason(verdict.reason)
        named = " ".join(str(verdict.subject or "").split())[:80]
        return verdict.shows == "yes", (f"the vision check says {verdict.shows}"
                                        + (f" (subject: {named})" if named else "") + f": {why}")
    raise VisionUnavailable("the vision check could not run (no verdict from either model)")


@dataclass
class Choice:
    sel: ft.Selection
    photo: dict[str, Any]
    others: list[dict[str, Any]] = field(default_factory=list)   # the next-ranked photos of the same subject


def select(db: Any, run: dict[str, Any], sheet: dict[str, Any], used: set[str] | None = None
           ) -> tuple[Choice | None, str]:
    """(the card's facts and photo, "") or (None, why there is no card). `used`: the facts told already
    (fb_text_supply.used_ids; without it those the run's own Reel and carousel state)."""
    from .content_ledger import unused_facts
    topic_id = run.get("topic_id") or (run.get("script_payload") or {}).get("topic_id") or ""
    photos, left = fitting_photos(db, run, topic_id)
    if len(photos) < MIN_PHOTOS:
        why = f"its topic has {len(photos)} fitting photo(s); a photo card needs at least {MIN_PHOTOS}"
        return None, why + (f" ({'; '.join(left[:3])})" if left else "")
    used = ft.run_used(run, sheet) if used is None else used
    spare = [f for f in unused_facts(db, topic_id, PLATFORM, sheet=sheet)
             if f.get("id") not in used and ft.source_names(f, sheet) and not is_tentative(f)]
    leads = [f for f in spare if ft.well_sourced(f)]
    leads.sort(key=ft.is_flat)   # what a thing is comes after what is surprising about it
    common = common_words(sheet, topic_id)
    for lead in leads:
        found = ranked_photos(lead, photos, common)
        if found:
            context = [f for f in spare if f is not lead][:1]
            return Choice(ft.Selection(FORMAT, run["run_id"], topic_id, lead, context), found[0], found[1:]), ""
    if not leads:
        return None, "its run's fact sheet has no spare, well sourced fact not yet stated on Facebook"
    return None, "no spare verified fact has a fitting photo of its subject"


# ------------------------------------------------------------------ the copy
class PhotoCardDraft(BaseModel):
    overlay: ft._Sentence
    paragraphs: list[ft._Paragraph]


WRITER_SYSTEM = ft.WRITER_SYSTEM + """

This post is a photo card: also write the OVERLAY, the one line drawn on the photograph. It is one sentence of at most
20 words stating the LEAD fact only (list its id), never a question, no exclamation mark. It may begin with a number
only when that number is a figure the LEAD fact gives, whole, in its unit. The caption (the paragraphs) never repeats
the overlay word for word: it says the fact in other words and adds the context."""


def _starts_with_number(line: str) -> float | None:
    from . import fact_sheet
    from .script_engine import spelled_numbers
    first = (re.findall(r"[^\s]+", line.strip()) or [""])[0].strip("\"'“‘(")
    if re.match(r"\d", first):
        found = fact_sheet.numbers_in(line.strip()[:len(first) + 12])
        return found[0] if found else None
    got = spelled_numbers(first.lower())
    return got[0] if got else None


def overlay_problems(overlay: str, ids: list[str], sel: ft.Selection, body: str, run_payload: dict[str, Any]
                     ) -> list[str]:
    """The rules the drawn line is held to (spec P1): at most OVERLAY_WORDS words, the lead fact only, every number
    whole from it with its figure as signed (the figure gate on the drawn line), number-led only with a figure the
    fact signs, no bait, never a question, and never word for word in the caption or the run's own copy."""
    from . import bait_check, fact_sheet, figures
    from .figure_gate import figure_faults
    problems = []
    line = " ".join((overlay or "").split())
    if not line:
        return ["the card has no overlay line"]
    if ft.words(line) > OVERLAY_WORDS:
        problems.append(f"the overlay is {ft.words(line)} words; at most {OVERLAY_WORDS} are drawn")
    if line.endswith("?") or "!" in line:
        problems.append("the overlay is a statement: no question, no exclamation mark")
    if "#" in line or ft._LINK.search(line) or ft._EMOJI.search(line):
        problems.append("the overlay carries a hashtag, a link or an emoji")
    lead = sel.lead
    if ids != [lead["id"]]:
        problems.append(f"the overlay must state the lead fact {lead['id']} only (it cites {', '.join(ids) or 'none'})")
    signed_text = f"{lead['statement']} {lead.get('hedge') or ''}"
    supported = fact_sheet.numbers_in(signed_text) + ft._spelled(signed_text)
    for number in fact_sheet.numbers_in(line):
        if not fact_sheet._number_supported(number, supported):
            problems.append(f"the overlay's {number:g} is not in the lead fact")
    signed = [g for t in (lead["statement"], lead.get("hedge") or "") if t for g in figures.parse(t)]
    problems += [f"overlay figure: {x}" for x in figure_faults(line, signed)]
    first = _starts_with_number(line)
    # number-led only with a signed figure: a number in the lead fact's own (undisputed) statement (spec 3)
    if first is not None and not (signed and not lead.get("disputed")
                                  and fact_sheet._number_supported(first, fact_sheet.numbers_in(lead["statement"]))):
        problems.append("the overlay leads with a number, and the lead fact signs no such figure")
    bait = bait_check.bait_phrases(line, platform=PLATFORM)
    if bait:
        problems.append("engagement bait or clickbait on the overlay: " + ", ".join(bait))
    if ft._norm(line) and ft._norm(line) in ft._norm(body):
        problems.append("the caption repeats the overlay word for word")
    own = {ft._norm(s.group(0)) for t in ft.run_texts(run_payload) for s in ft._SENTENCE.finditer(t.replace("\n", " "))}
    if ft._norm(line) in own:
        problems.append("the overlay repeats the run's own copy word for word")
    return problems


def ledger_plan(sel: ft.Selection, text: str, post_key: str, photo: str):
    from .content_ledger import PostPlan
    return PostPlan(topic_id=sel.topic_id, kind=KIND, platforms=[PLATFORM], run_id=sel.run_id,
                    facts=[f["statement"] for f in sel.facts], caption=text, photos=[photo], post_key=post_key)


def write_copy(db: Any, choice: Choice, sheet: dict[str, Any], run: dict[str, Any], post_key: str,
               held: dict[str, Any] | None = None
               ) -> tuple[str | None, str | None, list[dict[str, Any]], list[str], dict[str, Any]]:
    """(the overlay, the caption's full text, its trace, [], the second reader's scores) once a draft passes every rule,
    the ledger's gate (fact, caption and photo), both fact checks and the second reader; else (None, None, trace, the
    last draft's problems, scores). One rewrite each (fb_text_post.written)."""
    from .content_ledger import check as ledger_check
    sel = choice.sel
    payload = run.get("script_payload") or {}
    title = str(payload.get("title") or run.get("topic_id") or "")
    wrote: list[str] = []

    def caption(draft: PhotoCardDraft) -> tuple[str, list[dict[str, Any]]]:
        return ft.assemble(ft.TextPostDraft(paragraphs=draft.paragraphs))

    def check(draft: PhotoCardDraft, done: set[str]) -> ft.Checked:
        body, trace = caption(draft)
        overlay, ids = " ".join(draft.overlay.text.split()), list(draft.overlay.fact_ids)
        text = ft.full_text(body, sel.sources(sheet))
        problems = overlay_problems(overlay, ids, sel, body, payload)
        problems += ft.copy_problems(body, trace, sel, sheet, payload)
        problems = problems or list(ledger_check(db, ledger_plan(sel, text, post_key, choice.photo["path"]),
                                                 label=getattr(db, "run_label", None)).reasons)
        both = [{"sentence": overlay, "fact_ids": ids, "trace_type": "domain_fact"}, *trace]
        return (problems or ft.fact_check(f"{overlay}\n\n{body}", both, sheet, done=done, writers=wrote), body,
                trace)
    draft, trace, problems, scores = ft.written(
        sel, lambda found: ft._write(WRITER_SYSTEM, ft._prompt(sel, title, found), PhotoCardDraft, "fb_photo_card"),
        check, PhotoCardDraft, held, wrote)
    if draft is None:
        return None, None, trace, problems, scores
    return " ".join(draft.overlay.text.split()), ft.full_text(caption(draft)[0], sel.sources(sheet)), trace, [], scores


# ------------------------------------------------------------------ the card
class CardRefused(ValueError):
    """The card could not be drawn to the design system's own record (a cut, an overlap, a line under its gate), or
    its credit or AI label is not as it must be: no card is offered."""


def _credit_font(cw: int, lines: list[str], width: int, d, most: int):
    """The credit role on the carousel canvas (its token sizes), the largest that sets the credit in at most `most`
    lines, each within the column: (font, drawn lines), or None when no size does."""
    from . import brand
    from .brand_system import role_sizes
    from .multi_format import FRAME_CREDIT_LINES, _credit_weight, _credit_wrap
    from .typography import role_font, text_size
    for tier, _size in enumerate(role_sizes("credit", "carousel", cw)):
        font = role_font(brand.DATA_FONT, "credit", "carousel", tier, width=cw, weight=_credit_weight(),
                         surface="photo card credit")
        drawn = [ln for line in lines for ln in _credit_wrap(d, line, font, width)]
        if len(drawn) <= min(most, FRAME_CREDIT_LINES) and all(text_size(d, ln, font)[0] <= width for ln in drawn):
            return font, drawn
    return None


def _draw_credit(im, lay, credit: dict[str, Any], margin: int, fill=None):
    """The photo's credit at the foot of the card (frame_credit_plates: each line planned to its target), recorded as
    the element "photo_credit". Returns the image, or None when the credit does not fit
    whole under the fact line (it is then the caption's first lines: spec P1 "on the image or the first caption
    line")."""
    from PIL import ImageDraw

    from . import brand
    from .multi_format import FRAME_CREDIT_LEADING, FRAME_CREDIT_PX, frame_credit_plates
    from .still_layout import union
    from .typography import record_contrast
    cw, chh = im.size
    d = ImageDraw.Draw(im)
    gap = round(24 * cw / 1080)   # plate_form's block.gap token: the credit is a block of its own
    above = max((e["box"][3] for e in lay.elements), default=0)
    zone_foot = lay.zone[3]
    from .brand_system import role_sizes

    def lead_of(px: float) -> int:
        return round(px * FRAME_CREDIT_LEADING / FRAME_CREDIT_PX)
    most = int((zone_foot - above - gap) // lead_of(min(role_sizes("credit", "carousel", cw))))
    fitted = _credit_font(cw, credit["lines"], cw - 2 * margin, d, most)
    if fitted is None:
        return None
    font, drawn = fitted
    lead = lead_of(font.size)
    top = zone_foot - lead * len(drawn)
    if top - above < gap:
        return None
    fill = fill or brand.STONE_LT
    # round 2: the system's text-ground block (plate_form's opaque INK plate)
    # behind the credit's lines, never lighter than the ground it covers
    from . import plate_form
    boxes = [d.textbbox((margin, top + k * lead), ln, font=font, anchor="la") for k, ln in enumerate(drawn)]
    lyr, plate_rec = plate_form.layer(im, [(b, fill, "credit") for b in boxes], form="block", safe=lay.zone)
    im = plate_form.with_block(im, lyr, im)
    im, plates = frame_credit_plates(im, margin, top, lead, drawn, font, fill)
    lay.plates["photo_credit"] = plates
    record_contrast(lay, "photo_credit", plates)
    lay.meta["credit"] = {"lines": credit["lines"], "drawn": drawn, "px": font.size, "fill": list(fill[:3]),
                          "plate": {k: plate_rec.get(k) for k in ("form", "blocks", "side_pad", "tier")},
                          "box": list(union([p.box for p in plates if not p.empty]))}
    return im


CREDIT_FILLS = ("STONE_LT", "BONE")   # the credit's tier, then the lighter tier above it (graphics._plan_gated's move)


def _platform_ratio(im, plates) -> float | None:
    """The credit's lowest ratio after the platform re-encode, measured as multi_format._delivered_contrast measures
    every element: on the card as saved (CAROUSEL_JPEG), then platform_encode."""
    from .multi_format import MultiFormatGenerator, _jpeg_like, platform_encode
    delivered = platform_encode(_jpeg_like(im, MultiFormatGenerator.CAROUSEL_JPEG))
    vals = [v for v in (p.measure(delivered) for p in plates if not p.empty) if v is not None]
    return min(vals) if vals else None


def _credit_on_card(im, lay, credit: dict[str, Any], margin: int) -> tuple[Any, list[dict[str, Any]]]:
    """The card with its credit drawn, when a tier of CREDIT_FILLS clears brand.TEXT_CONTRAST after the platform
    re-encode (round 2 ruling); else (None, the trials): the credit is then the caption's first lines. A failed trial
    leaves `lay` as it was."""
    from . import brand
    trials: list[dict[str, Any]] = []
    base = im.convert("RGB")
    for name in CREDIT_FILLS:
        n = len(lay.elements)
        drawn = _draw_credit(base.copy(), lay, credit, margin, getattr(brand, name))
        if drawn is None:
            trials.append({"fill": name, "fits": False})
            break
        ratio = _platform_ratio(drawn, lay.plates["photo_credit"])
        trials.append({"fill": name, "fits": True, "platform": round(ratio, 2) if ratio is not None else None})
        if ratio is not None and ratio >= brand.TEXT_CONTRAST:
            return drawn, trials
        del lay.elements[n:]
        lay.plates.pop("photo_credit", None)
        lay.meta.pop("credit", None)
    return None, trials


def card_path(run: dict[str, Any], post_id: int) -> Path:
    return _run_dir(run) / CARD_DIR / f"fb_photo_card_{post_id}.jpg"


def render(path: Path, photo: str, overlay: str, subject: str) -> dict[str, Any]:
    """Draws the card at `path` and keeps its record beside it (still_layout.json): the carousel's immersive slide on
    Facebook's copy (no masthead on an interior slide; the subject in the kicker), the overlay as its body, the
    photo's credit at its foot. Every element's ratio is measured again on the saved JPEG and after a platform
    re-encode (multi_format._delivered_contrast). Returns the record; CardRefused when it has a problem."""
    from . import still_layout
    from .multi_format import MultiFormatGenerator, _delivered_contrast, _render_state, frame_credit
    gen = MultiFormatGenerator()
    card = {"heading": "", "body": overlay}
    credit = frame_credit(photo)
    shown = Path(photo)
    _render_state.foot_credit = True     # the text leaves the credit its room at the foot
    try:
        im, lay, attempts = still_layout.drawn(lambda tight: gen._render_carousel_slide(
            "immersive", shown, shown, card, 1, 2, {}, "", True, tight=tight, subject=subject))
    finally:
        _render_state.foot_credit = False
    margin = gen._px(im.size[0])(gen.MARGIN)
    place = "none"
    trials: list[dict[str, Any]] = []
    if credit["required"]:
        drawn, trials = _credit_on_card(im, lay, credit, margin)
        im, place = (drawn, "image") if drawn is not None else (im, "caption")
    path.parent.mkdir(parents=True, exist_ok=True)
    gen._save_slide(im.convert("RGB"), path)
    _delivered_contrast(lay, path)
    recipe = {"renderer": "fb_photo_card.render", "archetype": "immersive", "photo": str(photo),
              "photo_next": str(photo), "card": card, "index": 1, "total": 2, "facebook": True, "subject": subject,
              "credit": credit.get("lines") or [], "credit_place": place, "license": credit.get("license") or "",
              "share_alike": bool(credit.get("share_alike")),
              "credit_drawn": (lay.meta.get("credit") or {}).get("drawn") or [], "credit_trials": trials,
              "credit_plate": (lay.meta.get("credit") or {}).get("plate")}
    entry = still_layout.save(path, lay, recipe, attempts)
    if entry["problems"]:
        raise CardRefused("its own record: " + "; ".join(entry["problems"][:3]))
    return entry


def credit_problems(entry: dict[str, Any], photo: str, text: str = "") -> list[str]:
    """Whether the post carries its photo's credit as multi_format.frame_credit writes it: the same
    lines, the licence string word for word, a CC BY-SA photo's card under CC BY-SA (its own licence line), drawn on
    the card (its record) or, where it does not fit there whole, as the first lines of the caption `text`."""
    from .multi_format import FRAME_SHARE_ALIKE, frame_credit
    credit = frame_credit(photo)
    if not credit["required"]:
        return []
    recipe = entry.get("recipe") or {}
    if recipe.get("credit_place") == "caption":
        head = text.splitlines()[:len(credit["lines"])]
        drawn = " · ".join(head) if head == credit["lines"] else ""
        where = "the caption's first lines"
    else:
        drawn = " ".join(recipe.get("credit_drawn") or [])
        where = "the card"

    def flat(s: str) -> str:   # wrapping may break a line inside an address: compare the characters
        return re.sub(r"[\s·]+", "", s)
    out = []
    if flat(drawn) != flat(" ".join(credit["lines"])):
        out.append(f"the credit on {where} is not the photo's credit as its licence asks it")
    if credit["license"] and credit["license"] not in drawn:
        out.append(f"the licence string {credit['license']!r} is not on {where}")
    if credit["share_alike"] and f"This frame: {FRAME_SHARE_ALIKE[0]}" not in drawn:
        out.append("a CC BY-SA photo's card is not marked CC BY-SA")
    return out


def ai_record(path: Path) -> dict[str, Any]:
    """The card's AI label, as the publisher computes it (ai_label.assess_photos): a real photo carries none."""
    from .ai_label import assess_photos
    label = assess_photos([path])
    return {"on": bool(label["on"]), "facebook_hold": bool(label["facebook_hold"]),
            "reasons": list(label.get("reasons") or [])[:3]}


def file_sha(path: str | Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


# ------------------------------------------------------------------ drafts
Offer = tuple[Choice, dict[str, Any], dict[str, Any], str]


def find(db: Any, slot: datetime, later: list[Any] | None = None) -> tuple[Offer | None, str]:
    """((the facts and photo, their run, their sheet, ""), "") from the first episode in turn that gives a card for
    `slot`, or (None, why none does: the first episode's reason). `later`: what other days are planned to carry."""
    from . import fb_text_supply as supply
    day, made, reason = slot.astimezone(post_schedule.tz()).date(), [*supply.told(db), *(later or [])], ""
    for e in supply.rotation(db, day, made):
        try:
            sheet = supply.sheet_of(e.topic_id)
            if not sheet.get("facts") or supply.kept_off(db, e, slot, made):
                continue
            choice, why = select(db, e.run, sheet, supply.used_ids(db, e, sheet, made, day))
            if choice:
                supply.mark_care(db, choice.sel)
                return (choice, e.run, sheet, ""), ""
            reason = reason or why
        except Exception as error:   # noqa: BLE001 - one bad sheet or photo pool costs its topic
            feed_faults.note(f"the facts or photos of {e.topic_id}", error)
    return None, reason or "no episode has a spare fact with a photo of its subject"


def offers(db: Any, now: datetime, end: datetime) -> list[tuple[datetime, Offer | None]]:
    """[(slot, what its card is made from or None)] for each card slot from now to `end` whose day has no post yet."""
    from . import fb_text_supply as supply
    out: list[tuple[datetime, Offer | None]] = []
    for slot in slots_between(now + post_schedule.LEAD, end, db):
        day = slot.astimezone(post_schedule.tz()).date()
        if ft.slot_open(db, slot, KIND) and not ft.day_drafted(db, day) and not ft.feed_day_taken(
                db, day, at=slot, now=now):
            begun = feed_budget.kept(db, feed_budget.what(KIND, slot))   # what an outage left half checked goes on
            out.append((slot, begun[0] if begun else find(db, slot, [supply.virtual(o, s) for s, o in out if o])[0]))
    return out


def another(db: Any, slot: datetime, failed: Any, later: list[Any]) -> Offer | None:
    """Another card for a slot whose draft did not pass its checks."""
    return find(db, slot, later)[0]


def make_other(db: Any, post: dict[str, Any]) -> dict[str, Any] | None:
    """Another card for the day of `post` (Swap), or None when no other episode gives one."""
    slot = post_schedule.booking_time(post["detail"].get("slot") or post.get("due_at"))
    if slot is None:
        return None
    begun = feed_budget.kept(db, feed_budget.what(KIND, slot, ft.stands_for(post)))
    offer = begun[0] if begun else find(db, slot)[0]
    return make_draft(db, slot, offer, replaces=ft.stands_for(post)) if offer else None


def make_draft(db: Any, slot: datetime, offer: Offer, replaces: int | None = None) -> dict[str, Any] | None:
    """Drafts the photo card of `slot` from what `find` gave it: the scheduled_posts row (status "draft" when drawn and
    checked, "skipped" with its reason when the photo was not confirmed, the copy failed or the card could not be drawn
    to its record), or None when the slot is closed (fb_text_post.slot_open). `replaces`: the card it is offered instead
    of (Swap)."""
    if replaces is None and not ft.slot_open(db, slot, KIND):
        return None
    choice, run, sheet, _ = offer
    name = feed_budget.what(KIND, slot, replaces)
    held = feed_budget.take(db, name, offer) or {}
    detail: dict[str, Any] = {"slot": slot.astimezone(UTC).isoformat(), "format": FORMAT.code, "run_id": run["run_id"],
                              "topic_id": choice.sel.topic_id, "revision": 1, "made_at": datetime.now(UTC).isoformat(),
                              "care": choice.sel.care, "sensitive": choice.sel.sensitive,
                              **({"replaces": replaces} if replaces is not None else {})}
    post_id = db.add_scheduled_post(run["run_id"], KIND, detail["slot"], [], status=ft.DRAFT)
    try:
        checks = list(held.get("looks") or [])
        shown, seen = (checks[-1]["shows"], checks[-1]["why"]) if checks else (False, "")
        for photo in [] if checks else [choice.photo, *choice.others][:SUBJECT_LOOKS]:   # on a "no", the next one, once
            shown, seen = confirm_subject(photo, choice.sel.lead)
            checks.append({"photo": Path(photo["path"]).name, "shows": shown, "why": seen})
            if shown or "says no" not in seen:
                break
    except Exception:
        # no verdict (an outage) or any error: the slot is not drafted, so the next planning pass tries it again
        # (round 4, ruling F3); never a textless draft holding the slot
        with db._conn() as conn:
            conn.execute("DELETE FROM scheduled_posts WHERE id = ? AND status = ?", (post_id, ft.DRAFT))
        raise
    if shown:
        choice.photo = next(p for p in [choice.photo, *choice.others] if Path(p["path"]).name == checks[-1]["photo"])
    detail["subject_check"] = {"photo": checks[-1]["photo"], "fact": choice.sel.lead.get("id"), "shows": shown,
                               "why": seen, "looks": checks}
    if not shown:   # the photo must visibly show the fact's subject: unconfirmed -> no card, said why
        db.update_scheduled_post(post_id, ft.SKIPPED, detail=dict(detail, reason=f"its photo was not confirmed to show "
                                                                                 f"the fact's subject ({seen})"[:400]))
        return ft.get(db, post_id, KIND)
    sel = choice.sel
    detail["facts"] = [{k: f.get(k) for k in ("id", "statement", "hedge", "disputed", "evidence")} for f in sel.facts]
    detail["sources"] = sel.sources(sheet)
    detail["photo"] = choice.photo["path"]
    try:
        overlay, text, trace, problems, scores = write_copy(db, choice, sheet, run, f"fbphoto:{post_id}", held)
    except Exception as e:
        feed_budget.keep(db, name, offer, {**(getattr(e, "state", None) or {}), "looks": checks})
        # the writer or a checker could not run: the slot is not drafted, so the next planning pass tries it again
        with db._conn() as conn:
            conn.execute("DELETE FROM scheduled_posts WHERE id = ? AND status = ?", (post_id, ft.DRAFT))
        raise
    if text is None or overlay is None:   # write_copy returns both or neither
        db.update_scheduled_post(post_id, ft.SKIPPED, detail=dict(detail, reason="the writer's drafts failed the "
                                                                                 "checks", problems=problems[:8],
                                                                  reader=scores))
        return ft.get(db, post_id, KIND)
    path = card_path(run, post_id)
    subject = _subject(run)
    try:
        entry = render(path, choice.photo["path"], overlay, subject)
        if entry["recipe"]["credit_place"] == "caption":   # too long to set whole on the card: the caption's head
            text = with_credit(entry["recipe"]["credit"], text)
        problems = credit_problems(entry, choice.photo["path"], text)
        label = ai_record(path)
        if label["on"] or label["facebook_hold"]:
            problems.append("its AI label would be on (" + "; ".join(label["reasons"]) + "): a card shows a real photo")
        if problems:
            raise CardRefused("; ".join(problems))
    except Exception as e:   # noqa: BLE001 - a card that cannot be drawn to its record is not offered, said why
        from .typography import LayoutError
        if not isinstance(e, (CardRefused, LayoutError)):
            log.exception("Photo card %s could not be drawn.", post_id)
        db.update_scheduled_post(post_id, ft.SKIPPED, detail=dict(detail, overlay=overlay, text=text, trace=trace,
                                                                  reason=f"the card could not be drawn: {e}"[:400]))
        return ft.get(db, post_id, KIND)
    ratios = [e.get("contrast") for e in entry["elements"] if isinstance(e.get("contrast"), (int, float))]
    body = ft.body_of(text)
    detail.update(reader=scores, hook=overlay, words=ft.words(body))
    detail.update(overlay=overlay, text=text, trace=trace, checked=True, card=str(path), card_sha=file_sha(path),
                  credit=entry["recipe"]["credit"], credit_place=entry["recipe"]["credit_place"],
                  license=entry["recipe"]["license"],
                  share_alike=entry["recipe"]["share_alike"], ai_label=label,
                  contrast_min=round(min(ratios), 2) if ratios else None)
    db.update_scheduled_post(post_id, ft.DRAFT, detail=detail)
    return ft.get(db, post_id, KIND)


def with_credit(lines: list[str], text: str) -> str:
    """The caption with the photo's credit as its first lines (spec P1: "or the first caption line")."""
    return chr(10).join(lines) + chr(10) * 2 + text


def _subject(run: dict[str, Any]) -> str:
    from .multi_format import standalone_subject
    try:
        return standalone_subject(run.get("script_payload") or {}) or ""
    except Exception:   # noqa: BLE001 - the kicker is a label; a card without it is still the design system's
        return ""


def plan_drafts(db: Any, now: datetime | None = None, say: Any = None) -> list[int]:
    return ft.plan_drafts(db, now, say=say, lane=LANE)


# ------------------------------------------------------------------ the lane's hooks (fb_text_post.handle)
def content_sha(post: dict[str, Any]) -> str:
    """What an Approve & post confirmation is bound to besides the slot: the caption, the overlay and the card's
    bytes (a card drawn again is a different card)."""
    d = post.get("detail") or {}
    return ft.text_sha(f"{d.get('text') or ''}\n{d.get('overlay') or ''}\n{file_sha(d.get('card') or '')}")


def photo_repeat(db: Any, post: dict[str, Any]) -> str:
    """Why the card's photo repeats another post's (the content ledger's photo gate, its own rows aside), or "": checked
    again at approval (refuse_booking) and at posting (round 6, N4: a same-topic carousel or card may have shown it
    since the draft, which had no ledger rows yet)."""
    import dataclasses

    from .content_ledger import check
    d = post.get("detail") or {}
    if not d.get("photo"):
        return ""
    probe = dataclasses.replace(plan_for(d, post["id"]), facts=[], caption="", captions={})
    return "; ".join(check(db, probe, label=getattr(db, "run_label", None)).reasons)


def refuse_booking(db: Any, post: dict[str, Any]) -> str:
    """The lane hook fb_text_post.handle asks before booking an approved card: a reason refuses it."""
    return photo_repeat(db, post)


def plan_for(detail: dict[str, Any], post_id: int):
    return ledger_plan(ft._selection(detail), detail["text"], f"fbphoto:{post_id}", detail["photo"])


def confirm_body(db: Any, post: dict[str, Any], mode: str = "") -> str:
    d = post["detail"]
    return (f"with the card's photo, its line and its credit, and this caption word for word:{mode}\n"
            + ft._block(d["overlay"]) + ft._block(d["text"]))


def caption_body(d: dict[str, Any]) -> str:
    """The caption as written and checked: without the credit lines it may open with, and its source line."""
    text = d.get("text") or ""
    if d.get("credit_place") == "caption" and d.get("credit"):
        text = text.split(chr(10) * 2, 1)[-1]
    return ft.body_of(text)


def _credit_line(d: dict[str, Any]) -> str:
    lines = d.get("credit") or []
    if lines:
        return "\n".join(lines)
    return f"none needed ({d.get('license') or 'its licence asks for none'})"


def card(db: Any, post: dict[str, Any], note: str = "", photo: bool = False) -> tuple[str, list[list[dict[str, str]]]]:
    """The photo card's review card: the line drawn on it, its credit, the caption word for word, its facts, the
    photo and its checks; `photo`: the shorter caption sent with the card's image (its own screen)."""
    from .telegram_ui import button
    d = ft._detail(post)
    status = post.get("status") or ft.DRAFT
    lines = [f"{LANE.icon} <b>Facebook photo card</b> · {FORMAT.code} {html.escape(FORMAT.name)}",
             html.escape(db.run_label(post["run_id"]))]
    if note:
        lines += ["", note]
    slot = slot_for(db, post) if status == ft.DRAFT else post_schedule.booking_time(post.get("due_at"))
    lines.append(f"🗓 <b>Slot:</b> {html.escape(post_schedule.fmt(slot)) if slot else 'no free slot ahead'}"
                 + (f" · {ft.STATUS_WORDS.get(status, status)}" if status != ft.DRAFT else ""))
    if d.get("overlay") and not photo:   # on its own screen the image shows the line and its credit
        where = "first in the caption" if d.get("credit_place") == "caption" else "on the card"
        lines += ["", "<b>On the card</b>", ft._block(d["overlay"]), f"<b>Credit ({where})</b>",
                  ft._block(_credit_line(d))]
    if d.get("text"):
        lines += ["", "<b>The caption, word for word</b>", ft._block(d["text"], expandable=True)]
        if d.get("checked"):
            label = "AI label: none (a real photo)" if not (d.get("ai_label") or {}).get("on") else "AI label: on"
            lines.append(f"{ft.words(caption_body(d))} words ({FORMAT.min_words}-{FORMAT.max_words}) · bait "
                         f"check passed · fact checks passed · contrast {d.get('contrast_min')}:1 at least · {label}")
            lines += ft.read_lines(d)
    check = d.get("subject_check") or {}
    if check.get("why"):   # round 6 (N1): what the vision look saw, for the human who approves the image
        lines.append(f"🔎 <b>Subject check</b> ({html.escape(str(check.get('photo') or ''))}): "
                     + html.escape(str(check["why"])[:300]))
    if not photo:
        for f in d.get("facts") or []:
            urls = [str(e.get("url") or "") for e in f.get("evidence") or [] if e.get("url")][:2]
            lines += ["", f"<b>Fact {html.escape(str(f.get('id')))}</b>", html.escape(f.get("statement") or "")]
            if urls:
                lines.append("Evidence: " + " · ".join(html.escape(u) for u in urls))
        if d.get("photo"):
            lines.append(f"Photo: {html.escape(Path(d['photo']).name)}"
                         + (" · CC BY-SA card" if d.get("share_alike") else ""))
    if status == ft.SKIPPED and d.get("reason"):
        lines += ["", f"⏭ Not offered: {html.escape(d['reason'])}"]
        lines += [f"• {html.escape(p)}" for p in (d.get("problems") or [])[:4]]
    if d.get("dry_run_note") and status in ("pending", "simulated"):
        lines += ["", html.escape(d["dry_run_note"])]
    rows: list[list[dict[str, str]]] = []
    pid = post["id"]
    if status == ft.DRAFT and d.get("text"):
        rows.append([button("✅ Approve & post", f"fbpask:{pid}")])
        rows.append(([] if photo else [button("🏞 See the card", f"fbp:{pid}")]) + [button("⏭ Skip", f"fbpskip:{pid}")])
    elif status == ft.SKIPPED and d.get("text") and d.get("skipped_by") == "operator" and slot_for(db, post):
        rows.append([button("↩️ Undo skip", f"fbpundo:{pid}")])
    elif status == "pending":
        rows.append([button("⏹ Cancel photo card", f"cancelask:{pid}")])
    elif status == "unknown":
        lines += ["", "Its upload never answered. Check the Facebook Page, then say whether it is there."]
        rows.append([button("✅ It posted", f"fbpok:{pid}"), button("🔁 It didn't post", f"fbpno:{pid}")])
    return "\n".join(lines), rows


CAPTION_LIMIT = 1024   # Telegram's photo caption


def screen(db: Any, post: dict[str, Any], send_photo: Any, back: list) -> bool:
    """The card's own screen: its image with the review caption and buttons (True when sent; False when there is no
    card to show or its caption would not fit a photo message: the text card is shown instead)."""
    path = Path(str((post.get("detail") or {}).get("card") or ""))
    if not path.is_file():
        return False
    from .telegram_pages import shown_len, truncate
    text, rows = card(db, post, photo=True)
    if shown_len(text) > CAPTION_LIMIT:   # the image with its slot and buttons; the words stay on its review card
        head, _ = card(db, dict(post, detail={k: v for k, v in post["detail"].items() if k != "text"}), photo=True)
        text = head + chr(10) * 2 + "Its caption, word for word, is on Facebook week and on the page that asks you."
    # G10's entity-aware cut (cand14 review N4): never inside a tag or an entity, its open tags closed
    return bool(send_photo(path, truncate(text, CAPTION_LIMIT), rows + back))


# ------------------------------------------------------------------ posting
def retry_tag(post: dict[str, Any]) -> str:
    """The request's own part of its idempotency key (publish_photos: <run>-fb_photo-1-<tag>): the post, its revision
    and its content, so a database reset that reuses row ids never reuses a key."""
    d = post["detail"]
    return f"p{post['id']}-r{d.get('revision') or 1}-{content_sha(post)[:8]}"


def publish_post(db: Any, publisher: Any, post: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    """Posts a booked photo card (its slot has come) through `publisher` (MetaPublisher.publish_photos, Facebook
    only: Upload-Post upload_photos) and records the content ledger once it is published."""
    d = post["detail"]
    if file_sha(d.get("card") or "") != d.get("card_sha"):   # round 4 (F5): the image approved, or nothing
        why = "the card changed since you approved it, so it was held and not posted"
        db.record_publication(d.get("topic_id") or "", post["run_id"], CHANNEL, "failed", {"error": why})
        return {"status": "failed", "error": why}
    changed = ft.not_as_approved(post, content_sha(post))
    if changed:
        db.record_publication(d.get("topic_id") or "", post["run_id"], CHANNEL, "failed", {"error": changed})
        return {"status": "failed", "error": changed}
    repeat = photo_repeat(db, post)   # round 6 (N4): another post showed its photo since it was drafted
    if repeat:
        why = f"held and not posted: {repeat}"
        db.record_publication(d.get("topic_id") or "", post["run_id"], CHANNEL, "failed", {"error": why})
        return {"status": "failed", "error": why}
    res = publisher.publish_photos(post["run_id"], d.get("topic_id") or "", KIND, [d["card"]], caption=d["text"],
                                   platforms=[PLATFORM], dry_run=dry_run, retry_tag=retry_tag(post))
    if res.get("status") == "published":
        from .content_ledger import record
        try:
            record(db, plan_for(d, post["id"]), "published")
        except Exception:   # noqa: BLE001 - a post that went out is never reported failed for its record
            log.exception("Content ledger: the Facebook photo card %s posted but could not be recorded.", post["id"])
    return res
