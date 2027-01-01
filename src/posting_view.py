"""
src/posting_view.py
===================
The Posting screens (the review of 2026-10-25): every booked or posted episode as a numbered list, each post on
its own line; one episode's posts in plain words, with confirmations before anything is posted or cancelled; and
🗓 The week, the coming week's posting slots with what is booked in each and which are free, including the slot each
waiting carousel will actually take (one posts in a carousel slot: the one whose deadline is earliest).
"""
import html
import json
import logging
import re
import time as clock
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import post_schedule
from .control import (POST_ICON, POST_NAME, UPLOAD_NAME, _episode_bookings, _post_links, _when, clip_words,
                      is_paused)
from .hold_advice import BOOKED, for_surface
from .notifications import QUOTE_LIMIT

log = logging.getLogger(__name__)

STATUS = {"pending": "booked", "waiting": "waits for its slot", "published": "posted", "failed": "didn't post",
          "unknown": "not sure it posted: check the platform", "cancelled": "cancelled", "posting": "posting now",
          "expired": "expired (it waited over 7 days)", "blocked": "held: it can't post as it is"}
SPACING = "sensitive-topic spacing"   # QF-73: why a sensitive topic's carousel waits, and why it expired
NO_SLOT = "no carousel slot before its deadline"   # rc86: why one expired that only lost its slots to other carousels
PLAN_REASONS = (SPACING, NO_SLOT)     # an expiry the carousel plan caused: its booking's "spacing_why" says how
AFTER_REEL = "after its Reel, in a carousel slot"   # a waiting carousel with no planned slot, nothing held against it
HELD_NOTE = QUOTE_LIMIT   # a held carousel's reason on Details: whole up to an item's folded text (LAND-32 port 2)
# ("story": the Story pictures posted until 2026-12-24, src/story_retired.py, in an episode's history only)
KIND_ICON = {"reel": "🎬", "story": "📱", "carousel": "🖼", "fb_text": "📝", "fb_photo": "🏞", "fb_gallery": "🖼",
             "tiktok": "🎵"}
SHORT_UNCONFIRMED = "YouTube Short: unconfirmed; check YouTube before retrying"
FOLLOWER_LIVE = ("pending", "waiting", "published", "unknown", "posting")   # main.rebook_followers refuses beside these
REBOOK_LABEL = "📱 Rebook missing posts"   # within the 28-character label cap
# Why a booking was cancelled, in the operator's words (a bare "cancelled" gave no idea what had happened or
# whether anything was needed: operator, 2026-10-27)
CANCEL_WHY = {"the Reel did not post": "its Reel's slot failed, so it was not posted",
              "cancelled by the operator": "you cancelled it",
              "cancelled with its Reel": "you cancelled its Reel",
              "replaced by a new version": "you asked for a new version of this episode"}
# A blocked booking (QF-110): the release checks refused it at its slot, so trying again cannot change it.
# A cancel (or the clean chat's Undo of a booked Approve) refused because the Reel began to post (QF-69, wording
# approved 2026-11-16); the review panel keeps its Approved item when a cancel answers this
NOT_CANCELLED = "⏹ Not cancelled: the Reel has started posting or has posted. Posting shows what happened."
# The same for a carousel or card booking whose upload has begun or ended (QF-69b): {name} is UPLOAD_NAME's word
NOT_CANCELLED_PHOTOS = "⏹ Not cancelled: its {name} upload has begun or has ended. Posting shows what happened."
BLOCKED_NEXT = ("Trying again won't change this. Make a new version (you review it first), or cancel. Once its cause "
                "is put right, Book again takes the next free time.")


def legacy_new_version(db, run_id: str) -> bool:
    """Whether ♻️ Make a new version is the remedy for a run that is not booked: held only because it was approved
    before the review proof existed (telegram_state.LEGACY_APPROVAL), finished (simulated or approved), with no
    booking and nothing of its Reel live (TG G1 round 3c). main.prepare_new_version accepts exactly these."""
    from .telegram_state import LEGACY_APPROVAL, publication_problem
    run = db.get_run(run_id) or {}
    if run.get("status") not in ("simulated", "approved"):
        return False
    if db.list_scheduled_posts(("pending", "waiting", "blocked", "posting"), run_id=run_id):
        return False
    if any(p.get("status") in ("published", "unknown") for p in db.list_publications(run_id)):
        return False
    try:
        return publication_problem(db, run_id) == LEGACY_APPROVAL
    except Exception:  # noqa: BLE001 - its proof cannot be read: no remedy is offered on a guess
        return False


def new_version_button(db, run_id: str) -> dict[str, str]:
    return {"text": "♻️ Make a new version", "callback_data": f"newversionask:{db.run_key(run_id)}"}


def blocked_buttons(db, post: dict[str, Any]) -> list[list[dict[str, str]]]:
    """What can work on a blocked booking: a new version (it asks first); booking it again at the next free slot,
    which checks it now and books it only when nothing holds it any more (r5: a release that fixes its cause, lander
    ruling 2026-12-19); cancelling it (asks first); the details."""
    key = db.run_key(post["run_id"])
    return [[new_version_button(db, post["run_id"])],
            [{"text": "⏭ Book again: next free slot",   # bound to the time shown: a replay books it once (QF-197)
              "callback_data": f"movepost:{post['id']}:{booking_revision(post.get('due_at'))}"}],
            [{"text": "⏹ Cancel booking", "callback_data": f"cancelask:{post['id']}"},
             {"text": "📋 Details", "callback_data": f"cpost:{key}"}]]


def _short_thumbnail(pubs, shorts) -> str:
    """Whether the posted Short has its cover: "set" (by the bot itself, the button, or the try after posting until
    QF-83), else "not set", with what YouTube asks for when it said so."""
    tries = [x for x in pubs if x.get("channel") == "youtube:thumbnail"]
    if any(x.get("status") == "published" for x in tries):
        return "set"
    if tries and max(tries, key=lambda x: x["id"]).get("status") == "pending":
        return "not set yet, YouTube is still processing the video"
    if not tries and not any('"thumbnail"' in (x.get("response_payload_json") or "") for x in shorts):
        return "not set"
    error = ""
    for x in shorts:  # the try made right after the Short posted
        try:
            first = (json.loads(x.get("response_payload_json") or "{}").get("thumbnail") or {})
        except ValueError:
            first = {}
        if first.get("set"):
            return "set"
        error = str(first.get("error") or error)
    if tries:  # the latest button tap says more than the first try
        try:
            error = str(json.loads(tries[-1].get("response_payload_json") or "{}").get("error") or error)
        except ValueError:
            pass
    return "not set" + (" (YouTube needs the channel verified: youtube.com/verify)" if "403" in error else "")


def expiry_words(p: dict[str, Any]) -> str:
    """Why an expired booking expired, as its expiry recorded it (UI-01g round 3: a carousel held at its slot with
    no carousel slot left in its window, found by the posting loop or by a Redraw tap), with the end of its window;
    "" for a booking whose expiry recorded no reason (it waited past its deadline: STATUS's words) and for one the
    carousel plan left without a slot (PLAN_REASONS), which status_words words from its own record. Only a reason
    the expiry itself wrote (with its expired_at) counts, never one left in the detail from before."""
    detail = p.get("detail") or {}
    reason = str(detail.get("reason") or "")
    if p["status"] != "expired" or not detail.get("expired_at") or not reason or reason in PLAN_REASONS:
        return ""
    end = post_schedule._parse(detail.get("window_end"))
    return reason + (f" (until {post_schedule.fmt(end)})" if end else "")


def status_words(db, p: Dict[str, Any], on_episode: bool = False) -> str:
    """A booking's state as the operator reads it; a cancelled one says why and what can be done."""
    words = STATUS.get(p["status"], p["status"])
    from .slide_fix import is_held, standing
    if is_held(p):   # rc102
        return f"held: {standing(db, p)}"
    if expiry_words(p):   # UI-01g round 3: its true reason, not "it waited over 7 days"
        return "expired: " + expiry_words(p)
    if p["status"] == "expired" and (p.get("detail") or {}).get("reason") in PLAN_REASONS:   # QF-73: its true reason
        why = (p.get("detail") or {}).get("spacing_why")
        why = why if isinstance(why, dict) else None
        if (p.get("detail") or {}).get("by") == "operator":
            return "expired: you let it expire (" + expiry_reason(why) + ")"
        return "expired: " + why_words(why, past=True)
    if p["kind"] == "story" and p["status"] == "unknown":   # gone from both platforms after a day: nothing to check
        return "not known whether it posted"
    if p["status"] == "unknown" and (p.get("detail") or {}).get("failed"):
        return "went out in part"
    if p["status"] != "cancelled":
        return words
    reason = str((p.get("detail") or {}).get("reason") or "")
    words += ": " + CANCEL_WHY.get(reason, reason or "no reason was recorded")
    # Booking again is for an episode whose carousel is off (main.rebook_followers refuses otherwise)
    live = [x for x in db.list_scheduled_posts(FOLLOWER_LIVE, run_id=p["run_id"]) if x["kind"] == "carousel"]
    if p["kind"] == "carousel" and not live and (db.get_run(p["run_id"]) or {}).get("status") == "published":
        if rebook_too_late(db, p["run_id"]):
            return words + "; no carousel time is left before its deadline"
        words += "; its Reel has posted since: " + (f"tap {REBOOK_LABEL} below" if on_episode
                                                     else "open the episode to book it again")
    return words


def expiry_reason(why: dict[str, Any] | None) -> str:
    """The reason an expiring carousel's booking stores when the carousel plan left it no slot: SPACING when
    sensitive-topic spacing held it back, NO_SLOT when it only lost its slots to other carousels (rc86: a slot loss
    was stored as spacing). `why` is its wait's "why"; a record without one dates from QF-73, when only spacing had
    one."""
    return SPACING if (why or {}).get("kind", "spacing") == "spacing" else NO_SLOT


SLOT_DAYS = 7
SLOT_GRACE = timedelta(hours=3)          # main.MISSED_SLOT_GRACE: how long after its time a slot may still post
PROMOTED_PREFIX = "promoted:"            # main.PROMOTED_PREFIX: a dry run promoted to real posting
POSTS_ONLY_PROMOTED_KEY = "posts_only_promoted"   # main.POSTS_ONLY_PROMOTED_KEY
PAUSED_LINE = "⏸ <b>Paused</b>: nothing posts until you resume (a Reel slot missed by over 3 h moves to the next free one)."


def _first_upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _clock(when: datetime) -> str:
    """'17:00 MDT (19:00 EDT)': the operator's time, the audience's when the zones differ."""
    from . import config
    from .local_time import local, strftime   # "%Z": the zone label (TIMEZONE_LABEL in the operator's zone)
    audience = when.astimezone(post_schedule.tz())
    mine = local(when)
    if config.TIMEZONE == config.POST_TIMEZONE:
        return strftime(audience, "%H:%M %Z")
    return f"{strftime(mine, '%H:%M %Z')} ({strftime(audience, '%H:%M %Z')})"


def _skipped(db, run_id: str) -> Optional[str]:
    """Why the daemon skips the run's bookings (main._may_post), or None: a process that posts only promoted runs
    skips every run not promoted, dry or live (verification, 2026-10-25)."""
    if db.get_setting(PROMOTED_PREFIX + run_id):
        return None
    if db.get_setting("run_mode:" + run_id) == "dry_run":
        return "it's a dry run, so it posts only once you promote it (Post for real)"
    if db.get_setting(POSTS_ONLY_PROMOTED_KEY) == "true":
        return "this bot posts only runs you promoted (Post for real)"
    return None


def wont_post(db, run_id: str, outlook: dict[str, Any] | None = None) -> Optional[str]:
    """Why a booked post will not go out though its countdown runs, or None: the daemon skips the run (_skipped),
    or (QF-73) the carousel plan gives its waiting carousel no slot before its deadline, for sensitive-topic spacing
    or because other carousels take every slot of its window (carousel_outlook: one answer for every screen, the
    Needs-you alert and its expiry; told as the alert is: no_slot_told)."""
    skipped = _skipped(db, run_id)
    if skipped:
        return skipped
    for post in db.list_scheduled_posts(("waiting",), run_id=run_id):
        wait = spacing_wait(db, post, outlook=outlook)
        if not wait or not no_slot_told(wait) or wait["unconfirmed"]:
            continue   # it posts at its planned slot, or nothing is known until the other publication is
        then = ("this is the plan as booked, and it changes if the bookings do" if not acts_offered(wait) else
                "post it anyway, or it expires then" if wait["next"] else "it expires then")
        if wait["kind"] == "spacing":
            return (f"its carousel is waiting for {SPACING} and no spaced slot comes before its deadline, "
                    f"{post_schedule.fmt(wait['deadline'])}" + (f" ({why_words(wait['why'])})" if wait["lost"] else "")
                    + f": {then}")
        return (f"its carousel has no carousel slot before its deadline, {post_schedule.fmt(wait['deadline'])}: "
                f"{why_words(wait['why'])}; {then}")
    return None


def post_error(detail: Dict[str, Any]) -> str:
    """What went wrong, in words: "Instagram didn't post", not "partial: failed=['instagram']"."""
    if detail.get("alone"):   # a Facebook gallery: its own reason, no other platform had it to post
        return clip_words(str(detail.get("error") or detail.get("reason") or ""), 300)
    failed = list((detail.get("failed") or {}).keys())
    if not failed:
        m = re.search(r"failed=\[([^\]]*)\]", str(detail.get("error") or ""))
        failed = [p.strip(" '\"") for p in m.group(1).split(",") if p.strip(" '\"")] if m else []
    if failed:
        names = ", ".join(p.capitalize().replace("Youtube", "YouTube") for p in failed)
        return f"{names} didn't post; the others did"
    # A carousel held at its slot keeps its reason whole up to an item's folded text (LAND-32 port 2): a "Carousel
    # not posted" item that has to cut a long reason says the whole of it is here, one tap away.
    return clip_words(str(detail.get("error") or detail.get("reason") or ""), HELD_NOTE if detail.get("held") else 300)


INSTAGRAM_ONLY = "Instagram only"
SENT_TO = "carousel_platforms"   # a carousel booking's detail: the platforms its upload was for, when not all


def carousel_reach(db: Any, post: dict[str, Any] | None = None, slot: datetime | None = None) -> str:
    """INSTAGRAM_ONLY for a carousel that goes or went to Instagram alone, else "": a waiting one by the `slot` the
    plan gives it (post_schedule.carousel_platforms, the answer the slot loop reads at that slot; with no `post`,
    any carousel in that slot), one whose upload began by its booking's record (SENT_TO: main._post_photos). The
    words every screen, receipt and notice uses for it."""
    if post is not None and post.get("status") != "waiting":
        sent = (post.get("detail") or {}).get(SENT_TO) or ()
    else:
        sent = post_schedule.carousel_platforms(slot, post_schedule.feed_posts_on(db)) if slot else ()
    return INSTAGRAM_ONLY if sent and "facebook" not in sent else ""


SET_ASIDE_CLIP = 40   # characters of a set-aside FACEBOOK_CAROUSEL_DAYS value Status quotes


def facebook_days_line(db: Any) -> str:
    """Status's one line about FACEBOOK_CAROUSEL_DAYS, plain text (Status escapes it: it may quote operator text).
    While the setting narrows Facebook (some carousel day is Instagram only, by post_schedule.carousel_platforms):
    the days a carousel also goes to Facebook, or that there is none. While its value was set aside because it could
    not be read (config.facebook_carousel_days_note, the one reader): the value as written, its whitespace collapsed
    and clipped, and what happens instead. "" while the setting is unset or names every carousel day: Status is then
    as it was."""
    from . import config
    if config.FACEBOOK_CAROUSEL_DAYS is None and config.facebook_carousel_days_note:
        written = clip_words(" ".join(config.FACEBOOK_CAROUSEL_DAYS_RAW.split()), SET_ASIDE_CLIP)
        return f'FACEBOOK_CAROUSEL_DAYS "{written}" not used: carousels go to Facebook on every carousel day'
    feed = post_schedule.feed_posts_on(db)
    reach = {day: post_schedule.carousel_platforms(day, feed) for day in post_schedule.WEEKDAYS}
    if not any(sent and "facebook" not in sent for sent in reach.values()):
        return ""
    days = [day.capitalize() for day, sent in reach.items() if "facebook" in sent]
    return f"Carousels on Facebook: {', '.join(days)}" if days else "Carousels go to Facebook on no day"


def _reach(db: Any, post: dict[str, Any] | None = None, slot: datetime | None = None, sep: str = " · ") -> str:
    """carousel_reach as a line or sentence adds it: after `sep`, or nothing."""
    reach = carousel_reach(db, post, slot)
    return sep + reach if reach else ""


def carousel_slot_words(db: Any, slot: datetime) -> str:
    """A carousel slot as a reply, question or notice names it: its time, and that a carousel posted there goes
    to Instagram only when that is so."""
    return post_schedule.fmt(slot) + _reach(db, slot=slot, sep=", ")


def _spacing_reason(db, post: dict[str, Any], slot: datetime) -> str:
    """Why sensitive-topic spacing keeps this carousel from `slot` (db.topic_problem), "" when it does not."""
    topic_id = (db.get_run(post["run_id"]) or {}).get("topic_id")
    return db.topic_problem(topic_id, slot, run_id=post["run_id"], spacing_only=True) if topic_id else ""


def _rank(post: dict[str, Any], deadline: datetime, reel_at: datetime, overrides: Any = (), lead: Any = None,
          ahead: Any = ()) -> tuple:
    """The daemon's order at a carousel slot (main._post_carousel_if_due takes the plan's pick): a carousel given
    priority (QF-81's redraw, QF-73's Post anyway) first, then the one whose `deadline` is earliest (rc86: the newest
    went first, so a newer carousel that still had a later slot took an older one's last slot; ties: the earlier Reel,
    `reel_at`, then the lower booking id). Among those given priority, the earlier choice goes first (QF-73b: its
    "priority_at"; one recorded without a time counts as the earliest), so a later choice never moves a slot a reply
    already named; a "what if" (`overrides`, or `ahead` for one that keeps its spacing check: QF-73b round 2), not
    chosen yet, counts as chosen now, after every earlier choice. `lead` asks what if that carousel went before every
    other."""
    detail = post.get("detail") or {}
    if post["id"] == lead:
        return (True, float("inf"), post["id"])
    if not detail.get("priority"):
        if post["id"] in overrides or post["id"] in ahead:
            return (True, float("-inf"), post["id"])
        return (False, -deadline.timestamp(), -reel_at.timestamp(), -post["id"])
    chosen = post_schedule._parse(detail.get("priority_at") or detail.get("spacing_override_at"))
    return (True, -chosen.timestamp() if chosen else 0.0, post["id"])


def _carousels_out(db, now: datetime) -> list[datetime]:
    """When carousels really went out (or may have) in the last two days. One at the operator's own time leaves no mark
    (carousel_posted_on), and may follow a late Reel hours after its booked time; one whose upload the bot's end cut off
    leaves no publication, only its booking and when it was tried."""
    with db._conn() as conn:
        rows = conn.execute("SELECT created_at FROM publications WHERE channel = 'upload-post:carousel' AND status IN "
                            "('published', 'unknown') AND created_at >= ?",
                            ((now - timedelta(days=2)).astimezone(UTC).isoformat(),)).fetchall()
    out = [post_schedule._parse(r[0]) for r in rows]
    for p in db.list_scheduled_posts(("posting", "unknown")):
        if p["kind"] == "carousel":
            detail = p.get("detail") or {}
            tried = detail.get("tried_at") or (detail.get("claim") or {}).get("at")
            out.append(post_schedule._parse(tried or p.get("due_at") or p.get("updated_at")))
    return [t.astimezone(post_schedule.tz()) for t in out if t]


