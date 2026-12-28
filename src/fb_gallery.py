"""
src/fb_gallery.py
=================
The Facebook gallery of a carousel that went to Instagram alone because of its day (a day that is no Facebook carousel
day, or one whose one Facebook picture or text post was another): it is owed, and goes to Facebook alone on a later free
Facebook day. Production, 27 December 2026: four days a week a carousel left Facebook out and nothing made up for it.

- A booking of its own: scheduled_posts kind "fb_gallery" with its time, once per episode (`_add`, one transaction).
  Cancelled, posted or failed, it is never booked by itself again. It never touches the carousel's own booking.
- Only for a carousel that is out on Instagram and whose record says it was sent there alone (posting_view.SENT_TO). An
  AI label, a failed platform and a cancelled carousel leave no such record, so none of those is owed.
- Its day (`free_slot`): a Facebook carousel day at a carousel slot, with no carousel planned, no other non-Reel
  Facebook post and no other gallery that day, and sensitive topics as far apart as ever. It takes no day away: when a
  carousel or another Facebook post wants its day, it moves to the next free one (`replan`, before every posting pass).
- LIMIT after the Instagram post it is no longer owed: later the picture post of an old episode stands alone, its Reel
  long out of the feed; two weeks hold a free day at any pace the bot posts at. One gallery a day, the oldest first.
- Never twice: `on_facebook` reads every receipt and booking of the episode under the claim, just before the upload; the
  upload has its own idempotency key (TAG) and is sent once (publisher.UploadPostPublisher._send_once); one that never
  answered, or was cut off, is asked about and never sent again by itself. Instagram is in no request of it.
"""
from __future__ import annotations

import html
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import post_schedule
from .fb_text_post import GALLERY as KIND, feed_day_taken

log = logging.getLogger(__name__)

LIMIT = timedelta(days=14)       # how long after the Instagram post its Facebook gallery is owed
RETRIES = 2                      # how often you may send a failed one again, as for a carousel
TAG = "owed"                     # in its idempotency key: <run>-carousel-1-owed, a retry <run>-carousel-1-owed-retry1
NO_DAY = "no_day"                # detail of one that expired for want of a free day: booked again when a day comes free
CHANNEL = "upload-post:carousel"
HOLDING = ("pending", "posting", "published", "unknown")   # a gallery in one of these has its day


def key_tag(post: dict[str, Any]) -> str:
    tries = int((post.get("detail") or {}).get("retries") or 0)
    return f"{TAG}-retry{tries}" if tries else TAG


def is_gallery_receipt(payload: dict[str, Any]) -> bool:
    """Whether a carousel receipt is a gallery's own (the links on Posting: src/control.py)."""
    return f"-carousel-1-{TAG}" in str(payload.get("request_id") or "")


def _receipts(db: Any, run_id: str) -> list[tuple[str, datetime | None, dict[str, Any]]]:
    with db._conn() as conn:
        rows = conn.execute("SELECT status, created_at, response_payload_json FROM publications WHERE run_id = ? AND "
                            "channel = ? AND status IN ('published', 'unknown')", (run_id, CHANNEL)).fetchall()
    out = []
    for r in rows:
        try:
            payload = json.loads(r["response_payload_json"] or "{}")
        except ValueError:
            payload = {}
        out.append((r["status"], post_schedule._parse(r["created_at"]), payload if isinstance(payload, dict) else {}))
    return out


def on_facebook(db: Any, run_id: str, own: dict[str, Any] | None = None) -> str:
    """Why this episode's pictures are, or may be, on Facebook already; "" when they are not. A receipt that names no
    platform counts, and so does an upload that never answered, until you say of the gallery that it did not post."""
    asked = post_schedule._parse(((own or {}).get("detail") or {}).get("not_posted_at"))
    for status, at, payload in _receipts(db, run_id):
        if "facebook" not in (payload.get("platforms") or ["facebook"]):
            continue
        if status == "published":
            return "its pictures are on Facebook already"
        if "facebook" not in (payload.get("failed") or {}) and not (asked and at and at <= asked):
            return "its pictures may be on Facebook already"
    from .posting_view import SENT_TO
    for p in db.list_scheduled_posts(("posting", "published", "unknown"), run_id=run_id):
        if p["id"] == (own or {}).get("id"):
            continue
        if p["kind"] == KIND or (p["kind"] == "carousel" and p["status"] != "published"
                                 and "facebook" in ((p.get("detail") or {}).get(SENT_TO) or ["facebook"])):
            return "its pictures may be on Facebook already"
    return ""


