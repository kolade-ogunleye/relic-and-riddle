"""
src/post_schedule.py
====================
When each kind of post goes out (POST_TIMEZONE, US Eastern by default).

  Reels      one a day, alternating between REEL_POST_TIMES (12:00 / 19:00); or two, one at each (src/cadence.py)
  Carousels  CAROUSEL_DAYS (Tue-Thu) at the other Reel time, so two feed posts never land together; with two Reels a
             day two of them, half-way between the Reels (carousel_pair); to Instagram and, on
             FACEBOOK_CAROUSEL_DAYS (unset, or without Facebook text posts and photo cards: every carousel day),
             Facebook (carousel_platforms); one that went to Instagram alone gets its Facebook post on a later free
             day (src/fb_gallery.py)
  TikTok     TIKTOK_OFFSET_MINUTES after that day's Reel (its cross-post, QF-152), on the Reel's day

All times are timezone-aware; the database stores them in UTC.
"""

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, Optional, Tuple
from zoneinfo import ZoneInfo

from . import config

log = logging.getLogger(__name__)
LEAD = timedelta(minutes=10)  # don't book a slot that starts within minutes of approval
WEEKDAYS = config.WEEKDAYS
CAROUSEL_PLATFORMS = ("instagram", "facebook")   # each gets its own carousel request (publisher.publish_photos)


def tz() -> ZoneInfo:
    return ZoneInfo(config.POST_TIMEZONE)


def _times() -> list:
    return [time(*(int(x) for x in t.split(":"))) for t in config.REEL_POST_TIMES]


def reel_time(day: date) -> datetime:
    times = _times()
    return datetime.combine(day, times[day.toordinal() % len(times)], tz())


# rc92 (src/cadence.py): with two Reels a day, a set of taken days holds this mark and the moments taken, no days.
TWO_A_DAY = "two a day"
APART = timedelta(hours=2)   # two Reels of one day are at least this far apart: closer REEL_POST_TIMES hold one a day


def day_slots(day: date) -> list[datetime]:
    """The Reel slots of a day that may hold two: the first and the last of REEL_POST_TIMES."""
    first, last = (datetime.combine(day, t, tz()) for t in (min(_times()), max(_times())))
    return [first, last] if last - first >= APART else [reel_time(day)]


def free_slot(day: date, now: datetime, taken: Iterable[Any]) -> datetime | None:
    """The Reel slot `day` still offers: its one slot (reel_time), or with two a day (TWO_A_DAY in `taken`) the
    earlier one no Reel holds. None when it is taken or no longer ahead."""
    taken = set(taken)
    held = [t for t in taken if isinstance(t, datetime)]
    return next((slot for slot in (day_slots(day) if TWO_A_DAY in taken else [reel_time(day)])
                 if day not in taken and slot >= now + LEAD and all(abs(slot - t) >= APART for t in held)), None)


def next_reel_slot(now: datetime, taken_days: Iterable[Any] = ()) -> datetime:
    """The first free Reel slot (free_slot) from today on."""
    day = now.astimezone(tz()).date()
    while True:
        slot = free_slot(day, now, taken_days)
        if slot:
            return slot
        day += timedelta(days=1)


# ------------------------------------------------------------------ until when a review can be decided
REVIEW_LEAD = timedelta(minutes=30)      # an approval on the last minute still makes the slot, its Undo time included
# a review that comes later than this before the day's last slot is for tomorrow
REVIEW_SAME_DAY = timedelta(hours=4)
REVIEW_LEAST = timedelta(hours=3)        # never less to decide in


def review_closes(now: datetime) -> datetime:
    """When a review that arrives now closes (operator, 2026-12-25): half an hour before the day's last Reel slot,
    or, when
    it comes within four hours of that, before the next day's first; never in less than three hours. The slots are
    those of
    the settings, in the audience's zone, whether a day holds one Reel or two and whatever is booked at a time of its
    own.
    An open review never holds up a daily run: its worker hands the wait over (main.review_hand_off_at)."""
    day = now.astimezone(tz()).date()
    slots = [day_slots(day)[-1], *(slot for n in (1, 2) for slot in day_slots(day + timedelta(days=n)))]
    if now > slots[0] - REVIEW_SAME_DAY:
        slots.pop(0)
    return next(slot - REVIEW_LEAD for slot in slots if slot - REVIEW_LEAD - now >= REVIEW_LEAST)