def carousel_outlook(db, now: datetime | None = None, overrides: Any = (), lead: Any = None,
                     may_post: Any = None, ahead: Any = (), feed_rule: bool = True) -> dict[str, Any]:
    """QF-73: the one answer to where each waiting carousel will post, as the daemon picks them, used by Posting, the
    episode, the dashboard, Slots, wont_post, the Needs-you alert and the expiry record alike.

    At each carousel slot (counted until its posting window closes, main.MISSED_SLOT_GRACE, unless a carousel already
    posted that day) the eligible carousel of the highest _rank takes it. A carousel is eligible from 48 h after its
    Reel to its deadline (post_schedule.carousel_may_take; while its Reel hasn't posted, its slot is a forecast) unless
    sensitive-topic spacing refuses it there; a sensitive carousel the plan puts in a slot counts on that day, as it
    will once posted. Post anyway (detail "spacing_override", or `overrides` to ask "what if") sets spacing aside for
    a carousel spacing held back; for one that only lost its slots to other carousels it gives priority alone (detail
    "post_anyway", or `ahead` to ask "what if"), and spacing still applies (QF-73b round 2). A
    carousel whose Reel is still to post (booked, late or held) cannot take a slot sooner than 48 h from now, so a
    slot whose posting window is open takes only a carousel whose Reel has posted (QF-73b: the slot loop posts the
    plan's pick). `may_post` is the daemon's own run filter (its
    _may_post); the screens use the settings it keeps (_skipped). A day on which a Facebook text post or photo
    card went out takes no carousel (one still booked gives way), unless the two may share it
    (fb_text_post.shares_the_day: midweek, 4 hours apart), you chose Post anyway for it, or the day's carousel goes
    to Instagram only (post_schedule.carousel_platforms);
    `feed_rule=False` asks where they would go without that rule (the daemon's notice). A carousel at the operator's
    own time (src/own_time.py) is in the plan at that time and competes for no slot; no other takes a slot within
    post_schedule.APART of it.

    Returns {"plan": {booking id: slot}, "over": the ids spacing is set aside for, "chosen": the ids Post anyway was
    chosen for (with or without spacing set aside), "now", "waits": {booking id: wait}, "refused": {booking id:
    [(slot, spacing's reason), ...]}, "own": the ids at the operator's own time,
    "load": (the waiting carousels this plan looked at, those of them it gives a
    slot: load_line)}. A wait is given for a carousel spacing refused at a slot
    (in the plan, or earlier at its slot: its booking's "waiting_for"), one you chose to post anyway that gets no
    slot, one a carousel you chose to post anyway displaced (it would otherwise have taken that slot), and (QF-73b)
    one that loses every slot to other carousels, whose deadlines are earlier as a rule: {"kind": "spacing" | "slot",
    "reason": spacing's words, "why": what keeps it from a slot (why_words), "lost": a slot it lost is named,
    "earliest": its planned slot or None (none before its deadline), "deadline", "state": its Reel's, "unconfirmed":
    spacing waits for an unconfirmed publication, "override": Post anyway was chosen}."""
    from . import cadence, config
    from .topic_policy import TOO_CLOSE, UNCONFIRMED, _day
    now = now or datetime.now(UTC)
    overrides, ahead = set(overrides), set(ahead)
    allowed = may_post or (lambda run_id: not _skipped(db, run_id))
    waiting = [p for p in db.list_scheduled_posts(("waiting",)) if allowed(p["run_id"])]  # as the daemon skips
    reels = {p["id"]: post_schedule.carousel_reel(db, p) for p in waiting}
    waiting = [p for p in waiting if reels[p["id"]][0] in ("posted", "booked")]   # a Reel that won't post: no slot yet
    over = {p["id"] for p in waiting if (p.get("detail") or {}).get("spacing_override")} | overrides
    chosen = over | ahead | {p["id"] for p in waiting if (p.get("detail") or {}).get("post_anyway")}
    out: dict[str, Any] = {"plan": {}, "waits": {}, "over": over, "chosen": chosen, "now": now, "refused": {},
                           "load": (0, 0), "own": set()}
    if not waiting:
        return out
    feed_on = post_schedule.feed_posts_on(db)
    runs = {p["id"]: db.get_run(p["run_id"]) or {} for p in waiting}
    plan: dict[int, datetime] = out["plan"]
    for p in waiting:   # at your own time, or right after its late Reel, while spacing allows it
        at = post_schedule.own_slot(p, reels[p["id"]][1], runs[p["id"]].get("status") == "published", now, SLOT_GRACE)
        if at and (p["id"] in over or post_schedule.AGAINST_RULE in p["detail"] or not _spacing_reason(db, p, at)):
            plan[p["id"]] = at.astimezone(post_schedule.tz())
    own, everyone = dict(plan), waiting
    out["own"] = set(own)
    waiting = [p for p in waiting if p["id"] not in own]
    gone = _carousels_out(db, now)
    from .fb_text_post import feed_moments, grid_kept_off
    feed = feed_moments(db) if feed_rule else []
    taken = db.get_setting("carousel_posted_on")

    def instagram_only() -> None:
        """An own time on a day whose one Facebook picture or text post is another: Instagram alone."""
        for pid, at in own.items():
            if grid_kept_off(at, feed) or (taken or "").startswith(at.date().isoformat()) or any(
                    s.date() == at.date() and s < at for s in [*plan.values(), *gone]):
                plan[pid] = post_schedule.InstagramSlot.combine(at.date(), at.timetz())
        for pid, at in plan.items():     # each slot keeps the platforms this plan gives it
            plan[pid] = post_schedule.with_reach(at, feed_on)
    if not waiting:
        instagram_only()
        out["load"] = (len(everyone), len(plan))
        return out
    topics = {pid: run.get("topic_id") for pid, run in runs.items()}
    sensitive = {t: bool((db.get_topic_by_id(t) or {}).get("sensitivity")) for t in set(topics.values()) if t}
    shown = [(topics[pid], at) for pid, at in own.items() if sensitive.get(topics[pid])]   # each sensitive one planned
    deadlines = {p["id"]: post_schedule.carousel_deadline(reels[p["id"]][1]) for p in waiting}
    seen: dict[int, dict[str, Any]] = {p["id"]: {"refused": "", "lost": None, "displaced": None} for p in waiting}

    def rank(p: dict[str, Any]) -> tuple:
        return _rank(p, deadlines[p["id"]], reels[p["id"]][1], overrides, lead, ahead)
    day = min(max(now - SLOT_GRACE, reels[p["id"]][1] + post_schedule.carousel_gap()) for p in waiting
              ).astimezone(post_schedule.tz()).date()
    last = max(deadlines.values()).astimezone(post_schedule.tz()).date()
    slots = cadence.carousel_slots(db)
    for slot in [s for n in range((last - day).days + 1) for s in slots(day + timedelta(days=n))]:
        if slot + SLOT_GRACE <= now or post_schedule.carousel_taken(taken, slot):
            continue
        if any(abs(max(slot, now) - at) < post_schedule.APART for at in own.values()) or any(
                abs(slot - at) < post_schedule.APART or slot <= at < slot + SLOT_GRACE for at in gone):
            continue   # beside one at your own time, or used: a carousel really went out near it, or while it was open
        slot = post_schedule.second_of_day(slot, taken, [*plan.values(), *gone])
        eligible = []
        feed_day = "facebook" in post_schedule.carousel_platforms(slot, feed_on) and grid_kept_off(slot, feed)
        for p in waiting:
            if p["id"] in plan or not post_schedule.carousel_may_take(slot, reels[p["id"]][1]):
                continue
            if feed_day and p["id"] not in chosen:
                continue   # its Facebook post would be that day's second non-Reel feed post: the next free day
            if reels[p["id"]][0] != "posted" and slot < now + post_schedule.carousel_gap():
                continue   # its Reel is still to post (late, or held: QF-110), so no earlier than now: not this slot
            if slot <= now and runs[p["id"]].get("status") != "published":
                continue   # its posting window is open and its run has not posted: the slot loop cannot post it
            reason = "" if p["id"] in over else _spacing_reason(db, p, slot)
            topic = topics[p["id"]]
            if not reason and p["id"] not in over and sensitive.get(topic) and any(
                    t != topic and abs((_day(slot) - _day(s)).days) <= config.SENSITIVE_TOPIC_GAP_DAYS for t, s in shown):
                reason = TOO_CLOSE
            if reason:
                seen[p["id"]]["refused"] = UNCONFIRMED if reason == UNCONFIRMED else seen[p["id"]]["refused"] or reason
                out["refused"].setdefault(p["id"], []).append((slot, reason))
            else:
                eligible.append(p)
        if not eligible:
            continue
        win = max(eligible, key=rank)
        plan[win["id"]] = slot
        if sensitive.get(topics[win["id"]]):
            shown.append((topics[win["id"]], slot))
        rest = [p for p in eligible if p is not win]
        for p in rest:
            seen[p["id"]]["lost"] = seen[p["id"]]["lost"] or (slot, win)
        plain = [p for p in rest if p["id"] not in chosen]
        if win["id"] in chosen and plain:   # the one that would have taken it, but for Post anyway
            runner = max(plain, key=rank)
            seen[runner["id"]]["displaced"] = seen[runner["id"]]["displaced"] or (slot, win)
    instagram_only()
    out["load"] = (len(everyone), len(plan))
    for p in waiting:
        pid, s, detail = p["id"], seen[p["id"]], p.get("detail") or {}
        # spacing held it back: at a slot of the plan, or (no slot left to plan) at an earlier slot, its booking says
        spaced = pid not in over and bool(s["refused"] or (pid not in plan and detail.get("waiting_for") == "spacing"))
        if pid in plan and not spaced:
            continue
        if pid not in plan and not (spaced or pid in chosen or s["displaced"] or s["lost"]
                                    or isinstance(detail.get("spacing_why"), dict)):
            continue   # no slot of its window is left to plan, and nothing was ever said about it
        # QF-73b: one that only loses to other carousels (their deadlines earlier, as a rule) has a wait as well: the
        # screens and the Needs-you notice say so, never "after its Reel" up to a silent expiry (QF-110: never silent)
        kind = "spacing" if spaced else "slot"
        lost = s["displaced"] or s["lost"]
        why: dict[str, Any] = {"kind": kind, "chosen": pid in chosen}
        if pid not in plan and lost:
            why.update(slot=lost[0].isoformat(), to=db.run_label(lost[1]["run_id"]), to_chosen=lost[1]["id"] in chosen,
                       sooner=deadlines[lost[1]["id"]] < deadlines[pid])
        elif pid not in plan and not s["refused"] and isinstance(detail.get("spacing_why"), dict):
            why = detail["spacing_why"]   # no slot is left to plan: the record its booking keeps says why
        refused = s["refused"] if s["refused"] != UNCONFIRMED else ""
        out["waits"][pid] = {"kind": kind, "reason": refused or str(detail.get("spacing") or s["refused"]),
                             "why": why, "lost": bool(why.get("slot")), "earliest": plan.get(pid),
                             "deadline": deadlines[pid], "state": reels[pid][0],
                             "unconfirmed": s["refused"] == UNCONFIRMED,
                             # Post anyway already did what it can: set spacing aside (a spacing wait), or gave
                             # priority (any other); priority alone does not answer spacing (QF-73b round 2)
                             "override": pid in (over if kind == "spacing" else chosen)}
    return out


def carousel_plan(db, now: Optional[datetime] = None, days: int = SLOT_DAYS + 7,
                  outlook: dict[str, Any] | None = None) -> Dict[int, datetime]:
    """The carousel slot each waiting carousel will take, as the daemon picks them (carousel_outlook: one per
    carousel slot, priority first, then the earliest deadline; post_schedule.carousel_may_take, from 48 h to 7 days
    after its Reel posts or, while it hasn't, after its Reel's slot; sensitive-topic spacing unless you chose Post
    anyway). A carousel with no slot before it expires is left out; so is a slot more than `days` days ahead.
    `outlook`: the plan already asked for at `now`."""
    now = now or datetime.now(timezone.utc)
    end = now.astimezone(post_schedule.tz()).date() + timedelta(days=days)
    plan = (outlook or carousel_outlook(db, now))["plan"]
    return {pid: slot for pid, slot in plan.items() if slot.date() < end}


def no_slot_told(wait: dict[str, Any]) -> bool:
    """Whether a wait the plan gives no slot is said now (the Needs-you item, the Won't-post warning, the episode's
    lines: one rule). One that only loses its slots to other carousels is said as soon as that is so, while its Reel
    is only booked too (rc86: it was said once its Reel had posted, days later); sensitive-topic spacing is said
    once its Reel has posted, when its window is known."""
    return not wait["earliest"] and (wait["state"] == "posted" or wait["kind"] == "slot")


def acts_offered(wait: dict[str, Any]) -> bool:
    """Whether Post anyway and Let it expire are offered for a wait that is said: once its Reel has posted, as
    before rc86. Until then the plan is a forecast: a Post anyway chosen on it holds while every Reel posts at its
    slot, and not when its Reel's booking then moves (the slot its reply named went to another carousel, and a third
    lost its slot unnamed; measured: docs/reviews/rc86-carousel-2026-12-20/README.md, "Post anyway")."""
    return wait["state"] == "posted"


def load_line(outlook: dict[str, Any]) -> str:
    """One line for Posting and Slots while the carousel plan leaves at least one waiting carousel without a slot,
    else "". Its numbers are the plan's own (carousel_outlook's "load"). It compared the carousels with the slots
    still to come in number, so six carousels beside six slots, none of them left in the sixth's window, showed
    nothing (rc86 review)."""
    waiting, placed = outlook["load"]
    left = waiting - placed
    if left <= 0:
        return ""
    return (f"🖼 {waiting} carousel{'' if waiting == 1 else 's'} waiting, {placed} with a slot; {left} "
            + ("has none before its deadline" if left == 1 else "have none before their deadlines"))


def carousel_receipt(db, post_id: int, now: datetime | None = None,
                     may_post: Any = None) -> tuple[datetime | None, str]:
    """What a reply says of a waiting carousel just booked, re-timed or redrawn (rc86: the approval receipt, Post
    now and Redraw named post_schedule.first_carousel_slot, a slot the plan may give to another carousel): (the slot
    the carousel plan gives it, "") or (None, why it has none, as Posting words it: its wait, with the carousel that
    takes its slot, and where its choice comes (receipt_next); "" when the plan holds nothing against it: no slot
    of its window is left, or its run is not posted by this bot)."""
    outlook = carousel_outlook(db, now, may_post=may_post)
    slot = outlook["plan"].get(post_id)
    wait = None if slot else outlook["waits"].get(post_id)
    if not wait:
        return slot, ""
    return None, (spacing_words(wait) + (": " + why_words(wait["why"]) if wait["kind"] == "slot" else "")
                  + receipt_next(db, wait))


def receipt_next(db, wait: dict[str, Any]) -> str:
    """What a receipt says comes next for a carousel the plan gives no slot, "" when nothing is said of it yet
    (no_slot_told). It promised "a notice says what you can do" every time (rc86 review): while its Reel is only
    booked the notice offers no choice yet, so the receipt says when the choice comes; and while posting is paused
    the posting loop sends no notice at all, so it names the screen that offers the choice."""
    if not no_slot_told(wait) or wait["unconfirmed"]:
        return ""
    if not acts_offered(wait):
        return "; Post anyway and Let it expire are offered once its Reel has posted"
    return "; its page on Posting says what you can do" if is_paused(db) else "; a notice says what you can do"


def stale_choice_words(db, post_id: Any) -> str:
    """The reply to Post anyway or Let it expire for a carousel the plan no longer keeps from a slot (a button of an
    earlier notice), saying what is true of that carousel now: it has left the queue (how), or it has a slot (which).
    It said "not waiting for sensitive-topic spacing any more" of every carousel, also of one that never waited for
    spacing (rc86 review). HTML."""
    post = _booking(db, str(post_id))
    if post is None or post["kind"] != "carousel":
        return "🖼 That carousel is not waiting any more: see Posting."   # its booking is gone
    label = html.escape(db.run_label(post["run_id"]))
    if post["status"] != "waiting":
        return (f"🖼 The carousel of {label} is not waiting any more ({html.escape(status_words(db, post))}). "
                "Nothing was changed.")
    slot = carousel_outlook(db)["plan"].get(post["id"])
    return (f"🖼 The carousel of {label} " + (f"has a carousel slot now, {html.escape(carousel_slot_words(db, slot))}"
                                              if slot else "is not held back any more: see Posting")
            + ". Nothing was changed.")


def post_anyway_outcome(db, post: dict[str, Any], now: datetime | None = None,
                        outlook: dict[str, Any] | None = None) -> dict[str, Any]:
    """What Post anyway would secure for this carousel, from the plan itself: {"slot": the slot the plan then gives
    it, or None; "blocked_by": the booking id of a carousel you already chose to post anyway that holds the only slot
    it could take (Post anyway then changes nothing: the first choice keeps its slot); "displaced": the booking ids
    it would leave with no slot before their deadline}. An earlier choice keeps the slot it was given (_rank), so
    the slot named here is the one it posts at unless a check at that slot holds it (QF-73b). Spacing is set aside
    only for a carousel spacing held back (sets_spacing_aside); for any other it is asked by rank alone, so the slot
    named is one spacing allows (QF-73b round 2)."""
    base = outlook or carousel_outlook(db, now)
    what_if = ({"overrides": {post["id"]}} if sets_spacing_aside(post, base) else {"ahead": {post["id"]}})
    then = carousel_outlook(db, base["now"], **what_if)
    slot = then["plan"].get(post["id"])
    if slot is None:   # which earlier choice holds the slot it could have taken: the one that would lose it
        first = carousel_outlook(db, base["now"], lead=post["id"], **what_if)
        blocked = [pid for pid, held in base["plan"].items()
                   if pid != post["id"] and pid in base["chosen"] and first["plan"].get(pid) != held]
        return {"slot": None, "blocked_by": blocked[0] if blocked else None, "displaced": []}
    lose = [pid for pid in base["plan"] if pid != post["id"] and pid not in then["plan"]]
    return {"slot": slot, "blocked_by": None, "displaced": lose}


def left_without(db, ids: Any) -> list[tuple[dict[str, Any], str, str]]:
    """rc86: the waiting carousels a Post anyway leaves without a slot (post_anyway_outcome's "displaced"), each as
    (its booking, its episode's label, its deadline in words: when it expires unless a slot comes free). The notice,
    the question and the reply name both: they said which carousel gives its slot up, never until when."""
    waiting = {p["id"]: p for p in db.list_scheduled_posts(("waiting",))}
    return [(waiting[i], db.run_label(waiting[i]["run_id"]),
             post_schedule.fmt(post_schedule.carousel_deadline(post_schedule.carousel_reel(db, waiting[i])[1])))
            for i in ids if i in waiting]


def gives_up(db, ids: Any) -> list[str]:
    """What Post anyway's question and its reply say of each carousel it leaves without a slot (left_without): one
    sentence each, without its full stop."""
    return [f"The carousel of {label} gives up that slot and has none left before its deadline, {until}: it expires "
            "then unless a slot comes free" for _, label, until in left_without(db, ids)]