def sent_at(db: Any, carousel: dict[str, Any]) -> datetime | None:
    """When the carousel went out on Instagram."""
    times = [at for status, at, payload in _receipts(db, carousel["run_id"])
             if at and status == "published" and "instagram" in (payload.get("platforms") or ["instagram"])]
    return max(times) if times else post_schedule._parse(carousel.get("updated_at"))


def owed(db: Any, now: datetime) -> list[tuple[dict[str, Any], datetime]]:
    """(the carousel's booking, when it went out) of each that Facebook is owed, the oldest first: posted within LIMIT,
    to Instagram alone by its own record, and with no gallery booked, cancelled, failed or out."""
    from .posting_view import SENT_TO
    with db._conn() as conn:
        ids = {r["id"] for r in conn.execute(
            "SELECT id FROM scheduled_posts c WHERE kind = 'carousel' AND status = 'published' AND updated_at >= ? AND "
            "detail_json LIKE ? AND NOT EXISTS (SELECT 1 FROM scheduled_posts g WHERE g.run_id = c.run_id AND "
            "g.kind = ? AND NOT (g.status = 'expired' AND COALESCE(g.detail_json, '') LIKE ?))",
            ((now - LIMIT).astimezone(UTC).isoformat(), f'%"{SENT_TO}"%', KIND, f'%"{NO_DAY}": true%')).fetchall()}
    if not ids:
        return []
    out = []
    for p in db.list_scheduled_posts(("published",)):
        if p["id"] in ids and (p.get("detail") or {}).get(SENT_TO) == ["instagram"]:
            at = sent_at(db, p)
            if at and at + LIMIT > now and not on_facebook(db, p["run_id"]):
                out.append((p, at))
    return sorted(out, key=lambda x: (x[1], x[0]["id"]))


# ------------------------------------------------------------------ its day
def _sensitive(db: Any, topic_id: str | None) -> bool:
    return bool(topic_id and (db.get_topic_by_id(topic_id) or {}).get("sensitivity"))


def _day(at: datetime) -> date:
    return at.astimezone(post_schedule.tz()).date()


def _holding(db: Any, own: int | None) -> list[tuple[str, date]]:
    """(run, day) of every other gallery that has its day."""
    from .fb_text_post import _day as day_of
    return [(p["run_id"], day) for p in db.list_scheduled_posts(HOLDING)
            if p["kind"] == KIND and p["id"] != own and (day := day_of(p.get("due_at")))]


def _fits(db: Any, run_id: str, now: datetime, until: datetime, own: dict[str, Any] | None,
          outlook: dict[str, Any] | None) -> Callable[[datetime], bool]:
    """Whether this episode's gallery may go to Facebook at a time up to `until`. `own`: its booking, left out of what
    takes a day."""
    from . import config
    from .posting_view import carousel_outlook
    outlook = outlook or carousel_outlook(db, now)
    runs = {p["id"]: p["run_id"] for p in db.list_scheduled_posts(("waiting",))}
    planned = [(runs.get(pid, ""), _day(at)) for pid, at in outlook["plan"].items()]
    others = _holding(db, (own or {}).get("id"))
    taken = {day for _, day in planned + others}
    topic, near = (db.get_run(run_id) or {}).get("topic_id"), set()
    if _sensitive(db, topic):   # the booked Reels and what is out: db.topic_problem; what is planned: here
        near = {day for run, day in planned + others
                if (other := (db.get_run(run) or {}).get("topic_id")) != topic and _sensitive(db, other)}

    def fits(slot: datetime) -> bool:
        day = _day(slot)
        return (slot <= until and "facebook" in post_schedule.carousel_platforms(day) and day not in taken
                and not any(abs((day - other).days) <= config.SENSITIVE_TOPIC_GAP_DAYS for other in near)
                and not feed_day_taken(db, day, exclude_id=(own or {}).get("id"))
                and not (topic and db.topic_problem(topic, slot, run_id=run_id, spacing_only=True)))
    return fits


def free_slot(db: Any, run_id: str, now: datetime, until: datetime, *, own: dict[str, Any] | None = None,
              outlook: dict[str, Any] | None = None) -> datetime | None:
    """The first carousel slot up to `until` that _fits, None when there is none."""
    from . import cadence
    fits, slots = _fits(db, run_id, now, until, own, outlook), cadence.carousel_slots(db)
    days = (_day(now) + timedelta(days=n) for n in range((_day(until) - _day(now)).days + 1))
    return next((s for day in days for s in slots(day) if s >= now + post_schedule.LEAD and fits(s)), None)


