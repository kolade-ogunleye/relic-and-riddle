"""
src/fb_gallery.py
=================
The Facebook gallery of a carousel that went to Instagram alone because of its day (a day that is no Facebook carousel
day, or one whose one Facebook picture or text post was another): it is owed, and goes to Facebook alone on a later free
Facebook day. Production, 27 December 2026: four days a week a carousel left Facebook out and nothing made up for it.

- A booking of its own: scheduled_posts kind "fb_gallery" with its time, once per episode (`_add`, one transaction), in
  a status an older release does not read as open (db.GALLERY_BOOKED). Cancelled, posted or failed, it is never booked
  by itself again. It never touches the carousel's own booking.
- Only for a carousel that is out on Instagram and whose record says it was sent there alone (posting_view.SENT_TO). An
  AI label, a failed platform and a cancelled carousel leave no such record, so none of those is owed.
- Its day (`Days`): a Facebook carousel day at a carousel slot, with no carousel planned, no other non-Reel Facebook
  post and no other gallery that day (from Tuesday to Thursday a text post or photo card may share it, four hours
  apart: fb_text_post.shares_the_day), and sensitive topics as far apart as ever, from the Reels that are booked, held
  or promised by an approval whose Undo still runs: a gallery never costs a Reel its slot. It takes no day away: when a
  carousel or another Facebook post wants its day, all galleries are planned again together, the one owed longest first
  (`arrange`, before every posting pass). All of it is asked once more inside the claim (`not_now`).
- LIMIT after the Instagram post it is no longer owed: later the picture post of an old episode stands alone, its Reel
  long out of the feed; two weeks hold a free day at any pace the bot posts at. One gallery a day, the oldest first.
- Never twice: `on_facebook` reads every receipt and booking of the episode under the claim, just before the upload; the
  upload has its own idempotency key (TAG) and is sent once (publisher.UploadPostPublisher._send_once); one that never
  answered, or was cut off, is asked about and never sent again by itself. Instagram is in no request of it.
- Its pictures are Facebook's own copies (carousel_fb/), byte for byte as they were when it was booked (`pictures`);
  Instagram's slides, whose text says "swipe", are never sent instead.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import post_schedule
from .fb_text_post import GALLERY as KIND, feed_day_taken
from .topic_policy import UNCONFIRMED

log = logging.getLogger(__name__)

LIMIT = timedelta(days=14)       # how long after the Instagram post its Facebook gallery is owed
RETRIES = 2                      # how often you may send a failed one again, as for a carousel
TAG = "owed"                     # in its idempotency key: <run>-carousel-1-owed, a retry <run>-carousel-1-owed-retry1
NO_DAY = "no_day"                # detail of one that expired for want of a free day: booked again when a day comes free
CHANNEL = "upload-post:carousel"
PASSING = (sqlite3.Error, OSError)   # a locked database or file: tried again at the next pass, never final
REFUSED = "galleries-refused"      # setting: {run: why}, what you were told of galleries that go nowhere: once each
OUT = ("posting", "published", "unknown")   # a gallery in one of these has its day for good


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


def owed(db: Any, now: datetime, broken: Callable[[str, Exception], None] | None = None) -> list[dict[str, Any]]:
    """Each gallery Facebook is owed and that is not booked, the oldest first: {"run_id", "files", "until", "post": its
    booking that expired for want of a day, or None}. Owed: the carousel went to Instagram alone by its own record,
    less than LIMIT ago (a retried one: less than LIMIT after your Retry), and it has no gallery booked, cancelled,
    failed or out. `broken`: told of an episode whose records cannot be read, which stops none of the others."""
    from .posting_view import SENT_TO
    lost = {p["run_id"]: p for p in db.list_scheduled_posts(("expired",))
            if p["kind"] == KIND and (p.get("detail") or {}).get(NO_DAY)}
    with db._conn() as conn:
        ids = {r["id"] for r in conn.execute(
            "SELECT id FROM scheduled_posts c WHERE kind = 'carousel' AND status = 'published' AND detail_json LIKE ? "
            "AND (updated_at >= ? OR run_id IN (SELECT value FROM json_each(?))) AND NOT EXISTS (SELECT 1 FROM "
            "scheduled_posts g WHERE g.run_id = c.run_id AND g.kind = ? AND NOT (g.status = 'expired' AND "
            "COALESCE(g.detail_json, '') LIKE ?))",
            (f'%"{SENT_TO}"%', (now - LIMIT).astimezone(UTC).isoformat(), json.dumps(list(lost)), KIND,
             f'%"{NO_DAY}": true%')).fetchall()}
    if not ids:
        return []
    out = []
    for p in db.list_scheduled_posts(("published",)):
        if p["id"] not in ids or (p.get("detail") or {}).get(SENT_TO) != ["instagram"]:
            continue
        try:
            went, post = sent_at(db, p), lost.get(p["run_id"])
            again = post_schedule._parse(((post or {}).get("detail") or {}).get("until"))
            until = max([t for t in (went and went + LIMIT, again) if t], default=None)
            if until and until > now and not on_facebook(db, p["run_id"], post):
                out.append({"run_id": p["run_id"], "files": (post or p)["files"], "until": until, "post": post})
        except PASSING:
            raise
        except Exception as e:  # noqa: BLE001
            if broken is None:
                raise
            broken(p["run_id"], e)
    return sorted(out, key=lambda x: (x["until"], x["run_id"]))


# ------------------------------------------------------------------ its day
def _day(at: datetime) -> date:
    return at.astimezone(post_schedule.tz()).date()


class Days:
    """What takes a day from a gallery, read once for a whole pass. `taken` holds the galleries that have a day:
    those out or on their way, and each one given a day here (`give`)."""

    def __init__(self, db: Any, now: datetime, outlook: dict[str, Any] | None = None, own: int | None = None) -> None:
        from .fb_text_post import _day as day_of
        from .posting_view import carousel_outlook
        from .publishable import promised
        self.db, self.now, self.own, self.feed = db, now, own, post_schedule.feed_posts_on(db)
        self._topics: dict[str, tuple[str, bool]] = {}
        runs = {p["id"]: p["run_id"] for p in db.list_scheduled_posts(("waiting",))}
        self.carousels = [(runs.get(pid, ""), _day(at))
                          for pid, at in (outlook or carousel_outlook(db, now))["plan"].items()]
        self.reels = [(p["run_id"], day) for p in [*db.list_scheduled_posts(("pending", "waiting", "blocked")),
                                                   *promised(db)]
                      if p["kind"] == "reel" and (day := day_of(p.get("due_at")))]
        self.taken = {p["run_id"]: day for p in db.list_scheduled_posts(OUT)
                      if p["kind"] == KIND and p["id"] != own and (day := day_of(p.get("due_at")))}

    def give(self, run_id: str, at: datetime) -> None:
        self.taken[run_id] = _day(at)

    def _topic(self, run_id: str) -> tuple[str, bool]:
        if run_id not in self._topics:
            topic = str((self.db.get_run(run_id) or {}).get("topic_id") or "")
            self._topics[run_id] = topic, bool(topic and (self.db.get_topic_by_id(topic) or {}).get("sensitivity"))
        return self._topics[run_id]

    def problem(self, run_id: str, at: datetime) -> str:
        """Why this episode's gallery does not go to Facebook at `at`: "" when it can, UNCONFIRMED while that depends
        on a sensitive post of unknown outcome, "no" for any other reason."""
        from . import config
        day, (topic, sensitive) = _day(at), self._topic(run_id)
        if "facebook" not in post_schedule.carousel_platforms(day, self.feed) or day in [
                d for run, d in [*self.carousels, *self.taken.items()] if run != run_id] or feed_day_taken(
                self.db, day, exclude_id=self.own, at=at, grid=True):
            return "no"
        if not sensitive:
            return ""
        for run, other in [*self.carousels, *self.reels, *self.taken.items()]:
            if abs((day - other).days) <= config.SENSITIVE_TOPIC_GAP_DAYS and self._topic(run)[1] and (
                    self._topic(run)[0] != topic):
                return "no"
        why = self.db.topic_problem(topic, at, run_id=run_id, spacing_only=True, daily=True)
        return UNCONFIRMED if why == UNCONFIRMED else "no" if why else ""

    def first(self, run_id: str, until: datetime) -> tuple[datetime | None, bool]:
        """(the first carousel slot up to `until` it can take, None when there is none; whether an unconfirmed post is
        what keeps it from one)."""
        from . import cadence
        slots, unsure = cadence.carousel_slots(self.db), False
        for n in range((_day(until) - _day(self.now)).days + 1):
            for slot in slots(_day(self.now) + timedelta(days=n)):
                if self.now + post_schedule.LEAD <= slot <= until:
                    why = self.problem(run_id, slot)
                    if not why:
                        return slot, False
                    unsure = unsure or why == UNCONFIRMED
        return None, unsure


def not_now(db: Any, post: dict[str, Any], now: datetime) -> str:
    """Why a gallery whose slot has come does not go out at this moment, asked inside its claim, right before the
    upload: its day was planned before the pass, and a Reel's long upload, a pause or an approval may have
    changed it."""
    from .posting_view import SLOT_GRACE
    at = post_schedule._parse(post.get("due_at"))
    if at is None or now >= at + SLOT_GRACE:
        return "its slot has passed"
    why = Days(db, now, own=post["id"]).problem(post["run_id"], now)
    return "" if not why else why if why == UNCONFIRMED else "its day is no longer free"


# ------------------------------------------------------------------ whether it may go
def pictures(files: list[str]) -> dict[str, str]:
    """{name: SHA-256} of Facebook's own copies of these slides, in the order they are sent. Raises ValueError when one
    is missing: Instagram's slides are never sent in their place."""
    from .publisher import facebook_slides
    sent = facebook_slides(files) if files else []
    if not sent or any(Path(f).parent.name != "carousel_fb" or not Path(f).is_file() for f in sent):
        raise ValueError("Facebook's copies of its pictures are no longer on disk")
    return {Path(f).name: hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in sent}