def sets_spacing_aside(post: dict[str, Any], outlook: dict[str, Any]) -> bool:
    """Whether Post anyway sets sensitive-topic spacing aside for this carousel: only when spacing is what holds it
    back (its wait, or its booking's record). One that only lost its slots to other carousels gets priority alone,
    and spacing keeps applying to it (QF-73b round 2: the QF-73 safety rule)."""
    detail = post.get("detail") or {}
    wait = outlook["waits"].get(post["id"])
    return bool(detail.get("spacing_override") or detail.get("waiting_for") == "spacing"
                or (wait or {}).get("kind") == "spacing")


def spacing_wait(db, post: dict[str, Any], now: datetime | None = None,
                 outlook: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """QF-73: how the carousel plan (carousel_outlook) holds a waiting carousel back, or None (it posts at its planned
    slot as any other). The outlook's wait, with "next": the slot Post anyway would give it (post_anyway_outcome;
    None when Post anyway cannot give it one, or was already chosen)."""
    if post.get("kind") != "carousel" or post.get("status") != "waiting":
        return None
    out = outlook or carousel_outlook(db, now)
    wait = out["waits"].get(post["id"])
    if wait is None:
        return None
    nxt = None if wait["earliest"] or wait["override"] else post_anyway_outcome(db, post, outlook=out)["slot"]
    return {**wait, "next": wait["earliest"] or nxt}


def why_words(why: dict[str, Any] | None, past: bool = False) -> str:
    """What keeps a carousel from a slot, in words (carousel_outlook's "why", kept on its booking as "spacing_why")."""
    why = why or {"kind": "spacing"}
    if not why.get("slot"):
        if why.get("kind", "spacing") == "spacing":
            return f"{SPACING} left no carousel slot before its deadline"
        return "no carousel slot " + ("was" if past else "is") + " left before its deadline"
    took = "took" if past else "takes"
    slot = post_schedule.fmt(datetime.fromisoformat(why["slot"]))
    other = str(why.get("to") or "another episode")
    if why.get("to_chosen"):
        who = f"the carousel of {other}, which you " + ("also " if why.get("chosen") else "") + "chose to post anyway,"
    else:   # a record without "sooner" lost its slot under the order of its day (before rc86: the newest first)
        who = f"the carousel of {other}, " + ("whose deadline is earlier," if why.get("sooner")
                                              else "which goes first,")
    if why.get("kind", "spacing") == "spacing":
        return f"{SPACING} held it back, then {who} {took} its spaced slot, {slot}"
    return f"{who} {took} its " + ("only " if why.get("chosen") else "") + f"carousel slot, {slot}"


def spacing_words(wait: dict[str, Any], slot: datetime | None = None) -> str:
    """The wait in words: the slot it will take (the plan's, as the daemon picks), or that none is left."""
    slot = slot or wait.get("earliest")
    if slot:
        return f"waiting: {SPACING}, earliest {post_schedule.fmt(slot)}"
    if wait.get("unconfirmed"):
        return f"waiting: {SPACING}, until another sensitive topic's publication is confirmed"
    if wait.get("kind", "spacing") == "spacing":
        return f"waiting: {SPACING}, no spaced slot before its deadline, {post_schedule.fmt(wait['deadline'])}"
    return f"waiting: no carousel slot before its deadline, {post_schedule.fmt(wait['deadline'])}"


def spacing_buttons(post: dict[str, Any], wait: dict[str, Any] | None = None) -> list[list[dict[str, str]]]:
    """What you can do about a carousel the plan leaves no slot for: post it anyway at the slot the plan then gives
    it (only while there is one: post_anyway_outcome), or let it expire, as it does if you do nothing."""
    row = [{"text": "⏹ Let it expire", "callback_data": f"carexpire:{post['id']}"}]
    if wait is None or wait.get("next"):
        row.insert(0, {"text": "▶️ Post anyway", "callback_data": f"carspaceask:{post['id']}"})
    return [row]


def story_frames_sent(db, run_id: str, detail: dict[str, Any]) -> int:
    """How many Story frames of a run have gone out, retries included (QF-103): the distinct frame numbers with a
    published upload-post:story receipt, together with the booking's own record of them, its first send's
    posted_parts and the frame a successful retry sent. The booking's record is needed for a retry made before
    QF-80, recorded as part 1 whatever frame it sent. A retry's frame is taken as retry_post chooses it (the
    booking's `part`, else the frame after posted_parts), because retry_post stores no `part` of its own:
    a production episode's first send stored {posted_parts 2} and no part, and its retry sent frame 3 (2026-10-25)."""
    parts = set(range(1, int(detail.get("posted_parts") or 0) + 1))
    if (detail.get("last_retry") or {}).get("status") == "published":
        parts.add(int(detail.get("part") or int(detail.get("posted_parts") or 0) + 1))
    for pub in db.list_publications(run_id):
        if pub.get("channel") == "upload-post:story" and pub.get("status") == "published":
            try:
                part = json.loads(pub.get("response_payload_json") or "{}").get("part")
            except ValueError:
                part = None
            if part:
                parts.add(int(part))
    return len(parts)


def _unbooked_reel(db, run_id: str, shorts: list, lines: list, buttons: list) -> None:
    """A Reel posted at once (no booking) that missed a part: each part's own state and its recovery, so the partial
    receipt's 🗓️ Posting opens what to do (QF-198: the page said only "Nothing is booked")."""
    from . import config
    if (db.get_run(run_id) or {}).get("status") != "published":
        return
    key, row = db.run_key(run_id), []
    missing, retries = reel_failed_platforms(db, run_id)
    unsure = reel_unsure(db, run_id)
    if missing or unsure:
        lines += ["", "🎬 <b>Reel</b> · posted" + "".join(
            f"; {words} {html.escape(', '.join(PLATFORM_WORDS.get(p, p) for p in names))}"
            for words, names in (("not on", missing), ("not known on", unsure)) if names)]
        if said := open_retry_line(db, run_id):
            lines.append(html.escape(said))
        if said or (missing and retries < 2):
            row += retry_row(db, run_id)
    states = {x.get("status") for x in shorts}
    if "unknown" in states and not states & {"published", "simulated"}:
        lines.append(html.escape(_short_open_line(db, run_id, shorts)))
        if short_unsettled(shorts):   # found or settled by you, never re-sent blindly (ruling 2026-12-19)
            row.append(short_check_button(key))
    elif shorts and not states & {"published", "simulated"} and config.YOUTUBE_SHORTS:
        lines.append(html.escape(_short_open_line(db, run_id, shorts)))
        row.append(short_check_button(key))   # Upload-Post's "failed" is not YouTube's word: it is looked up first
    elif not shorts:
        from . import short_upload
        private = short_upload.state(db, run_id)   # rc90: private first, not public yet
        if private:
            lines.append(html.escape(f"YouTube Short: {private[1]}"))
            row.append(short_check_button(key) if short_upload.is_missing(db, run_id) else
                       {"text": "▶️ Post Short now", "callback_data": f"ytshortask:{key}"})
    if row:
        buttons.append(row)


def _made(db, run_id: str) -> str:
    """The line under an episode's name: its headline and when it was made; the headline only where it says more."""
    label, name = db.run_label(run_id), db.run_name(run_id)
    title, _, at = label.rpartition(" · ")
    plain = title.strip("\"“” ").casefold().removeprefix("the ")
    return f"Made {at}" if at and plain == name.casefold().removeprefix("the ") else _first_upper(label)


def cancel_carousel(p: dict[str, Any]) -> list[dict[str, str]]:
    return [{"text": "⏹ Cancel carousel", "callback_data": f"cancelask:{p['id']}"}]


def _again_by(db, run_id: str) -> tuple[bool, datetime | None]:
    """(whether a carousel time is left for this episode's carousel, its last one)."""
    from . import cadence
    reel_at, slots = post_schedule.carousel_reel(db, {"run_id": run_id})[1], cadence.carousel_slots(db)
    return (post_schedule.first_carousel_slot(reel_at, slots=slots) is not None,
            post_schedule.last_carousel_slot(reel_at, slots))


def rebook_too_late(db, run_id: str) -> bool:
    """Whether booking again could only bring back a carousel you cancelled, and no time is left for it."""
    carousels = [p for p in db.list_scheduled_posts(("cancelled", "failed", "expired"), run_id=run_id)
                 if p["kind"] == "carousel"]
    yours = all((p.get("detail") or {}).get("reason") == "cancelled by the operator" for p in carousels)
    return bool(carousels) and yours and not tiktok_follows(db, run_id) and not _again_by(db, run_id)[0]


def carousel_again(db, run_id: str) -> str:
    """Whether and how a carousel that is cancelled alone can be booked again, and with which slides."""
    from .slide_fix import new
    held = " It then comes back held, with the correction of its slides as it is now." if new(
        db, db.get_run(run_id) or {}) else ""
    if (db.get_run(run_id) or {}).get("status") != "published":
        return "Once its Reel has posted, its page offers to book the carousel again." + held
    left, last = _again_by(db, run_id)
    if not left:
        return "It can't be booked again: no carousel time is left for it" + (
            f". The last one was {post_schedule.fmt(last)}." if last else ".")
    return (f"It can be booked again: {REBOOK_LABEL} on its page takes the next free carousel time. The last one for it "
            f"is {post_schedule.fmt(last) if last else 'today'}." + held)


def _at(value: Any) -> str:
    """A time on an episode's page, in one line of a phone: "Sun 27 Dec 11:00 ABT (12:00 EST)"."""
    return _when(value, ahead=False).replace(" audience)", ")")


def never_posts(db, post: dict[str, Any]) -> bool:
    """rc103: whether this carousel did not go out and never will (main._hold_carousel, binding or final): booking it
    again would only hold it again. One whose slides are back, or whose plan has a photo now, can be booked."""
    detail = post.get("detail") or {}
    if post["kind"] != "carousel" or post["status"] != "failed" or not (detail.get("binding") or detail.get("final")):
        return False
    if detail.get("binding"):
        return True
    from .carousel_lazy import no_real_photo, planned
    master = (db.get_run(post["run_id"]) or {}).get("master_video_path")
    folder = Path(master).parent if master else None
    if folder is None or not folder.is_dir():
        return True
    slides = any((folder / "carousel").glob("carousel_slide_*.jpg"))
    return not (slides or planned(folder) and not no_real_photo(folder))


def posting_episode(db, run_id: str) -> Tuple[str, List[List[Dict[str, str]]]]:
    """One episode's posts in plain words: booked, slot (with how far away), posted, its own links, what went
    wrong, and the actions on it; posting now and cancelling each ask first."""
    from .control import _promotion_problem
    from .notice_conditions import replaced
    from .slide_fix import is_held
    e = html.escape
    posts = dict(_episode_bookings(db)).get(run_id, [])
    from . import booked_version
    if booked_version.paused(db, run_id):
        return booked_version.status(db, run_id)
    outlook = carousel_outlook(db)   # QF-73: one plan for the slot, the wait, its warning and its buttons
    plan = outlook["plan"]
    lines = [f"<b>{e(db.run_name(run_id))}</b>", e(_made(db, run_id))]
    if is_paused(db):
        lines.append(PAUSED_LINE)
    why = wont_post(db, run_id, outlook) if any(p["status"] in ("pending", "waiting") for p in posts) else None
    if why:
        lines.append(f"⚠️ <i>Won't post: {e(why)}</i>")
    buttons: List[List[Dict[str, str]]] = []
    if not posts:
        lines += ["", "Nothing is booked for this episode."]
    from . import own_time
    run = db.get_run(run_id) or {}
    if own_time.bookable(db, run) and not _promotion_problem(run, db):
        buttons += own_time.buttons(db, None, run_id)
    key = db.run_key(run_id)
    shorts = [x for x in db.list_publications(run_id) if x.get("channel") == "youtube-shorts"]
    if run.get("status") == "publish_unknown":
        from . import reel_history
        if reel_history.pending(db, run_id):
            buttons.append([{"text": "🔎 Check Reel history", "callback_data": f"v2.reelhistory:{key}"}])
    if not any(p["kind"] == "reel" for p in posts):
        _unbooked_reel(db, run_id, shorts, lines, buttons)
    for p in posts:
        name, detail = POST_NAME.get(p["kind"], p["kind"]), p.get("detail") or {}
        if replaced(db, p):   # rc102: nothing to do about it, and nothing of it to press
            lines += ["", f"{KIND_ICON.get(p['kind'], '•')} {e(name)} · an earlier booking did not go out; "
                          "a later one took its place"]
            continue
        if p["kind"] == "reel" and any(x.get("status") in ("published", "simulated") for x in shorts):
            name = "Reel & Short"  # its YouTube Short goes with it, and its link is under it (operator, 2026-10-27)
        lines += ["", f"{KIND_ICON.get(p['kind'], '•')} <b>{e(name)}</b> · {e(status_words(db, p, on_episode=True))}"]
        if p["kind"] == "story":   # QF-103: what went out (retries included), of an episode posted while they were
            sent = story_frames_sent(db, run_id, detail)
            if sent:
                lines.append(f"  Frames {'posted' if p['status'] == 'published' else 'confirmed'}: {sent}")
        wait = spacing_wait(db, p, outlook=outlook) if p["status"] == "waiting" else None
        if wait:   # QF-73: why it waits, until when, and (no slot left) what you can do, all from the one plan
            lines.append("  " + e(_first_upper(spacing_words(wait, wait["earliest"]))))
            if wait["kind"] == "spacing":
                why = (wait["reason"] or "Too close to another sensitive topic") + (
                    "; " + why_words(wait["why"]) if wait["lost"] else "")
            else:
                why = _first_upper(why_words(wait["why"]))
            lines.append(f"  <i>{e(why)}. Its deadline: {e(post_schedule.fmt(wait['deadline']))}.</i>")
            if no_slot_told(wait) and not acts_offered(wait):
                lines.append("  <i>Its Reel has not posted yet: this is the plan as booked, and it changes if the "
                             "bookings do. Post anyway and Let it expire are offered once it has posted.</i>")
            elif no_slot_told(wait):
                then = e(carousel_slot_words(db, wait["next"])) if wait["next"] else ""
                lines.append(f"  <i>Post anyway posts it at {then}; if you do nothing, "
                             "it expires at its deadline.</i>" if wait["next"] else "  <i>No carousel slot is left for "
                             "it before its deadline, so it expires then.</i>")
                buttons += spacing_buttons(p, wait)
        elif p["status"] == "waiting":
            slot = plan.get(p["id"])
            lines.append("  Goes out: " + (e(_at(slot.isoformat())) + _own(p, outlook) if slot else
                                       "the first carousel slot 48 h after its Reel posts (the waiting carousel whose "
                                       "deadline is earliest goes first)"))
        elif p.get("due_at") and p["status"] != "published":
            due = "Goes out" if p["status"] in ("pending", "posting") else "Was due"
            lines.append(f"  {due}: {e(_at(p['due_at']))}" + _own(p, outlook))
        if p["kind"] == "carousel" and p["status"] == "waiting" and post_schedule.carousel_reel(db, p)[0] != "waiting":
            change, *undo = own_time.buttons(db, p, run_id)
            buttons += [change, cancel_carousel(p), *undo]
            from .carousel_lazy import no_real_photo, planned
            folder = Path(run.get("master_video_path") or "").parent
            if run.get("master_video_path") and planned(folder) and not no_real_photo(folder):
                buttons.append([{"text": "🖼 Preview carousel", "callback_data": f"ccar:{key}"}])
        elif p["kind"] == "carousel" and (p["status"] == "waiting" or is_held(p)):
            buttons.append(cancel_carousel(p))
        if p["kind"] == "carousel":   # rc102: its slides' words can be put right while it waits
            from . import slide_fix
            correct = slide_fix.button(db, run, p)
            if correct:
                buttons.append([correct])
        if p["kind"] == "carousel" and carousel_reach(db, p, plan.get(p["id"])):
            lines.append("  " + e(reach_line(p, plan.get(p["id"]), any(x["kind"] == "fb_gallery" for x in posts),
                                             db=db)))
        if p["kind"] == "fb_gallery" and p["status"] == "pending":
            lines.append("  Its carousel's pictures, on Facebook alone. It moves to a later day if a carousel needs "
                         "this one.")
            buttons.append([{"text": "⏹ Cancel gallery", "callback_data": f"cancelask:{p['id']}"}])
        if p["kind"] == "fb_gallery" and p["status"] == "unknown":   # its upload never answered: you say which
            buttons.append(tiktok_settle_row(p["id"]))
        if p["status"] == "published":
            lines.append(f"  Went out: {e(_at(detail.get('posted_at') or p.get('updated_at')))}")
            links = _post_links(db, run_id, p["kind"])
            if links:
                lines.append(f"  {links}")
        elif is_held(p):
            lines.append("  <i>It takes no slot until you use them. Another carousel can go first.</i>")
        elif p["status"] != "blocked" and detail.get("reason") not in PLAN_REASONS:   # a blocked one lists its
            # reasons below; a carousel the plan left without a slot says so in its status
            note = post_error(detail)
            if expiry_words(p) and note == clip_words(str(detail.get("reason")), 300):
                note = ""   # its status already says why it expired
            if p["kind"] == "story" and p["status"] == "cancelled":
                note = ""   # and why it was cancelled
            if note:  # only while it matters: a published post no longer shows its earlier error
                lines.append(f"  <i>{e(note)}</i>")
        from .rehearsal import would_not_post
        if p["status"] in ("pending", "waiting") and (found := would_not_post(db, p["id"])):   # rc98
            lines.append(f"  <b>Would not post</b> (found in a rehearsal): {e(clip_words(found, 400))}")
            if p["kind"] == "reel":
                buttons.append([new_version_button(db, run_id)])
        if p["kind"] == "reel" and p["status"] != "published":   # rc89: its Short, as Posting's list says it
            short = short_state(db, run_id, p)
            if short:
                lines.append(f"  YouTube Short: {e(short[1])}")
                from .short_upload import is_missing
                if is_missing(db, run_id):   # rc90: your answer is needed, and its slot need not wait for it
                    buttons.append([short_check_button(key)])
        if p["kind"] == "reel" and p["status"] == "blocked":
            reasons = detail.get("reasons") or [detail.get("reason") or "no reason was recorded"]
            # a held booking's words (UI-01h; a reason stored before them is said in them too)
            lines += [f"  • {e(for_surface(str(r), BOOKED))}" for r in reasons]
            lines.append(f"  <i>{e(BLOCKED_NEXT)}</i>")
            new_version, again, (cancel, _details) = blocked_buttons(db, p)   # Details is this screen
            buttons += [new_version, again, [cancel]]
        if p["kind"] == "reel" and p["status"] == "pending":
            change, *undo = own_time.buttons(db, p, run_id)
            buttons += [[*change, {"text": "⏹ Cancel booking", "callback_data": f"cancelask:{p['id']}"}], *undo]
            if booked_version.offer(db, run_id):
                buttons.append([new_version_button(db, run_id)])
        if p["kind"] in ("fb_text", "fb_photo") and p["status"] in ("pending", "unknown"):   # QF-151: its own card
            from .fb_text_post import lane_of
            lane = lane_of(p["kind"])
            buttons.append([{"text": f"{lane.icon} Open {lane.noun}", "callback_data": f"{lane.cb}:{p['id']}"}]
                           + ([{"text": f"⏹ Cancel {lane.noun}", "callback_data": f"cancelask:{p['id']}"}]
                              if p["status"] == "pending" else []))
        if p["kind"] == "tiktok" and p["status"] == "pending":   # QF-152: withdrawn alone; the Reel stands
            buttons.append([{"text": "⏹ Cancel TikTok", "callback_data": f"cancelask:{p['id']}"}])
        if p["kind"] == "tiktok" and p["status"] == "unknown":   # its upload never answered: you say which
            buttons.append(tiktok_settle_row(p["id"]))
        asked = unknown_answer(p, db)[1] if p["kind"] == "carousel" and p["status"] == "unknown" else []
        if asked:   # rc102: its upload never answered: you say which, before any Retry
            buttons.append(asked)
        elif p["kind"] in ("carousel", "fb_gallery") and p["status"] in ("unknown", "failed") and (
                detail.get("failed") or "failed=[" in str(detail.get("error") or "")):
            buttons.append([{"text": f"🔁 Retry {name}", "callback_data": f"retrypostask:{p['id']}"}])
        if p["kind"] == "reel" and p["status"] in ("unknown", "failed"):
            if said := open_retry_line(db, run_id):
                lines.append("  " + e(said))
            buttons.append(retry_row(db, run_id))
        if p["kind"] == "reel" and p["status"] == "published":
            pubs = db.list_publications(run_id)
            ok = lambda channel: any(x.get("channel") == channel and x.get("status") == "published" for x in pubs)  # noqa: E731
            row = []
            if "facebook" in _post_links(db, run_id, "reel"):
                missing = [w for w, c in (("captions", "facebook:captions"), ("cover", "facebook:cover")) if not ok(c)]
                if missing:   # what is there needs no line
                    lines.append(f"  ⚠️ Facebook has no {' and no '.join(missing)} yet")
                row.append({"text": "💬 Captions" + (" again" if ok("facebook:captions") else ""), "callback_data": f"fbcaptions:{key}"})
                row.append({"text": "🖼 Cover" + (" again" if ok("facebook:cover") else ""), "callback_data": f"fbcover:{key}"})
            shorts = [x for x in pubs if x.get("channel") == "youtube-shorts"]
            if not any(x.get("status") in ("published", "unknown", "simulated") for x in shorts):
                # posted without its Short (a Reel posted by Retry, or a Short that failed)
                private = None if shorts else short_state(db, run_id, p)   # rc90: private first says where it stands
                lines.append("  " + (e(_short_open_line(db, run_id, shorts)) if shorts else
                                     f"YouTube Short: {e(private[1]) if private else 'not posted'}"))
                # one that was sent and failed is looked up and settled by you first (ruling 2026-12-19); one never
                # sent is posted from here, and it asks (QF-159)
                from .short_upload import is_missing
                row.append(short_check_button(key) if short_unsettled(shorts) or is_missing(db, run_id) else
                           {"text": "▶️ Post Short now", "callback_data": f"ytshortask:{key}"})
            elif not any(x.get("status") in ("published", "simulated") for x in shorts):
                lines.append("  " + e(_short_open_line(db, run_id, shorts)))   # as the receipt and Runs (QF-198)
                if short_unsettled(shorts):
                    row.append(short_check_button(key))
            elif any(x.get("status") == "published" for x in shorts):
                if not _short_link(shorts):   # its link is with the Reel's above; one posted without says so
                    lines.append("  YouTube Short: posted (no link was kept)")
                thumb = _short_thumbnail(pubs, shorts)
                # One image for search, the page and the Shorts tab since 3 Nov 2026 (src/short_cover.py)
                if thumb != "set":
                    from . import short_cover
                    lines.append(f"  YouTube thumbnail: {thumb}" + (
                        "; the bot sets it by itself" if short_cover.pending(db, run_id) else
                        "; you gave its link, so the button below sets it" if short_cover.yours(db, run_id) else ""))
                if thumb != "set":
                    row.append({"text": "▶️ YouTube thumbnail", "callback_data": f"ytthumb:{key}"})
            if row:
                buttons.append(row)
            followers = [x for x in posts if x["kind"] == "carousel"]
            spaced = any(x["status"] == "expired" and (x.get("detail") or {}).get("reason") in PLAN_REASONS
                         for x in followers)   # QF-73: its own line gives the reason; nothing was cancelled
            # QF-195: an uploading part ("posting") is live: never "cancelled", never booked again beside it
            if not spaced and not any(x["status"] in FOLLOWER_LIVE or is_held(x) for x in followers):
                # the Reel posted after all (a retry), its carousel cancelled with the failed slot; one
                # whose expiry recorded why (UI-01g round 3), or cancelled for another reason, says so on its line
                lines.append(f"  {_first_upper(_followers_words(db, run_id))}: " + (
                    "not booked" if not followers else "cancelled with the failed slot" if all(
                        x["status"] == "cancelled" and (x.get("detail") or {}).get("reason") == "the Reel did not post"
                        for x in followers) else "not posted (see below)"))
                if any(never_posts(db, x) for x in followers) and not tiktok_follows(db, run_id):
                    lines.append("  <i>It will not post: booking it again would end the same way.</i>")
                elif not rebook_too_late(db, run_id):
                    buttons.append([{"text": REBOOK_LABEL, "callback_data": f"rebookask:{key}"}])
    from .short_upload import spare_lines
    spare = spare_lines(db, run_id)   # rc90: private copies nothing will make public; only you can delete them
    if spare:
        lines += ["", *(f"<i>{e(line)}</i>" for line in spare)]
        buttons.append([{"text": "▶️ Open YouTube Studio", "url": studio_url()}])
    return "\n".join(lines), buttons + [[{"text": "← Posting", "callback_data": "cposts:"}]]


def _own(post: dict[str, Any], outlook: dict[str, Any]) -> str:
    """After a post's time: that it is your own time, or that it waits for its Reel's."""
    at = post_schedule.own_at(post)
    if not at or (post["status"] == "waiting" and post["id"] not in outlook["own"]):
        return ""
    return ", your own time" if outlook["plan"].get(post["id"], at) == at else ", right after its late Reel"


def instagram_why(db: Any, slot: datetime, day: str = "") -> str:
    """Why a carousel at `slot` goes to Instagram alone (post_schedule.carousel_platforms): its day is no Facebook
    carousel day, or Facebook has its one picture or text post that day. `day`: the word for it, else its name."""
    day = day or slot.astimezone(post_schedule.tz()).strftime("%A")
    plain = slot.astimezone(post_schedule.tz()).date()
    if "facebook" in post_schedule.carousel_platforms(plain, post_schedule.feed_posts_on(db)):
        return f"Facebook has its one picture or text post {day if day == 'today' else 'on ' + day}"
    return f"{day} is a day for Instagram only"


def reach_line(post: dict[str, Any], slot: datetime | None = None, gallery: bool = False, *, db: Any) -> str:
    """The episode page's line under a carousel that goes or went to Instagram only (carousel_reach): why, and that its
    Facebook gallery is below when it has one (`gallery`: src/fb_gallery.py). One that is not booked is not promised. A
    waiting one names its slot's day; the day counts as the slot loop reads it there."""
    if post.get("status") == "waiting" and slot:
        return f"{INSTAGRAM_ONLY}: {instagram_why(db, slot)}."
    return f"{INSTAGRAM_ONLY}: Facebook was left out for its day" + (
        ". Its Facebook gallery is below." if gallery else ".")


def _post_now_followers(db, run_id: str, run: dict[str, Any]) -> set:
    """The carousel Post now will really post: the one booked for the run, or (a run not booked yet, whose Post now
    books it after the Reel: main.promote_run) the one on disk or planned. Only Upload-Post posts it, so
    none without it (it was promised whatever was booked or set up: review 1 of UI-02)."""
    from .publisher import UploadPostPublisher
    if not UploadPostPublisher().configured():
        return set()
    if run.get("status") == "scheduled":
        return {p["kind"] for p in db.list_scheduled_posts(("pending", "waiting"), run_id=run_id)} & {"carousel"}
    run_dir = Path(run.get("master_video_path") or "").parent if run.get("master_video_path") else None
    if run_dir is None or not run_dir.is_dir():
        return set()
    from .carousel_lazy import planned
    # A planned carousel (QF-81) has no slides on disk until its slot draws it, yet promote_run books it
    return {"carousel"} if planned(run_dir) or any((run_dir / "carousel").glob("carousel_slide_*.jpg")) else set()


def _is_documentary(run: dict[str, Any]) -> bool:
    return (run.get("content_format") == "deep_dive"
            or (run.get("script_payload") or {}).get("delivery_profile") == "deep_dive_16x9")


def posting_plan(db, run_id: str) -> dict[str, Any]:
    """What a posting confirmation of this run promises, read as the coordinator acts on it (QF-162): the targets
    really attempted (accounts set up, YOUTUBE_SHORTS; a documentary YouTube alone), whether Yes books a slot or
    posts now (a documentary always now: main.promote_run), the slot it books (publishable.schedule, the slot main
    books) or why none can be booked yet, and its Reel booking. A confirmation is bound to all of it
    (control._promotion_binding, QF-163): a change in any of it refuses the old one."""
    from . import config
    from .publisher import attempted_platforms
    run = db.get_run(run_id) or {}
    documentary = _is_documentary(run)
    targets = attempted_platforms(documentary=documentary)
    booking = next((p for p in db.list_scheduled_posts(("pending", "blocked"), run_id=run_id) if p["kind"] == "reel"),
                   None)
    plan = "now" if documentary or not config.POST_SCHEDULING else "slots"
    slot = hold = None
    if plan == "slots" and run.get("status") != "scheduled":
        from .publishable import schedule
        booked = schedule(db, posting="slot", topic_id=run.get("topic_id") or "", run_id=run_id)
        slot, hold = booked.get("slot"), booked.get("scheduling_hold")
    return {"documentary": documentary, "targets": targets, "plan": plan, "slot": slot, "hold": hold,
            "booking": [booking["id"], booking["due_at"], booking["status"]] if booking else None,
            "status": run.get("status")}


PLATFORM_WORDS = {"facebook": "Facebook", "instagram": "Instagram", "youtube": "YouTube"}


def targets_words(targets: list[str]) -> str:
    """"Facebook and Instagram, then as a YouTube Short": the targets attempted, in words."""
    names = " and ".join(PLATFORM_WORDS.get(t, t) for t in targets if t != "youtube-short")
    return names + (", then as a YouTube Short" if "youtube-short" in targets else "")


def consent_words(db, run_id: str, now: bool) -> str | None:
    """The sentence a posting confirmation states (QF-162): what posts, where, and when; None when no account is
    set up, so nothing can post. `now`: Post now (else Post for real, which books a slot where posting slots are on)."""
    plan = posting_plan(db, run_id)
    if not plan["targets"]:
        return None
    if plan["documentary"]:
        return "The documentary goes out now on YouTube. A documentary is never booked into a slot."
    run = db.get_run(run_id) or {}
    follows = _post_now_followers(db, run_id, run)
    where = targets_words(plan["targets"])
    if now or plan["plan"] == "now":
        return f"The Reel goes out now on {where}" + ("; the carousel in its slot." if follows else ".")
    after = "; the carousel in its next slot." if follows else "."
    if plan["hold"]:
        return f"The Reel would be booked on {where}, but no slot can be booked for it yet: {plan['hold']}"
    if plan["slot"]:
        when = post_schedule.fmt(datetime.fromisoformat(plan["slot"]))
        return f"The Reel is booked for {when} on {where}{after}"
    return f"The Reel is booked into the next free posting slot on {where}{after}"


def daily_mode_words(db) -> str:
    """How the daily runs post, as this service recorded its mode (QF-162: it always said "dry-run mode")."""
    from .control import runs_are_dry
    return ("The daily runs stay in dry-run mode; only this run is posted." if runs_are_dry(db)
            else "The daily runs post live as well; each one still comes to you for review first.")


def confirm_post_now(db, run_id: str) -> Tuple[str, List[List[Dict[str, str]]]]:
    label = html.escape(db.run_label(run_id))
    # Only what will really be attempted, from YOUTUBE_SHORTS and the accounts set up (it promised YouTube
    # whatever the Shorts setting: UI-02), and when (QF-162)
    run = db.get_run(run_id) or {}
    no = [{"text": "✖ Not now", "callback_data": f"cpost:{db.run_key(run_id)}"}]
    what = consent_words(db, run_id, now=True)
    if what is None:
        return (f"⚡ <b>Post it now?</b>\n{label}\n\nNo posting account is set up, so nothing can be posted now. "
                "Set one up first.", [no])
    data, why = _post_now_data(db, run_id, run)
    if data is None:   # nothing is offered (and no confirmation written) that could not post (TG G1 F8)
        if legacy_new_version(db, run_id):   # what works for it, named and on this screen (TG G1 round 3c)
            from .telegram_state import NEW_VERSION_ADVICE
            advice = html.escape(NEW_VERSION_ADVICE)
            return (f"⚡ <b>Not offered for posting</b>\n{label}\n\n{html.escape(why)} {advice}",
                    [[new_version_button(db, run_id)], no])
        return (f"⚡ <b>Not offered for posting</b>\n{label}\n\n{html.escape(why)}", [no])
    return (f"⚡ <b>Post it now?</b>\n{label}\n\n{html.escape(what)} This can't be undone.",
            [[{"text": "✅ Yes, post it now", "callback_data": data}], no])


def reel_targets() -> list[str]:
    """The platforms a Reel upload attempts with the accounts set up (publisher.attempted_platforms), its Short
    aside (that is its own upload)."""
    from .publisher import attempted_platforms
    return [t for t in attempted_platforms() if t != "youtube-short"]


def reel_failed_platforms(db, run_id: str) -> tuple[list[str], int]:
    """The platforms a Reel did not reach, so Retry may send it there, and how many Reel retries were made. One whose
    answer never came is not among them (reel_unsure). Only the platforms of the accounts set up (reel_targets) are ever
    named or sent, whatever an older receipt says (review R2-1)."""
    missing, _, retries = _reel_standing(db, run_id)
    return missing, retries


def reel_unsure(db, run_id: str) -> list[str]:
    """The platforms that may have the Reel: an upload to them was sent and nobody knows its end. Never sent again
    before you say it did not post."""
    return _reel_standing(db, run_id)[1]


def where_unsure(db, run_id: str) -> str:
    """Where to look before you answer, in words: the platforms in question, or both when no receipt names one."""
    return " and ".join(PLATFORM_WORDS.get(p, p) for p in reel_unsure(db, run_id)) or "Facebook and Instagram"


def _reel_standing(db, run_id: str) -> tuple[list[str], list[str], int]:
    """(missing, unsure, retries) from the run's publication receipts (a partial Upload-Post outcome names its sides; a
    merged result lists missing_platforms). A platform any receipt shows posted is neither, in whatever order the
    receipts stand (rc100): a retry's own is written before its publishers', and where one publisher refuses, the next
    may post. The direct ones name what they posted by its id alone, without an address. "It didn't post" settles what
    was unsure, and what an upload named as posted without an address; an address is proof."""
    missing: set = set()
    posted: set = set()
    unsure: set = set()
    named: set = set()     # said to be posted, with no address
    refused: set = set()   # named as refused by an upload that went out elsewhere
    broke = False          # the upload raised (main's own receipt): no platform is named
    retries = answered_to = 0
    for pub in db.list_publications(run_id):
        try:
            payload = json.loads(pub.get("response_payload_json") or "{}")
        except ValueError:
            continue
        status, sent = pub.get("status"), set(payload.get("platforms") or [])
        if payload.get("retry"):
            retries += 1
            answered_to = int(payload.get("not_posted_to") or 0)
            if status == "published":
                posted |= sent - set(payload.get("missing_platforms") or [])
            elif status == "unknown":
                unsure |= sent
            else:
                unsure -= sent
            continue
        channel = str(pub.get("channel") or "")
        if ":" in channel or channel == "dry-run":  # carousel, captions, past Stories: not the Reel's own receipts
            continue
        if channel == db.UPLOAD_ANSWER_CHANNEL:
            if status == db.NOT_POSTED:
                # you said it did not post: none of its Reel targets has it (QF-166 ruling), as the accounts set up
                # attempt them; a documentary is not re-sent from here (review F2)
                if not _is_documentary(db.get_run(run_id) or {}):
                    missing |= set(reel_targets())
                unsure, named, broke = set(), set(), False
            continue
        if channel == "coordinator":
            broke = broke or status == "unknown"
            continue
        ok = payload.get("ok") or {}
        live = {p for p in ok if isinstance(ok, dict) and ok[p]}
        posted |= live | set(payload.get("post_urls") or {}) | set(payload.get("post_ids") or {})
        settled = pub["id"] <= answered_to   # part of a retry you said did not post
        if not settled:
            named |= set(ok) - live
        if status in ("unknown", "failed"):
            failed = set(payload.get("failed") or {})
            refused |= failed
            if status == "failed" and not (failed or payload.get("post_urls") or payload.get("post_ids")):
                # Failed outright: no platform took it, so every platform it was sent to is missing (the retry
                # said "Every platform has this Reel; nothing to retry": production, 2026-10-26)
                failed = sent or set((payload.get("envelope") or {}).get("platforms") or (
                    ["youtube"] if channel == "youtube-shorts" else ["facebook", "instagram"]))
            elif status == "unknown" and channel != "youtube-shorts" and not settled:
                unsure |= (sent or set(reel_targets())) - failed - set(ok)
            missing |= failed
        missing |= set(payload.get("missing_platforms") or [])
    if broke:
        unsure |= set(reel_targets()) - refused
    posted |= set(on_record(db, run_id))     # Upload-Post's own record, where its answer had said "failed"
    unsure -= posted | named
    targets = set(reel_targets())
    return sorted((missing - posted - named - unsure) & targets), sorted(unsure & targets), retries


def booking_revision(due_at: Any) -> str:
    """A booking's time as a button carries it (QF-197): Book again and Undo act on the booking only from that time."""
    import hashlib
    return hashlib.sha256(str(due_at).encode("utf-8")).hexdigest()[:10]


def photo_failed_platforms(detail: dict[str, Any]) -> dict[str, str]:
    """The platforms a carousel did not reach: its record's `failed`, or (an older record) the
    platforms named in its error text."""
    failed = dict(detail.get("failed") or {})
    if not failed:
        m = re.search(r"failed=\[([^\]]*)\]", str(detail.get("error") or ""))
        failed = {p.strip(" '\""): "" for p in m.group(1).split(",") if p.strip(" '\"")} if m else {}
    only = detail.get(SENT_TO)
    if isinstance(only, list):   # a carousel sent to Instagram only has nothing to retry on Facebook
        failed = {p: why for p, why in failed.items() if p in only}
    return failed


# QF-167: posting actions that ask first, each stating its consequence, then act once on a one-use confirmation
ACTION_CONSENT = "posting-action-consent"


CHOICE_WORDS = {   # what was already chosen after "It didn't post" (QF-166 ruling)
    "posted": "Retry Reel already posted it.",
    "requeued": "You already sent its topic back to the queue; this run is closed and not re-sent.",
}


def choice_words(db, run_id: str, choice: str | None) -> str:
    """What was already chosen, or why nothing can be chosen now (a retry under way, or one whose outcome is not
    known: then its own It posted / It didn't post, on the same Needs-you item)."""
    if choice == "retrying" and db.retry_unanswered(run_id):
        claim = db.retry_claim(run_id) or {}
        where = " and ".join(PLATFORM_WORDS.get(p, p) for p in claim.get("platforms") or []) or "the platforms"
        return (f"Its last retry's outcome (retry {claim.get('n')}) is not known. Check {where}, then answer It "
                "posted or It didn't post for that retry on its Needs-you item.")
    if choice == "retrying":
        return "A retry of this Reel is under way; its result comes here when it ends."
    return CHOICE_WORDS.get(choice or "", "That run is not waiting for this choice.")


def retry_question(db, run_id: str) -> list[dict[str, str]]:
    """A Retry Reel of unknown outcome, answered (review F1): one-use, only while that retry waits for it. Each
    answer names its retry (`rpok:<key>:<n>`), so an older retry's button never settles a later one (review R2-2)."""
    data = f"{db.run_key(run_id)}:{(db.retry_claim(run_id) or db.open_retry(run_id) or {}).get('n', 0)}"
    return [{"text": "✅ It posted", "callback_data": f"rpok:{data}"},
            {"text": "🔁 It didn't post", "callback_data": f"rpno:{data}"}]


def nothing_to_retry(db, run_id: str) -> str:
    """Why Retry Reel has no platform to send to."""
    if reel_unsure(db, run_id):
        return (f"It is not known whether {where_unsure(db, run_id)} has this Reel, so it is not sent there again. "
                "Look there, then answer It posted or It didn't post.")
    return "Every platform has this Reel; nothing to retry."


def retry_row(db, run_id: str) -> list[dict[str, str]]:
    """The Retry Reel button of an episode, or, while its last retry's outcome is unknown and none is under way, the two
    answers to that one (rc100: it was refused for good, with nothing to settle it)."""
    if db.open_retry(run_id) and db.retry_unanswered(run_id):
        return retry_question(db, run_id)
    return [{"text": "🔁 Retry Reel", "callback_data": f"retryreelask:{db.run_key(run_id)}"}]


def open_retry_line(db, run_id: str) -> str:
    """What the two answers are about: "" when no retry waits for one."""
    waiting = db.open_retry(run_id)
    if not waiting or not db.retry_unanswered(run_id):
        return ""
    where = " and ".join(PLATFORM_WORDS.get(p, p) for p in reel_unsure(db, run_id) or waiting["platforms"]) or (
        "the platforms")
    return (f"⚠️ Retry {waiting['n']} of this Reel was sent and its answer is not known. Look at {where}, then say "
            "whether it posted.")


def not_posted_buttons(db, run_id: str) -> list[dict[str, str]]:
    """The two choices after "It didn't post" while the choice is open: 🔁 Retry Reel (while retries are left and the
    last one is not of unknown outcome) and ↩️ Back to queue; each opens its consequence-stating question."""
    if not hasattr(db, "not_posted_choice"):
        return []
    choice = db.not_posted_choice(run_id)
    if choice == db.CHOICE_RETRYING and db.retry_unanswered(run_id):
        return retry_question(db, run_id)
    if choice != db.CHOICE_OPEN:
        return []
    key = db.run_key(run_id)
    _, _, why = _ask_consequence(db, "retryreel", key)
    retry = [] if why else [{"text": "🔁 Retry Reel", "callback_data": f"retryreelask:{key}"}]
    return retry + [{"text": "↩️ Back to queue", "callback_data": f"npqueueask:{key}"}]


def _booking(db, post_id: str) -> dict[str, Any] | None:
    try:
        wanted = int(str(post_id).strip())
    except ValueError:
        return None
    return next((p for p in db.list_scheduled_posts(
        ("pending", "waiting", "published", "failed", "unknown", "cancelled", "expired", "blocked", "posting"))
        if p["id"] == wanted), None)


def action_binding(db, verb: str, ref: str) -> dict[str, Any] | None:
    """What a posting action's confirmation is for: the booking or run as it is now (status, detail, receipts).
    A change in any of it (another tap acted, a slot came) refuses the old confirmation."""
    if verb in ("retrypost", "carspace", "carredraw"):
        post = _booking(db, ref)
        if post is None:
            return None
        bound = {"verb": verb, "booking": [post["id"], post["status"], post.get("due_at"),
                                           json.dumps(post.get("detail") or {}, sort_keys=True, default=str)]}
        if verb == "carspace" and post["status"] == "waiting":   # round 2 S-1: the feed posts its question names
            slot = post_anyway_outcome(db, post)["slot"]
            bound["feed"] = feed_also(db, slot) if slot else ""
        return bound
    run_id = db.resolve_run(ref)
    run = db.get_run(run_id)
    if not run:
        return None
    pubs = [[p.get("channel"), p.get("status")] for p in db.list_publications(run_id)]
    posts = [[p["id"], p["kind"], p["status"]] for p in db.list_scheduled_posts(
        ("pending", "waiting", "published", "failed", "unknown", "cancelled", "expired", "blocked", "posting"),
        run_id=run_id)]
    from . import config
    return {"verb": verb, "status": run.get("status"), "receipts": pubs, "bookings": posts,
            "to": reel_failed_platforms(db, run_id)[0] if verb == "retryreel" else [],
            "choice": db.not_posted_choice(run_id) if hasattr(db, "not_posted_choice") else None,
            # what follows it and where it goes, as its question names them (review F4)
            "short": _short_follows(db, run_id), "followers": bool(config.POST_SCHEDULING), "targets": reel_targets(),
            "tiktok": tiktok_follows(db, run_id)}   # TIKTOK_POSTS, like the Short (cand14 review S2)


TIKTOK_STANDS = ("pending", "waiting", "blocked", "posting", "published", "unknown")


def tiktok_standing(db, run_id: str) -> str | None:
    """Why the run's TikTok is not booked (again) by its followers' booking (main._book_tiktok_checked, the one
    rule): "live" while one is booked, posting, posted or of unknown outcome (never sent twice); "cancelled" when you
    cancelled it alone (that stays; one cancelled with its Reel or its failed slot is booked again); else None."""
    tiktoks = [p for p in db.list_scheduled_posts(TIKTOK_STANDS + ("cancelled",), run_id=run_id)
               if p["kind"] == "tiktok"]
    if any(p["status"] != "cancelled" for p in tiktoks):
        return "live"
    if any((p.get("detail") or {}).get("reason") == "cancelled by the operator" for p in tiktoks):
        return "cancelled"
    return None


def carousel_standing(db, run_id: str) -> str | None:
    """Why a Reel's retry does not book its carousel again (main._retry_reel_locked and its confirmation read this one
    rule): "live" while one is booked, posting or posted; "settled" when you cancelled it alone, or its own post
    failed, expired or was never answered (Rebook is there for it); None when there is none, or it was cancelled with
    its Reel or its failed slot."""
    carousels = [p for p in db.list_scheduled_posts(FOLLOWER_LIVE + ("cancelled", "failed", "expired"), run_id=run_id)
                 if p["kind"] == "carousel"]
    if any(p["status"] in ("pending", "waiting", "published", "posting") for p in carousels):
        return "live"
    if any(p["status"] != "cancelled" or (p.get("detail") or {}).get("reason") == "cancelled by the operator"
           for p in carousels):
        return "settled"
    return None


def carousel_elsewhere(db, post: dict[str, Any]) -> str:
    """Where a held carousel already is under another booking, in words, or "": one that is booked, being sent, out, or
    may be out is never drawn and posted again (production, 27 December: a carousel held on the 26th and posted on the
    27th still offered "Redraw and post next slot")."""
    said = {"published": "is posted already", "posting": "is being posted now", "waiting": "is booked again already",
            "pending": "is booked again already", "unknown": "may be posted already: look at the accounts first"}
    others = [p["status"] for p in db.list_scheduled_posts(tuple(said), run_id=post["run_id"])
              if p["kind"] == "carousel" and p["id"] != post["id"]]
    others += [p["status"] for p in db.list_publications(post["run_id"])
               if p.get("channel") == "upload-post:carousel" and p.get("status") in ("published", "unknown")]
    return next((words for status, words in said.items() if status in others), "")


def carousel_feed_refusal(db, post: dict[str, Any], now: datetime | None = None) -> str | None:
    """Why a carousel's retry may not go to Facebook today, or None (cand14 review S5): a text post or photo card holds
    today's one non-Reel Facebook feed post, or today's carousels go to Instagram only
    (post_schedule.carousel_platforms: the setting holds for a retry as for a slot). main.retry_post and its
    confirmation read this one rule. None for a carousel that was sent to Instagram only: it has no Facebook retry
    (photo_failed_platforms)."""
    if post.get("kind") != "carousel" or "facebook" not in photo_failed_platforms(post.get("detail") or {}):
        return None
    from .fb_text_post import feed_post_on
    at = now or datetime.now(UTC)
    today = at.astimezone(post_schedule.tz()).date()
    feed = post_schedule.feed_posts_on(db)
    reach = post_schedule.carousel_platforms(today, feed)
    if reach and "facebook" not in reach:
        left = any("facebook" in post_schedule.carousel_platforms(day, feed) for day in post_schedule.WEEKDAYS)
        return f"{today.strftime('%A')} is a day for Instagram only" + (
            ". Retry the carousel on a day it also goes to Facebook." if left else
            ", as every carousel day is now, so it cannot go to Facebook.")
    held = feed_post_on(db, at)
    return (f"{held}, and the Facebook Page takes one non-Reel feed post a day. Retry the carousel on another day."
            if held else None)


def _followers_words(db, run_id: str, carousel: bool = True) -> str:
    """What booking the run's followers books, in words: "carousel", or with its TikTok; "" when neither
    (`carousel` False: a Reel's retry that leaves a settled carousel as it is)."""
    return " and ".join((["carousel"] if carousel else []) + (["TikTok"] if tiktok_follows(db, run_id) else []))


def tiktok_follows(db, run_id: str) -> bool:
    """Whether booking the run's followers books a TikTok too: TIKTOK_POSTS on, a rendered Reel that is not a
    documentary, and no TikTok standing (tiktok_standing). Its confirmations name it (cand14 review S2)."""
    from . import config
    run = db.get_run(run_id) or {}
    return bool(getattr(config, "TIKTOK_POSTS", False) and run.get("master_video_path") and not _is_documentary(run)
                and tiktok_standing(db, run_id) is None)


def _short_follows(db, run_id: str) -> bool:
    from . import config
    shorts = [x for x in db.list_publications(run_id) if x.get("channel") == "youtube-shorts"]
    run = db.get_run(run_id) or {}
    return bool(config.YOUTUBE_SHORTS and not _is_documentary(run)
                and not any(x.get("status") in ("published", "unknown", "simulated") for x in shorts))


def _ask_consequence(db, verb: str, ref: str) -> tuple[str, str, str | None]:
    """(title, what it does in words, why it is not offered or None) for one of ASKED_ACTIONS."""
    from . import config
    if verb == "retryreel":
        run_id = db.resolve_run(ref)
        platforms, retries = reel_failed_platforms(db, run_id)
        answered = db.upload_answer(run_id) if hasattr(db, "upload_answer") else None
        choice = db.not_posted_choice(run_id) if answered == db.NOT_POSTED else None
        if answered == "published":
            return "Retry Reel", "", "You confirmed this Reel posted, so it is not re-sent."
        if answered and choice != db.CHOICE_OPEN:
            return "Retry Reel", "", choice_words(db, run_id, choice)
        if _is_documentary(db.get_run(run_id) or {}):   # Retry Reel never sends a documentary (review R2-1)
            return "Retry Reel", "", "A documentary is not re-sent from here." + (
                " Back to queue (on its Needs-you item) makes it again." if answered else "")
        if not reel_targets():
            return "Retry Reel", "", "No posting account is set up, so it cannot be re-sent."
        if said := open_retry_line(db, run_id):
            return "Retry Reel", "", said + " The two answers are on its page in Posting."
        if not platforms:
            return "Retry Reel", "", nothing_to_retry(db, run_id)
        if retries >= 2:
            return "Retry Reel", "", "This Reel has been retried twice; check the platforms by hand."
        then = []
        if _short_follows(db, run_id):
            then.append("then its YouTube Short")
        stands = carousel_standing(db, run_id)
        # main._retry_reel_locked books them with _book_followers, the TikTok included (cand14 review S2)
        words = _followers_words(db, run_id, carousel=stands is None) if stands != "live" else ""
        if config.POST_SCHEDULING and words:
            then.append(f"its {words} {'are' if ' and ' in words else 'is'} booked again after it")
        names = " and ".join(PLATFORM_WORDS.get(p, p) for p in platforms)
        if choice == db.CHOICE_OPEN:   # after "It didn't post": the approved video, and the queue it closes
            return ("Retry Reel", f"The approved Reel is sent again now to {names} (retry {retries + 1} of 2), after "
                    "its release checks run again" + (f"; {', and '.join(then)}." if then else ".")
                    + " Back to queue is no longer offered while it is retried; its topic stays out of the queue.",
                    None)
        return ("Retry Reel", f"The Reel is sent again now to {names} only (retry {retries + 1} of 2), after its "
                f"release checks run again" + (f"; {', and '.join(then)}." if then else "."), None)
    if verb == "npqueue":
        run_id = db.resolve_run(ref)
        choice = db.not_posted_choice(run_id)
        if choice != db.CHOICE_OPEN:
            return "Back to queue", "", choice_words(db, run_id, choice)
        return ("Back to queue", "This run is closed as not posted and its topic goes back to the queue: a new run "
                "makes "
                "it again, with its own review (paid production again). Retry Reel is no longer offered for this run.",
                None)
    if verb == "rebook":
        run_id = db.resolve_run(ref)
        run = db.get_run(run_id) or {}
        if run.get("status") != "published":
            return "Book again", "", "The Reel must be posted first; its carousel follows it."
        now = datetime.now(UTC)
        if rebook_too_late(db, run_id):
            return "Book carousel again", "", carousel_again(db, run_id)
        if tiktok_follows(db, run_id):   # main.rebook_followers -> _book_followers books it too (cand14 review S2)
            return ("Book carousel and TikTok again", f"Its TikTok is booked for "
                    f"{post_schedule.fmt(post_schedule.tiktok_time(now))} and its carousel for its next carousel slot "
                    "(Posting shows it once booked). Each posts when due.", None)
        return ("Book carousel again", "Its carousel is booked for its next carousel slot (Posting shows it once "
                "booked). It posts when due.", None)
    post = _booking(db, ref)
    if post is None:
        return "Posting", "", "That booking is no longer recorded."
    name = POST_NAME.get(post["kind"], post["kind"])
    if verb == "retrypost" and post["kind"] == "fb_gallery":
        from . import fb_gallery
        slot = None if (why := fb_gallery.retry_problem(post)) else fb_gallery.retry_slot(db, post, datetime.now(UTC))
        if why or slot is None:
            return "Retry gallery", "", why or "Facebook has no free day in the next two weeks."
        tries = int((post.get("detail") or {}).get("retries") or 0)
        return ("Retry gallery", f"Its gallery is booked again for {post_schedule.fmt(slot)}, on Facebook alone (retry "
                f"{tries + 1} of {fb_gallery.RETRIES}), and checked again "
                "there. Look at the Facebook Page first: if it is there after all, it would post twice.", None)
    if verb == "retrypost":
        if post["kind"] == "story":   # an older notice's button
            from .story_retired import REASON
            return f"Retry {name}", "", f"{REASON}, so nothing is sent again."
        if post["kind"] == "carousel" and (first := answer_first(db, post)):
            return f"Retry {name}", "", first
        failed = photo_failed_platforms(post.get("detail") or {})
        if post["status"] == "posting":
            return f"Retry {name}", "", "It is being posted or retried now; its result shows on Posting."
        if post["status"] not in ("failed", "unknown") or not failed:
            return f"Retry {name}", "", "Nothing to retry for that booking."
        names = " and ".join(PLATFORM_WORDS.get(p, p) for p in sorted(failed))
        tries = int((post.get("detail") or {}).get("retries") or 0)
        if ((post.get("detail") or {}).get("last_retry") or {}).get("status") == "unknown":
            return f"Retry {name}", "", ("The last retry's outcome is unknown: check the platform first, so nothing "
                                         "posts twice.")
        if tries >= 2:
            return f"Retry {name}", "", "It has been retried twice; it is not retried again automatically."
        feed = carousel_feed_refusal(db, post)
        if feed:
            return f"Retry {name}", "", feed
        return (f"Retry {name}", f"Its {name} are sent again now to {names} only (retry {tries + 1} of 2); the "
                "platform that posted is never sent them twice.", None)
    if verb == "carspace":   # the slot Post anyway secures, from the plan main.post_carousel_anyway acts on
        if post["status"] != "waiting":
            return "Post anyway", "", "That carousel is not waiting for a slot any more: see Posting."
        outlook = carousel_outlook(db)
        outcome = post_anyway_outcome(db, post, outlook=outlook)
        if outcome["blocked_by"]:
            other = _booking(db, str(outcome["blocked_by"]))
            return "Post anyway", "", (
                "It can't take that slot: the carousel of "
                + (db.run_label(other["run_id"]) if other else "another episode")
                + ", which you chose to post anyway first, holds its only carousel slot. Nothing was changed.")
        if not outcome["slot"]:
            return "Post anyway", "", "That carousel has no carousel slot left before its deadline, so it can't post."
        aside = ("setting sensitive-topic spacing aside for this carousel only" if sets_spacing_aside(post, outlook)
                 else "ahead of the other waiting carousels")
        lost = "".join(f" {said}." for said in gives_up(db, outcome["displaced"]))   # with when each expires
        also = feed_also(db, outcome["slot"])   # round 2 S-1: Post anyway sets the feed rule aside; it is said
        then = carousel_slot_words(db, outcome["slot"])
        return ("Post anyway", f"The carousel posts at {then}, {aside}, if its checks "
                "pass there." + lost + (f" {also}" if also else ""), None)
    # carredraw
    detail = post.get("detail") or {}
    if post["status"] != "failed" or not detail.get("held"):
        return "Redraw carousel", "", "That carousel is not held any more."
    if other := carousel_elsewhere(db, post):
        return "Redraw carousel", "", f"That carousel {other}."
    return ("Redraw carousel", "Its held slides are discarded and it is drawn again for its next carousel slot, "
            "ahead of the other waiting carousels; the new drawing is checked again there before it posts.", None)


def feed_also(db, slot: datetime) -> str:
    """One line naming the text posts and photo cards booked or posted on `slot`'s day (POST_TIMEZONE), for a carousel
    that takes that day anyway (Post anyway sets the one-non-Reel-feed-post-a-day rule aside: round 2 S-1), or "":
    also for a day whose carousel goes to Instagram only (it is no Facebook feed post)."""
    from .fb_text_post import FEED_KINDS, LIVE, _day, lane_of, post_label, shares_the_day
    if carousel_reach(db, slot=slot):
        return ""
    day = slot.astimezone(post_schedule.tz()).date()
    posts = [p for p in db.list_scheduled_posts(LIVE) if p["kind"] in FEED_KINDS and _day(p.get("due_at")) == day]
    if not posts:
        return ""

    def named(some: list[dict[str, Any]]) -> str:
        return " and ".join(f"the {lane_of(p['kind']).noun} of {post_label(db, p)} at "
                            f"{_clock(post_schedule.booking_time(p['due_at']))}" for p in some)
    out = [p for p in posts if p["status"] == "pending" and not shares_the_day(
        day, slot, post_schedule._parse(p["due_at"]))]   # not posted: it gives way (fb_text_post.slot_problem)
    stay = [p for p in posts if p not in out]
    said = [f"That day also has {named(stay)}: {len(stay) + 1} Facebook feed posts that day."] if stay else []
    return " ".join(said + ([f"Its Facebook post takes the place of {named(out)}."] if out else []))


LOOK_FIRST = "Upload-Post says it failed. Look at the Page and Instagram first: it has said so of posts that were up."
HISTORY_SECONDS = 12     # what the look at Upload-Post's record may take before a Retry Reel's question is asked


RECORDED = "reel-on-record:"   # setting per run: {platform: link or ""} that Upload-Post's own record shows as posted


def on_record(db, run_id: str) -> dict[str, str]:
    """The platforms Upload-Post's own record has shown to have this Reel (reel_record): never sent it again."""
    try:
        found = json.loads(db.get_setting(RECORDED + run_id) or "{}")
    except (AttributeError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def reel_record(db, run_id: str) -> tuple[str, set[str]]:
    """(what Upload-Post's own upload history says of this run's Reel, for the question before it is sent again: each
    platform posted, with its link, or failed; those it is still being uploaded to). A post it shows is kept
    (on_record): neither the question nor the retry itself then names that platform. ("", nothing) while no uploader is
    set up. It never uploads."""
    from .publisher import UploadPostPublisher
    asker = UploadPostPublisher()
    if not asker.configured():
        return "", set()
    rows = [p for p in db.list_publications(run_id) if p.get("channel") in ("upload-post", "reel-retry")]
    ids, sent = [run_id], None
    for row in sorted(rows, key=lambda p: p["id"]):
        try:
            said = json.loads(row.get("response_payload_json") or "{}")
        except ValueError:
            said = {}
        sent = sent or post_schedule._parse(row.get("created_at"))
        ids += [str(said["request_id"])] if said.get("request_id") else []
        ids += [f"{run_id}-{said['retry']}"] if said.get("retry") else []
    posted, going, failed = dict(on_record(db, run_id)), set(), set()
    unread, until = False, clock.monotonic() + HISTORY_SECONDS
    for rid in dict.fromkeys(ids):
        answer = asker.upload_history(rid, sent, timeout=(4, 6)) if clock.monotonic() < until else None
        unread = unread or answer is None
        for part in ("history", "in_progress"):
            for item in (answer or {}).get(part) or []:
                platform = str(item.get("platform") or "").lower()
                if platform not in ("facebook", "instagram") or str(item.get("request_id") or rid) != rid:
                    continue
                if part == "in_progress":
                    going.add(platform)
                elif item.get("success") is True:
                    link = str(item.get("post_url") or "")
                    posted[platform] = link if link.startswith("https://") else posted.get(platform, "")
                else:
                    failed.add(platform)
    if posted != on_record(db, run_id):
        db.set_setting(RECORDED + run_id, json.dumps(posted))
    going -= set(posted)
    said = {**dict.fromkeys(failed, "failed"), **dict.fromkeys(going, "still being uploaded"),
            **{p: "posted" + (f", {link}" if link else ", no link given") for p, link in posted.items()}}
    lines = [f"• {PLATFORM_WORDS.get(p, p)}: {words}" for p, words in sorted(said.items())]
    if not lines:
        return "Upload-Post's record " + ("could not be read now." if unread else "names no post of it."), going
    return ("Upload-Post's record:\n" + "\n".join(lines)
            + ("\nPart of it could not be read now." if unread else "")), going


def _look_before_retry(db, run_id: str) -> tuple[str, str]:
    """(Upload-Post's record for the Retry Reel question, why the retry is not offered now or "")."""
    try:
        said, going = reel_record(db, run_id)
    except Exception as e:  # noqa: BLE001 - the look at the record never keeps the question from being asked
        log.warning("Upload-Post's record of %s could not be looked up: %s", run_id, type(e).__name__)
        return "Upload-Post's record could not be read now.", ""
    left = reel_failed_platforms(db, run_id)[0]
    if going & set(left):
        names = " and ".join(PLATFORM_WORDS.get(p, p) for p in sorted(going & set(left)))
        return said, f"Upload-Post is still uploading it to {names}. Look again in a few minutes."
    if not left and (posted := on_record(db, run_id)):
        names = " and ".join(PLATFORM_WORDS.get(p, p) for p in sorted(posted))
        return said, f"Upload-Post's record shows it posted on {names}, so nothing is left to retry. Look there."
    return said, ""


RUN_VERBS = ("retryreel", "rebook", "npqueue")   # ASKED_ACTIONS addressed by run key; the rest by booking id


def confirm_action(db, verb: str, ref: str) -> tuple[str, list[list[dict[str, str]]]]:
    """A posting action's confirmation (QF-167): what it does (part, platforms, timing, what follows), Yes acting
    once on a one-use confirmation of the state it describes, and Not now (changes nothing)."""
    from .control import issue_consent
    # a run's verbs carry its run key, a booking's verbs its booking id: never read one as the other (review M2:
    # Back to queue's key was read as a booking id and listed another run's text posts with their Cancel buttons)
    post = None if verb in RUN_VERBS else _booking(db, ref)
    run_id = db.resolve_run(ref) if verb in RUN_VERBS else (post or {}).get("run_id")
    back = [{"text": "✖ Not now", "callback_data": f"cpost:{db.run_key(run_id)}" if run_id else "cposts:"}]
    label = html.escape(db.run_label(run_id)) if run_id else ""
    title, what, why = _ask_consequence(db, verb, ref)
    record, yes = "", "✅ Yes, do it"
    if verb == "retryreel" and run_id and not why:     # what the record shows as posted is not offered (below: what is)
        said, why = _look_before_retry(db, run_id)
        record = f"\n\n⚠️ {LOOK_FIRST}" + (f"\n{html.escape(said)}" if said else "")
        if not why:
            title, what, why = _ask_consequence(db, verb, ref)
            left = [PLATFORM_WORDS.get(p, p) for p in reel_failed_platforms(db, run_id)[0]]
            yes = f"✅ Yes, to {left[0]}" if len(left) == 1 else "✅ Yes, to both"
    icon = {"rebook": "📱", "carspace": "▶️"}.get(verb, "🔁")
    token = None if why else issue_consent(db, ACTION_CONSENT, f"{verb}:{ref}", action_binding(db, verb, ref))
    if not token:
        return (f"{icon} <b>{html.escape(title)}: not offered</b>\n{label}\n\n"
                f"{html.escape(why or 'It cannot be read now, so nothing is offered.')}{record}", [back])
    final = " You can cancel the bookings on Posting." if verb == "rebook" else " This can't be undone."
    text_post, cancels = "", []
    if verb == "npqueue" and run_id:   # cand14 review S6 (QF-151 C2): its text post and photo card stay booked
        from .fb_text_post import stays
        text_post, cancels = stays(db, run_id)
    return (f"{icon} <b>{html.escape(title)}?</b>\n{label}\n\n{html.escape(what)}{final}{record}"
            + (f"\n\n{html.escape(text_post)}" if text_post else ""),
            [[{"text": yes, "callback_data": f"{verb}:{ref}:{token}"}], *[[c] for c in cancels], back])


SHORT_CHECK = "🔎 Check YouTube Short"
SHORT_SENT_BEFORE = ("A YouTube Short was sent before: tap 🔎 Check YouTube Short on Posting first, so it never goes "
                     "up twice.")
SHORT_REPOST_CONSENT = "short-repost-consent"   # one "Not there, post it", used once (control.take_consent)
SHORT_REPOST_SECONDS = 15 * 60                  # time to look in YouTube Studio before the answer
SHORT_REPLY_MARK = "[Short {key}]"              # a reply to the check screen carries the Short's link (telegram_bot)
SHORT_UNDO_PREFIX = "short-live-undo:"          # "It's on YouTube" undoable for notifications.UNDO_SECONDS (main)


def short_busy(out: dict) -> str:
    """The answer while another action on the Short holds its lease (publisher._busy): when it started and when it
    may be tried again, never that it "is running" (its process may have died: review round 2, L-b)."""
    from .local_time import show
    try:
        started = show(float(out["started"]), "%H:%M %Z")
        until = show(float(out["until"]), "%H:%M %Z")
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        return "▶️ Another action on this YouTube Short has not finished; try again in a few minutes. Nothing was sent."
    return (f"▶️ An action on this Short started at {started} and has not finished; try again after {until}. "
            "Nothing was sent.")


def short_sending_line(since: str, timed: bool = True) -> str:
    """An upload or retry of the Short may still be streaming (publisher.short_still_sending: the process sending it
    is still running, or, when that cannot be told, its row written before the POST is younger than its worst case;
    whatever the lease says): when it started, in the operator's zone, and either that its process still runs or when
    it counts as unknown if no outcome is recorded (review rounds 3 and 5). Plain text."""
    from datetime import UTC, datetime

    from .local_time import show
    from .publisher import SHORT_SENDING_SECONDS
    try:
        at = datetime.fromisoformat(str(since))
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return "An upload of it is still being sent (its start time cannot be read)"
    if not timed:
        return (f"An upload of it is still being sent: it started at {show(at.timestamp(), '%d %b %H:%M %Z')}, and "
                "the process sending it is still running")
    return (f"An upload of it is still being sent: it started at {show(at.timestamp(), '%d %b %H:%M %Z')}, and with "
            f"no outcome recorded it counts as an attempt of unknown outcome from "
            f"{show(at.timestamp() + SHORT_SENDING_SECONDS, '%H:%M %Z')}")


def short_limit_line(until: float) -> str:
    """A YouTube refusal for the daily upload limit of Upload-Post's project (publisher.daily_limit_until): when it
    resets, in the operator's zone, and that a retry before then fails again (rc88, production 22 Dec). Plain text."""
    return (f"YouTube's daily upload limit for Upload-Post was reached: it resets at {short_limit_time(until)}"
            ", and a retry before then fails again")


def short_limit_time(until: float) -> str:
    from .local_time import show
    return show(until, "%H:%M %Z on %d %b")


_RESET_WORDS = re.compile(r"\bresets?\b|\bUTC\b|\bPacific Time\b", re.IGNORECASE)


def without_reset(words: str) -> str:
    """Upload-Post's words without its sentences on when the limit resets (in UTC): the card says the reset once, in
    the operator's zone (short_limit_line). Its words as they are when nothing else would be left."""
    from .telegram_pages import sentence_stops
    cuts = [0] + sentence_stops(words)
    parts = [words[a:b].strip() for a, b in zip(cuts, cuts[1:] + [len(words)], strict=True) if words[a:b].strip()]
    kept = [part for part in parts if not _RESET_WORDS.search(part)]
    return " ".join(kept) if kept else words


def short_last_words(db, run_id: str) -> tuple[str, float | None]:
    """Upload-Post's own words on the Short's newest failed attempt ("" when none were kept) and, while it is still
    ahead, the time before which a retry fails again."""
    from .publisher import short_retry_after
    payloads = [dict(_short_said(row), row_status=row.get("status")) for row in db.list_publications(run_id)
                if row.get("channel") == "youtube-shorts"]
    words = next((str(p["said"]) for p in reversed(payloads) if p.get("row_status") == "failed"
                  and isinstance(p.get("said"), str) and p["said"].strip()), "")
    return words, short_retry_after(payloads)


def _short_said(row: dict[str, Any]) -> dict[str, Any]:
    """A Short row's payload (publisher.with_reset); {} when it cannot be read."""
    from .publisher import with_reset
    try:
        said = json.loads(row.get("response_payload_json") or "{}")
    except ValueError:
        return {}
    return with_reset(said) if isinstance(said, dict) else {}


def _short_link(shorts: list) -> bool:
    """Whether a published Short row kept a link."""
    return any(url for x in shorts if x.get("status") == "published"
               for url in (_short_said(x).get("post_urls") or {}).values())


SHORT_REASON_CLIP = 80   # characters of Upload-Post's reason on Posting; 🔎 Check YouTube Short has it whole


def short_failure_words(shorts: list) -> str:
    """Why the newest failed Short failed, in a few words, with when a retry can work (rc89, Posting's list and the
    episode's card). YouTube's daily limit is said as its own; anything else is Upload-Post's word (operator ruling
    2026-12-19: its "failed" is not YouTube refusing it). A row from before rc88 has no "said" or "retry_after" and
    keeps Upload-Post's whole answer in "error", the account's e-mail address included: only the limit's code and
    the reset time are read from such an answer, and nothing of it is shown."""
    from .publisher import DAILY_LIMIT_CODE, platform_words, short_retry_after
    said = _short_said(shorts[-1])
    error = str(said.get("error") or "")
    until = short_retry_after([_short_said(x) for x in shorts])
    if until:
        return f"failed: YouTube's daily upload limit; retry after {short_limit_time(until)}"
    if said.get("retry_after"):
        return "failed: YouTube's daily upload limit, which has reset since"
    if DAILY_LIMIT_CODE in error:
        return "failed: YouTube's daily upload limit"
    words = str(said.get("said") or "") or ("" if "{" in error else platform_words({"error": error}))
    words = re.sub(r"^youtube:\s*", "", words.strip(), flags=re.IGNORECASE).rstrip(".")
    if re.fullmatch(r"(status \w+|no reason given)?", words):
        return "Upload-Post says it failed, with no reason given"
    return f"Upload-Post says it failed: {clip_words(words, SHORT_REASON_CLIP)}"


def _short_in_flight(db, run_id: str, shorts: list) -> bool:
    """Whether the Short is being sent now: a row written before a POST that may still be going, or Upload-Post's
    retry being waited for by an action that still renews its lease (publisher._short_wait: up to 15 minutes)."""
    from .publisher import (SHORT_LEASE_PREFIX, SHORT_LEASE_RENEW_SECONDS, SHORT_LEASE_SECONDS, short_sending_since)
    rows = [dict(x, said=_short_said(x)) for x in shorts]
    if short_sending_since(rows):
        return True
    if not rows or rows[-1].get("status") != "unknown" or rows[-1]["said"].get("last_status") != "retry scheduled":
        return False
    try:
        lease = json.loads(db.get_setting(SHORT_LEASE_PREFIX + run_id) or "{}")
        renewed = float(lease["until"]) - SHORT_LEASE_SECONDS
    except (ValueError, TypeError, KeyError):
        return False
    return clock.time() - renewed < 3 * SHORT_LEASE_RENEW_SECONDS


PRIVATE_SHORT_ICON = {"wait": POST_ICON["pending"], "send": POST_ICON["posting"], "ready": "🔒", "problem": "⚠️"}


def short_state(db, run_id: str, reel: dict[str, Any] | None = None) -> tuple[str, str] | None:
    """(icon, words) for the episode's YouTube Short beside its Reel and carousel, or None when there is
    none to speak of (Shorts off, a documentary, a cancelled Reel). `reel`: its Reel's booking. The Short has no
    booking of its own, so it is never counted in "still to post": it goes with the Reel that is."""
    from .publisher import attempted_platforms
    shorts = [x for x in db.list_publications(run_id) if x.get("channel") == "youtube-shorts"]
    states = {x.get("status") for x in shorts}
    if "published" in states:
        return POST_ICON["published"], "posted"
    if "simulated" in states:
        return "🧪", "not posted (dry run)"
    if shorts:
        if _short_in_flight(db, run_id, shorts):
            return POST_ICON["posting"], "sending now"
        if shorts[-1].get("status") == "failed":
            return POST_ICON["failed"], short_failure_words(shorts)
        return POST_ICON["unknown"], "not found yet: check YouTube"
    run = db.get_run(run_id) or {}
    if _is_documentary(run) or "youtube-short" not in attempted_platforms():
        return None
    from . import short_upload
    private = short_upload.state(db, run_id, reel)   # rc90: private first; never when Shorts go up at the slot
    if private:
        return PRIVATE_SHORT_ICON[private[0]], private[1]
    booked = (reel or {}).get("status")
    if run.get("status") == "published":
        # the Reel's booking is settled only once its Short's upload has ended (main._post_one_due)
        return (POST_ICON["posting"], "sending now") if booked == "pending" else ("⚠️", "not posted")
    if booked in ("pending", "blocked", "posting"):
        return POST_ICON["pending"], "goes with the Reel"
    if booked in ("failed", "unknown"):
        return "•", "not sent: it goes with the Reel"
    return None


def _short_open_line(db, run_id: str, shorts: list) -> str:
    """The episode card's line for a Short sent and not confirmed: being sent, failed (why, and when a retry can
    work), or of unknown outcome. Plain text."""
    if _short_in_flight(db, run_id, shorts):
        return "YouTube Short: sending now; nothing more is sent meanwhile"
    if shorts[-1].get("status") != "failed":
        return SHORT_UNCONFIRMED
    words = short_failure_words(shorts)
    if words.startswith("failed: "):   # YouTube's own limit: looking in Studio first would change nothing
        return f"YouTube Short: {words}; use 🔎 Check YouTube Short"
    return f"YouTube Short: {words}; look in YouTube Studio, then 🔎 Check YouTube Short"


def short_sending_screen(db, ref: str) -> str:
    """What the card shows at once after 📤 Not there, post it or ✅ Yes, post the Short, until the answer (rc89: the
    question stood there for 10 s and more with its button, so a second tap could follow). HTML, with no button."""
    label = html.escape(db.run_label(db.resolve_run(ref.partition(":")[0])))
    return (f"📤 <b>Sending the YouTube Short</b>\n{label}\n\nYour answer is checked, then it is sent to Upload-Post. "
            "This can take up to 15 minutes. The result shows here, or in Notifications if you open another screen. "
            "Nothing more to tap.")


def working_screen(db, action: str, run_id: str) -> str:
    """What stands in place of the question from the tap on, until the answer (rc102: "Yes, post it now" stood there for
    minutes, and the answer then replaced whatever page was open). HTML; it has no button that acts."""
    from .control import audit_action_name
    return (f"⏳ <b>{html.escape(audit_action_name(action + ':') or 'Working on it')}</b>\n"
            + (f"{html.escape(db.run_label(run_id))}\n" if run_id else "")
            + "\nThis can take up to 15 minutes. The result shows here, or in Notifications if you open another "
              "screen. Nothing more to tap.")


SHORT_CARD_PREFIX = "short-sending-card:"   # + <run>|<send>: a send whose answer the bot owes (short_sender())


def short_owed(db, run_id: str, send: str, owed: bool) -> None:
    """Keeps, or drops, that the bot owes the answer of this Short's send (`send`: its tap, so a second tap's refusal
    never drops the first one's): a process that ends meanwhile leaves the
    record, and the next one says what Posting knows (telegram_bot._say_cut_off_shorts)."""
    from .publisher import short_sender
    if owed:
        db.set_setting(f"{SHORT_CARD_PREFIX}{run_id}|{send}", json.dumps(short_sender()))
        return
    with db._conn() as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (f"{SHORT_CARD_PREFIX}{run_id}|{send}",))


def short_sends_owed(db) -> set[str]:
    """The sends of a Short whose answer the bot owes (short_owed's `send`)."""
    with db._conn() as conn:
        return {key.rpartition("|")[2] for (key,) in conn.execute(
            "SELECT key FROM settings WHERE key LIKE ?", (SHORT_CARD_PREFIX + "%",)).fetchall()}


def short_cut_off(db) -> list[str]:
    """The runs whose Short's send was cut off: its process is gone (or cannot be told, as after a move to another
    host). Each is returned once."""
    from .publisher import _sender_alive
    runs = []
    with db._conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (SHORT_CARD_PREFIX + "%",)).fetchall()
    for key, value in rows:
        try:
            sender = json.loads(value or "{}")
        except ValueError:
            sender = {}
        if _sender_alive(sender if isinstance(sender, dict) else {}) is True:
            continue
        run_id, _, send = key[len(SHORT_CARD_PREFIX):].rpartition("|")
        short_owed(db, run_id, send, False)
        runs.append(run_id)
    return list(dict.fromkeys(runs))


