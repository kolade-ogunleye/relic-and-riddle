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
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

# Envelope metadata field -> the card labels that show it, word for word. A field added to the envelope without a
# card line is refused by check_envelope (the allowlist cannot drift from the card).
ENVELOPE_FIELDS: dict[str, tuple[str, ...]] = {
    "title": ("reel.title", "short.title"),
    "caption": ("reel.caption", "short.description"),
    "hashtags": ("hashtags", "short.tags"),
    "first_comment": ("reel.first_comment",),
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
    final, _ = publishable_hashtags(payload.get("hashtags") or [], hashtag_candidates(topic))
    units = run_units(payload)
    return {
        "title": retag(units(payload["title"]), final),
        "caption": with_disclosure(retag(units(payload["caption"]), final), payload),
        "location": payload.get("location", {}),
        "hashtags": final,
        "meta_topic_categories": payload.get("meta_topic_categories", []),
        "first_comment": retag(units(payload.get("first_comment", "")), final),
        "is_ai_generated": bool(ai_label.get("on")) if isinstance(ai_label, dict) else META_IS_AI_GENERATED,
        "youtube_title": retag(units(payload.get("youtube_title", "")), final),
        "description": (with_disclosure(retag(units(payload.get("description", "")), final), payload)
                        if payload.get("description") else ""),
        "tags": list(payload.get("tags", [])),
    }


def is_documentary(payload: dict[str, Any]) -> bool:
    """Whether the run posts as the 16:9 documentary (to YouTube) rather than as the Reel."""
    from .delivery_profiles import get_delivery_profile
    try:
        return get_delivery_profile(str(payload.get("delivery_profile") or "reel")).name == "deep_dive_16x9"
    except KeyError:
        return False


def card_copy(meta: dict[str, Any], youtube: bool = False) -> dict[str, str]:
    """{label: the exact string posted}, from the envelope metadata through the publishers' own field builders.
    `youtube`: the documentary's YouTube upload; otherwise the Reel (Facebook and Instagram) and its Short."""
    from .publisher import reel_fields, youtube_fields, youtube_short_fields
    out: dict[str, str] = {"hashtags": " ".join(meta.get("hashtags") or [])}
    if youtube:
        yt = youtube_fields(meta)
        out.update({"youtube.title": yt["title"], "youtube.description": yt["description"],
                    "youtube.tags": ", ".join(yt["tags"])})
        return out
    reel = reel_fields(meta)
    short = youtube_short_fields(meta)
    out.update({"reel.title": reel["title"], "reel.caption": reel["caption"],
                "reel.first_comment": reel["first_comment"],
                "short.title": short["title"], "short.description": short["description"],
                "short.tags": ", ".join(short["tags"])})
    return out


REEL_CAPTION = "Reel caption (Instagram and Facebook)"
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
    return ({REEL_CAPTION: reel_fields(meta)["caption"], SHORT_DESCRIPTION: youtube_short_fields(meta)["description"]},
            {REEL_CAPTION: CAPTION_MAX, SHORT_DESCRIPTION: YOUTUBE_DESCRIPTION_MAX})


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


CAROUSEL_PLATFORMS = ("instagram", "facebook")   # each gets its own carousel request (publisher.publish_photos)


def carousel_base(payload: dict[str, Any], final: list[str]) -> str:
    """The carousel's own caption (the Reel caption for a script without one) carrying no hashtag outside `final`:
    the text the carousel post starts from (main.PipelineCoordinator._carousel_post) and the card shows."""
    return retag(run_units(payload)((payload.get("carousel_caption") or "").strip() or payload.get("caption", "")), final)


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
    from . import config, post_schedule
    from .topic_policy import SensitiveSpacingError, next_safe_slot
    now = now or datetime.now(UTC)
    posting = posting if posting in POSTINGS else "now"
    slot, hold = None, ""
    note = ""
    if posting == "slot" and config.POST_SCHEDULING:
        booked = db.list_scheduled_posts(("pending",))
        taken = post_schedule.booked_reel_days(booked)   # an unreadable Reel holds only itself (Q3): a note, not a hold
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
        reason = slot_reason(db.get_topic_by_id(topic_id), datetime.fromisoformat(slot))
    seconds = window_seconds if window_seconds is not None else config.APPROVAL_TIMEOUT_SECONDS
    return {"posting": "slot" if slot or (hold and posting == "slot") else ("now" if posting == "slot" else posting),
            "slot": slot, "closes": (now + timedelta(seconds=int(seconds))).isoformat(),
            **({"scheduling_hold": hold} if hold else {}), **({"booking_note": note} if note else {}),
            **({"slot_reason": reason} if reason else {})}


def photo_posts(run_dir: Path | None) -> list[Path]:
    """The Story frames and carousel slides a run would post (Stories: multi_format.story_posting_frames; a carousel:
    at most 10 slides, Instagram's copy and Facebook's), for the card's AI-label line."""
    if run_dir is None or not Path(run_dir).is_dir():
        return []
    from .multi_format import story_posting_frames
    stories = [Path(p) for _, p in story_posting_frames(sorted(str(p) for p in (Path(run_dir) / "stories").glob("story_*.jpg")))]
    slides = [p for folder in ("carousel", "carousel_fb")
              for p in sorted((Path(run_dir) / folder).glob("carousel_slide_*.jpg"))[:10]]
    return stories + slides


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
    copy = card_copy(meta, youtube=documentary)
    carousel, at_slot = ({}, False) if documentary else _review_carousel(payload, final, run_dir)
    copy.update(carousel)
    from .carousel_lazy import no_real_photo
    # QF-65c: a plan with no real photo to draw on (its every picture AI-made) is held when Approve books it
    # (PipelineCoordinator._book_followers): the card says so instead of promising slides
    held = no_real_photo(run_dir) if at_slot else None
    return {"copy": copy, "hashtags": final, "dropped": dropped, "candidates": candidates,
            "documentary": documentary, "shorts": bool(config.YOUTUBE_SHORTS),
            **({"carousel_at_slot": True} if at_slot else {}),
            **({"carousel_held": held} if held else {}),
            "carousel_own": bool((payload.get("carousel_caption") or "").strip()),
            "ai_label": label, "ai_label_photos": ai_label.assess_photos(photos) if photos else None,
            **schedule(db, now=now, window_seconds=window_seconds,
                       posting="now" if documentary and posting == "slot" else posting,
                       topic_id=(topic or {}).get("id") or payload.get("topic_id") or topic_id,
                       run_id=run_id or payload.get("run_id") or "")}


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
    """The card's record for display and timers (Undo, the posting line): {} when there is none or it cannot be read.
    It never authorizes anything; a post is checked with load_record."""
    try:
        record = load_record(db, run_id)
    except (ValueError, sqlite3.Error):
        return {}
    return record if isinstance(record, dict) else {}


def checked_review_copy(db, run: dict, record: dict | None) -> dict:
    """Check the saved card against the current platform strings before offering or accepting approval."""
    if not isinstance(record, dict):
        return {"error": "The posting copy is unavailable."}
    if record.get("error"):
        return {"error": str(record["error"])}
    if not isinstance(record.get("copy"), dict) or record.get("posting") not in POSTINGS:
        return {"error": "The saved posting copy is incomplete."}
    payload = run.get("script_payload") or {}
    try:
        mode = db.get_setting("run_mode:" + run["run_id"]) if run.get("run_id") else None
        if mode in ("live", "dry_run") and (record["posting"] == "dry_run") != (mode == "dry_run"):
            return {"error": "The posting mode changed. Resend this review to see what approval does."}
        topic = topic_for(db, payload.get("topic_id") or run.get("topic_id"))
        meta = envelope_metadata(payload, topic, ai_label=record.get("ai_label"))
        youtube = is_documentary(payload)
        check_envelope(meta, record, youtube)
        if not youtube:
            root = Path(run["master_video_path"]).parent if run.get("master_video_path") else None
            carousel, _ = _review_carousel(payload, meta["hashtags"], root)
            shown = {k: v for k, v in record["copy"].items() if k.startswith(("carousel.", "alt."))}
            if shown != carousel:
                return {"error": "The saved carousel text differs from the current post. Resend this review."}
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
        return {"error": str(exc) or "The posting copy could not be verified."}
    return record


def carousel_post_base(payload: dict[str, Any], db: Any, run_id: str, topic_id: str = "") -> tuple[str, list[str]]:
    """(the carousel's caption base, the hashtags it may carry), as the run's review card showed them. Raises
    ValueError when a review card was sent and showed another carousel caption (or none): the carousel is posted
    by its own path, days after Approve, so it is held to the card as the Reel's envelope is (check_envelope)."""
    topic = topic_for(db, payload.get("topic_id") or topic_id)
    final, _ = publishable_hashtags(payload.get("hashtags") or [], hashtag_candidates(topic))
    base = carousel_base(payload, final)
    record = load_record(db, run_id)
    if record is not None:
        _check_shown_copy(record, carousel_captions(base))
    return base, final


def check_envelope(metadata: dict[str, Any], record: dict[str, Any] | None, youtube: bool) -> None:
    """Raises ValueError when the envelope carries a field outside the allowlist, or (when a review card was sent)
    a string the card did not show word for word."""
    outside = sorted(set(metadata) - set(ENVELOPE_FIELDS) - set(RECORDED_ONLY))
    if outside:
        raise ValueError(f"Not posted: {', '.join(outside)} is not a publishable field (not on the review card).")
    if record is not None:
        expected = card_copy(metadata, youtube=youtube)
        if youtube:   # the documentary's upload carries no hashtags (publisher.youtube_fields)
            expected.pop("hashtags")
        _check_shown_copy(record, expected)


def _check_shown_copy(record: dict, expected: dict[str, str]) -> None:
    if record.get("error"):
        raise ValueError(f"Not posted: {record['error']}")
    shown = record.get("copy") or {}
    for label, text in expected.items():
        if shown.get(label) != text:
            raise ValueError(f"Not posted: the {label} to be posted is not what the review card showed, "
                             "so it is not posted.")
