"""
src/publishable.py
==================
What one Approve publishes, as the exact strings each platform receives (QF-43).

The writer's copy (title, captions, first comment, hashtags, YouTube title and description) reached publication with
shape checks only, and part of it was never shown: the review card showed the caption before the illustration
disclosure and the carousel clean-up, and not the YouTube title, description, tags or the carousel alt texts.

  ENVELOPE_FIELDS     the allowlist: every metadata field a Reel envelope may carry, each mapped to the card lines
                      that show it (RECORDED_ONLY fields are kept for the record and posted by no publisher)
  envelope_metadata   the envelope's metadata, built from the allowlisted payload fields only, with the hashtags
                      restricted to the topic's candidate list (hashtag_candidates)
  card_copy           {label: exact final string}, computed with the publishers' own field builders
  card_record         what the review card showed (stored under "review-copy" when the card is sent)
  check_envelope      raises when an envelope field is outside the allowlist or differs from what the card showed

Topic-agnostic: the hashtag candidates come from the topic's own record (its hashtag list and its names).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .post_schedule import CAROUSEL_PLATFORMS

# Envelope metadata field -> the card labels that show it, word for word. A field added to the envelope without a
# card line is refused by check_envelope (the allowlist cannot drift from the card).
ENVELOPE_FIELDS: dict[str, tuple[str, ...]] = {
    "title": ("reel.title", "short.title"),
    "caption": ("reel.caption", "reel.facebook_caption", "short.description"),
    "hashtags": ("hashtags", "short.tags"),
    "first_comment": ("reel.first_comment", "short.first_comment"),
    "youtube_title": ("youtube.title",),
    "description": ("youtube.description",),
    "tags": ("youtube.tags",),
}
# Kept in the envelope for the record; no publisher posts them as text (the AI label is a platform flag derived from
# the post's media and the setting, src/ai_label.py, never from the writer).
RECORDED_ONLY = ("location", "meta_topic_categories", "is_ai_generated")
# The payload fields a post's text is made from (the writer's, or an operator's edit of them).
PUBLISHABLE_FIELDS = ("title", "caption", "carousel_caption", "first_comment", "hashtags", "youtube_title",
                      "description", "tags")

REVIEW_COPY = "review-copy"          # telegram_state namespace: what each run's review card showed
# r5 (2026-12-19): who wrote a card's copy, and from what. A release that changes how the post text is written (the
# Facebook opening and the credit authors, 74fd2b0d) made every card sent before it read as "post text needs
# attention", the words of an edit after review. BUILT_BY is the release that wrote the copy (release_info), MADE_FROM
# a digest of the payload fields the copy is written from (COPY_SOURCES): the same text with a different copy is a
# change of code, never an edit. made_before_release reads them.
BUILT_BY, MADE_FROM = "built_by", "made_from"
MADE_BEFORE_RELEASE = "made_before_release"   # checked_review_copy's flag on such a card's error
# Lander ruling r5 (2026-12-19): an approved booking posts exactly the copy the operator approved (the record's "copy"),
# never a rebuild by a later release's builders (rc82 ordered Facebook's text differently and blocked the approved Gol
# Gumbaz Reel). build_envelope puts the approved strings in the metadata under this key; the publishers' field
# builders send them (publisher._approved_text). The checks still run on them: post_problems, lengths, credits; an
# edit after approval is refused by the approval's binding (telegram_state.publication_problem).
APPROVED_COPY = "approved_copy"
# rc91: the same post as short captions with one credit line (short_copy), shown on the card beside "copy" and approved
# with it. It is posted only while the credits page it names is live and complete (short_copy_now); else "copy" is.
SHORT_COPY = "short_copy"
OUR_EDIT_SAID = "our_edit_said"   # its lines name the licence of our own edit (rc92); a card without it is earlier
COPY_SOURCES = PUBLISHABLE_FIELDS + ("location", "meta_topic_categories", "narration_script", "delivery_profile",
                                     "topic_id")
HASHTAGS_MIN, HASHTAGS_MAX = 3, 5    # Instagram allows at most 5 per post
NAME_TAG_MAX = 25                    # characters of a hashtag made from one of the topic's names, "#" included

_TAG = re.compile(r"(?<![\w&/#])#([^\W\d_]\w*)")
_HASHTAG_ONLY_LINE = re.compile(r"^(?:\s*#\w+)+\s*$")
_TRAILING_HASHTAGS = re.compile(r"(?:\s+#\w+)+\s*$")


def _key(tag: str) -> str:
    return str(tag or "").strip().lstrip("#").casefold()


def _camel(name: Any) -> str:
    """'Derinkuyu Underground City' -> '#DerinkuyuUndergroundCity' ("" for nothing usable)."""
    words = re.findall(r"[^\W_]+", str(name or ""))
    if words and words[0].casefold() == "the":
        words = words[1:]
    tag = "".join(w[:1].upper() + w[1:] for w in words)
    return f"#{tag}" if tag and not tag[0].isdigit() else ""


def hashtag_candidates(topic: dict[str, Any] | None) -> list[str]:
    """The hashtags a post on `topic` may carry: the topic record's own list (generic engagement tags removed), then
    one tag for each of its names (its title, place, city, region, country, sub-theme). [] without a record."""
    if not topic:
        return []
    from .script_engine import GENERIC_HASHTAGS
    loc = topic.get("location") or {}
    names: list[Any] = []
    title = str(topic.get("title") or "").split(":")[0]   # "Göbekli Tepe: The 11,000-Year-Old Sanctuary" -> its name
    for value in (title, loc.get("name"), loc.get("city"), loc.get("region"), loc.get("country"),
                  topic.get("sub_theme")):
        names += re.split(r"[,/;]", value) if isinstance(value, str) else []
    out: list[str] = []
    seen = set()
    named = [t for t in (_camel(n) for n in names) if len(t) <= NAME_TAG_MAX]   # a long title makes no hashtag
    for tag in [str(h).strip() for h in topic.get("hashtags") or []] + named:
        if not _TAG.fullmatch(tag) or tag.lower() in GENERIC_HASHTAGS or _key(tag) in seen:
            continue
        seen.add(_key(tag))
        out.append(tag)
    return out


def publishable_hashtags(written: Iterable[Any], candidates: list[str]) -> tuple[list[str], list[str]]:
    """(the hashtags posted, the written ones left out). The writer's tags that are on the candidate list, in its
    order (spelled as the list spells them), topped up from the list to HASHTAGS_MIN, at most HASHTAGS_MAX."""
    allowed = {_key(c): c for c in candidates}
    kept: list[str] = []
    dropped: list[str] = []
    for tag in [str(t).strip() for t in written or []]:
        if _key(tag) in allowed and allowed[_key(tag)] not in kept:
            kept.append(allowed[_key(tag)])
        elif tag and _key(tag) not in allowed:
            dropped.append(tag)
    for tag in candidates:
        if len(kept) >= HASHTAGS_MIN:
            break
        if tag not in kept:
            kept.append(tag)
    return kept[:HASHTAGS_MAX], dropped


def retag(text: str, final: list[str]) -> str:
    """`text` carrying no hashtag outside `final`: its hashtag line (a line of tags, or a run of them closing a
    line) becomes `final`; any other hashtag loses its "#" and stays as a word, so no sentence is cut. Credit
    lines go as they are (QF-42 sanitises them at ingest)."""
    if not text:
        return text or ""
    from .credits import is_attribution_line
    keep = {_key(t) for t in final}
    out: list[str] = []
    placed = False
    for line in text.splitlines():
        if is_attribution_line(line):
            out.append(line)
            continue
        if _HASHTAG_ONLY_LINE.match(line):
            if not placed and final:
                out.append(" ".join(final))
                placed = True
            continue
        trailing = _TRAILING_HASHTAGS.search(line)
        if trailing and trailing.start() > 0:
            out.append(_TAG.sub(lambda m: m.group(0) if _key(m.group(1)) in keep else m.group(1),
                                line[:trailing.start()]).rstrip())
            if not placed and final:
                out.append(" ".join(final))
                placed = True
            continue
        out.append(_TAG.sub(lambda m: m.group(0) if _key(m.group(1)) in keep else m.group(1), line))
    return "\n".join(out)


def topic_for(db: Any, topic_id: str) -> dict[str, Any] | None:
    getter = getattr(db, "get_topic_by_id", None)
    if not callable(getter) or not topic_id:
        return None
    try:
        return getter(topic_id)
    except (sqlite3.Error, ValueError, TypeError):  # an unreadable record gives no candidates: no writer hashtag is posted
        return None


def run_units(payload: dict[str, Any]):
    """The posted text's unit writer: each figure's unit in the run's one form (typography.UNIT_FORM_RULE, lander
    ruling R11), read from the payload's narration as every drawn surface reads it."""
    from .typography import run_unit_forms, house_units
    forms = run_unit_forms(str(payload.get("narration_script") or ""))
    return lambda text: house_units(str(text or ""), forms) if text else (text or "")