def short_note(db, run_id: str, head: str, said: str) -> tuple[str, list[dict[str, str]], bool]:
    """(text, buttons, whether it needs you) of a notice about a Short: `head`, its episode, `said` (HTML), and what
    is offered now. It needs you while the Short is neither posted nor being sent."""
    shorts = [x for x in db.list_publications(run_id) if x.get("channel") == "youtube-shorts"]
    key = db.run_key(run_id)
    settled = any(x.get("status") in ("published", "simulated") for x in shorts)
    buttons = ([short_check_button(key)] if short_unsettled(shorts) else []) + [
        {"text": "🗓️ Posting", "callback_data": f"cpost:{key}"}]
    return (f"{'▶️' if settled else '⚠️'} <b>{html.escape(head)}</b>\n<b>{html.escape(db.run_label(run_id))}</b>\n{said}",
            buttons, not settled)


def short_unsettled(shorts: list) -> bool:
    """A Short whose newest row is "unknown" or "failed", none published or simulated: it is found or settled through
    🔎 Check YouTube Short (operator ruling 2026-12-19), never re-sent by Post Short now."""
    states = [x.get("status") for x in shorts]
    return bool(states) and states[-1] in ("unknown", "failed") and not {"published", "simulated"} & set(states)


def short_check_button(key: str) -> dict[str, str]:
    return {"text": SHORT_CHECK, "callback_data": f"shfind:{key}"}


