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
                "reel.facebook_caption": reel["facebook_caption"], "reel.first_comment": reel["first_comment"],
                "short.title": short["title"], "short.description": short["description"],
                "short.tags": ", ".join(short["tags"]), "short.first_comment": short["first_comment"]})
    return out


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


CAROUSEL_PLATFORMS = ("instagram", "facebook")   # each gets its own carousel request (publisher.publish_photos)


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
    if posting == "slot" and config.POST_SCHEDULING:
        try:
            taken = {datetime.fromisoformat(p["due_at"]).astimezone(post_schedule.tz()).date()
                     for p in db.list_scheduled_posts(("pending",)) if p.get("kind") == "reel" and p.get("due_at")}
            slot = (next_safe_slot(db, topic_id, now, taken, run_id=run_id) if hasattr(db, "topic_problem")
                    else post_schedule.next_reel_slot(now, taken)).isoformat()
        except SensitiveSpacingError as exc:   # no day is safe yet: the card says so, never "posted at once"
            hold = str(exc)
        except (KeyError, ValueError, TypeError, AttributeError):  # a schedule misconfiguration never costs the card
            slot = None
    elif posting == "now" and topic_id and hasattr(db, "topic_problem"):
        hold = db.topic_problem(topic_id, now, run_id=run_id, spacing_only=True)
    seconds = window_seconds if window_seconds is not None else config.APPROVAL_TIMEOUT_SECONDS
    return {"posting": "slot" if slot or (hold and posting == "slot") else ("now" if posting == "slot" else posting),
            "slot": slot, "closes": (now + timedelta(seconds=int(seconds))).isoformat(),
            **({"scheduling_hold": hold} if hold else {})}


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
    slides = run_dir is not None and any((Path(run_dir) / "carousel").glob("carousel_slide_*.jpg"))
    from .carousel_lazy import no_real_photo, planned
    at_slot = run_dir is not None and not slides and planned(run_dir)   # drawn when it takes its slot (QF-81)
    # QF-65c: a plan with no real photo to draw on (its every picture AI-made) is held when Approve books it
    # (PipelineCoordinator._book_followers): the card says so instead of promising slides
    held = no_real_photo(run_dir) if at_slot and not documentary else None
    if not documentary and (slides or at_slot or payload.get("carousel_caption")):  # a run with a carousel to post
        copy.update(carousel_copy(payload, final, run_dir))
    held_copy = post_problems(copy, metadata=None if documentary else meta)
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
            **({"carousel_at_slot": True} if at_slot and not documentary else {}),
            **({"carousel_held": held} if held else {}),
            **({"copy_held": held_copy} if held_copy else {}),
            **({"copy_removed": removed} if removed else {}),
            "carousel_own": bool((payload.get("carousel_caption") or "").strip()),
            "ai_label": label, "ai_label_photos": ai_label.assess_photos(photos) if photos else None,
            **schedule(db, now=now, window_seconds=window_seconds,
                       posting="now" if documentary and posting == "slot" else posting,
                       topic_id=(topic or {}).get("id") or payload.get("topic_id") or topic_id,
                       run_id=run_id or payload.get("run_id") or "")}


def save_record(db: Any, run_id: str, record: dict[str, Any]) -> None:
    from .telegram_state import put
    put(db, REVIEW_COPY, run_id, record)


def load_record(db: Any, run_id: str) -> dict[str, Any] | None:
    """The card's record, or None when no card was sent for the run (the command line, no Telegram)."""
    if not hasattr(db, "_conn"):
        return None
    from .telegram_state import get
    try:
        return get(db, REVIEW_COPY, run_id)
    except sqlite3.OperationalError as e:  # no transport table: this database never sent a card
        if "no such table" in str(e):
            return None
        raise


def carousel_post_base(payload: dict[str, Any], db: Any, run_id: str, topic_id: str = "") -> tuple[str, list[str]]:
    """(the carousel's caption base, the hashtags it may carry), as the run's review card showed them. Raises
    ValueError when a review card was sent and showed another carousel caption (or none): the carousel is posted
    by its own path, days after Approve, so it is held to the card as the Reel's envelope is (check_envelope)."""
    topic = topic_for(db, payload.get("topic_id") or topic_id)
    final, _ = publishable_hashtags(payload.get("hashtags") or [], hashtag_candidates(topic))
    base = carousel_base(payload, final)
    from .release import ReleaseBlocked
    record = load_record(db, run_id)
    if record is not None:
        shown = record.get("copy") or {}
        legacy = is_legacy_card(record)
        for label, text in carousel_captions(base).items():
            if legacy and label == "carousel.facebook":
                continue   # derived from the approved Instagram caption with the same function (lander ruling, F1)
            if shown.get(label) != text and not (legacy and _approved(shown.get(label), text)):
                raise ReleaseBlocked(f"Not posted: the {label} to be posted is not what the review card showed.")
    held = post_problems(carousel_captions(base), screen="booking")
    if held:   # no retry changes it (review REL-BAIT F1)
        raise ReleaseBlocked(" ".join(held))
    return base, final