def envelope_metadata(payload: dict[str, Any], topic: dict[str, Any] | None,
                      ai_label: dict[str, Any] | None = None) -> dict[str, Any]:
    """A Reel envelope's metadata, from the allowlisted payload fields only. `ai_label`: the post's AI label as
    derived from its media (ai_label.assess_video, QF-65a); without one, the setting alone (META_IS_AI_GENERATED)."""
    from .config import META_IS_AI_GENERATED
    from .publisher import with_disclosure
    from .bait_check import strip_bait
    final, _ = publishable_hashtags(payload.get("hashtags") or [], hashtag_candidates(topic))
    units = run_units(payload)
    # Release bait check (2026-12-05): a bait sentence an earlier script, a cached one or an operator's edit still
    # carries is removed where that is safe (bait_check.strip_bait), so the card shows and Approve posts the same
    # text; bait that cannot be removed safely holds the post (post_problems, check_envelope).

    def unbait(text: Any) -> str:
        return strip_bait(str(text or ""))[0]
    return {
        "title": retag(units(payload["title"]), final),
        "caption": with_disclosure(retag(units(unbait(payload["caption"])), final), payload),
        "location": payload.get("location", {}),
        "hashtags": final,
        "meta_topic_categories": payload.get("meta_topic_categories", []),
        "first_comment": retag(units(unbait(payload.get("first_comment", ""))), final),
        "is_ai_generated": bool(ai_label.get("on")) if isinstance(ai_label, dict) else META_IS_AI_GENERATED,
        "youtube_title": retag(units(payload.get("youtube_title", "")), final),
        "description": (with_disclosure(retag(units(unbait(payload.get("description", ""))), final), payload)
                        if payload.get("description") else ""),
        "tags": list(payload.get("tags") or []),
    }


def is_documentary(payload: dict[str, Any]) -> bool:
    """Whether the run posts as the 16:9 documentary (to YouTube) rather than as the Reel."""
    from .delivery_profiles import get_delivery_profile
    try:
        return get_delivery_profile(str(payload.get("delivery_profile") or "reel")).name == "deep_dive_16x9"
    except KeyError:
        return False


def card_copy(meta: dict[str, Any], youtube: bool = False, tiktok: bool = False) -> dict[str, str]:
    """{label: the exact string posted}, from the envelope metadata through the publishers' own field builders.
    `youtube`: the documentary's YouTube upload; otherwise the Reel (Facebook and Instagram) and its Short, and
    (`tiktok`, TIKTOK_POSTS on when the card is made) its TikTok cross-post's caption (QF-152). The Reel's envelope is
    checked without it (check_envelope): the TikTok is a booking of its own, checked when it posts (tiktok_caption)."""
    from .publisher import reel_fields, tiktok_fields, youtube_fields, youtube_short_fields
    out: dict[str, str] = {"hashtags": " ".join(meta.get("hashtags") or [])}
    if youtube:
        yt = youtube_fields(meta)
        out.update({"youtube.title": yt["title"], "youtube.description": yt["description"],
                    "youtube.tags": ", ".join(yt["tags"])})
        return out
    reel = reel_fields(meta)
    short = youtube_short_fields(meta)
    out.update({"reel.title": reel["title"], "reel.caption": reel["caption"],
                "reel.facebook_caption": reel["facebook_caption"], "reel.first_comment": reel["first_comment"],
                "short.title": short["title"], "short.description": short["description"],
                "short.tags": ", ".join(short["tags"]), "short.first_comment": short["first_comment"]})
    if tiktok:
        out["tiktok.caption"] = tiktok_fields(meta)["caption"]
    return out


def tiktok_card_privacy(db: Any, run_id: str) -> str:
    """The TikTok privacy level the run's approved review card recorded (card_record's "tiktok"), which binds the
    upload (lander ruling, review QF-152 B1). Raises ReleaseBlocked when the card recorded none."""
    from .release import ReleaseBlocked
    try:
        record = load_record(db, run_id)
    except ValueError as exc:
        raise ReleaseBlocked(str(exc)) from exc
    level = ((record or {}).get("tiktok") or {}).get("privacy_level") if isinstance(record, dict) else None
    if not isinstance(level, str) or not level:
        raise ReleaseBlocked("Not posted: the review card you approved recorded no TikTok privacy level.")
    return level


def tiktok_caption(db: Any, run_id: str, meta: dict[str, Any]) -> str:
    """The TikTok cross-post's caption (QF-152), as the run's review card listed it for TikTok word for word, or raises
    ReleaseBlocked: Approve covers only what the card showed, so a card made while TikTok was off (or before it, a
    legacy card), one with no record (the command line), or one whose TikTok text differs from the one to be posted,
    posts no TikTok; nor does a caption with engagement bait or one another platform receives word for word
    (post_problems, with TikTok posting)."""
    from .publisher import tiktok_fields
    from .release import ReleaseBlocked
    text = tiktok_fields(meta)["caption"]
    try:
        record = load_record(db, run_id)
    except ValueError as exc:
        raise ReleaseBlocked(str(exc)) from exc
    if record is None or record.get("error"):
        raise ReleaseBlocked("Not posted: the TikTok caption was not on a review card you approved.")
    shown = record.get("copy") or {}
    if "tiktok.caption" not in shown:
        raise ReleaseBlocked("Not posted: the review card you approved did not list the TikTok caption (TikTok was "
                             "off when it was made), so its Approve does not cover a TikTok.")
    approved = approved_card_copy(db, run_id)
    if approved is not None and posted_copy(record, meta.get(APPROVED_COPY)):
        approved = meta[APPROVED_COPY]   # the envelope's: with the short captions while their page stands (rc91)
    if approved is not None and isinstance(approved.get("tiktok.caption"), str):
        # lander ruling r5: an approved run's TikTok posts the caption approved, never this release's rebuild
        meta = {**meta, APPROVED_COPY: approved}
        text = approved["tiktok.caption"]
    elif shown["tiktok.caption"] != text:
        raise ReleaseBlocked("Not posted: the TikTok caption to be posted is not what the review card showed.")
    from .publisher import TIKTOK_CAPTION_MAX
    if len(text) > TIKTOK_CAPTION_MAX:
        raise ReleaseBlocked(f"Not posted: the TikTok caption is {len(text)} characters; TikTok takes at most "
                             f"{TIKTOK_CAPTION_MAX}. Make a new version with a shorter caption.")
    held = post_problems(card_copy(meta, tiktok=True), metadata=meta, screen="booking")
    if held:
        raise ReleaseBlocked(" ".join(held))
    return text