def review_seconds(now: datetime) -> int:
    """The same as seconds from now."""
    return int((review_closes(now) - now).total_seconds())


def tiktok_time(reel_slot: datetime) -> datetime:
    """The TikTok cross-post's slot: TIKTOK_OFFSET_MINUTES after its Reel (config keeps it on the Reel's day)."""
    return reel_slot + timedelta(minutes=config.TIKTOK_OFFSET_MINUTES)


# The companions timed from their Reel's slot (moved with it, re-timed when it posts early): {kind: its time}
TIMED_FOLLOWERS = {"tiktok": tiktok_time}


def follower_time(kind: str, reel_slot: datetime) -> datetime:
    return TIMED_FOLLOWERS[kind](reel_slot)


def carousel_time(day: date) -> Optional[datetime]:
    if WEEKDAYS[day.weekday()] not in config.CAROUSEL_DAYS:
        return None
    times = _times()
    return datetime.combine(day, times[(day.toordinal() + 1) % len(times)], tz())


def carousel_pair(day: date) -> list[datetime]:
    """The two carousel slots of a carousel day whose two Reel times hold a Reel each: half the time between the Reels
    before each of them (12:00 and 19:00: 08:30 and 15:30), so a carousel is never beside a Reel."""
    if WEEKDAYS[day.weekday()] not in config.CAROUSEL_DAYS:
        return []
    slots = day_slots(day)
    half = (slots[-1] - slots[0]) / 2
    return [s for s in (slot - half for slot in slots) if s.date() == day] if half else [carousel_time(day)]


class InstagramSlot(datetime):
    """A carousel slot of a day whose Facebook grid an earlier carousel is: it goes to Instagram alone."""


class FacebookSlot(datetime):
    """A planned carousel slot whose carousel goes to Facebook as well: the plan's own answer, kept with the slot, so
    every reader of one plan says the same (posting_view.carousel_outlook)."""


def with_reach(slot: datetime, feed: bool) -> datetime:
    """`slot` with the platforms its carousel goes to. `feed`: feed_posts_on, read once for the whole plan."""
    if isinstance(slot, InstagramSlot):
        return slot
    reach = carousel_platforms(slot, feed)
    kind = FacebookSlot if "facebook" in reach else InstagramSlot if reach else None
    return kind.combine(slot.date(), slot.timetz()) if kind else slot


def second_of_day(slot: datetime, mark: str | None, planned: Iterable[datetime]) -> datetime:
    """`slot`, as an InstagramSlot when an earlier carousel took a slot of its day (`mark`: carousel_mark) or is
    planned (`planned`) in one: Facebook takes one non-Reel feed post a day, the first carousel's, whatever its slot."""
    day = slot.date()
    if any(s.date() == day and s < slot for s in planned) or (
            mark and mark.startswith(f"{day} ") and mark < carousel_mark(slot)):
        return InstagramSlot.combine(day, slot.timetz())
    return slot


def carousel_mark(slot: datetime) -> str:
    """What the setting carousel_posted_on holds once a carousel took `slot`: its day, or, of two, its time too."""
    return slot.date().isoformat() if slot == carousel_time(slot.date()) else slot.strftime("%Y-%m-%d %H:%M")


def carousel_taken(mark: str | None, slot: datetime) -> bool:
    """Whether `mark` (carousel_mark) says that this slot, or a later one of its day, was taken."""
    day = slot.date().isoformat()
    return mark == day or bool(mark and mark.startswith(day + " ") and mark >= carousel_mark(slot))


def feed_posts_on(db: Any = None) -> bool:
    """Whether Facebook text posts or photo cards are on: the one read of it for the carousels' days
    (carousel_platforms) and the galleries (src/fb_gallery.py). `db`: where the choice is kept."""
    from . import feed_switch
    return any(feed_switch.on(db, kind) for kind in feed_switch.KINDS)