# The card labels of the texts a viewer reads (hashtags, tags and alt texts are not prose)
_PROSE = ("reel.title", "reel.caption", "reel.facebook_caption", "reel.first_comment", "short.title", "short.description",
          "short.first_comment", "youtube.title", "youtube.description")


def review_button_names() -> tuple[str, str]:
    """(edit, redo): the two review buttons as the review the operator sees labels them (review REL-BAIT H3): the
    clean chat's panel (review_panel: "Edit text", "Regenerate"), else the V2 card (telegram_bot._v2_review_keyboard:
    "✏️ Edit text", "♻️ Redo with a note"), else the live card ("✏️ Edit text", "♻️ Regenerate"); the same order of
    precedence as send_review_card."""
    from . import config
    if getattr(config, "TELEGRAM_CLEAN_CHAT", False):
        return "Edit text", "Regenerate"
    if getattr(config, "TELEGRAM_CARDS_V2", False):
        return "✏️ Edit text", "♻️ Redo with a note"
    return "✏️ Edit text", "♻️ Regenerate"


def _fix(screen: str, kind: str) -> str:
    """What fixes a hold, on the screen that shows it (review REL-BAIT F2, H3): the review's own buttons; a blocked
    booking names Make a new version (posting_view.BLOCKED_NEXT follows it)."""
    if screen == "booking":
        return "Make a new version and change the caption at its review" if kind == "caption" else "Make a new version"
    edit, redo = review_button_names()
    return (f"Tap {edit} and change the caption" if kind == "caption"
            else f"Tap {redo} for a new version (this text cannot be edited on the review)")
_PLATFORM_LABELS = {"instagram": "Instagram", "facebook": "Facebook", "youtube_short": "the YouTube Short"}


def _posted_platforms(copy: dict[str, str]) -> set[str]:
    """The Reel platforms that post: Instagram and Facebook, and the YouTube Short while Shorts are on (TikTok only
    once QF-152 posts it)."""
    from . import config
    return {"instagram", "facebook"} | ({"youtube_short"} if config.YOUTUBE_SHORTS and "short.description" in copy
                                        else set())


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
        if (label in _PROSE or label.startswith("carousel.")) and not (label.startswith("short.")
                                                                         and "youtube_short" not in posted):
            # capitals in a title are a headline's (the cover's lines are drawn so); asks and clickbait are read
            platform = "youtube" if label.startswith(("short.", "youtube.")) else None
            found = [f for f in bait_findings(text, shouting=not label.endswith("title"), platform=platform)
                     if label.endswith("title") is False or f.kind in (ASK, CLICKBAIT)]
            if found:
                fix = _fix(screen, "caption" if label in ("reel.caption", "reel.facebook_caption") else "other")
                out.append(f"Not posted: the {label} still has engagement bait ("
                           + "; ".join(dict.fromkeys(f"'{f.phrase}' ({f.kind})" for f in found))
                           + f"). {fix}, keeping a genuine question with no ask to comment, share or follow.")
    sets = [({"instagram": copy.get("carousel.instagram", ""), "facebook": copy.get("carousel.facebook", "")},
             "carousel caption", "other")]
    if "reel.caption" in copy:
        sets.append(({"instagram": copy["reel.caption"], "facebook": copy.get("reel.facebook_caption", ""),
                      "youtube_short": copy.get("short.description", "")}, "Reel caption", "caption"))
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


def check_envelope(metadata: dict[str, Any], record: dict[str, Any] | None, youtube: bool) -> None:
    """Raises ValueError when the envelope carries a field outside the allowlist, or (when a review card was sent)
    a string the card did not show word for word."""
    outside = sorted(set(metadata) - set(ENVELOPE_FIELDS) - set(RECORDED_ONLY))
    if outside:
        raise ValueError(f"Not posted: {', '.join(outside)} is not a publishable field (not on the review card).")
    from .release import ReleaseBlocked
    held = post_problems(card_copy(metadata, youtube=youtube), metadata=None if youtube else metadata,
                         screen="booking")
    if held:   # no retry changes it (review REL-BAIT F1): blocked, with Make a new version and Cancel
        raise ReleaseBlocked(" ".join(held))
    if record is None:
        return
    shown = record.get("copy") or {}
    legacy = not youtube and is_legacy_card(record)
    for label, text in card_copy(metadata, youtube=youtube).items():
        if youtube and label == "hashtags":   # the documentary's upload carries no hashtags (publisher.youtube_fields)
            continue
        if legacy and label in _DERIVED:   # derived from the approved caption below (lander ruling, F1)
            continue
        if shown.get(label) != text and not (legacy and _approved(shown.get(label), text)):
            raise ReleaseBlocked(f"Not posted: the {label} to be posted is not what the review card showed. "
                                 "Make a new version: it comes to you for review first.")