REEL_CAPTION = "Reel caption (Instagram)"
FACEBOOK_TEXT = "Facebook Reel text"
SHORT_DESCRIPTION = "YouTube Short description"
YOUTUBE_DESCRIPTION = "YouTube description"


def credit_texts(meta: dict[str, Any], youtube: bool = False) -> tuple[dict[str, str], dict[str, int]]:
    """({the text each platform receives that must carry the post's licence credits: the exact string, from the
    publishers' own field builders}, {name: the platform's character limit}), for credits.credit_reach_problems
    (QF-126). The Reel's one caption is Instagram's caption and Facebook's text; its Short's description is the
    caption with the hashtags; the documentary posts its description to YouTube."""
    from .credits import CAPTION_MAX, YOUTUBE_DESCRIPTION_MAX
    from .publisher import reel_fields, youtube_fields, youtube_short_fields
    if youtube:
        return ({YOUTUBE_DESCRIPTION: youtube_fields(meta)["description"]}, {YOUTUBE_DESCRIPTION: YOUTUBE_DESCRIPTION_MAX})
    reel = reel_fields(meta)
    return ({REEL_CAPTION: reel["caption"], FACEBOOK_TEXT: reel["facebook_caption"],
             SHORT_DESCRIPTION: youtube_short_fields(meta)["description"]},
            {REEL_CAPTION: CAPTION_MAX, FACEBOOK_TEXT: CAPTION_MAX, SHORT_DESCRIPTION: YOUTUBE_DESCRIPTION_MAX})


def payload_credit_texts(payload: dict[str, Any], youtube: bool = False) -> tuple[dict[str, str], dict[str, int]]:
    """credit_texts for a payload as the release gate reads it, before the topic's hashtag list is applied (the gate
    has no topic record): the copy with its illustration disclosure, through the same builders. The envelope is
    checked again with its exact strings when it is built (publisher.MetaPublisher.build_envelope)."""
    from .publisher import with_disclosure
    description = str(payload.get("description") or "")
    return credit_texts({"title": str(payload.get("title") or ""), "youtube_title": str(payload.get("youtube_title") or ""),
                         "caption": with_disclosure(str(payload.get("caption") or ""), payload),
                         "description": with_disclosure(description, payload) if description else "",
                         "hashtags": [str(t) for t in payload.get("hashtags") or []]}, youtube)


def envelope_credit_texts(payload: dict[str, Any], topic: dict[str, Any] | None = None,
                          youtube: bool = False) -> tuple[dict[str, str], dict[str, int]]:
    """credit_texts for the envelope `payload` makes (envelope_metadata: the posting clean-up applied), the strings
    publisher.MetaPublisher.build_envelope checks at the slot. The release gate reads them at review time, so a credit
    a clean-up step loses holds the run there and not after Approve (production, 2026-12-18). Without `topic` (the
    gate has no topic record) the hashtags are not placed; no credit is read from them."""
    return credit_texts(envelope_metadata({"title": "", "caption": "", **payload}, topic), youtube)


# CAROUSEL_PLATFORMS (post_schedule): every platform a carousel can go to. The review card shows and binds each
# one's caption; which of them a carousel posted on a given day goes to is post_schedule.carousel_platforms.


def carousel_base(payload: dict[str, Any], final: list[str]) -> str:
    """The carousel's own caption (the Reel caption for a script without one) carrying no hashtag outside `final`:
    the text the carousel post starts from (main.PipelineCoordinator._carousel_post) and the card shows."""
    from .bait_check import strip_bait
    text = (payload.get("carousel_caption") or "").strip() or payload.get("caption", "")
    return retag(run_units(payload)(strip_bait(text)[0]), final)


def carousel_captions(base: str) -> dict[str, str]:
    """{"carousel.<platform>": the caption that platform's carousel request carries} (before the photo credit lines
    the post adds from the slides' records)."""
    from .publisher import _caption_for
    return {f"carousel.{p}": _caption_for("carousel", base, [p]) for p in CAROUSEL_PLATFORMS} if base else {}


def carousel_copy(payload: dict[str, Any], final: list[str], run_dir: Path | None) -> dict[str, str]:
    """The carousel's caption per platform as its request carries it (before the photo credit lines the post adds
    from the slides' records), and each slide's alt text when the slides are on disk."""
    out: dict[str, str] = carousel_captions(carousel_base(payload, final))
    if run_dir is not None:
        from .multi_format import slide_alt_text
        for folder, platform in (("carousel", "instagram"), ("carousel_fb", "facebook")):
            for n, slide in enumerate(sorted((Path(run_dir) / folder).glob("carousel_slide_*.jpg"))[:10], 1):
                try:
                    alt = slide_alt_text(slide)
                except (OSError, ValueError, KeyError, TypeError):  # an unreadable record: no alt text is sent for it either
                    alt = ""
                if alt:
                    out[f"alt.{platform}.{n}"] = alt
    return out


def _review_carousel(payload: dict[str, Any], final: list[str], run_dir: Path | None) -> tuple[dict[str, str], bool]:
    """The carousel text this run will post and whether the slides are drawn at its slot."""
    from .carousel_lazy import planned
    slides = run_dir is not None and any((Path(run_dir) / "carousel").glob("carousel_slide_*.jpg"))
    at_slot = run_dir is not None and not slides and planned(run_dir)
    copy = carousel_copy(payload, final, run_dir) if slides or at_slot or payload.get("carousel_caption") else {}
    return copy, at_slot


POSTINGS = ("slot", "now", "dry_run")   # what Approve does: books a slot, posts at once, or simulates (posts nothing)


def schedule(db: Any, now: datetime | None = None, window_seconds: int | None = None,
             posting: str = "now", topic_id: str = "", run_id: str = "") -> dict[str, str | None]:
    """{"posting": what Approve does (POSTINGS; main.PipelineCoordinator._approve_posting), "slot": the Reel slot
    it books (topic_policy.next_safe_slot over the booked days, the slot main books; None unless Approve books one),
    "closes": when the review closes}, the times as ISO strings; plus "scheduling_hold" when Approve cannot post or
    book this sensitive topic yet (another sensitive publication too close or unconfirmed, QF-73)."""
    from . import cadence, config, post_schedule
    from .topic_policy import SensitiveSpacingError, next_safe_slot
    now = now or datetime.now(UTC)
    posting = posting if posting in POSTINGS else "now"
    slot, hold = None, ""
    from . import booked_version
    note = ""
    existing = booked_version.review_slot(db, run_id, now) if posting == "slot" else None
    if existing:
        slot, hold = existing
        if slot:
            note = "This replaces the original Reel at its existing time."
    elif posting == "slot" and config.POST_SCHEDULING:
        booked = db.list_scheduled_posts(("pending",)) + promised(db, run_id)
        taken = cadence.taken(db, booked, topic_id)   # an unreadable Reel holds only itself (Q3): a note, not a hold
        note = post_schedule.unreadable_note(booked)
        try:
            slot = (next_safe_slot(db, topic_id, now, taken, run_id=run_id) if hasattr(db, "topic_problem")
                    else post_schedule.next_reel_slot(now, taken)).isoformat()
        except SensitiveSpacingError as exc:   # no day is safe yet: the card says so, never "posted at once"
            hold = str(exc)
        except (KeyError, ValueError, TypeError, AttributeError):  # a misconfigured schedule never costs the card
            slot = None
    elif posting == "now" and topic_id and hasattr(db, "topic_problem"):
        hold = db.topic_problem(topic_id, now, run_id=run_id, spacing_only=True)
    reason = ""
    if slot and topic_id and hasattr(db, "get_topic_by_id"):   # why a slot days out (its anniversary): the card says so
        from .anniversaries import slot_reason
        reason = slot_reason(db.get_topic_by_id(topic_id), datetime.fromisoformat(slot)) or cadence.second_words(
            db, topic_id, datetime.fromisoformat(slot))
    seconds = window_seconds if window_seconds is not None else post_schedule.review_seconds(now)
    return {"posting": "slot" if slot or (hold and posting == "slot") else ("now" if posting == "slot" else posting),
            "slot": slot, "closes": (now + timedelta(seconds=int(seconds))).isoformat(),
            **({"scheduling_hold": hold} if hold else {}), **({"booking_note": note} if note else {}),
            **({"slot_reason": reason} if reason else {})}