# ------------------------------------------------------------------ whether it may go
def refusal(coordinator: Any, run_id: str, files: list[str], own: dict[str, Any] | None = None) -> str:
    """Why this gallery cannot go to Facebook, whatever its day; "" when nothing holds it."""
    from . import ai_label
    from .publisher import facebook_slides
    if out := on_facebook(coordinator.db, run_id, own):
        return out
    if not files or any(not Path(f).is_file() for f in files):
        return "its pictures are no longer on disk"
    if broken := coordinator._binding_problem(run_id, require_approval=True):
        return broken
    label = ai_label.assess_photos(facebook_slides(files))
    if label["facebook_hold"]:
        return "Facebook has no AI label for picture posts: " + "; ".join(label["facebook_reasons"][:3])
    return _repeats(coordinator, run_id)


def _plan(db: Any, run_id: str) -> Any:
    from . import content_ledger
    return content_ledger.run_plan(db, run_id, "carousel", ["facebook"])


def _repeats(coordinator: Any, run_id: str) -> str:
    """Why its photos repeat another Facebook post's, as main._carousel_repeat asks at a carousel's slot."""
    import dataclasses
    try:
        plan = _plan(coordinator.db, run_id)
    except Exception as e:  # noqa: BLE001 - as at a carousel's slot: said once, and the post goes on
        coordinator._ledger_error(run_id, "carousel", e)
        return ""
    if plan is None or not plan.photos:
        return ""
    verdict = coordinator._ledger_check(coordinator.db.get_run(run_id) or {}, "carousel",
                                        dataclasses.replace(plan, facts=[], caption="", captions={}))
    return "" if verdict is None or verdict.ok else str(verdict)


# ------------------------------------------------------------------ booking it
def _add(db: Any, run_id: str, slot: datetime, files: list[str], until: datetime) -> int | None:
    """Its booking, or None when the episode has one: asked and written in one transaction."""
    at = datetime.now(UTC).isoformat()
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM scheduled_posts WHERE run_id = ? AND kind = ? AND NOT (status = 'expired' AND "
                        "COALESCE(detail_json, '') LIKE ?)", (run_id, KIND, f'%"{NO_DAY}": true%')).fetchone():
            return None
        return conn.execute(
            "INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, created_at, "
            "updated_at) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)",
            (run_id, KIND, slot.astimezone(UTC).isoformat(), json.dumps(files),
             json.dumps({"until": until.astimezone(UTC).isoformat()}), at, at)).lastrowid


def book(coordinator: Any, carousel: dict[str, Any], out: datetime, now: datetime) -> tuple[datetime | None, str]:
    """(the time its gallery is booked for, "") or (None, why Facebook gets none, "" while it is only not booked
    yet)."""
    from . import content_ledger
    db, run_id, until = coordinator.db, carousel["run_id"], out + LIMIT
    skipped = coordinator.__dict__.setdefault("_galleries_refused", {})   # asked again at each start, not each pass
    if run_id in skipped:
        return None, skipped[run_id]
    slot = free_slot(db, run_id, now, until)
    if slot is None:
        return None, ""
    if why := refusal(coordinator, run_id, carousel["files"]):
        skipped[run_id] = why
        log.info("The Facebook gallery of %s is not booked: %s", run_id, why)
        return None, why
    pid = _add(db, run_id, slot, carousel["files"], until)
    if pid is None:
        return None, ""
    try:   # the facts and photos it shows are Facebook's from now on, as a booked carousel's
        if plan := _plan(db, run_id):
            content_ledger.record_booked(db, plan, pid)
    except Exception as e:  # noqa: BLE001 - a record never stops a post
        coordinator._ledger_error(run_id, "carousel", e)
    log.info("The Facebook gallery of %s is booked for %s (booking %s).", run_id, slot, pid)
    return slot, ""


def _info(coordinator: Any, run_id: str, text: str) -> None:
    from main import _notice
    _notice(coordinator, text, section="info", key=f"gallery-booked:{run_id}", run=run_id, replace=True,
            actions=coordinator._episode_action(run_id))


def book_owed(coordinator: Any, now: datetime) -> int:
    """Books every gallery that is owed and has a free day: those from before this was so at the first pass after a
    start, once each. Returns how many it booked."""
    n = 0
    for carousel, out in owed(coordinator.db, now):
        if not coordinator._may_post(carousel["run_id"]):
            continue
        slot, _why = book(coordinator, carousel, out, now)
        if slot:
            n += 1
            _info(coordinator, carousel["run_id"],
                  f"🖼 <b>{html.escape(coordinator.db.run_name(carousel['run_id']))}</b>: its gallery goes to Facebook "
                  f"{html.escape(post_schedule.fmt(slot))}. It went to Instagram only, for its day.")
    return n