def carousel_platforms(day: date | str, feed: bool | None = None) -> tuple[str, ...]:
    """The platforms a carousel posted on `day` goes to: the one answer for the slot loop (read at the slot), every
    screen, receipt and notice before it, and the Facebook text posts and photo cards, which keep off the days a
    carousel goes to Facebook. `day`: a date, a moment (its day in POST_TIMEZONE) or a weekday's name ("tue").
    () on a day that is not in CAROUSEL_DAYS; Instagram alone on a carousel day that is not in
    FACEBOOK_CAROUSEL_DAYS; both on the others, and on every carousel day while that setting is unset, or while neither
    Facebook text posts nor photo cards are on (it keeps days free for them alone: rc99). `feed`: whether they are
    (feed_posts_on), read once by a caller that asks about several days; a planned slot carries its answer. Read from
    the settings each time: a booking keeps no platform of its own, so a change of the setting (a restart) applies
    to every carousel still waiting, and nothing is booked again or moved. A day's second carousel (second_of_day)
    goes to Instagram alone."""
    if isinstance(day, InstagramSlot):
        return ("instagram",)
    if isinstance(day, FacebookSlot):
        return CAROUSEL_PLATFORMS
    if isinstance(day, datetime):
        day = day.astimezone(tz()).date()
    name = day if isinstance(day, str) else WEEKDAYS[day.weekday()]
    if name not in config.CAROUSEL_DAYS:
        return ()
    feed = feed_posts_on() if feed is None else feed
    facebook = config.FACEBOOK_CAROUSEL_DAYS if feed else None
    if facebook is None or name in facebook:
        return CAROUSEL_PLATFORMS
    return tuple(p for p in CAROUSEL_PLATFORMS if p != "facebook")


def log_carousel_days() -> None:
    """Says what the reading of FACEBOOK_CAROUSEL_DAYS set aside and why (config.facebook_carousel_days_note), once
    per start: the daemon calls it after logging is set up, beside local_time.log_zone, so the line is in
    pipeline.log. Nothing while the setting is unset or was read whole."""
    if config.facebook_carousel_days_note:
        log.warning(config.facebook_carousel_days_note)


def next_carousel_slot(now: datetime) -> datetime:
    day = now.astimezone(tz()).date()
    for _ in range(14):
        slot = carousel_time(day)
        if slot and slot >= now:
            return slot
        day += timedelta(days=1)
    raise ValueError("CAROUSEL_DAYS has no valid weekday")


# ------------------------------------------------------------ carousel window
# One rule for the three places that need it: the daemon posting a carousel (main._post_carousel_if_due), the
# Posting and Slots screens predicting its slot (posting_view.carousel_plan) and the confirmation sent when a run is
# booked (main._book_followers, main.post_now). A carousel may take a carousel slot from CAROUSEL_GAP_HOURS after
# its Reel until its deadline: CAROUSEL_MAX_AGE_DAYS after the Reel, or its first carousel slot CAROUSEL_GAP_HOURS
# after the Reel when that is later. Both count from when the Reel posted, or from its slot while it hasn't posted
# (operator, 2026-11-03: counted from the booking, a run approved Mon-Tue afternoon had a carousel that could never
# post; and every carousel gets its slot, a Reel posted off-slot too, though Thu 12:00 to Tue 19:00 is 5 d 7 h).

def carousel_gap() -> timedelta:
    return timedelta(hours=config.CAROUSEL_GAP_HOURS)


def carousel_max_age() -> timedelta:
    return timedelta(days=config.CAROUSEL_MAX_AGE_DAYS)


# Room around a time for the day and slot arithmetic done on it (a week's slots, a carousel's window).
_PLACEABLE = timedelta(days=400)


def booking_time(value: object) -> Optional[datetime]:
    """A stored booking time (an ISO string; one without an offset is UTC): None when none is stored, ValueError when
    one is stored but cannot be read or placed in the schedule's days (the one parser for bookings: Posting, Slots,
    Status, the release gate's forecast, the booked days; TG-G4 review S3). A caller tells an unknown time from a
    usable one by the exception."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"booking time {value!r} is not a time")
    moment = datetime.fromisoformat(value)
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    try:
        (moment - _PLACEABLE).astimezone(tz())
        (moment + _PLACEABLE).astimezone(tz())
    except OverflowError as exc:
        raise ValueError(f"booking time {value} is outside the schedule's days") from exc
    return moment


UNREADABLE_BOOKING = ("This Reel's booked time is unreadable, so it is held: fix it on Posting with Change time "
                      "or Cancel booking")


class UnreadableBooking(ValueError):
    """A booking held because its time cannot be read; its message is said to the operator as it is."""


def unreadable_reels(posts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The booked Reels among `posts` whose time is missing, unreadable or outside the schedule's days."""
    out = []
    for p in posts:
        if p.get("kind") == "reel":
            try:
                if booking_time(p.get("due_at")) is not None:
                    continue
            except ValueError:
                pass
            out.append(p)
    return out