PLAN = ("slot", "scheduling_hold", "booking_note", "slot_reason")   # what the time decides, not the copy
PROMISED = "review-slot"   # telegram_state namespace: the slot an approval named, until its booking exists
PROMISE_HOURS = 2.0


def promised(db: Any, run_id: str = "") -> list[dict[str, Any]]:
    """The slots named to you by approvals whose Undo time still runs, as bookings to be (not `run_id`'s own): the
    next review shows, and its approval books, another one. Every place that asks whether a Reel slot is free adds them
    to the bookings. `db`: the store, or a connection to it."""
    from .telegram_state import get
    try:
        with nullcontext(db) if isinstance(db, sqlite3.Connection) else db._conn() as conn:
            rows = conn.execute(
                "SELECT a.run_id FROM approvals a JOIN runs r ON r.run_id = a.run_id WHERE a.decision = 'approved' "
                "AND r.status IN ('pending_approval', 'approved') AND a.run_id <> ? AND a.decision_timestamp >= ?",
                (run_id, (datetime.now(UTC) - timedelta(hours=PROMISE_HOURS)).isoformat())).fetchall()
            plans = [(row[0], get(db, PROMISED, row[0], conn=conn)) for row in rows]
    except (AttributeError, TypeError, ValueError, sqlite3.Error):   # nothing is on record: nothing is promised
        return []
    return [{"kind": "reel", "due_at": plan["slot"], "run_id": run, "status": "approved"}
            for run, plan in plans if isinstance(plan, dict) and plan.get("slot")]