class Told(str):
    """A refusal you are told of when it keeps an owed gallery from being booked (`arrange`)."""


def changed(files: list[str], own: dict[str, Any] | None) -> str:
    """Why its pictures are not those it was booked with; "" when they are. Read again just before the upload. A file
    that cannot be read now (another program has it open) raises OSError: that passes."""
    try:
        now = pictures(files)
    except ValueError as e:
        return str(e)
    if own is not None and list(((own.get("detail") or {}).get("pictures") or {}).items()) != list(now.items()):
        return "its pictures are no longer those it was booked with"
    return ""


def refusal(coordinator: Any, run_id: str, files: list[str], own: dict[str, Any] | None = None) -> str:
    """Why this gallery cannot go to Facebook, whatever its day; "" when nothing holds it. A database or a file that
    cannot be read now raises (PASSING): that is no answer."""
    from . import ai_label
    from .publisher import facebook_slides
    if out := on_facebook(coordinator.db, run_id, own) or changed(files, own):
        return out
    if broken := coordinator._binding_problem(run_id, require_approval=True, raising=True):
        return broken
    label = ai_label.assess_photos(facebook_slides(files))
    if label["facebook_hold"]:
        return Told("Facebook has no AI label for picture posts: " + "; ".join(label["facebook_reasons"][:3]))
    return Told(_repeats(coordinator, run_id))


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
def _add(db: Any, item: dict[str, Any], slot: datetime) -> int | None:
    """Its booking, or None when the episode has one: asked and written in one transaction. One that had expired for
    want of a day is booked again with its count of retries, and so with its key."""
    due, now = slot.astimezone(UTC).isoformat(), datetime.now(UTC).isoformat()
    detail = {"until": item["until"].astimezone(UTC).isoformat(), "pictures": pictures(item["files"])}
    if old := item.get("post"):
        kept = {k: v for k, v in (old.get("detail") or {}).items() if k not in (NO_DAY, "reason", "expired_at")}
        done = db.update_scheduled_post(old["id"], "pending", due_at=due, detail={**kept, **detail}, expect="expired")
        return old["id"] if done else None
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM scheduled_posts WHERE run_id = ? AND kind = ?",
                        (item["run_id"], KIND)).fetchone():
            return None
        return conn.execute(
            "INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, detail_json, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (item["run_id"], KIND, due, db.GALLERY_BOOKED, json.dumps(item["files"]), json.dumps(detail), now,
             now)).lastrowid