def unreadable_note(posts: Iterable[dict[str, Any]]) -> str:
    """The card's note (never a hold) beside a booking made while other Reels' times are unreadable (Q3)."""
    count = len(unreadable_reels(posts))
    if not count:
        return ""
    return (f"{count} booked Reel{' has' if count == 1 else 's have'} an unreadable time and "
            f"{'is' if count == 1 else 'are'} held: fix {'it' if count == 1 else 'them'} on Posting")


OWN_TIME = "own_time"   # a booking's detail: the time the operator chose for it (src/own_time.py)
FOLLOW = timedelta(minutes=30)   # a carousel at an own time goes out at least this long after its Reel
AGAINST_RULE = "against_clear_day"   # beside it: chosen although a sensitive topic is too close (a carousel's alone)


def own_at(post: dict[str, Any]) -> datetime | None:
    """The operator's own time of this booking while it still is its time: whatever moves the booking later changes
    due_at alone, and it is an ordinary booking again."""
    due = post.get("due_at")
    return _parse(due) if due and (post.get("detail") or {}).get(OWN_TIME) == due else None


def own_slot(post: dict[str, Any], reel_at: datetime, posted: bool, now: datetime,
             grace: timedelta) -> datetime | None:
    """When a carousel at its own time goes out: then, or FOLLOW after a late Reel. None once that is more than
    `grace` after its time, or has passed by as much: the carousel plan gives it a slot again."""
    at = own_at(post)
    if not at:
        return None
    slot = max(at, (reel_at if posted else max(reel_at, now)) + FOLLOW)
    return slot if slot <= at + grace and now < slot + grace else None


def booked_reel_days(posts: Iterable[dict[str, Any]]) -> set:
    """The audience's days of the booked Reels among `posts` whose time can be read. A Reel whose time cannot be read
    holds no day: it never posts while unreadable (main._post_one_due holds it), and each way back (Change time,
    Cancel) places it against these days, so other Reels book normally beside it (TG-G4 integration Q3; the lander's
    ruling replacing S1-5's hold on every booking). unreadable_reels names them. A Reel at the operator's own time is
    extra: it holds its day only when it is within APART of the day's slot."""
    days = set()
    for p in posts:
        if p.get("kind") != "reel":
            continue
        try:
            moment = booking_time(p.get("due_at"))
        except ValueError:
            continue
        if moment is not None:
            day = moment.astimezone(tz()).date()
            if own_at(p) is None or abs(moment - reel_time(day)) < APART:
                days.add(day)
    return days


def _parse(iso: object) -> Optional[datetime]:
    """booking_time, with an unreadable time read as none (where a fallback follows)."""
    try:
        return booking_time(iso)
    except ValueError:
        return None


def carousel_reel(db, post: Dict[str, Any]) -> Tuple[str, datetime]:
    """What a waiting carousel's window counts from, and where its Reel stands:
      ("posted", when it posted)   its Reel booking is published (or the run was posted without a Reel booking:
                                   Post for real, a retry, the CLI; then the carousel's own booking time)
      ("booked", its slot)         its Reel is booked and hasn't posted: the carousel's slot is a forecast
      ("waiting", its slot)        its Reel's booking failed, is unsure or was cancelled: the carousel waits for
                                   a Reel that posts and expires at the deadline counted from that Reel's slot."""
    reels = [p for p in db.list_scheduled_posts(("published", "pending", "unknown", "failed", "cancelled"),
                                                run_id=post["run_id"]) if p["kind"] == "reel"]
    published = [p for p in reels if p["status"] == "published"]
    if published:
        reel = max(published, key=lambda p: p["id"])
        return "posted", (_parse((reel.get("detail") or {}).get("posted_at")) or _parse(reel.get("updated_at"))
                          or _parse(reel.get("due_at")) or _parse(post.get("created_at")) or datetime.now(timezone.utc))
    created = _parse(post.get("created_at")) or datetime.now(timezone.utc)
    pending = [p for p in reels if p["status"] == "pending" and _parse(p.get("due_at"))]
    if pending:
        return "booked", _parse(max(pending, key=lambda p: p["id"])["due_at"])
    if reels:  # its Reel never posted (yet): its last slot, or the carousel's booking when it had none
        slots = [x for x in (_parse(p.get("due_at")) for p in reels) if x]
        return "waiting", max(slots) if slots else created
    run = db.get_run(post["run_id"]) or {}
    return ("posted" if run.get("status") == "published" else "waiting"), created