def short_undo_row(db, run_id: str) -> list[list[dict[str, str]]]:
    """The ↩️ Undo of your "It's on YouTube", while it can still be undone (main.youtube_short_live), else none."""
    import json
    import time
    try:
        record = json.loads(db.get_setting(SHORT_UNDO_PREFIX + run_id) or "null")
    except ValueError:
        return []
    if not isinstance(record, dict) or record.get("undone") or float(record.get("until") or 0) <= time.time():
        return []
    return [[{"text": "↩️ Undo", "callback_data": f"shundo:{db.run_key(run_id)}:{record.get('token')}"}]]


def studio_url() -> str:
    """YouTube Studio's Shorts list for the channel (YOUTUBE_CHANNEL_ID), else Studio, which opens the signed-in
    channel."""
    from . import config
    channel = str(getattr(config, "YOUTUBE_CHANNEL_ID", "") or "").strip()
    return (f"https://studio.youtube.com/channel/{channel}/videos/short" if channel.startswith("UC")
            and channel.replace("-", "").replace("_", "").isalnum() else "https://studio.youtube.com/")


def _short_hold(db, run_id: str) -> str | None:
    """Why no Short can be sent for this run now (no Reel, Shorts off, not the review you approved, no account)."""
    from . import config
    from .publisher import attempted_platforms
    from .telegram_state import publication_problem
    run = db.get_run(run_id) or {}
    if not run.get("master_video_path"):
        return "It has no rendered Reel."
    if not config.YOUTUBE_SHORTS:
        return "YouTube Shorts are turned off (YOUTUBE_SHORTS)."
    try:
        broken = publication_problem(db, run_id, require_approval=True)
    except Exception:  # noqa: BLE001 - its proof cannot be read: never offered
        broken = "the record of the review you approved cannot be read"
    if broken:   # the Short follows a live Reel: the advice that works for it (TG G1 rounds 3c, 3d)
        from .telegram_state import LIVE_REEL_ADVICE
        return f"It is held: {broken}." + (f" {LIVE_REEL_ADVICE}" if run.get("status") == "published" else "")
    if "youtube-short" not in attempted_platforms():
        return "No YouTube account is set up for Shorts."
    return None