def _info(coordinator: Any, run_id: str, text: str) -> None:
    from main import _notice
    _notice(coordinator, text, section="info", key=f"gallery-booked:{run_id}", run=run_id, replace=True,
            actions=coordinator._episode_action(run_id))


def _hold_rows(coordinator: Any, run_id: str, pid: int) -> None:
    """The facts and photos it shows are Facebook's from now on, as a booked carousel's."""
    from . import content_ledger
    try:
        if plan := _plan(coordinator.db, run_id):
            content_ledger.record_booked(coordinator.db, plan, pid)
    except Exception as e:  # noqa: BLE001 - a record never stops a post
        coordinator._ledger_error(run_id, "carousel", e)


def _assign(days: Days, items: list[dict[str, Any]]) -> dict[str, tuple[datetime | None, bool]]:
    """{run: (its slot, whether an unconfirmed post keeps it from one)}: the one whose time runs out first gets the
    first day it can take. One whose slot is now keeps it."""
    out: dict[str, tuple[datetime | None, bool]] = {}
    for item in sorted(items, key=lambda x: (not x.get("due"), x["until"], x["run_id"])):
        slot, unsure = (item["at"], False) if item.get("due") else days.first(item["run_id"], item["until"])
        if slot:
            days.give(item["run_id"], slot)
        out[item["run_id"]] = slot, unsure
    return out