def carousel_deadline(reel_at: datetime) -> datetime:
    """The last moment a carousel whose Reel is out at reel_at may post: CAROUSEL_MAX_AGE_DAYS after the Reel, or
    its first carousel slot CAROUSEL_GAP_HOURS after the Reel when that is later, so it always has one."""
    try:
        first = next_carousel_slot(reel_at + carousel_gap())
    except ValueError:  # CAROUSEL_DAYS names no weekday: no carousel slot at all
        return reel_at + carousel_max_age()
    return max(reel_at + carousel_max_age(), first)


def carousel_may_take(slot: datetime, reel_at: datetime) -> bool:
    """Whether a carousel whose Reel is (or will be) out at reel_at may post in this carousel slot."""
    return reel_at + carousel_gap() <= slot <= carousel_deadline(reel_at)


def carousel_expired(slot: datetime, reel_at: datetime) -> bool:
    """Too old for this slot (and so for every later one)."""
    return slot > carousel_deadline(reel_at)


def first_carousel_slot(reel_at: datetime, now: Optional[datetime] = None,
                        slots: Any = lambda day: [carousel_time(day)]) -> Optional[datetime]:
    """The first carousel slot not before now that a carousel whose Reel is out at reel_at may take, or None when
    its deadline has passed (only when booked late: a carousel booked again days after the Reel). `slots`: a day's
    carousel slots (cadence.carousel_slots)."""
    now = now or datetime.now(timezone.utc)
    start = max(now, reel_at + carousel_gap())
    day, last = start.astimezone(tz()).date(), carousel_deadline(reel_at).astimezone(tz()).date()
    while day <= last:
        for slot in slots(day):
            if slot and slot >= now and carousel_may_take(slot, reel_at):
                return slot
        day += timedelta(days=1)
    return None


def last_carousel_slot(reel_at: datetime, slots: Any = lambda day: [carousel_time(day)]) -> datetime | None:
    """The last carousel slot a carousel whose Reel is out at reel_at may take, or None when it has none."""
    day, first = carousel_deadline(reel_at).astimezone(tz()).date(), reel_at.astimezone(tz()).date()
    while day >= first:
        for slot in reversed(list(slots(day))):
            if slot and carousel_may_take(slot, reel_at):
                return slot
        day -= timedelta(days=1)
    return None


def fmt(when: datetime) -> str:
    """A slot as the operator reads it: their own time first, the audience's zone in brackets when the two
    differ ("Tue 27 Oct 17:00 MDT (19:00 EDT audience)"). The chat showed the audience time first and the
    operator's in brackets, which read as two different appointments (operator, 2026-10-24)."""
    from .local_time import local, strftime   # "%Z": the zone label (TIMEZONE_LABEL in the operator's zone)
    audience = when.astimezone(tz())
    if config.TIMEZONE == config.POST_TIMEZONE:
        return strftime(audience, "%a %d %b %H:%M %Z")
    mine = local(when)
    theirs = strftime(audience, "%a %H:%M %Z" if audience.date() != mine.date() else "%H:%M %Z")
    return f"{strftime(mine, '%a %d %b %H:%M %Z')} ({theirs} audience)"


def fmt_ahead(when: datetime, now: Optional[datetime] = None) -> str:
    """fmt() plus how far away it is ("· in 2 d 21 h", "· in 40 min", "· 3 h ago"), for the panels."""
    now = now or datetime.now(timezone.utc)
    seconds = (when - now).total_seconds()
    past, seconds = seconds < 0, abs(seconds)
    days, rem = divmod(int(seconds), 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        span = f"{days} d {hours} h"
    elif hours:
        span = f"{hours} h {minutes:02d} min"
    else:
        span = f"{minutes} min"
    return f"{fmt(when)} · {span + ' ago' if past else 'in ' + span}"