def short_waits(db, run_id: str) -> str | None:
    """Why Post Short now waits for this run's Reel, with when that posts, or None. Never for good: a Reel that failed,
    or one no longer booked (cancelled, because you posted it by hand, say), leaves its Short to you."""
    status = (db.get_run(run_id) or {}).get("status")
    reels = [p for p in db.list_scheduled_posts(("pending", "blocked", "posting", "failed", "cancelled", "expired",
                                                 "published", "unknown"), run_id=run_id) if p["kind"] == "reel"]
    if status == "published" or db.upload_answer(run_id) == "published":
        return None
    by_hand = " Posted the Reel by hand? Cancel its booking on Posting first, then Post Short now."
    booked = next((p for p in reels if p["status"] in ("pending", "blocked", "posting")), None)
    if status == "publishing" or (booked and booked["status"] == "posting"):
        return "Its Reel is being posted now, and the Short follows it."
    if status == "publish_unknown":
        return "It is not known yet whether its Reel posted: answer It posted or It didn't post first."
    if booked and booked["status"] == "blocked":
        return "Its Reel is held and has not posted; the Short goes up with it." + by_hand
    if booked:
        return f"Its Reel has not posted yet; the Short goes up with it: {_when(booked.get('due_at'))}." + by_hand
    if status == "failed" or reels:
        return None
    return "Its Reel has not posted yet; the Short goes up with it."