def replan(coordinator: Any, now: datetime) -> None:
    """Before a posting pass: each booked gallery keeps its time while its day is still free, moves to the next free
    day when it is not, and expires when none is left."""
    from .posting_view import SLOT_GRACE, carousel_outlook
    db = coordinator.db
    booked = [p for p in db.list_scheduled_posts(("pending",)) if p["kind"] == KIND]
    if not booked:
        return
    outlook = carousel_outlook(db, now, may_post=coordinator._may_post)
    for post in booked:
        detail = post.get("detail") or {}
        until = post_schedule._parse(detail.get("until")) or now
        was, at = post.get("due_at"), post_schedule._parse(post.get("due_at"))
        if at and now < at + SLOT_GRACE and _fits(db, post["run_id"], now, until, post, outlook)(at):
            continue
        slot = free_slot(db, post["run_id"], now, until, own=post, outlook=outlook)
        if slot:
            if db.update_scheduled_post(post["id"], "pending", due_at=slot.astimezone(UTC).isoformat(),
                                        expect="pending", expect_due=was or ""):
                log.info("The Facebook gallery of %s moved from %s to %s.", post["run_id"], was, slot)
        elif db.update_scheduled_post(post["id"], "expired", expect="pending", detail={
                **detail, NO_DAY: True, "expired_at": now.isoformat(),
                "reason": f"no free Facebook day within {LIMIT.days} days of its carousel"}):
            _info(coordinator, post["run_id"],
                  f"⌛ <b>{html.escape(db.run_name(post['run_id']))}</b>: its Facebook gallery has no free day before "
                  f"{html.escape(post_schedule.fmt(until))}, so it is not posted. Its carousel is on Instagram.")


# ------------------------------------------------------------------ after it
def failed(detail: dict[str, Any], error: str) -> dict[str, Any]:
    """Its booking's record of an upload Facebook refused: what Posting and its Retry read (photo_failed_platforms).
    "alone": no other platform was asked, so nothing is said of any (post_error)."""
    return {**detail, "failed": {"facebook": error[:300]}, "error": error, "alone": True}


def retry_problem(post: dict[str, Any]) -> str:
    tries = int((post.get("detail") or {}).get("retries") or 0)
    if post["status"] != "failed" or not (post.get("detail") or {}).get("failed"):
        return "Nothing to retry for that booking."
    return "It has been retried twice; it is not retried again." if tries >= RETRIES else ""


def retry_slot(db: Any, post: dict[str, Any], now: datetime) -> datetime | None:
    """When a failed one would go out again: within LIMIT of your Retry, as a new one of today."""
    return free_slot(db, post["run_id"], now, now + LIMIT, own=post)


def retry(coordinator: Any, post: dict[str, Any], now: datetime) -> str:
    """🔁 Retry: booked again for the next free Facebook day, under a key of its own; every check runs again there."""
    db = coordinator.db
    if why := retry_problem(post) or refusal(coordinator, post["run_id"], post["files"], post):
        return f"🔁 Not retried: {html.escape(why.rstrip('.'))}."
    slot = retry_slot(db, post, now)
    if slot is None:
        return "🔁 Not retried: Facebook has no free day in the next two weeks."
    detail = {k: v for k, v in (post.get("detail") or {}).items() if k not in ("failed", "error")}
    detail.update(retries=int(detail.get("retries") or 0) + 1, until=(now + LIMIT).astimezone(UTC).isoformat())
    if not db.update_scheduled_post(post["id"], "pending", due_at=slot.astimezone(UTC).isoformat(), detail=detail,
                                    expect="failed"):
        return "🔁 Not retried: that booking changed meanwhile. Posting shows what happened."
    from . import notifications
    notifications.close_key(db, f"post-failed:{post['id']}")
    return (f"🔁 The Facebook gallery of {html.escape(db.run_name(post['run_id']))} is booked again: "
            f"{html.escape(post_schedule.fmt(slot))}.")


def settle(db: Any, post: dict[str, Any], posted: bool) -> bool:
    """Your answer to one whose upload never answered: out (its facts and photos stay Facebook's), or failed (a Retry is
    offered). Once only."""
    at = datetime.now(UTC).isoformat()
    detail = {**(post.get("detail") or {}), "confirmed_by": "operator", "confirmed_at": at}
    if not posted:
        detail = failed({**detail, "not_posted_at": at}, "you said it did not post")
    if not db.update_scheduled_post(post["id"], "published" if posted else "failed", detail=detail, expect="unknown"):
        return False
    if posted:
        from .content_ledger import record_published
        record_published(db, post["run_id"], "carousel", ["facebook"])
    return True