def arrange(coordinator: Any, now: datetime, quiet: str = "") -> set[int]:
    """Before a posting pass: every booked gallery has a day that is still free, every owed one gets a day, and one
    whose time is over expires. While all booked ones keep their days and none is owed, nothing moves; else all of
    them are planned together (`_assign`). Returns the bookings whose day is free, the only ones that may go out in
    this pass. `quiet`: the run whose carousel has just gone out: its own notice says the time."""
    from .posting_view import SLOT_GRACE, carousel_outlook
    db = coordinator.db
    booked = [p for p in db.list_scheduled_posts(("pending",)) if p["kind"] == KIND]
    skipped = coordinator.__dict__.setdefault("_galleries_refused", {})   # asked again at each start, not each pass

    def broken(run_id: str, e: Exception) -> None:
        """One episode's fault is said once, and the others go on."""
        log.error("The Facebook gallery of %s could not be planned.", run_id, exc_info=e)
        skipped[run_id] = f"it could not be planned ({type(e).__name__})"
        _refused(coordinator, run_id, skipped[run_id])
    new = [x for x in owed(db, now, broken) if x["run_id"] not in skipped and coordinator._may_post(x["run_id"])]
    booked = [p for p in booked if p["run_id"] not in skipped]
    if not booked and not new:
        return set()
    outlook = carousel_outlook(db, now, may_post=coordinator._may_post)
    days, items, keep = Days(db, now, outlook), [], True
    for post in booked:
        at = post_schedule._parse(post.get("due_at"))
        until = post_schedule._parse((post.get("detail") or {}).get("until")) or now
        try:
            fits = bool(at and now < at + SLOT_GRACE and at <= until and not days.problem(post["run_id"], at))
        except PASSING:
            raise
        except Exception as e:  # noqa: BLE001
            broken(post["run_id"], e)
            continue
        if fits and at:
            days.give(post["run_id"], at)
        keep = keep and fits
        items.append({"run_id": post["run_id"], "until": until, "at": at, "post": post,
                      "due": fits and at is not None and at < now + post_schedule.LEAD})
    if keep and not new:
        return {x["post"]["id"] for x in items}
    while True:   # an owed one that cannot go out at all leaves its day to the others
        plan, known = _assign(Days(db, now, outlook), items + new), len(new)
        for item in [x for x in new if plan[x["run_id"]][0]]:
            run_id = item["run_id"]
            try:
                why = refusal(coordinator, run_id, item["files"], item["post"])
            except PASSING as e:
                log.warning("The Facebook gallery of %s is not planned in this pass: %s", run_id, e)
                new.remove(item)
                continue
            except Exception as e:  # noqa: BLE001
                broken(run_id, e)
                new.remove(item)
                continue
            if why:
                skipped[run_id] = str(why)
                log.info("The Facebook gallery of %s is not booked: %s", run_id, why)
                new.remove(item)
                if isinstance(why, Told):
                    _refused(coordinator, run_id, str(why))
        if len(new) == known:
            break
    ready = set()
    for item in items:
        slot, unsure = plan[item["run_id"]]
        if slot and (slot == item["at"] or _move(coordinator, item, slot)):
            ready.add(item["post"]["id"])
        elif slot is None and not (unsure and now < item["until"]):   # unconfirmed: it stays as it is, and waits
            _expire(coordinator, item, now)
    for item in new:
        slot = plan[item["run_id"]][0]
        try:
            pid = _add(db, item, slot) if slot else None
        except (OSError, ValueError) as e:     # its pictures, read a moment ago: asked again at the next pass
            log.warning("The Facebook gallery of %s is not booked in this pass: %s", item["run_id"], e)
            continue
        if slot and pid:
            ready.add(pid)
            _hold_rows(coordinator, item["run_id"], pid)
            log.info("The Facebook gallery of %s is booked for %s (booking %s).", item["run_id"], slot, pid)
            if item["run_id"] != quiet:
                _say_when(coordinator, item["run_id"], slot)
    return ready