def short_refusal(db, run_id: str) -> str | None:
    """Why Post Short now is not offered for this run now, or None (confirm_short; the stale tap's answer: N3). A Short
    sent before (unknown or failed) is found or settled through 🔎 Check YouTube Short instead."""
    shorts = [p for p in db.list_publications(run_id) if p.get("channel") == "youtube-shorts"]
    states = [p.get("status") for p in shorts]
    run = db.get_run(run_id) or {}
    why = ("It has no rendered Reel." if not run.get("master_video_path") else
           "The YouTube Short is already posted." if "published" in states else
           "The last YouTube Short's outcome is unknown: tap 🔎 Check YouTube Short on Posting, so it never goes "
           "up twice." if "unknown" in states else None)
    from .short_upload import is_missing
    if not why and is_missing(db, run_id):   # rc90: your answer first
        why = "YouTube does not show its private copy: tap 🔎 Check YouTube Short first, so it never goes up twice."
    return why or _short_hold(db, run_id) or short_waits(db, run_id) or (
        SHORT_SENT_BEFORE if short_unsettled(shorts) else None)


def short_attempts(db, run_id: str) -> list[str]:
    """Every attempt already sent for the Short, oldest first: its kind (the upload, a retry, a new upload), when it
    was sent (the operator's clock, with its zone) and Upload-Post's last word on it, from the Short's rows (review
    round 2, N4: a second check never looks like the first). Your answers and their Undo are not attempts."""
    import json
    from .local_time import show
    from .publisher import SHORT_SENDING, short_request_id, short_still_sending
    first, seen = short_request_id(run_id), {}
    for row in db.list_publications(run_id):
        if row.get("channel") != "youtube-shorts":
            continue
        try:
            said = json.loads(row.get("response_payload_json") or "{}")
        except ValueError:
            said = {}
        said = said if isinstance(said, dict) else {}
        if said.get("confirmed_by") == "operator" or said.get("undid") or row.get("status") == "undone":
            continue
        rid = str(said.get("request_id") or first)
        if said.get("last_status") == "retry being sent":   # a retry whose own id never came back
            rid, kind = f"retry-of:{rid}", "retry"
        else:
            kind = "upload" if rid == first else "retry" if said.get("retry_of") else "new upload"
        word = str(said.get("last_status") or "").strip()
        state = row.get("status") or "unknown"
        last = (state if not word or word == state else f"{state}, {word}")
        if word in SHORT_SENDING and not short_still_sending(row.get("status"), said, row.get("created_at")):
            last = "outcome unknown: no answer was recorded"   # R3-2: past its worst case, it stays as evidence
        entry = seen.setdefault(rid, {"kind": kind, "at": row.get("created_at")})
        entry["last"] = last
    out = []
    for entry in seen.values():
        try:
            when = show(entry["at"], "%d %b %H:%M %Z")
        except (TypeError, ValueError):
            when = "time unknown"
        out.append(f"{entry['kind']} {when} ({entry['last']})")
    return out


def _attempt_lines(db, run_id: str) -> list[str]:
    sent = short_attempts(db, run_id)
    if not sent:
        return []
    times = {1: "once", 2: "twice"}.get(len(sent), f"{len(sent)} times")
    return ["", f"Sent {times}: " + html.escape("; ".join(sent)) + "."]


def short_check_screen(db, run_id: str, found: dict) -> tuple[str, list[list[dict[str, str]]]]:
    """What 🔎 Check YouTube Short found (main.check_youtube_short ran the lookup first: Upload-Post's history and
    retry record). Not found: a one-tap link to YouTube Studio and your answer, ✅ It's on YouTube (a reply with its
    link keeps the link) or 📤 Not there, post it, the latter with a one-use confirmation of the Short as it is now
    (SHORT_REPOST_SECONDS; a newer screen's confirmation revokes the older ones). While Upload-Post says it is still
    uploading or retrying, or says YouTube took it without giving its link ("probably posted"), or could not be asked
    about every upload, Not there is withheld: Open YouTube Studio, It's on YouTube and Check again only (review
    round 1, H1/M3)."""
    from .control import _short_repost_binding, issue_consent
    e = html.escape
    key = db.run_key(run_id)
    label = e(db.run_label(run_id))
    back = [{"text": "← Episode", "callback_data": f"cpost:{key}"}]
    if found.get("status") == "busy":
        text, rows = posting_episode(db, run_id)
        return short_busy(found) + "\n\n" + text, rows
    if found.get("status") != "not_found":
        text, rows = posting_episode(db, run_id)
        return "Nothing to check: this YouTube Short is settled.\n\n" + text, rows
    note = str(found.get("note") or "")
    again = [short_check_button(key) | {"text": "🔎 Check again"}]
    if found.get("sending"):   # R3-2: Upload-Post may not know it yet, so its word is not awaited
        lines = [f"🔎 <b>YouTube Short still being sent</b>\n{label}", "",
                 e(short_sending_line(found["sending"], found.get("sending_timed", True))) + ".",
                 *_attempt_lines(db, run_id),
                 "", "Check again later; nothing is sent again while it is being sent. Already on YouTube? Tap ✅ "
                 "<b>It's on YouTube</b>; to keep its link, reply to this message with it.",
                 "", f"<i>{SHORT_REPLY_MARK.format(key=key)}</i>"]
        return "\n".join(lines), [[{"text": "▶️ Open YouTube Studio", "url": studio_url()}],
                                   [{"text": "✅ It's on YouTube", "callback_data": f"shlive:{key}"}], again, back]
    if found.get("running"):
        lines = [f"🔎 <b>YouTube Short still uploading</b>\n{label}", "",
                 "Upload-Post says it is still uploading or retrying it" + (f" ({e(note)})" if note else "") + ".",
                 *_attempt_lines(db, run_id),
                 "", "Check again in a few minutes; nothing is sent again while it runs."]
        return "\n".join(lines), [again, back]
    studio = [{"text": "▶️ Open YouTube Studio", "url": studio_url()}]
    live = [{"text": "✅ It's on YouTube", "callback_data": f"shlive:{key}"}]
    if found.get("probable") or found.get("complete") is False:
        head = ("🔎 <b>YouTube Short probably posted</b>" if found.get("probable") else
                "🔎 <b>YouTube Short not confirmed</b>")
        lines = [f"{head}\n{label}", "",
                 (e(note) if note else "Upload-Post could not be asked about every upload of it") + ".",
                 *_attempt_lines(db, run_id), "",
                 "Look for it in YouTube Studio (Content, Shorts), then tap ✅ <b>It's on YouTube</b>. To keep its "
                 "link, reply to this message with it.",
                 "Not there? Tap 🔎 Check again: nothing is sent again while Upload-Post's record says it went up or "
                 "cannot be read.", "", f"<i>{SHORT_REPLY_MARK.format(key=key)}</i>"]
        return "\n".join(lines), [studio, live, again, back]
    lines = [f"🔎 <b>YouTube Short not found</b>\n{label}", ""]
    lines.append("YouTube does not show its private copy on the channel." if found.get("private") else
                 "Upload-Post's records do not show it on YouTube" + (f" ({e(note)})" if note else "") + ".")
    lines += _attempt_lines(db, run_id)
    words, until = short_last_words(db, run_id)
    if words:   # rc88: its own reason, never only "failed"; its reset said once, below, in the operator's zone
        lines += [f"Upload-Post's last word: {e((without_reset(words) if until else words).rstrip('.'))}."]
    if until:
        lines += [f"<b>{e(short_limit_line(until))}.</b>"]
    if not until and any(a.startswith("retry") or a.startswith("new upload") for a in short_attempts(db, run_id)):
        lines += ["Upload-Post reported those failed or unfinished. That is not YouTube refusing it (on 17 Dec a "
                  "Short it called failed was live): look in YouTube Studio before you answer."]
    lines += ["", "Look for it in YouTube Studio (Content, Shorts), then say:",
              "✅ <b>It's on YouTube</b>: it is recorded as posted. To keep its link, reply to this message with it.",
              "📤 <b>Not there, post it</b>: "
              + (found.get("then") or "Upload-Post retries it, or it is uploaded once more as a new upload. "
                                      "It goes up on YouTube at once.")]
    hold = _short_hold(db, run_id) or (until and f"before {short_limit_time(until)} it fails again; tap 🔎 Check "
                                                 "YouTube Short after then")
    token = None if hold else issue_consent(db, SHORT_REPOST_CONSENT, run_id, _short_repost_binding(db, run_id),
                                            seconds=SHORT_REPOST_SECONDS, exclusive=True)
    if not token:
        lines += ["", f"<i>Not there, post it is not offered: {e(hold or 'its files cannot be read now')}</i>"]
    lines += ["", f"<i>{SHORT_REPLY_MARK.format(key=key)}</i>"]
    rows = [studio, live] + ([again] if until else [])
    if token:
        rows.append([{"text": "📤 Not there, post it", "callback_data": f"shnot:{key}:{token}"}])
    return "\n".join(lines), rows + [back]


def confirm_short(db, run_id: str) -> tuple[str, list[list[dict[str, str]]]]:
    """▶️ Post Short now asks first (QF-159): the approved Reel goes up as a YouTube Short at once, with a one-use
    confirmation of the run as it is now (control.SHORT_CONSENT), good for five minutes. Nothing is offered (and no
    confirmation written) for a Short already posted or of unknown outcome, with Shorts off, or for a run that is
    not the review you approved."""
    from . import config
    from .control import SHORT_CONSENT, _short_binding, issue_consent
    label = html.escape(db.run_label(run_id))
    key = db.run_key(run_id)
    no = [{"text": "✖ Not now", "callback_data": f"cpost:{key}"}]
    why = short_refusal(db, run_id)
    token = None if why else issue_consent(db, SHORT_CONSENT, run_id, _short_binding(db, run_id))
    if not token:
        return (f"▶️ <b>Short not offered</b>\n{label}\n\n"
                f"{html.escape(why or 'Its files cannot be read, so it cannot be checked for posting.')}", [no])
    privacy = html.escape(config.YOUTUBE_SHORTS_PRIVACY)
    return (f"▶️ <b>Post Short now?</b>\n{label}\n\nThe Reel you approved goes up now on YouTube as a Short "
            f"({privacy}). This can't be undone.",
            [[{"text": "✅ Yes, post the Short", "callback_data": f"ytshort:{key}:{token}"}], no])


def _post_now_data(db, run_id: str, run: dict) -> tuple[str | None, str]:
    """(the Yes button's data, or None, why not). Post now takes a one-use confirmation of the run as it is now
    (control.promotion_consent: its approval, bytes, targets, plan and booking), good for five minutes: of a booked
    Reel it posts its booking (QF-163: that Yes carried no token, so a replayed or day-old tap posted); of a run not
    yet booked it promotes it, written only when the run can be posted (the live gate's reading, as Post for real)."""
    from .control import _promotion_problem, promotion_consent
    if run.get("status") == "scheduled":
        token = promotion_consent(db, run_id)
        if not token:
            return None, "Its files cannot be read, so it cannot be checked for posting."
        return f"postnow:{db.run_key(run_id)}:{token}", ""
    if run.get("status") not in ("simulated", "approved"):
        status = str(run.get("status") or "unknown").replace("_", " ")
        return None, f"It is {status}; only a finished run can be posted."
    why = _promotion_problem(run, db)
    token = None if why else promotion_consent(db, run_id)
    if not token:
        return None, why or "Its files cannot be read, so it cannot be checked for posting."
    return f"postnow:{db.run_key(run_id)}:{token}", ""


def confirm_new_version(db, run_id: str) -> tuple[str, list[list[dict[str, str]]]]:
    """Ask separately for a held appointment and for a blocked appointment that must be cancelled."""
    from . import booked_version
    if plan := booked_version.offer(db, run_id):
        return booked_version.confirmation(db, run_id, plan)
    from .control import issue_consent
    from .fb_text_post import stays
    text_post, cancels = stays(db, run_id)
    plan = booked_version.remedy(db, run_id)
    token = issue_consent(db, booked_version.CONSENT, run_id, plan, exclusive=True)
    if not plan or not token:
        text = booked_version.CHANGED + (f"\n\n{html.escape(text_post)}" if text_post else "")
        return text, [*[[c] for c in cancels], [{"text": "← Posting", "callback_data": "cposts:"}]]
    label = html.escape(db.run_label(run_id))
    booked = plan["remedy"] == "blocked"
    text = (f"♻️ <b>Make a new version?</b>\n{label}\n\n"
            + ("Its bookings are cancelled and a new version is made from " if booked else
               "A new version is made from ")   # a run held before its booking (TG G1 round 3c)
            + "this one, reusing what it can; it comes to you for review"
            + (", and is booked again only once you approve it." if booked else "."))
    return (text + (f"\n\n{html.escape(text_post)}" if text_post else ""),
            [[{"text": "✅ Yes, make it", "callback_data": f"newversion:{db.run_key(run_id)}:{token}"}],
             *[[c] for c in cancels],
             [{"text": "✖ Not now", "callback_data": f"v2.keepbookno:{db.run_key(run_id)}:{token}"}]])


def _reel_cancel_words(db, run_id: str) -> str:
    """What cancelling a Reel's booking leaves (QF-195): Post for real is promised only when the run, a finished dry
    run once its booking is gone, passes the one check every Post for real surface uses (control._postable)."""
    from .control import _postable, _promotion_problem
    after = {**(db.get_run(run_id) or {}), "status": "simulated"}   # db.cancel_reel_bookings: scheduled -> simulated
    tiktok = any(p["kind"] == "tiktok" for p in db.list_scheduled_posts(("pending", "waiting"), run_id=run_id))
    names = ["Reel", "carousel"] + (["TikTok"] if tiktok else [])
    said = (f"its {', '.join(names[:-1])} and {names[-1]} bookings are {'all ' if len(names) > 2 else ''}cancelled, "
            "its topic goes back to the queue (a new video of it may be made), and ")
    if _postable(after, db):   # rc103: its page has it; Reviews lists it only while no review waits
        return said + "you can still post it: its page on Posting has 🕐 Post at another time"
    return said + "it is not offered for posting afterwards: " + html.escape(
        (_promotion_problem(after, db) or "it is not a finished dry run").rstrip("."))


def confirm_cancel(db, post_id: int) -> Tuple[str, List[List[Dict[str, str]]]]:
    from .slide_fix import is_held
    post = next((p for p in db.list_scheduled_posts(("pending", "waiting", "blocked", "posting", "failed"))
                 if p["id"] == post_id and (p["status"] != "failed" or is_held(p))), None)
    if post is None:
        return "⏹ That booking is no longer pending.", [[{"text": "← Posting", "callback_data": "cposts:"}]]
    if post["status"] == "posting":   # QF-69b: its upload has begun, so it can no longer be cancelled
        return (NOT_CANCELLED_PHOTOS.format(name=UPLOAD_NAME.get(post["kind"], post["kind"])),
                [[{"text": "← Posting", "callback_data": "cposts:"}]])
    label = html.escape(db.run_label(post["run_id"]))
    what = (_reel_cancel_words(db, post["run_id"]) if post["kind"] == "reel"
            else f"only this {POST_NAME.get(post['kind'], post['kind'])} booking is cancelled")
    if post["kind"] == "carousel":
        what += (
            f". Its Reel is not touched. {carousel_again(db, post['run_id']).rstrip('.')}")
    from . import booked_version
    stamp = booked_version.cancel_stamp(db, post)
    suffix = f":{stamp}" if stamp else ""
    from .fb_text_post import stays
    text_post, cancels = stays(db, post["run_id"]) if post["kind"] == "reel" else ("", [])
    return (f"⏹ <b>Cancel this booking?</b>\n{label}\n\n{_first_upper(what)}."
            + (f"\n\n{html.escape(text_post)}" if text_post else ""),
            [[{"text": "✅ Yes, cancel it", "callback_data": f"cancelpost:{post_id}{suffix}"}], *[[c] for c in cancels],
             [{"text": "✖ Keep it", "callback_data": (
                 f"cpost:{db.run_key(post['run_id'])}" if db.get_run(post["run_id"]) else "v2.week:")}]])