def as_planned(db: Any, run_id: str, record: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """The card's record with its times as they are now: a review outlives the slot it was delivered for, and
    another one can take it. Until it is approved the slot an approval would book now; after it, the slot the
    approval named. When it closes is the approval's own record (approvals.expires_at), nothing else."""
    from .telegram_state import get
    if not isinstance(record, dict) or record.get("error") or not hasattr(db, "get_approval"):
        return record
    approval = db.get_approval(run_id) or {}
    out = dict(record)
    try:
        out["closes"] = datetime.fromtimestamp(float(approval["expires_at"]), UTC).isoformat()
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    if record.get("posting") != "slot":
        return out
    if approval.get("decision") == "pending":
        topic = (db.get_run(run_id) or {}).get("topic_id") or ""
        plan = schedule(db, now, posting="slot", topic_id=topic, run_id=run_id)
    else:
        try:
            plan = get(db, PROMISED, run_id)
        except (ValueError, sqlite3.Error):
            plan = None
    if isinstance(plan, dict):
        out = {k: v for k, v in out.items() if k not in PLAN} | {k: plan[k] for k in PLAN if plan.get(k)}
    return out


def photo_posts(run_dir: Path | None) -> list[Path]:
    """The carousel slides a run would post (at most 10, Instagram's copy and Facebook's), for the card's AI-label
    line."""
    if run_dir is None or not Path(run_dir).is_dir():
        return []
    return [p for folder in ("carousel", "carousel_fb")
            for p in sorted((Path(run_dir) / folder).glob("carousel_slide_*.jpg"))[:10]]


def card_record(payload: dict[str, Any], db: Any, run_dir: Path | None = None,
                window_seconds: int | None = None, now: datetime | None = None, topic_id: str = "",
                posting: str = "now", master: Path | None = None, cover: Path | None = None,
                run_id: str = "") -> dict[str, Any]:
    """Everything the review card shows of what Approve publishes. `topic_id`: the run's, for a payload without
    one (a documentary's: publish_run fills it in the same way before build_envelope). `posting`: what Approve
    does (POSTINGS); a documentary is never booked a slot (it goes to YouTube at once). `master` and `cover`: the
    video and cover Approve posts, whose media decide the AI label (QF-65a; without a master the label is on)."""
    from . import ai_label, config
    topic = topic_for(db, payload.get("topic_id") or topic_id)
    candidates = hashtag_candidates(topic)
    final, dropped = publishable_hashtags(payload.get("hashtags") or [], candidates)
    label = ai_label.assess_video(master, payload, cover=cover)
    meta = envelope_metadata(payload, topic, ai_label=label)
    documentary = is_documentary(payload)
    photos = [] if documentary else photo_posts(run_dir)
    tiktok = not documentary and bool(getattr(config, "TIKTOK_POSTS", False))   # QF-152: Approve covers its caption
    copy = card_copy(meta, youtube=documentary, tiktok=tiktok)
    carousel, at_slot = ({}, False) if documentary else _review_carousel(payload, final, run_dir)
    copy.update(carousel)
    from .carousel_lazy import no_real_photo
    # QF-65c: a plan with no real photo to draw on (its every picture AI-made) is held when Approve books it
    # (PipelineCoordinator._book_followers): the card says so instead of promising slides
    held = no_real_photo(run_dir) if at_slot else None
    held_copy = post_problems(copy, metadata=None if documentary else meta)
    short = {} if documentary else short_copy(payload, meta, run_dir, run_id or payload.get("run_id") or "",
                                              str((topic or {}).get("id") or payload.get("topic_id") or topic_id), copy,
                                              topic)
    # review REL-BAIT S1: what the safe removal took out before posting, said on the card (never removed silently)
    from .bait_check import removed_sentences
    sources = [("caption", payload.get("caption")), ("first comment", payload.get("first_comment"))]
    if not documentary and "carousel.instagram" in copy:
        sources.append(("carousel caption", (payload.get("carousel_caption") or "").strip()))
    removed = [dict(r, field=field) for field, text in sources if isinstance(text, str) and text
               for r in removed_sentences(text)]
    return {PER_PLATFORM: PER_PLATFORM_VERSION,   # review REL-BAIT H1: written with the per-platform texts
            "copy": copy, "hashtags": final, "dropped": dropped, "candidates": candidates,
            "documentary": documentary, "shorts": bool(config.YOUTUBE_SHORTS),
            **({"tiktok": {"privacy_level": config.TIKTOK_PRIVACY_LEVEL,
                           "offset_minutes": config.TIKTOK_OFFSET_MINUTES}} if tiktok else {}),
            **({"carousel_at_slot": True} if at_slot else {}),
            **({"carousel_held": held} if held else {}),
            **({"copy_held": held_copy} if held_copy else {}),
            **({SHORT_COPY: short} if short else {}),
            **({"copy_removed": removed} if removed else {}),
            "carousel_own": bool((payload.get("carousel_caption") or "").strip()),
            "ai_label": label, "ai_label_photos": ai_label.assess_photos(photos) if photos else None,
            BUILT_BY: current_release(), MADE_FROM: copy_sources_digest(payload),
            **schedule(db, now=now, window_seconds=window_seconds,
                       posting="now" if documentary and posting == "slot" else posting,
                       topic_id=(topic or {}).get("id") or payload.get("topic_id") or topic_id,
                       run_id=run_id or payload.get("run_id") or "")}


def current_release() -> str | None:
    """The release writing post text now (release_info.release_label: its tag, git describe or short commit), None
    when it cannot be told (not a checkout)."""
    try:
        from .release_info import release_label
        return release_label()
    except Exception:  # noqa: BLE001 - unknown: a card it writes is never called an earlier release's
        return None


def copy_sources_digest(payload: dict[str, Any] | None) -> str:
    """A digest of the payload fields a post's text is written from (COPY_SOURCES): it changes with an edit of the
    text, never with a change of the code that writes the post from it."""
    from .checkpoints import fingerprint
    payload = payload if isinstance(payload, dict) else {}
    return fingerprint({k: payload.get(k) for k in COPY_SOURCES})


def made_before_release(record: dict[str, Any] | None, payload: dict[str, Any] | None) -> bool:
    """Whether a card whose copy differs from what this code writes was written by an earlier release from the text
    it still has: the payload's text is the one the card was made from (MADE_FROM), and the release that wrote it
    (BUILT_BY) is not this one. A card recorded before these were (no MADE_FROM, no BUILT_BY) was written by an
    earlier release. False for an edit since the card, or a card this release wrote (its topic or settings changed):
    those keep their own words. It changes only what the hold says; nothing posts on it."""
    if not isinstance(record, dict):
        return False
    if MADE_FROM in record and record[MADE_FROM] != copy_sources_digest(payload):
        return False
    if BUILT_BY not in record:
        return True
    return record[BUILT_BY] is not None and record[BUILT_BY] != current_release()


def _ledger_credits(run_dir: Path) -> list[dict[str, Any]]:
    from .credits import required_credits
    return required_credits(json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8")), Path(run_dir))


def _ledger_topic(run_dir: Path) -> dict[str, Any]:
    """The topic as the run's ledger names it: enough to know the subject's name where the topic record is not here."""
    data = json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8"))
    return {"title": str(data.get("topic_title") or "")}


def short_copy(payload: dict[str, Any], meta: dict[str, Any], run_dir: Path | None, run_id: str, topic_id: str,
               copy: dict[str, str], topic: dict[str, Any] | None = None) -> dict[str, Any]:
    """The post's short captions (src/short_caption.py), for its card: {"copy": {label: exact text}, "address", "line",
    "lengths", "over"}, or {"problem": why the full credits are posted instead}; {} while no credits page is set up
    (the card is then exactly as before). `meta`, `copy`: the envelope's metadata and the card's full copy. The page is
    written here as it will be published and read back: a page that would not hold every credit is no page."""
    from . import credits_page, short_caption
    from .credits import asset_attribution, is_share_alike
    from .publisher import ILLUSTRATION_DISCLOSURE, used_illustrations
    deck_problem = ""
    if not credits_page.enabled():
        return {}
    try:
        if run_dir is None or not run_id:
            raise credits_page.PageProblem("the episode's files are not here")
        required = _ledger_credits(run_dir)
        credit = short_caption.credit_of(required)
        if credit.problem:
            raise credits_page.PageProblem(credit.problem)
        version = credits_page.record_of(run_id, Path(run_dir))
        address = credits_page.address_of(credits_page.slug_for(topic_id))
        written = credits_page.page_html({"title": topic_id, "versions": [version]})
        page = credits_page.Page.read(address, written, run_id)
        if page.missing(required):
            raise credits_page.PageProblem("its credits page would not hold every credit")
        said = credits_page.printed(address)
        disclosure = ILLUSTRATION_DISCLOSURE if used_illustrations(payload) else ""
        subject = short_caption.subject_of(topic or _ledger_topic(run_dir))
        reel = short_caption.fit(meta["caption"], meta["hashtags"], credit, said,
                                 short_caption.reel_texts(meta["title"], "tiktok.caption" in copy), disclosure, subject)
        texts, over = dict(reel.texts), list(reel.over)
        lengths = reel.lengths()
        if "carousel.instagram" in copy:
            # The slides are not drawn yet: measured with the credit of every photo they may show; the line itself is
            # written at the slot, for the photos they do show (main._carousel_request)
            pictures = [{"kind": "image", "line": asset_attribution(r), "record": r}
                        for r in credits_page.picture_records(Path(run_dir)) if asset_attribution(r)]
            if any(is_share_alike(i["record"].get("license") or "") for i in pictures):
                pictures.append({"kind": "share_alike", "line": "", "record": None})
            shown = short_caption.credit_of(pictures)
            deck_problem = shown.problem
            if not deck_problem:
                deck = short_caption.fit(carousel_base(payload, meta["hashtags"]), meta["hashtags"], shown, said,
                                         short_caption.carousel_texts, subject=subject)
                lengths.update(deck.lengths())
                over += deck.over
                for label, text in deck.texts.items():
                    line = shown.line(deck.extra, said)
                    texts[label] = text.removesuffix("\n\n" + line) if line else text
        held = post_problems({**copy, **texts})
        if held:
            raise credits_page.PageProblem(held[0])
    except Exception as e:  # noqa: BLE001 - a card without short captions, never no card
        return {"problem": str(e) or type(e).__name__}
    return {"copy": texts, "address": address, "line": credit.line(reel.extra, said), "lengths": lengths, "over": over,
            OUR_EDIT_SAID: True,
            **({"carousel_problem": deck_problem} if deck_problem else {})}


def short_copy_check(payload: dict[str, Any], run_dir: Path, run: dict[str, Any]) -> dict[str, Any] | None:
    """The release report's line on the short captions and the credits page: what they are, or why the full credits go
    out. Never a hold of its own: "licence_credits" holds a post whose full credits are not whole, short captions or
    not. None for a documentary, and while no credits page is set up."""
    from .credits_page import enabled
    if not enabled() or is_documentary(payload):
        return None
    meta = envelope_metadata({"title": "", "caption": "", **payload}, None)   # the gate has no topic record
    meta["hashtags"] = [str(t) for t in payload.get("hashtags") or []][:HASHTAGS_MAX]
    short = short_copy(payload, meta, run_dir, str(run.get("run_id") or ""), str(run.get("topic_id") or ""),
                       card_copy(meta))
    if "copy" not in short:
        return {"name": "short_captions", "status": "pass",
                "detail": f"The captions go out with their full credits: {short.get('problem')}."}
    longest = short["lengths"].get("reel.facebook_caption")
    return {"name": "short_captions", "status": "pass",
            "detail": (f"The credits page {short['address']} will hold every credit; Facebook's caption is {longest} "
                       "characters. The captions carry their full credits while the page is not live.")}


@dataclass
class ShortNow:
    """What may be posted now of a card's short captions: the whole copy with them in place, and where their credits
    stand; or nothing, and why the full credits are posted."""

    copy: dict[str, str] | None = None
    on_page: Any = None
    why: str = ""


def short_copy_now(record: dict[str, Any] | None, run_id: str, run_dir: Path) -> ShortNow:
    """The approved card's short captions when they may be posted at this moment: the credits page is live, read over
    HTTPS just now, and holds every credit of this run whole. Anything else is the full credits, never a hold."""
    from . import credits_page, short_caption
    short = (record or {}).get(SHORT_COPY)
    if not isinstance(short, dict) or not isinstance(short.get("copy"), dict):
        return ShortNow(why=str((short or {}).get("problem") or "") if isinstance(short, dict) else "")
    why = credits_page.setup_problem()
    if why:
        return ShortNow(why=why)
    address = str(short.get("address") or "")
    if not address.startswith(credits_page.address_of("")):
        return ShortNow(why="the credits page's address changed since the review")
    try:
        required = _ledger_credits(run_dir)
        page = credits_page.live(address, run_id) if required else credits_page.Page(address)
        missing = page.missing(required)
        if missing:
            return ShortNow(why=f"the credits page does not hold {len(missing)} of {len(required)} credits yet")
        credit = short_caption.credit_of(required, short_caption.OUR_EDIT if short.get(OUR_EDIT_SAID) else "")
    except Exception as e:  # noqa: BLE001 - whatever the page or its reader does, the post goes out with full credits
        return ShortNow(why=str(e) or type(e).__name__)
    copy = {**record["copy"], **{k: str(v) for k, v in short["copy"].items()}} if record else {}
    on_page = short_caption.OnPage(page, credit, address)
    for label in ("reel.caption", "reel.facebook_caption", "short.description", "tiktok.caption"):
        if required and label in short["copy"] and not on_page.has_line(copy[label]):
            return ShortNow(why=f"the {label} approved does not carry its credit line")
    return ShortNow(copy, on_page)


def on_page_of(envelope: dict[str, Any], run_dir: Path) -> Any:
    """The credits page as the envelope's own check read it (publisher.build_envelope), None for full credits: a later
    step of the same post never asks the page again, so it cannot disagree with the text already chosen."""
    from . import credits_page, short_caption
    held = envelope.get("credits") or {}
    if held.get("form") != "short":
        return None
    page = credits_page.Page(str(held["address"]), held.get("page"))
    credit = short_caption.credit_of(_ledger_credits(run_dir), str(held.get("our_edit") or ""))
    return short_caption.OnPage(page, credit, page.address)


def posted_copy(record: dict[str, Any] | None, copy: Any) -> bool:
    """Whether `copy` is what an approved card may post: its copy word for word, or that with its short captions."""
    shown = (record or {}).get("copy") or {}
    short = ((record or {}).get(SHORT_COPY) or {}).get("copy")
    return copy == shown or (isinstance(short, dict) and copy == {**shown, **short})


def approved_card_copy(db: Any, run_id: str) -> dict[str, str] | None:
    """The copy of the review card the operator approved ({label: exact string}), which is what an approved run posts
    (APPROVED_COPY); None when the run is not approved, or was approved without a card (the command line). Raises
    ValueError when a card was reviewed and its record is gone (load_record): never read as "nothing to match"."""
    approval = (db.get_approval(run_id) or {}) if hasattr(db, "get_approval") else {}
    if approval.get("decision") != "approved":
        return None
    record = load_record(db, run_id)
    if not isinstance(record, dict) or record.get("error") or not isinstance(record.get("copy"), dict):
        return None
    return {k: v for k, v in record["copy"].items() if isinstance(v, str)}


def approved_carousel(db: Any, run_id: str) -> dict[str, str]:
    """{platform: the carousel caption the approved card showed for it} (before the photo credit lines the post adds),
    {} when the run is not approved or its card showed none. A legacy card's Facebook caption was derived at posting
    (is_legacy_card): it is left out, and that platform's caption is made as before."""
    copy = approved_card_copy(db, run_id) or {}
    legacy = bool(copy) and is_legacy_card(load_record(db, run_id))
    return {p: copy[f"carousel.{p}"] for p in CAROUSEL_PLATFORMS
            if isinstance(copy.get(f"carousel.{p}"), str) and not (legacy and p == "facebook")}


def copy_mismatch(label: str, record: dict[str, Any] | None, payload: dict[str, Any] | None) -> str:
    """Why the `label` to be posted is held: not what the review card showed. For a card an earlier release wrote
    (made_before_release), that the release changed how it is written, not that its text changed."""
    if payload is not None and made_before_release(record, payload):
        return (f"Not posted: the {label} to be posted is not what the review card showed: the card was made before "
                "this release, which writes it differently. Make a new version: it comes to you for review first.")
    return (f"Not posted: the {label} to be posted is not what the review card showed. "
            "Make a new version: it comes to you for review first.")


def save_record(db: Any, run_id: str, record: dict[str, Any], *, release=None, conn=None) -> None:
    from .checkpoints import fingerprint
    from .telegram_state import put
    posted = {k: v for k, v in record.items() if k not in ("copy_digest", "release_digest")}
    put(db, REVIEW_COPY, run_id, {**posted, "copy_digest": fingerprint(posted),
                                  "release_digest": fingerprint(release) if release else None}, conn=conn)


LEGACY_COPY_MIGRATION = "migration:review-copy-digest"   # settings key: when the one-time stamping below ran


def stamp_legacy_review_copies(db: Any) -> dict[str, list[str]]:
    """One-time migration (TG G1 F2): posting copies recorded before save_record stamped their digest. A run approved
    on such a card is stamped only where the record proves its copy is the one approved: the card the run was approved
    on still matches every file and the payload on disk (the card's fingerprint binds the payload the copy was made
    from), and the copy recomputed from that payload is the stored copy word for word (checked_review_copy). Any
    other is left as it is, and publication_problem holds it with the true reason (telegram_state.LEGACY_APPROVAL).
    Returns {"stamped": [...], "held": [...]}; runs once per database (the settings key records it)."""
    from .telegram_state import approved_card_problem, get
    out: dict[str, list[str]] = {"stamped": [], "held": []}
    if not hasattr(db, "_conn") or db.get_setting(LEGACY_COPY_MIGRATION):
        return out
    try:
        with db._conn() as conn:
            keys = [r[0] for r in conn.execute("SELECT key FROM telegram_transport WHERE namespace=?", (REVIEW_COPY,))]
    except sqlite3.OperationalError:   # no transport table: no card was ever sent
        keys = []
    for run_id in keys:
        try:
            record = get(db, REVIEW_COPY, run_id)
        except ValueError:
            continue
        approval = db.get_approval(run_id) or {}
        if (not isinstance(record, dict) or "copy_digest" in record or record.get("error")
                or not isinstance(record.get("copy"), dict) or approval.get("decision") != "approved"
                or approval.get("telegram_message_id") is None):
            continue
        run = db.get_run(run_id) or {}
        proven = (approved_card_problem(db, run_id, approval) is None
                  and not checked_review_copy(db, run, record).get("error"))
        if proven:
            save_record(db, run_id, record)   # release_digest None: the gate report at delivery cannot be proven
            # a pre-digest record was never bound to its approval: no binding stands for it (r5 re-review R1)
            with db._conn() as conn:
                conn.execute("DELETE FROM telegram_transport WHERE namespace='review-copy-approved' AND key=?",
                             (f"{run_id}:{approval.get('telegram_message_id')}",))
            out["stamped"].append(run_id)
        else:
            out["held"].append(run_id)
    db.set_setting(LEGACY_COPY_MIGRATION, json.dumps({"at": datetime.now(UTC).isoformat(), **out}))
    return out


def load_record(db: Any, run_id: str) -> dict[str, Any] | None:
    """The card's record, or None when no card was sent for the run (the command line, no Telegram). A run that was
    reviewed in Telegram always has one to be checked against: when it is gone or unreadable, this raises, so a
    missing record is never read as "no card, nothing to match" (TG G1 review)."""
    if not hasattr(db, "_conn"):
        return None
    from .telegram_state import get, reviewed_in_telegram
    try:
        record = get(db, REVIEW_COPY, run_id)
    except sqlite3.OperationalError as e:  # no transport table: this database never sent a card
        if "no such table" in str(e):
            return None
        raise
    except ValueError:
        record = "unreadable"
    if record is None and not reviewed_in_telegram(db, run_id):
        return None
    if not isinstance(record, dict):
        raise ValueError("Not posted: the posting copy the review card showed is no longer recorded, so the post "
                         "cannot be checked against it.")
    return record


def shown_record(db: Any, run_id: str) -> dict[str, Any]:
    """The card's record for display and timers (Undo, the posting line), its times as they are now (as_planned): {}
    when there is none or it cannot be read. It never authorizes anything; a post is checked with
    load_record."""
    try:
        record = load_record(db, run_id)
    except (ValueError, sqlite3.Error):
        return {}
    return as_planned(db, run_id, record) if isinstance(record, dict) else {}


def checked_review_copy(db, run: dict, record: dict | None) -> dict:
    """Check the saved card against the current platform strings before offering or accepting approval."""
    if not isinstance(record, dict):
        return {"error": "The posting copy is unavailable."}
    if record.get("error"):
        return {"error": str(record["error"])}
    if not isinstance(record.get("copy"), dict) or record.get("posting") not in POSTINGS:
        return {"error": "The saved posting copy is incomplete."}
    from .credits import EARLIER_SHARE_ALIKE_NOTICE
    from .release import approved_before_posting
    if not approved_before_posting(run) and any(EARLIER_SHARE_ALIKE_NOTICE in str(v) for v in record["copy"].values()):
        # rc92: its report was saved as passed and its text is unchanged, so nothing else would hold it
        return {"error": "Its captions offer the whole video under CC BY-SA 4.0, the sound too, which we may not "
                         "offer: the card was made before this release, which offers the pictures only. Open it "
                         "again: the card then shows the text this release posts.", MADE_BEFORE_RELEASE: True}
    payload = run.get("script_payload") or {}
    try:
        mode = db.get_setting("run_mode:" + run["run_id"]) if run.get("run_id") else None
        if mode in ("live", "dry_run") and (record["posting"] == "dry_run") != (mode == "dry_run"):
            return {"error": "The posting mode changed. Open this review again to see what approval does."}
        topic = topic_for(db, payload.get("topic_id") or run.get("topic_id"))
        meta = envelope_metadata(payload, topic, ai_label=record.get("ai_label"))
        youtube = is_documentary(payload)
        check_envelope(meta, record, youtube, payload)
        if not youtube:
            root = Path(run["master_video_path"]).parent if run.get("master_video_path") else None
            carousel, _ = _review_carousel(payload, meta["hashtags"], root)
            shown = {k: v for k, v in record["copy"].items() if k.startswith(("carousel.", "alt."))}
            if is_legacy_card(record):   # as carousel_post_base holds a legacy card (lander ruling, REL-BAIT F1)
                shown.pop("carousel.facebook", None)
                carousel = {k: v for k, v in carousel.items() if k != "carousel.facebook"}
                if _approved(shown.get("carousel.instagram"), carousel.get("carousel.instagram", "")):
                    shown["carousel.instagram"] = carousel.get("carousel.instagram")
            if shown != carousel:
                if made_before_release(record, payload):
                    return {"error": "The carousel text this release posts is not what the review card showed: the "
                                     "card was made before this release, which writes it differently. Open it "
                                     "again: the card then shows the text this release posts.",
                            MADE_BEFORE_RELEASE: True}
                return {"error": "The saved carousel text differs from the current post. Open this review again."}
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
        if getattr(exc, "copy_label", None) and made_before_release(record, payload):
            # Not an edit: this release writes it differently. Resend makes the card again with what is posted now.
            return {"error": f"The {exc.copy_label} this release posts is not what the review card showed: the card "
                             "was made before this release, which writes it differently. Open it again: the "
                             "card then shows the text this release posts.", MADE_BEFORE_RELEASE: True}
        return {"error": str(exc) or "The posting copy could not be verified."}
    return record


def carousel_post_base(payload: dict[str, Any], db: Any, run_id: str, topic_id: str = "") -> tuple[str, list[str]]:
    """(the carousel's caption base, the hashtags it may carry), as the run's review card showed them. Raises
    ValueError when a review card was sent and showed another carousel caption (or none): the carousel is posted
    by its own path, days after Approve, so it is held to the card as the Reel's envelope is (check_envelope)."""
    topic = topic_for(db, payload.get("topic_id") or topic_id)
    final, _ = publishable_hashtags(payload.get("hashtags") or [], hashtag_candidates(topic))
    base = carousel_base(payload, final)
    from .release import ReleaseBlocked
    record = load_record(db, run_id)
    approved = approved_carousel(db, run_id) if record is not None else {}
    if approved:
        # lander ruling r5: an approved carousel posts the captions approved (main._carousel_request sends them),
        # checked as they are; a later release's rebuild of them never holds it
        held = post_problems({f"carousel.{p}": text for p, text in approved.items()}, screen="booking")
        if held:
            raise ReleaseBlocked(" ".join(held))
        return base, final
    if record is not None:
        if record.get("error"):
            raise ValueError(f"Not posted: {record['error']}")
        shown = record.get("copy") or {}
        legacy = is_legacy_card(record)
        for label, text in carousel_captions(base).items():
            if legacy and label == "carousel.facebook":
                continue   # derived from the approved Instagram caption with the same function (lander ruling, F1)
            if shown.get(label) != text and not (legacy and _approved(shown.get(label), text)):
                raise ReleaseBlocked(copy_mismatch(label, record, payload).split(" Make a new version")[0])
    held = post_problems(carousel_captions(base), screen="booking")
    if held:   # no retry changes it (review REL-BAIT F1)
        raise ReleaseBlocked(" ".join(held))
    return base, final


# The card labels of the texts a viewer reads (hashtags, tags and alt texts are not prose)
_PROSE = ("reel.title", "reel.caption", "reel.facebook_caption", "reel.first_comment", "short.title", "short.description",
          "short.first_comment", "youtube.title", "youtube.description", "tiktok.caption")


def review_button_names() -> tuple[str, str]:
    """(edit, redo): the two review buttons as the review the operator sees labels them (review REL-BAIT H3)."""
    return "Edit text", "New version"


def _fix(screen: str, kind: str) -> str:
    """What fixes a hold, on the screen that shows it (review REL-BAIT F2, H3): the review's own buttons; a blocked
    booking names Make a new version (posting_view.BLOCKED_NEXT follows it)."""
    if screen == "booking":
        return "Make a new version and change the caption at its review" if kind == "caption" else "Make a new version"
    edit, redo = review_button_names()
    return (f"Tap {edit} and change the caption" if kind == "caption"
            else f"Tap {redo} for a new version (this text cannot be edited on the review)")
_PLATFORM_LABELS = {"instagram": "Instagram", "facebook": "Facebook", "youtube_short": "the YouTube Short",
                    "tiktok": "TikTok"}


def _posted_platforms(copy: dict[str, str]) -> set[str]:
    """The Reel platforms that post: Instagram and Facebook, the YouTube Short while Shorts are on, and the TikTok
    cross-post while TikTok posts are on and the card lists its caption (QF-152)."""
    from . import config
    return ({"instagram", "facebook"} | ({"youtube_short"} if config.YOUTUBE_SHORTS and "short.description" in copy
                                         else set())
            | ({"tiktok"} if getattr(config, "TIKTOK_POSTS", False) and "tiktok.caption" in copy else set()))


def post_problems(copy: dict[str, str], metadata: dict[str, Any] | None = None, screen: str = "card") -> list[str]:
    """Why Approve must not post this copy ({card label: exact string}), or []: engagement bait or clickbait still in
    a text after the safe removal (bait_check; it needs the one edit), or two platforms that post receiving identical
    text for one post (platform_copy; review REL-BAIT F2: only the platforms that post). Each reason says what fixes
    it on `screen` ("card": the review card; "booking": a blocked booking)."""
    from .bait_check import ASK, CLICKBAIT, bait_findings
    from .platform_copy import identical_pairs
    out = []
    posted = _posted_platforms(copy)
    for label, text in copy.items():
        if (label in _PROSE or label.startswith("carousel.")) and not (
                (label.startswith("short.") and "youtube_short" not in posted)
                or (label.startswith("tiktok.") and "tiktok" not in posted)):
            # capitals in a title are a headline's (the cover's lines are drawn so); asks and clickbait are read
            platform = ("youtube" if label.startswith(("short.", "youtube.")) else
                        "tiktok" if label.startswith("tiktok.") else None)
            found = [f for f in bait_findings(text, shouting=not label.endswith("title"), platform=platform)
                     if label.endswith("title") is False or f.kind in (ASK, CLICKBAIT)]
            if found:
                fix = _fix(screen, "caption" if label in ("reel.caption", "reel.facebook_caption", "tiktok.caption")
                           else "other")
                out.append(f"Not posted: the {label} still has engagement bait ("
                           + "; ".join(dict.fromkeys(f"'{f.phrase}' ({f.kind})" for f in found))
                           + f"). {fix}, keeping a genuine question with no ask to comment, share or follow.")
    sets = [({"instagram": copy.get("carousel.instagram", ""), "facebook": copy.get("carousel.facebook", "")},
             "carousel caption", "other")]
    if "reel.caption" in copy:
        sets.append(({"instagram": copy["reel.caption"], "facebook": copy.get("reel.facebook_caption", ""),
                      "youtube_short": copy.get("short.description", ""), "tiktok": copy.get("tiktok.caption", "")},
                     "Reel caption", "caption"))
        # the first comment: Instagram's and Facebook's are one Upload-Post request (one first_comment)
        sets.append(({"instagram": copy.get("reel.first_comment", ""),
                      "youtube_short": copy.get("short.first_comment", "")}, "Reel's first comment", "other"))
    for texts, what, kind in sets:
        texts = {p: t for p, t in texts.items() if p in posted}
        pairs = identical_pairs(texts)
        if pairs:
            said = ", ".join(f"{_PLATFORM_LABELS[a]} and {_PLATFORM_LABELS[b]}" for a, b in pairs)
            fix = _fix(screen, kind)
            out.append(f"Not posted: {said} would receive the same {what} word for word, and duplicates are demoted. "
                       + (f"{fix} so it has more than one sentence." if kind == "caption" else f"{fix}."))
    return out


# Labels a review card sent before the per-platform texts (release 2026-12-05) did not carry, and the ones whose text
# changed with them: such a legacy card's approval covers them through its approved caption (lander ruling, review
# REL-BAIT F1): they are derived from it with the same functions, never refused for being new.
_DERIVED = ("reel.facebook_caption", "short.description", "short.first_comment")


# The version stamp every card record written since the per-platform texts carries (review REL-BAIT H1): a record
# without it was written before them (a legacy card); a stamped record missing one of their fields is damaged and is
# held to every field (a missing one never matches: blocked, never posted unchecked).
PER_PLATFORM = "per_platform"
PER_PLATFORM_VERSION = 1


def is_legacy_card(record: dict[str, Any] | None) -> bool:
    """Whether a review card record was written before the per-platform texts: it carries no PER_PLATFORM stamp."""
    shown = (record or {}).get("copy") or {}
    return bool(shown) and PER_PLATFORM not in (record or {})


def _approved(shown: str | None, text: str) -> bool:
    """Whether `text` is what a legacy card showed, or that with only its bait removed (bait_check.strip_bait),
    trailing whitespace aside (review REL-BAIT H2: the strip trims a trailing newline the envelope may keep)."""
    from .bait_check import strip_bait
    return shown is not None and (shown.rstrip() == text.rstrip() or strip_bait(shown)[0].rstrip() == text.rstrip())


def approved_over_limits(copy: dict[str, str]) -> list[str]:
    """Each approved string over its platform's limit now ("the reel.title is 300 characters, over its 255"): the
    builders cut the strings they build, never an approved one (r5 review F8). Tags: their number."""
    from .credits import CAPTION_MAX, YOUTUBE_DESCRIPTION_MAX
    limits = {"reel.title": 255, "reel.caption": CAPTION_MAX, "reel.facebook_caption": CAPTION_MAX,
              "reel.first_comment": CAPTION_MAX, "short.title": 100, "short.description": YOUTUBE_DESCRIPTION_MAX,
              "youtube.title": 100, "youtube.description": YOUTUBE_DESCRIPTION_MAX}
    over = [f"the {label} is {len(copy[label]):,} characters, over its {limit:,}"
            for label, limit in limits.items() if isinstance(copy.get(label), str) and len(copy[label]) > limit]
    over += [f"the {label} has {n} tags, over its 30" for label in ("short.tags", "youtube.tags")
             if isinstance(copy.get(label), str) and (n := len([t for t in copy[label].split(", ") if t])) > 30]
    return over


def check_envelope(metadata: dict[str, Any], record: dict[str, Any] | None, youtube: bool,
                   payload: dict[str, Any] | None = None) -> None:
    """Raises ValueError when the envelope carries a field outside the allowlist, or (when a review card was sent)
    a string the card did not show word for word. `payload`: the one the metadata was built from, so a card an earlier
    release wrote is named as such (copy_mismatch); the hold is the same."""
    outside = sorted(set(metadata) - set(ENVELOPE_FIELDS) - set(RECORDED_ONLY) - {APPROVED_COPY})
    if outside:
        raise ValueError(f"Not posted: {', '.join(outside)} is not a publishable field (not on the review card).")
    from .release import ReleaseBlocked
    held = post_problems(card_copy(metadata, youtube=youtube), metadata=None if youtube else metadata,
                         screen="booking")
    if held:   # no retry changes it (review REL-BAIT F1): blocked, with Make a new version and Cancel
        raise ReleaseBlocked(" ".join(held))
    if isinstance(metadata.get(APPROVED_COPY), dict):
        over = approved_over_limits(card_copy(metadata, youtube=youtube))
        if over:   # r5 review F8: never cut: the builders' own cuts made it fit, so only a lower limit holds it
            raise ReleaseBlocked("Not posted: " + "; ".join(over) + ". Make a new version: it comes to you for "
                                 "review first.")
    if record is None:
        return
    if record.get("error"):
        raise ValueError(f"Not posted: {record['error']}")
    shown = record.get("copy") or {}
    if isinstance(metadata.get(APPROVED_COPY), dict) and posted_copy(record, metadata[APPROVED_COPY]):
        return   # an approved run sends the approved strings themselves (APPROVED_COPY): checked above, never rebuilt
    legacy = not youtube and is_legacy_card(record)
    for label, text in card_copy(metadata, youtube=youtube).items():
        if youtube and label == "hashtags":   # the documentary's upload carries no hashtags (publisher.youtube_fields)
            continue
        if legacy and label in _DERIVED:   # derived from the approved caption below (lander ruling, F1)
            continue
        if shown.get(label) != text and not (legacy and _approved(shown.get(label), text)):
            held = ReleaseBlocked(copy_mismatch(label, record, payload))
            held.copy_label = label   # checked_review_copy names a card an earlier release wrote
            raise held