def _refused(coordinator: Any, run_id: str, why: str) -> None:
    """Says once, also across restarts, that Facebook gets no gallery of an episode, and why."""
    db = coordinator.db
    try:
        said = json.loads(db.get_setting(REFUSED) or "{}")
    except ValueError:
        said = {}
    if said.get(run_id) == why:
        return
    db.set_setting(REFUSED, json.dumps(dict([*((r, w) for r, w in said.items() if r != run_id), (run_id, why)][-50:])))
    _info(coordinator, run_id, f"🖼 <b>{html.escape(db.run_name(run_id))}</b>: Facebook gets no gallery: "
                               f"{html.escape(why.rstrip('.')[:300])}. Its carousel is on Instagram.")


def _say_when(coordinator: Any, run_id: str, slot: datetime) -> None:
    _info(coordinator, run_id, f"🖼 <b>{html.escape(coordinator.db.run_name(run_id))}</b>: its gallery goes to Facebook "
                               f"{html.escape(post_schedule.fmt(slot))}. It went to Instagram only, for its day.")


def _move(coordinator: Any, item: dict[str, Any], slot: datetime) -> bool:
    post = item["post"]
    if not coordinator.db.update_scheduled_post(post["id"], "pending", due_at=slot.astimezone(UTC).isoformat(),
                                                expect="pending", expect_due=post.get("due_at") or ""):
        return False
    log.info("The Facebook gallery of %s moved from %s to %s.", item["run_id"], post.get("due_at"), slot)
    _say_when(coordinator, item["run_id"], slot)   # in place of the notice that named the other time
    return True


def _expire(coordinator: Any, item: dict[str, Any], now: datetime) -> None:
    db, run_id, over = coordinator.db, item["run_id"], now >= item["until"]
    if not db.update_scheduled_post(item["post"]["id"], "expired", expect="pending", detail={
            **(item["post"].get("detail") or {}), NO_DAY: True, "expired_at": now.isoformat(),
            "reason": f"no free Facebook day within {LIMIT.days} days of its carousel"}):
        return
    why = (f"its {LIMIT.days} days are over" if over else
           f"it has no free day before {html.escape(post_schedule.fmt(item['until']))}")
    _info(coordinator, run_id, f"⌛ <b>{html.escape(db.run_name(run_id))}</b>: its gallery does not go to Facebook, "
                               f"{why}. Its carousel is on Instagram.")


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
    days = Days(db, now, own=post["id"])
    for other in db.list_scheduled_posts(("pending",)):
        if other["kind"] == KIND and (at := post_schedule._parse(other.get("due_at"))):
            days.give(other["run_id"], at)
    return days.first(post["run_id"], now + LIMIT)[0]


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