def _other_free_slots(db, day, reel_at: datetime, kinds: set, now: datetime) -> list[tuple[datetime, str]]:
    """The day's TikTok, Facebook text post and photo card slots that hold no booking (each only while its flag is
    on), as (time, line): free, passed, a draft waiting for review or skipped, or not used because the day already
    has its one non-Reel Facebook feed post."""
    from . import config, fb_photo_card
    from . import fb_text_post as ft
    rows = []
    if config.TIKTOK_POSTS and "tiktok" not in kinds:
        at = post_schedule.tiktok_time(reel_at)
        state = ("<i>passed</i>" if at < now else "no TikTok with this Reel" if "reel" in kinds
                 else "<b>free</b> (follows the Reel)")
        rows.append((at, f"  🎵 TikTok {_clock(at)} · {state}"))
    lanes = [(ft.KIND, ft.slot_on, "text post")] if ft.enabled(db) else []
    lanes += [(fb_photo_card.KIND, fb_photo_card.slot_on, "photo card")] if fb_photo_card.enabled(db) else []
    for kind, slot_on, noun in lanes:
        at = slot_on(day, db)
        if not at or kind in kinds:
            continue
        name = f"{KIND_ICON[kind]} {_first_upper(noun)} {_clock(at)}"
        if kind == ft.KIND:
            fmt = ft.format_for(at, db)
        made = ft._for_slot(db, at, kind)
        if kind == ft.KIND:   # what was written for the day, else what the day is for
            fmt = ft.ALL_FORMATS.get((made or {}).get("detail", {}).get("format") or "", fmt)
            name += f" · {fmt.code} “{fmt.name}”"
        taken = ft.feed_day_taken(db, day, at=at)
        if made and made["status"] == ft.DRAFT:
            state = f"draft waiting for your review · {html.escape(db.run_label(made['run_id']))}"
        elif made and made["status"] == ft.SKIPPED:
            reason = (made.get("detail") or {}).get("reason")
            state = "skipped" + (f": {html.escape(reason)}" if reason else "")
        elif at < now:
            state = "<i>passed</i>"
        elif taken:
            state = f"not used: {html.escape(taken)} (one Facebook feed post a day)"
        else:
            state = "<b>free</b>"
        rows.append((at, f"  {name} · {state}"))
    return rows


def slots_screen(db, week: int = 0, now: Optional[datetime] = None) -> Tuple[str, List[List[Dict[str, str]]]]:
    """🗓 The week: the coming week, day by day in time order: each Reel and carousel slot, and each TikTok,
    Facebook text post and photo card slot whose flag is on, with what is booked in it, or free; a waiting carousel
    in the slot it will really take."""
    now = now or datetime.now(timezone.utc)
    week = max(0, min(int(week or 0), 3))
    from .local_time import local
    # rc103: each post stands under your own day, as Home and Posting say it (one at 23:00 stood under the next day);
    # what is free is reckoned by the audience's days, one more at each end
    start = local(now).date() + timedelta(days=7 * week)
    days = [start + timedelta(days=i) for i in range(-1, 8)]
    bookings = {}
    unreadable = []
    undated_kinds = set()
    from .publishable import promised   # a slot an approval named, whose booking comes when its Undo time is over
    for p in db.list_scheduled_posts(("pending", "posting", "published", "unknown", "failed")) + promised(db):
        kind = p["kind"]
        if kind not in POST_NAME:
            continue
        active = p["status"] in ("pending", "posting", "unknown")
        try:
            due = post_schedule.booking_time(p.get("due_at"))
        except ValueError:
            due, words = None, "Booking time unreadable"
        else:
            # A finished carousel with no stored time is history; an active one with none is booked at a time
            # nobody can name: it is listed, and its slots are not advertised as free (TG-G4 review S2-1).
            if due is None and kind == "carousel" and not active:
                continue
            words = "Booking time unknown" if kind == "carousel" else "Booking time unreadable"
        day = due.astimezone(post_schedule.tz()).date() if due else None
        if day is None:
            label = html.escape(db.run_label(p["run_id"]))
            unreadable.append(f"  {KIND_ICON[kind]} {POST_NAME[kind]} · {label} · {words}")
            if active:
                undated_kinds.add(kind)
        elif days[0] <= day <= days[-1]:
            bookings.setdefault(day, []).append((due, p))
    outlook = carousel_outlook(db, now)
    plan = {slot: pid for pid, slot in carousel_plan(db, now, days=7 * (week + 1) + 7, outlook=outlook).items()}
    waiting = {p["id"]: p for p in db.list_scheduled_posts(("waiting",))}
    lines = ["🗓 <b>The week</b> · " + ("the next 7 days" if week == 0 else f"week of {start.strftime('%a %d %b')}"),
             "<i>Your time, the audience's (US Eastern) in brackets.</i>"]
    if is_paused(db):
        lines.append(PAUSED_LINE)
    if unreadable:
        lines += ["", *unreadable]
    from . import cadence
    two, carousel_slots, free = cadence.two(db), cadence.carousel_slots(db), 0
    mark = db.get_setting("carousel_posted_on")
    yours: dict[Any, list[tuple[datetime, str]]] = {day: [] for day in days[1:-1]}
    for day in days:
        reel_at = post_schedule.reel_time(day)
        dated = bookings.get(day, [])
        kinds = {p["kind"] for _, p in dated}
        rows = []   # (time, line): the day's slots in time order
        held = [when for when, p in dated if p["kind"] == "reel"]
        full = post_schedule.booked_reel_days(p for _, p in dated)   # an extra Reel at your own time leaves it free
        for at in post_schedule.day_slots(day) if two else [] if full else [reel_at]:
            if any(abs(at - when) < post_schedule.APART for when in held):
                continue
            if at < now:
                rows.append((at, f"  🎬 Reel {_clock(at)} · <i>passed</i>"))
            elif "reel" in undated_kinds:
                rows.append((at, f"  🎬 Reel {_clock(at)} · no readable booking"))
            else:
                free += local(at).date() in yours
                rows.append((at, f"  🎬 Reel {_clock(at)} · <b>free</b>"))
        for when, booked in dated:
            kind = booked["kind"]
            state = "" if booked["status"] == "pending" else " · " + (
                status_words(db, booked) if booked["status"] == "unknown"   # rc93: a part that is out is said as out
                else STATUS.get(booked["status"], booked["status"]))
            label = html.escape(db.run_name_within(booked["run_id"], 26))
            rows.append((when, f"  {KIND_ICON[kind]} {POST_NAME[kind]} {_clock(when)} · {label}{html.escape(state)}"))
        slots, feed = carousel_slots(day), post_schedule.feed_posts_on(db)
        own = [at for at in plan if at.date() == day and at not in slots]   # at your own time, beside the slots
        for car in (post_schedule.with_reach(post_schedule.second_of_day(c, mark, plan), feed) for c in [*slots, *own]):
            taken = waiting.get(plan.get(car))
            if not taken and any(abs(car - at) < post_schedule.APART for at in own):
                continue
            if taken:
                rows.append((car, f"  🖼 Carousel {_clock(car)} · {html.escape(db.run_name_within(taken['run_id'], 26))}"
                                  + _reach(db, slot=car)))
            elif "carousel" not in kinds:
                availability = "no readable booking" if "carousel" in undated_kinds else "<b>free</b>"
                rows.append((car, f"  🖼 Carousel {_clock(car)} · " + ("<i>passed</i>" if car < now
                                                                    else availability + _reach(db, slot=car))))
        rows += _other_free_slots(db, day, reel_at, kinds, now)
        for at, line in rows:
            if local(at).date() in yours:
                yours[local(at).date()].append((at, line))
    for day, rows in yours.items():
        lines += ["", f"<b>{day.strftime('%a %d %b')}</b>", *(line for _, line in sorted(rows, key=lambda r: r[0]))]
    summary = "Free Reel count unavailable." if "reel" in undated_kinds else f"{free} free Reel time{'' if free == 1 else 's'}"
    lines[2:2] = [summary] + ([load_line(outlook)] if load_line(outlook) else [])
    nav = []
    if week > 0:
        nav.append({"text": "◀ Earlier", "callback_data": f"cslots:{week - 1}"})
    if week < 3:
        nav.append({"text": "Later ▶", "callback_data": f"cslots:{week + 1}"})
    return "\n".join(lines), ([nav] if nav else []) + [[{"text": "← Posting", "callback_data": "cposts:"}]]


def episode_by_number(db, n: str) -> Optional[str]:
    """The run of episode `n`, in the order Posting shows them (posting_page.runs_shown)."""
    from .posting_page import runs_shown
    try:
        index = int(str(n).strip()) - 1
    except ValueError:
        return None
    runs = runs_shown(db)
    return runs[index] if 0 <= index < len(runs) else None


def carousel_standing_on(db, post: dict[str, Any]) -> tuple[set[str], dict[str, str], list[str]]:
    """Where a carousel of unknown outcome stands: (the platforms that have it, those that do not and why, those nobody
    knows of), from its receipts, its booking and your answers so far (rc102: it could never be settled). An upload that
    names none of its platforms is in doubt on every one it was sent to."""
    detail = post.get("detail") or {}
    sent = {str(p) for p in detail.get(SENT_TO) or ("instagram", "facebook")}
    out = {p for p, live in (detail.get("ok") or {}).items() if live} | set(detail.get("post_urls") or {})
    unsure: set[str] = set()
    rows = [r for r in db.list_publications(post["run_id"]) if r.get("channel") == "upload-post:carousel"] if db else []
    for row in rows:
        try:
            said = json.loads(row.get("response_payload_json") or "{}")
        except ValueError:
            said = {}
        ok = {p for p, live in (said.get("ok") or {}).items() if live}
        to = {str(p) for p in said.get("platforms") or sent}
        if row.get("status") == "published":
            out |= to
        elif row.get("status") == "unknown":
            out |= ok
            unsure |= to - ok - set(said.get("failed") or {})
    # A retry that never answered was sent to what had failed, so that is not known to have failed any more
    again = (detail.get("last_retry") or {}).get("status") == "unknown"
    missing = {**({} if again else photo_failed_platforms(detail)),
               **{p: "you said it did not post" for p in detail.get("not_on") or []}}
    if not any(r.get("status") == "unknown" for r in rows):
        named = set(photo_failed_platforms(detail))
        if named and not again:   # an answer that names what failed: the others have it
            out |= sent - set(missing)
        else:   # interrupted before its receipt was written
            unsure = named or sent - set(missing)
    unsure -= out | set(missing)
    missing.update({p: "it was not sent" for p in sent - out - unsure if p not in missing})
    return out, {p: why for p, why in missing.items() if p not in out}, sorted(unsure)


def answer_first(db, post: dict[str, Any]) -> str:
    """Why a carousel is not sent again yet: a platform may have it, and only you can say; "" when all is known."""
    unsure = carousel_standing_on(db, post)[2] if post.get("status") == "unknown" else []
    names = " and ".join(PLATFORM_WORDS.get(p, p) for p in unsure)
    return f"it is not known whether {names} has it. Look there, then answer on its page in Posting." if names else ""


def carousel_settle(db, post: dict[str, Any], platform: str, posted: bool) -> str:
    """Your answer for one platform of a carousel of unknown outcome, once. While another is in doubt it stays the
    question; then the booking and its receipts are settled together: posted, or with what a Retry sends it to."""
    out, missing, unsure = carousel_standing_on(db, post)
    if post["status"] != "unknown" or platform not in unsure:
        return "Nothing changed: it was settled before."
    from .content_ledger import record_published
    now, name = datetime.now(UTC).isoformat(), PLATFORM_WORDS.get(platform, platform)
    detail = dict(post.get("detail") or {}, confirmed_by="operator", confirmed_at=now)
    if posted:
        out.add(platform)
        detail["ok"] = {**(detail.get("ok") or {}), platform: True}
    else:
        missing[platform] = "you said it did not post"
        detail["not_on"] = sorted({*(detail.get("not_on") or []), platform})
    left = [p for p in unsure if p != platform]
    status = "unknown"
    if not left:
        # one that is out in part stays "unknown" with what failed: every reader calls that "went out in part"
        status = "published" if not missing else "unknown" if out else "failed"
        detail["failed"] = missing
        detail.pop("not_on", None)
        if (detail.get("last_retry") or {}).get("status") == "unknown":
            detail["last_retry"] = {**detail["last_retry"], "status": "failed" if missing else "published"}
        if not missing:
            detail.pop("error", None)
    if not db.update_scheduled_post(post["id"], status, detail=detail, expect="unknown",
                                    expect_due=post.get("due_at"), owner=post["run_id"]):
        return "Nothing changed: it was settled meanwhile."
    if posted:
        record_published(db, post["run_id"], "carousel", [platform])
    if left:
        other = PLATFORM_WORDS.get(left[0], left[0])
        return f"{'✅' if posted else '✖'} Recorded for {name}. Now {other}: did it post there?"
    db.answer_carousel_receipts(post["run_id"], sorted(out))
    where = " and ".join(PLATFORM_WORDS.get(p, p) for p in sorted(out))
    lacks = " and ".join(PLATFORM_WORDS.get(p, p) for p in sorted(missing))
    return (f"✅ Recorded: the carousel is on {where}." if not missing else
            f"Recorded: it is on {where}, not on {lacks}. Retry sends it to {lacks} only." if out else
            "Recorded: the carousel did not post. Retry sends it again.")


def unknown_answer(post: dict[str, Any], db: Any = None) -> tuple[str, list[dict[str, str]]]:
    """Where to check a booking whose upload never answered, and its own one-use answer row (cand14 review N1, S4):
    a TikTok's It posted / It didn't post; a text post's or photo card's, with its Open button (the Facebook Page
    alone); a carousel booking is checked on Facebook and Instagram (Posting offers its retry), a
    carousel sent to Instagram only (carousel_reach) on Instagram."""
    kind = post["kind"]
    if kind == "tiktok":
        return "TikTok, then say whether it posted", tiktok_settle_row(post["id"])
    if kind == "fb_gallery":
        return "the Facebook Page, then say whether it posted", tiktok_settle_row(post["id"])
    from .fb_text_post import LANES
    if kind in LANES:
        lane = LANES[kind]
        return "the Facebook Page, then say whether it posted", [
            {"text": "✅ It posted", "callback_data": f"{lane.cb}ok:{post['id']}"},
            {"text": "✖ It didn't post", "callback_data": f"{lane.cb}no:{post['id']}"},
            {"text": f"{lane.icon} Open {lane.noun}", "callback_data": f"{lane.cb}:{post['id']}"}]
    unsure = carousel_standing_on(db, post)[2]
    if not unsure:   # each platform's outcome is known: a Retry sends it to the one that failed
        return ("Instagram (it was sent to Instagram only)" if carousel_reach(None, post) else
                "Facebook and Instagram"), []
    name = PLATFORM_WORDS.get(unsure[0], unsure[0])
    yes, no = ("✅ It posted", "✖ It didn't post") if len(unsure) == 1 else (f"✅ On {name}", f"✖ Not on {name}")
    return (" and ".join(PLATFORM_WORDS.get(p, p) for p in unsure) + ", then say whether it posted"
            + ("" if len(unsure) == 1 else " on each"),
            [{"text": yes, "callback_data": f"ttok:{post['id']}:{unsure[0]}"},
             {"text": no, "callback_data": f"ttno:{post['id']}:{unsure[0]}"}])


def tiktok_settle_row(post_id: int) -> list[dict[str, str]]:
    """The one-use answer for a TikTok, or a carousel's Facebook gallery, whose upload never answered (QF-152, as the
    other kinds): it posted or not."""
    return [{"text": "✅ It posted", "callback_data": f"ttok:{post_id}"},
            {"text": "✖ It didn't post", "callback_data": f"ttno:{post_id}"}]


def tiktok_settle(db, post_id: int, posted: bool, platform: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    """The operator's answer for a TikTok of unknown outcome: published (its ledger rows held for good) or failed
    (they are freed). Once only: a second tap, or one after it was settled otherwise, changes nothing and says so."""
    from . import notifications
    post = next((p for p in db.list_scheduled_posts(("unknown", "published", "failed", "cancelled", "expired"))
                 if p["id"] == int(post_id) and p["kind"] in ("tiktok", "fb_gallery", "carousel")), None)
    if post is not None and post["kind"] == "carousel":
        said = carousel_settle(db, post, platform, posted)
        notifications.close_key(db, f"post-failed:{post['id']}")
        text, rows = posting_episode(db, post["run_id"])
        return f"{said}\n\n{text}", rows
    if post is not None and post["kind"] == "fb_gallery":
        from . import fb_gallery
        done = post["status"] == "unknown" and fb_gallery.settle(db, post, posted)
        if done:
            notifications.close_key(db, f"post-failed:{post['id']}")
        text, rows = posting_episode(db, post["run_id"])
        return ("Nothing changed: it was settled before." if not done else "✅ Recorded: the gallery is on Facebook."
                if posted else "Recorded: the gallery did not post.") + "\n\n" + text, rows
    if post is None:
        return "🎵 That TikTok is no longer recorded.", [[{"text": "← Posting", "callback_data": "cposts:"}]]
    if post["status"] != "unknown":
        text, rows = posting_episode(db, post["run_id"])
        return f"Nothing changed: this TikTok is {STATUS.get(post['status'], post['status'])}.\n\n" + text, rows
    detail = dict(post.get("detail") or {}, confirmed_by="operator", confirmed_at=datetime.now(UTC).isoformat())
    if not db.update_scheduled_post(post["id"], "published" if posted else "failed", detail=detail,
                                    expect="unknown", owner=post["run_id"]):
        text, rows = posting_episode(db, post["run_id"])
        return "Nothing changed: it was settled meanwhile.\n\n" + text, rows
    if posted:
        from .content_ledger import record_published
        record_published(db, post["run_id"], "reel", ["tiktok"], caption=_tiktok_text(db, post, detail))
    notifications.close_key(db, f"post-failed:{post['id']}")
    text, rows = posting_episode(db, post["run_id"])
    return ("✅ Recorded: the TikTok posted." if posted else "Recorded: the TikTok did not post.") + "\n\n" + text, rows


def _tiktok_text(db, post: dict[str, Any], detail: dict[str, Any]) -> str:
    """The TikTok's own caption as sent (its upload's result), or, for an upload interrupted before it answered, the
    TikTok caption made from the run's payload as the card showed it (never the Reel's Instagram caption)."""
    text = (detail.get("result") or {}).get("text")
    if text:
        return text
    from . import publishable
    from .publisher import tiktok_fields
    approved = (publishable.approved_card_copy(db, post["run_id"]) or {}).get("tiktok.caption")
    if approved:   # r5 review F7: what the approved card showed is what was sent, whatever this release writes
        return approved
    run = db.get_run(post["run_id"]) or {}
    meta = publishable.envelope_metadata(run.get("script_payload") or {},
                                         publishable.topic_for(db, run.get("topic_id") or ""))
    return tiktok_fields(meta)["caption"]
