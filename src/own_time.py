"""
src/own_time.py
===============
A post at the operator's own day and time, beside the automatic plan (rc93): 🕐 Change time on an episode's Posting
page: Instantly, the next four free times of the posting plan, or typed words. A time is said back with what it changes
for every other post, and booked only on a one-use Yes.

The rules:
  An own time is a booking whose detail holds "own_time" equal to its due_at (post_schedule.own_at). Whatever else
  moves the booking changes due_at alone, so it is an ordinary booking again.
  A Reel at an own time is extra: it holds no Reel slot unless it is within post_schedule.APART of one
  (post_schedule.booked_reel_days; with two a day every slot is held by distance, cadence.taken).
  A carousel at an own time keeps out of the carousel plan's slots and marks none as taken
  (posting_view.carousel_outlook, main._post_carousel_if_due). It follows a late Reel after post_schedule.FOLLOW. When
  its Reel is hours late, the bot was off, or a sensitive topic is too close, the plan gives it a slot again, with
  nothing to write; moved_by_itself says so.
  A carousel may be booked without the free day between sensitive topics, said as such; a Reel may not (the database
  refuses it). A carousel's Instantly is the time now: the next pass of the posting loop posts it.
  It posts through the same loop, claims and checks as every other booking.
  What a time does to others is the carousel plan asked twice, as it is and as it would be (what_if): no second planner.
"""
from __future__ import annotations

import contextlib
import copy
import html
import json
import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import config, post_schedule
from .local_time import local, strftime, zone
from .post_schedule import AGAINST_RULE, APART, FOLLOW, LEAD, OWN_TIME, own_at

FARTHEST = timedelta(days=60)
CHOICES = 4                         # times offered on a page
STAR_REACH = 1.1                    # from this many times the reach on, a star's line names it
NOW = "now"                         # a button's time: a carousel's Instantly
WAIT = "posttime"                   # the bot's one typed input (awaiting_reply) while the page is open
WAIT_SECONDS = 600
CONSENT = "own-time-consent"
UNDO = "own-time-undo:"             # setting per booking: its rows before and after the last change
SEEN = "carousel-slots-seen"        # {carousel booking: its planned slot}, so a later change is said
CHANGED = "That post changed meanwhile. It is shown as it is now. Nothing was changed."
STANDS = {   # why a post's time can no longer be changed, by its booking's status
    "blocked": ("The checks hold this Reel, so a new time would not help. Make a new version, or tap ⏭ Book again once "
                "the cause is put right."),
    "posting": "It is going out now.", "published": "It has gone out.", "cancelled": "That booking was cancelled.",
    "unknown": "It may have gone out; no answer came. Check the platforms first.", "failed": "It did not go out.",
    "expired": "It ran out of time and did not go out."}
TAKEN = "That time was taken meanwhile by another Reel. Choose another one. Nothing was changed."
EXAMPLES = "“tomorrow 15:30”, “Sat 9 am”, “26 Dec 18:00” or “in 1 hour”"
UNCLEAR = f"I can't read that as a day and time. Type it like {EXAMPLES}. Nothing was changed."

Rows = list[list[dict[str, str]]]


# ------------------------------------------------------------------ reading a time
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\s*([ap]\.?m\b\.?)?|\b(\d{1,2})\s*([ap]\.?m\b\.?)|\b(noon|midnight)\b")
_IN = re.compile(r"in (an?|\d{1,3}) (minute|min|hour|hr|h|day)s?")


def waits_for(kind: str) -> str:
    """The typed input that waits, as the operator knows it: this page, or the command they sent."""
    from .slide_fix import WAIT as SLIDES
    return {WAIT: "Own time", SLIDES: "Correct the slides"}.get(kind, f"/{kind}")


def _named(word: str, names: tuple[str, ...]) -> int | None:
    """Which name `word` is, or begins with three letters or more ("sat", "tues", "sept")."""
    return next((n for n, name in enumerate(names) if len(word) >= 3 and name.startswith(word)), None)


def read(words: str, now: datetime) -> datetime:
    """The moment the operator's words name, in their zone. ValueError, in words for them, when they are not clear:
    every word must be understood. A day's midnight is the one that ends it."""
    text = re.sub(r"\s*\b(abt|alberta time)$", "", " ".join(words.lower().replace(",", " ").split()))
    here = now.astimezone(zone())
    if ahead := _IN.fullmatch(text):
        n = 1 if ahead[1].startswith("a") else int(ahead[1])
        unit = {"m": "minutes", "h": "hours", "d": "days"}[ahead[2][0]]
        return (now + timedelta(**{unit: n})).astimezone(zone()).replace(second=0, microsecond=0)
    clocks = list(_CLOCK.finditer(text))
    if len(clocks) != 1:
        raise ValueError(UNCLEAR)
    found = clocks[0]
    hour, minute = (12, 0) if found[6] else (int(found[1] or found[4]), int(found[2] or 0))
    if half := (found[3] or found[5] or "")[:1]:
        if not 1 <= hour <= 12:
            raise ValueError(UNCLEAR)
        hour = hour % 12 + (12 if half == "p" else 0)
    if hour > 23 or minute > 59:
        raise ValueError(UNCLEAR)
    ends = timedelta(days=int(found[6] == "midnight"))
    if ends:
        hour = 0
    rest = [w for w in (text[:found.start()] + " " + text[found.end():]).split() if w not in ("at", "on", "of")]

    def at(day: date) -> datetime:
        day += ends
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone())
    return at(_day(rest, here, at))


def _day(rest: list[str], here: datetime, at: Callable[[date], datetime]) -> date:
    today = here.date()
    if rest in ([], ["today"]):
        return today
    if rest == ["tomorrow"]:
        return today + timedelta(days=1)
    try:
        if len(rest) == 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", rest[0]):
            return date.fromisoformat(rest[0])
        weekday = _named(rest[0], _DAYS)
        if weekday is not None and len(rest) == 1:
            day = today + timedelta(days=(weekday - today.weekday()) % 7)
            return day if at(day) > here else day + timedelta(days=7)
        parts = rest[1:] if weekday is not None else list(rest)
        year = int(parts.pop()) if len(parts) == 3 and re.fullmatch(r"\d{4}", parts[-1]) else None
        number, name = parts if parts[0][0].isdigit() else reversed(parts)
        month, numbered = _named(name, _MONTHS), re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", number)
        if month is None or not numbered:
            raise ValueError
        day = date(year or today.year, month + 1, int(numbered[1]))
        if year is None and (today - day).days > 180:   # "2 Jan", typed in December
            day = day.replace(year=today.year + 1)
    except (ValueError, IndexError) as exc:
        raise ValueError(UNCLEAR) from exc
    if weekday is not None and day.weekday() != weekday:
        raise ValueError(f"{day.day} {day:%B} is a {day:%A}, not a {_DAYS[weekday].capitalize()}. Nothing was changed.")
    return day


def _said(at: datetime) -> str:
    here = local(at)
    night = f" (the night after {here - timedelta(days=1):%A})" if not (here.hour or here.minute) else ""
    return strftime(here, "%A %d %B, %H:%M %Z") + night


def _short(at: datetime, now: datetime) -> str:
    """"today 11:00", "Mon 28 Dec 18:00": in the operator's zone, for a line that names several times."""
    here = local(at)
    return f"today {here:%H:%M}" if here.date() == local(now).date() else f"{here:%a %d %b %H:%M}"


# ------------------------------------------------------------------ what a booking does to the others
@contextlib.contextmanager
def what_if(db: Any, change: Callable[[Any], Any]) -> Iterator[Any]:
    """`db` as it would read after `change(connection)` to its bookings. The change is made on this connection's own
    copy of the table (a temporary table hides the real one), so nothing is written and nothing waits."""
    with db._conn() as conn:
        conn.execute("CREATE TEMP TABLE scheduled_posts AS SELECT * FROM main.scheduled_posts")
        change(conn)
        then = copy.copy(db)
        then._conn = lambda: contextlib.nullcontext(conn)
        yield then


def _plans(db: Any, run_id: str, change: Callable[[Any], Any], now: datetime) -> tuple[dict[str, Any], dict[str, Any]]:
    """The carousel plan as it is, and as `change` would make it."""
    from .posting_view import _skipped, carousel_outlook

    def allowed(run: str) -> bool:
        return run == run_id or not _skipped(db, run)
    before = carousel_outlook(db, now, may_post=allowed)
    with what_if(db, change) as then:
        return before, carousel_outlook(then, now, may_post=allowed)


def _others(db: Any, run_id: str, before: dict[str, Any], after: dict[str, Any], now: datetime) -> str:
    """One plain line: which waiting carousels of other episodes take another slot, lose their last one, or lose (or get
    back) their Facebook post."""
    from .posting_view import INSTAGRAM_ONLY, carousel_reach
    said = []
    for post in db.list_scheduled_posts(("waiting",)):
        was, then = before["plan"].get(post["id"]), after["plan"].get(post["id"])
        alone, before_alone = bool(carousel_reach(db, slot=then)), bool(carousel_reach(db, slot=was))
        if post["run_id"] == run_id or (was == then and alone == before_alone):
            continue
        name = f"{db.run_name(post['run_id'])} carousel"
        if then is None and (after["waits"].get(post["id"]) or {}).get("unconfirmed"):
            said.append(f"{name} waits until the other sensitive post is confirmed")
        elif then is None:
            said.append(f"{name} would lose its last slot, {_short(was, now)}")
        elif was is None:
            said.append(f"{name} gets a slot, {_short(then, now)}")
        elif was == then:
            said.append(f"{name} keeps {_short(then, now)} but " + (
                f"goes to {INSTAGRAM_ONLY}: that day's Facebook picture post is another" if alone else
                "goes to Facebook too"))
        else:
            said.append(f"{name} moves from {_short(was, now)} to {_short(then, now)}"
                        + (f" ({INSTAGRAM_ONLY})" if alone and not before_alone else ""))
    return "; ".join(said) + "." if said else ""


def _booking_of(run: dict[str, Any], at: datetime) -> Callable[[Any], Any]:
    """The bookings an approval of the run makes with its Reel at `at`, for what_if."""
    from . import carousel_lazy
    folder = Path(run["master_video_path"]).parent
    posts: list[tuple[str, str | None, str]] = [("reel", at.astimezone(UTC).isoformat(), "pending")]
    if carousel_lazy.planned(folder) or carousel_lazy.drawn(folder):
        posts.append(("carousel", None, "waiting"))

    def change(conn: Any) -> None:
        for kind, due, status in posts:
            conn.execute("INSERT INTO scheduled_posts (id, run_id, kind, due_at, status, files_json, created_at) "
                         "SELECT COALESCE(MAX(id), 0) + 1, ?, ?, ?, ?, '[]', ? FROM scheduled_posts",
                         (run["run_id"], kind, due, status, datetime.now(UTC).isoformat()))
    return change


def queue_spacing(db: Any, topic_id: str, now: datetime | None = None) -> str:
    """Show a sensitive Reel's effect before rendering. Only its Reel is known at this point.
    The review forecasts again with the actual assets, carousel and latest calendar."""
    from .publishable import schedule
    from .topic_policy import sensitivity_note
    if not config.POST_SCHEDULING or not sensitivity_note(db.get_topic_by_id(topic_id) or {}):
        return ""
    now = now or datetime.now(UTC)
    ref = "queue-spacing-preview"
    unavailable = "The effect on other carousels could not be checked. Check Posting before starting."
    if db.get_run(ref):
        return unavailable
    planned = schedule(db, now, posting="slot", topic_id=topic_id)
    if planned.get("scheduling_hold"):
        return str(planned["scheduling_hold"])
    if not planned["slot"]:
        return unavailable
    slot = datetime.fromisoformat(planned["slot"])

    def preview(conn: Any) -> None:
        # Only this connection sees the added run and booking. Keep the full runs table on disk.
        # The regular spacing query joins scheduled_posts to runs and topics on these two IDs.
        conn.execute("CREATE TEMP TABLE preview_run AS SELECT * FROM main.runs WHERE 0")
        conn.execute("INSERT INTO temp.preview_run(run_id, topic_id, status) VALUES (?, ?, 'scheduled')",
                     (ref, topic_id))
        conn.execute("CREATE TEMP VIEW runs AS SELECT * FROM main.runs UNION ALL SELECT * FROM temp.preview_run")
        conn.execute("INSERT INTO temp.scheduled_posts (id, run_id, kind, due_at, status, files_json, created_at) "
                     "SELECT COALESCE(MAX(id), 0) + 1, ?, 'reel', ?, 'pending', '[]', ? FROM temp.scheduled_posts",
                     (ref, slot.astimezone(UTC).isoformat(), now.isoformat()))

    effect = _others(db, ref, *_plans(db, ref, preview, now), now)
    return f"If approved for {_short(slot, now)}, this Reel could change the plan. {effect}" if effect else ""


def approve_effect(db: Any, run_id: str, now: datetime | None = None) -> str:
    """For the review page: one plain line (not HTML) saying what Approve would do to other episodes' carousels
    ("Gol Gumbaz carousel moves from today 11:00 to Mon 28 Dec 18:00."), or "". It holds nothing: you decide."""
    from .publishable import is_documentary, schedule
    now, run = now or datetime.now(UTC), db.get_run(run_id) or {}
    if not run.get("master_video_path") or run.get("content_format") == "deep_dive" \
            or is_documentary(run.get("script_payload") or {}):
        return ""
    slot = schedule(db, now, posting="slot", topic_id=run["topic_id"], run_id=run_id)["slot"]
    if not slot:
        return ""
    return _others(db, run_id, *_plans(db, run_id, _booking_of(run, datetime.fromisoformat(slot)), now), now)


def moved_by_itself(db: Any, now: datetime, may_post: Callable[[str], bool]) -> list[tuple[dict[str, Any], str]]:
    """Each waiting carousel whose Reel is out and whose planned slot is another one than at the last look, and each
    one that lost its own time, with the line that says so. One left without a slot is not in it: its own notice rings
    (main._watch_carousel_spacing)."""
    from .posting_view import carousel_outlook
    seen = json.loads(db.get_setting(SEEN) or "{}")
    waiting = [p for p in db.list_scheduled_posts(("waiting",)) if p["kind"] == "carousel"]
    if not waiting and not seen:
        return []
    outlook, kept, said = carousel_outlook(db, now, may_post=may_post), {}, []
    for post in waiting:
        key, slot, chosen = str(post["id"]), outlook["plan"].get(post["id"]), own_at(post)
        own = chosen.astimezone(UTC).isoformat() if chosen else None
        if own and post["id"] in outlook["own"]:
            kept[key] = own
            continue
        last = seen.get(key) or own
        lost = own is not None and last == own
        if slot is None:
            if last and (lost or (outlook["waits"].get(post["id"]) or {}).get("unconfirmed")):
                kept[key] = last   # said once it has a slot, or the other post is known
            continue
        state, reel_at = post_schedule.carousel_reel(db, post)
        if state != "posted" and not own:
            continue
        kept[key] = slot.astimezone(UTC).isoformat()
        was = datetime.fromisoformat(last or kept[key])
        if was != slot and (state == "posted" or lost):
            why = next((reason for at, reason in outlook["refused"].get(post["id"], ())
                        if at.date() == was.astimezone(at.tzinfo).date()), "")
            if lost and not why:
                why = "its Reel was not out in time" if state != "posted" or reel_at + FOLLOW > was else (
                    "it could not post then")
            said.append((post, f"{db.run_name(post['run_id'])} carousel moved from {_short(was, now)} to "
                               f"{_short(slot, now)}" + (f": {why}" if why else "")))
    if kept != seen:
        db.set_setting(SEEN, json.dumps(kept))
    return said


def _told(db: Any, now: datetime, change: Callable[[], Any]) -> Any:
    """Makes the operator's own change; the slots it gives carousels were said before the Yes, so they are no news."""
    from .posting_view import carousel_outlook
    before, done, after = carousel_outlook(db, now)["plan"], change(), carousel_outlook(db, now)["plan"]
    seen = json.loads(db.get_setting(SEEN) or "{}")
    seen.update({str(pid): slot.astimezone(UTC).isoformat() for pid, slot in after.items() if slot != before.get(pid)})
    db.set_setting(SEEN, json.dumps(seen))
    return done


# ------------------------------------------------------------------ the post a button names
def _target(db: Any, ref: str) -> dict[str, Any] | None:
    """The post of a button: "b<booking>", a booked Reel or a waiting carousel, or "e<run key>", a finished run that is
    not booked. None once it is going out, has gone out, or is otherwise not to be booked."""
    from .control import _promotion_problem
    if ref[:1] == "b" and ref[1:].isdigit():
        post = next((p for p in db.list_scheduled_posts(("pending", "waiting")) if p["id"] == int(ref[1:])), None)
        if not post or (post["kind"], post["status"]) not in (("reel", "pending"), ("carousel", "waiting")):
            return None
        run = db.get_run(post["run_id"]) or {}
        if post["kind"] == "reel" and run.get("status") in db.POSTING_RUN_STATUSES:
            return None
        return {"ref": ref, "run": run, "kind": post["kind"], "post": post}
    run = db.get_run(db.resolve_run(ref[1:])) or {}
    if ref[:1] != "e" or not bookable(db, run) or _promotion_problem(run, db):
        return None
    return {"ref": ref, "run": run, "kind": "reel", "post": None}


def bookable(db: Any, run: dict[str, Any]) -> bool:
    """Whether this is a finished Reel with no booking that is open, posting, posted or of unknown outcome."""
    return bool(config.POST_SCHEDULING and run.get("status") in ("simulated", "approved")
                and run.get("content_format") != "deep_dive" and not any(
                    p["kind"] == "reel" for p in db.list_scheduled_posts(
                        ("pending", "blocked", "posting", "published", "unknown"), run_id=run["run_id"])))


def buttons(db: Any, post: dict[str, Any] | None, run_id: str) -> Rows:
    """What an episode's page offers for the time of one of its posts (`post` None: the episode is not booked), and the
    Undo of its last change."""
    if post is None:
        ref, name = f"e{db.run_key(run_id)}", "🕐 Post at another time"
    else:
        ref, name = f"b{post['id']}", ("🕐 Change time" if post["kind"] == "reel" else "🕐 Change carousel time")
    rows = [[{"text": name, "callback_data": f"v2.time:{ref}"}]]
    if post and _undo_record(db, post):
        from .posting_view import booking_revision
        undo_data = f"v2.timeundo:{ref}:{booking_revision(post['due_at'])}"
        rows.append([{"text": "↩️ Undo time change", "callback_data": undo_data}])
    return rows


def _spacing(db: Any, run: dict[str, Any], at: datetime) -> str:
    return db.topic_problem(run["topic_id"], at, run_id=run["run_id"], spacing_only=True)


def _slots(db: Any, day: date) -> list[datetime]:
    """The plan's Reel times of a day: one, or two."""
    from . import cadence
    return post_schedule.day_slots(day) if cadence.two(db) else [post_schedule.reel_time(day)]


def _taken(db: Any, target: dict[str, Any]) -> set[Any]:
    """What the other Reels leave no room for (cadence.taken): those booked, and those an approval has just named."""
    from . import cadence
    from .publishable import promised
    own = (target["post"] or {}).get("id")
    return cadence.taken(db, [p for p in db.list_scheduled_posts(("pending",)) if p["id"] != own]
                         + promised(db, target["run"]["run_id"]), target["run"]["topic_id"])


def slot_taken(db: Any, kind: str, at: datetime, taken: set[Any]) -> bool:
    """Whether `at` is a Reel time of the plan that another Reel holds."""
    day = at.astimezone(post_schedule.tz()).date()
    return kind == "reel" and at in _slots(db, day) and (
        day in taken or any(isinstance(t, datetime) and abs(t - at) < APART for t in taken))


def _reel_choices(db: Any, target: dict[str, Any], now: datetime) -> list[datetime]:
    post, run, taken = target["post"] or {}, target["run"], _taken(db, target)
    found, cursor = [], now
    while cursor < now + FARTHEST:
        slot = post_schedule.next_reel_slot(cursor, taken)
        if slot != post_schedule._parse(post.get("due_at")) and not _spacing(db, run, slot):
            found.append(slot)
        cursor = slot + timedelta(minutes=1)
    return found


def _carousel_choices(db: Any, target: dict[str, Any], now: datetime) -> list[datetime]:
    """The carousel times no other carousel has, on days whose one Facebook picture post is not another. One held back
    between sensitive topics is offered the times against that rule too."""
    from . import cadence
    from .fb_text_post import feed_moments, grid_kept_off
    from .posting_view import carousel_outlook
    post = target["post"]
    outlook, feed, on = carousel_outlook(db, now), feed_moments(db), post_schedule.feed_posts_on(db)
    held = post["id"] in outlook["refused"] or bool((post.get("detail") or {}).get("waiting_for"))
    others = [at for pid, at in outlook["plan"].items() if pid != post["id"]]
    slots, reel_at = cadence.carousel_slots(db), post_schedule.carousel_reel(db, post)[1]
    start = max(now + LEAD, reel_at + post_schedule.carousel_gap())
    day = start.astimezone(post_schedule.tz()).date()
    return [s for n in range(FARTHEST.days) for s in slots(day + timedelta(days=n))
            if s >= start and s != outlook["plan"].get(post["id"]) and not any(abs(s - t) < APART for t in others)
            and not ("facebook" in post_schedule.carousel_platforms(s, on) and grid_kept_off(s, feed))
            and (held or not _spacing(db, target["run"], s))]


def _choices(db: Any, target: dict[str, Any], now: datetime) -> list[datetime]:
    """Every free time of the posting plan for this post, the next one first: the only times a button offers."""
    return (_reel_choices if target["kind"] == "reel" else _carousel_choices)(db, target, now)


def refusal(db: Any, target: dict[str, Any], at: datetime, now: datetime, at_once: bool = False) -> str:
    """Why the post cannot be booked at `at`, or "". `at_once`: a carousel's Instantly."""
    from .control import is_paused
    if at_once and is_paused(db):
        return "Everything is paused, so nothing posts. Resume first. Nothing was changed."
    if at < now + LEAD and not at_once:
        return (f"{_said(at)} is " + ("in the past" if at <= now else "less than 10 minutes away")
                + ". Choose a later time. Nothing was changed.")
    if at > now + FARTHEST:
        return f"{_said(at)} is more than {FARTHEST.days} days away. Nothing was changed."
    if target["kind"] == "carousel":
        state, reel_at = post_schedule.carousel_reel(db, target["post"])
        if state == "waiting":
            return "Its Reel has no time yet, and a carousel only follows its Reel. Nothing was changed."
        first = reel_at + FOLLOW
        if at < first:
            goes = "goes" if state == "booked" else "went"
            first += timedelta(minutes=1 if first.second or first.microsecond else 0)
            return (f"Its Reel {goes} out {_said(reel_at)}. The carousel can follow it from {_said(first)} on. "
                    "Nothing was changed.")
        return ""   # too close to a sensitive topic: said, and the operator decides
    if slot_taken(db, "reel", at, _taken(db, target)):
        return TAKEN
    if why := _spacing(db, target["run"], at):
        return f"{why.rstrip('.')}. Choose another day. Nothing was changed."
    return ""


# ------------------------------------------------------------------ what a time changes
def own_mark(db: Any, kind: str, at: datetime, against: bool = False) -> dict[str, Any]:
    """What a booking's detail holds for `at`: {} for a Reel exactly at a time of the plan, an ordinary booking."""
    if kind == "reel" and at in _slots(db, at.astimezone(post_schedule.tz()).date()):
        return {}
    return {OWN_TIME: at.astimezone(UTC).isoformat(), **({AGAINST_RULE: True} if against else {})}


def _moved(db: Any, target: dict[str, Any], at: datetime) -> tuple[str, str]:
    """The booking's new due_at and detail (JSON)."""
    post = target["post"]
    kept = {k: v for k, v in (post.get("detail") or {}).items() if k not in (OWN_TIME, AGAINST_RULE)}
    against = post["kind"] == "carousel" and bool(_spacing(db, target["run"], at))
    return at.astimezone(UTC).isoformat(), json.dumps({**kept, **own_mark(db, post["kind"], at, against)})


def _effects(db: Any, target: dict[str, Any], at: datetime, now: datetime) -> list[str]:
    """What booking the post at `at` does, a plain line each: to the plan, its followers and the other posts."""
    post, run_id = target["post"], target["run"]["run_id"]

    def move_it(conn: Any) -> None:
        conn.execute("UPDATE scheduled_posts SET due_at = ?, detail_json = ? WHERE id = ?",
                     (*_moved(db, target, at), post["id"]))
    before, after = _plans(db, run_id, move_it if post else _booking_of(target["run"], at), now)
    lines = _left(target, before, now)
    lines += (_as_reel(db, target, at, before, after, now) if target["kind"] == "reel" else
              _as_carousel(db, target, at, after, now))
    lines += _beside(db, post, at, after, now)
    if others := _others(db, run_id, before, after, now):
        lines.append(f"⚠️ {others}" if "would lose" in others else others)
    return lines


def _left(target: dict[str, Any], before: dict[str, Any], now: datetime) -> list[str]:
    """The time a booked post leaves, and who may take it."""
    post = target["post"]
    if not post:
        return []
    was = before["plan"].get(post["id"]) if post["kind"] == "carousel" else post_schedule._parse(post["due_at"])
    if not was:
        return []
    then = (", your own time." if was == own_at(post) else ". The next episode can take that time."
            if post["kind"] == "reel" else ". Another carousel can take that time.")
    return [f"It leaves {_short(was, now)}{then}"]


def _as_reel(db: Any, target: dict[str, Any], at: datetime, before: dict[str, Any], after: dict[str, Any],
             now: datetime) -> list[str]:
    """Whether it is extra or one of the day's Reels, and what goes with it: its Short, its TikTok, its carousel."""
    post, run_id = target["post"], target["run"]["run_id"]
    slots = _slots(db, at.astimezone(post_schedule.tz()).date())
    near = next((s for s in slots if abs(s - at) < APART), None)
    lines = ["It is extra: that day's planned Reel keeps its time." if not near else
             "It counts as " + ("one of that day's Reels." if len(slots) > 1 else "that day's Reel.") if near == at else
             f"It is less than 2 hours from the planned Reel time {_short(near, now)}, so no other Reel gets it."]
    if config.YOUTUBE_SHORTS:
        lines.append("Its YouTube Short goes public with it.")
    if any(p["kind"] == "tiktok" for p in db.list_scheduled_posts(("pending",), run_id=run_id)) or (
            not post and config.TIKTOK_POSTS):
        lines.append(f"Its TikTok goes with it, {_short(post_schedule.tiktok_time(at), now)}.")
    waiting = db.list_scheduled_posts(("waiting",))
    ids = ({p["id"] for p in waiting if p["run_id"] == run_id} if post else   # not booked yet: the one what_if booked
           set(after["plan"]) - {p["id"] for p in waiting})
    for pid in ids:
        was, then = before["plan"].get(pid), after["plan"].get(pid)
        lines.append(("Its carousel moves from " + f"{_short(was, now)} to {_short(then, now)}." if was and was != then
                      else f"Its carousel goes out {_short(then, now)}.") if then else
                     "Its carousel then has no slot before its deadline.")
    return lines


def _as_carousel(db: Any, target: dict[str, Any], at: datetime, after: dict[str, Any], now: datetime) -> list[str]:
    """What is unusual about this time for a carousel: the rules it goes against, and what that costs."""
    from .topic_policy import _day
    from .posting_view import INSTAGRAM_ONLY, carousel_reach
    lines, since = [], at - post_schedule.carousel_reel(db, target["post"])[1]
    if since < post_schedule.carousel_gap():
        lines.append(f"It follows its Reel after {int(since.total_seconds() // 3600)} h; the plan waits "
                     f"{config.CAROUSEL_GAP_HOURS:g} h.")
    if carousel_reach(db, slot=after["plan"].get(target["post"]["id"])):
        lines.append(f"{INSTAGRAM_ONLY}: Facebook takes one picture post a day, on its own days.")
    if why := _spacing(db, target["run"], at):
        lines.append(f"⚠️ Sensitive topics need a free day between them, and here is none: {why.rstrip('.')}.")
        for p in db.list_scheduled_posts(("pending",)):   # its Reel's upload would be refused after this one posted
            due = post_schedule._parse(p["due_at"])
            topic = (db.get_run(p["run_id"]) or {}).get("topic_id")
            if p["kind"] == "reel" and due and due > at and topic != target["run"]["topic_id"] and abs(
                    (_day(due) - _day(at)).days) <= config.SENSITIVE_TOPIC_GAP_DAYS and (
                    db.get_topic_by_id(topic) or {}).get("sensitivity"):
                lines.append(f"⚠️ The {db.run_name(p['run_id'])} Reel, {_short(due, now)}, is then held for the same "
                             "rule and moves to a later time.")
    return lines


def _beside(db: Any, post: dict[str, Any] | None, at: datetime, after: dict[str, Any], now: datetime) -> list[str]:
    """The other Reels and carousels that go out less than two hours from `at`."""
    own = (post or {}).get("id")
    near = [(when, p, "Reel") for p in db.list_scheduled_posts(("pending", "published")) if p["kind"] == "reel"
            and p["id"] != own and (when := post_schedule._parse(p["due_at"]))]
    near += [(after["plan"][p["id"]], p, "carousel") for p in db.list_scheduled_posts(("waiting",))
             if p["id"] in after["plan"] and p["id"] != own]
    return [f"⚠️ Only {int(abs(when - at).total_seconds() // 60)} min from the {db.run_name(p['run_id'])} {what}, "
            f"{_short(when, now)}. Two hours apart is better."
            for when, p, what in sorted(near, key=lambda n: n[0]) if abs(when - at) < APART]


# ------------------------------------------------------------------ booking it, and its undo
@contextlib.contextmanager
def _choosing(db: Any) -> Iterator[None]:
    """Under the lock every Reel's slot is chosen under (main._choosing_a_slot)."""
    from .publication_lock import publication_lock
    with publication_lock(db.db_path, "reel-slot", wait=60):
        yield


def _still(conn: Any, db: Any, pid: int, status: str, due: str | None, owner: str) -> bool:
    """Whether the booking is as it was read, and no upload of its Reel has begun."""
    from . import booked_version
    row = conn.execute("SELECT p.run_id, p.status, p.due_at, p.kind, r.status AS run FROM scheduled_posts p "
                       "JOIN runs r ON r.run_id = p.run_id WHERE p.id = ?", (pid,)).fetchone()
    return bool(row and row["run_id"] == owner and (row["status"], row["due_at"]) == (status, due)
                and not (row["kind"] in booked_version.KINDS and booked_version.held(conn, row["run_id"]))
                and not (row["kind"] == "reel" and row["run"] in db.POSTING_RUN_STATUSES))


def _write(conn: Any, db: Any, pid: int, status: str, due: str | None, detail: str | None) -> None:
    row = conn.execute("SELECT run_id, kind FROM scheduled_posts WHERE id = ?", (pid,)).fetchone()
    db._check_topic_booking(conn, row["run_id"], row["kind"], due, status)   # QF-73, in the same transaction
    conn.execute("UPDATE scheduled_posts SET due_at = ?, detail_json = ?, updated_at = ? WHERE id = ?",
                 (due, detail, datetime.now(UTC).isoformat(), pid))


def move(db: Any, target: dict[str, Any], at: datetime) -> bool:
    """Moves a booking to `at`, its TikTok with it, in one transaction with the record its Undo reads. False when it
    has changed, or begun to post, since `target` was read: nothing is changed then. ValueError: another Reel took
    that time of the plan."""
    post = target["post"]
    with _choosing(db):
        if slot_taken(db, post["kind"], at, _taken(db, target)):
            raise ValueError(TAKEN)
        return _move(db, target, at)


def _move(db: Any, target: dict[str, Any], at: datetime) -> bool:
    post, moved = target["post"], _moved(db, target, at)
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not _still(conn, db, post["id"], post["status"], post["due_at"], post["run_id"]):
            return False
        kinds = tuple(post_schedule.TIMED_FOLLOWERS) if post["kind"] == "reel" else ()
        found = conn.execute("SELECT id, status, due_at, detail_json, kind FROM scheduled_posts WHERE id = ? OR ("
                             f"run_id = ? AND status = 'pending' AND kind IN ({','.join('?' * len(kinds))})) "
                             "ORDER BY id != ?", (post["id"], post["run_id"], *kinds, post["id"])).fetchall()
        before, after = [], []
        for pid, status, due, detail, kind in found:
            before.append([pid, status, due, detail])
            after.append([pid, status, *moved] if pid == post["id"] else
                         [pid, status, post_schedule.follower_time(kind, at).astimezone(UTC).isoformat(), detail])
            _write(conn, db, *after[-1])
        if post["kind"] == "carousel" or post_schedule._parse(post["due_at"]):   # never back to an unreadable time
            _remember(conn, post["id"], {"before": before, "after": after})
    return True


def _remember(conn: Any, post_id: int, record: dict[str, Any]) -> None:
    conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                 (f"{UNDO}{post_id}", json.dumps(record), datetime.now(UTC).isoformat()))


def _undo_record(db: Any, post: dict[str, Any]) -> dict[str, Any] | None:
    """The change an Undo of this booking takes back, while the booking still is as that change left it."""
    record = json.loads(db.get_setting(f"{UNDO}{post['id']}") or "null")
    return record if record and record["after"][0][1:3] == [post["status"], post["due_at"]] else None


def undo(db: Any, target: dict[str, Any], cancel: Callable[[int], str] | None, now: datetime) -> str:
    """Puts the booking back as it was before its last own time: its time and its TikTok's, or not booked at all."""
    post, record = target["post"], _undo_record(db, target["post"])
    if not record:
        return "↩️ There is nothing to undo any more. Nothing was changed."
    if "before" not in record:   # it was not booked
        return cancel(post["id"]) if cancel else "↩️ Undo works while the bot is running. Nothing was changed."
    pid, _, due, _ = record["before"][0]
    was = post_schedule._parse(due)
    if was and was < now + LEAD:
        return f"↩️ Not undone: its earlier time, {_said(was)}, has passed. Nothing was changed."
    with _choosing(db):
        if was and slot_taken(db, post["kind"], was, _taken(db, target)):
            return f"↩️ Not undone: another Reel has its earlier time, {_said(was)}. Nothing was changed."
        with db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for old, new in zip(record["before"], record["after"], strict=True):
                if _still(conn, db, *new[:3], owner=post["run_id"]):
                    _write(conn, db, *old)
                elif new[0] == pid:   # its TikTok, cancelled since, stays cancelled; the post itself must stand
                    return f"↩️ {CHANGED}"
            conn.execute("DELETE FROM settings WHERE key = ?", (f"{UNDO}{pid}",))
    return "↩️ Undone: " + (f"it goes out {_said(was)}, as before." if was else "the plan chooses its time, as before.")


# ------------------------------------------------------------------ the screens
def _binding(db: Any, target: dict[str, Any] | None, at: datetime, at_once: bool) -> dict[str, Any] | None:
    """What a Yes confirms: the time, the run you approved, and every open booking as it is stored: what was said of
    them is worked out from these, and a late Reel moves its words each minute."""
    from .control import _promotion_binding
    held = _promotion_binding(db, target["run"]["run_id"]) if target else None
    if not target or held is None:
        return None
    post = target["post"]
    return {"at": NOW if at_once else at.astimezone(UTC).isoformat(), "post": post["id"] if post else None,
            "against": _spacing(db, target["run"], at),   # a sensitive run may post at once, with no booking
            "booked": sorted([p["id"], p["status"], p["due_at"]] for p in db.list_scheduled_posts(
                ("pending", "waiting", "posting"))),
            **{k: held[k] for k in ("decision", "revision", "card", "fingerprint", "targets", "status")}}


def _review_waits(db: Any, now: datetime) -> bool:
    """Whether the review waits for the operator's words: one typed input at a time."""
    from .review_panel import INPUT
    waiting = json.loads(db.get_setting("awaiting_reply") or "null")
    return bool(waiting and waiting[0] == INPUT and waiting[1] > now.timestamp())


def _head(db: Any, target: dict[str, Any]) -> str:
    return f"<b>{html.escape(db.run_label(target['run']['run_id']))}</b> · {target['kind'].capitalize()}"


def _back(db: Any, target: dict[str, Any], words: str) -> list[dict[str, str]]:
    return [{"text": words, "callback_data": f"cpost:{db.run_key(target['run']['run_id'])}"}]


def _audience_line(at: datetime) -> str:
    """The audience's clock beside the operator's, once, computed for this time ("" where they are the same)."""
    if config.TIMEZONE == config.POST_TIMEZONE:
        return ""
    city = config.POST_TIMEZONE.rpartition("/")[2].replace("_", " ")
    return (f"Good times for your audience: {at.astimezone(post_schedule.tz()):%H:%M} in {city} is "
            f"{strftime(local(at), '%H:%M %Z')}.")


def _star(db: Any, kind: str) -> tuple[Callable[[datetime], bool], str]:
    """Whether a time is one whose posts did better so far (audience.star_slots, of last night), and the line that says
    why, or how far the figures are from saying it."""
    from .audience import STAR_FROM, STARS
    star: dict[str, Any] = json.loads(db.get_setting(STARS) or "{}").get(kind) or {"measured": 0}
    if "clock" not in star:
        n = star["measured"]
        return lambda s: False, (f"No star yet: {n} of {STAR_FROM} posts measured." if n < STAR_FROM else
                                 "No star: no time did clearly better so far.")

    def starred(s: datetime) -> bool:
        there = s.astimezone(post_schedule.tz())
        return f"{there:%H:%M}" == star["clock"] and star["day"] in ("", post_schedule.WEEKDAYS[there.weekday()])
    hour = int(star["clock"][:2])
    part = "morning" if hour < 12 else "midday" if hour < 17 else "evening"
    when = f"{_DAYS[_named(star['day'], _DAYS) or 0]} {part}" if star["day"] else part
    reached = f": they reached {star['reach']:.1f}x as many people" if star["reach"] >= STAR_REACH else ""
    return starred, (f"⭐ {when.capitalize()} posts did better so far{reached}, {star['posts']} posts. "
                     "The topic matters too.")


def choose(db: Any, target: dict[str, Any], now: datetime, lead: str = "", page: int = 0) -> tuple[str, Rows]:
    """🕐 Change time: Instantly and the plan's next four free times; the later ones, and typed words, a page on."""
    reel, ref = target["kind"] == "reel", target["ref"]
    free = _choices(db, target, now)
    page = max(0, min(page, (len(free) - 1) // CHOICES))
    slots = free[page * CHOICES:(page + 1) * CHOICES]
    starred, why = _star(db, target["kind"])
    against = {s for s in slots if not reel and _spacing(db, target["run"], s)}
    lines = [_audience_line(slots[0])] if slots else []
    lines.append(why)
    if against:
        lines.append("⚠️ needs a free day between sensitive topics: another one is too close.")
    lines.append("Nothing is booked before you say yes.")
    text = (f"✋ {html.escape(lead)}\n\n" if lead else "") + f"🕐 <b>Change time</b>\n{_head(db, target)}\n\n" + (
        "\n".join(html.escape(line) for line in lines if line))
    rows = []
    if reel and not page:
        rows.append([{"text": "⚡ Instantly", "callback_data": f"postnowask:{db.run_key(target['run']['run_id'])}"}])
    elif not page and post_schedule.carousel_reel(db, target["post"])[0] == "posted":
        rows.append([{"text": "⚡ Instantly", "callback_data": f"v2.timeat:{ref}:{NOW}"}])
    rows += [[{"text": ("⚠️ " if s in against else "⭐ " if starred(s) else "") + f"{local(s):%a %d · %H:%M}",
               "callback_data": f"v2.timeat:{ref}:{int(s.timestamp() // 60)}"}] for s in slots]
    more = len(free) > (page + 1) * CHOICES
    turn = [{"text": words, "callback_data": f"v2.time:{ref}:{n}"} for words, n, there in (
        ("◀ Earlier times", page - 1, page > 0), ("Later times ▶", page + 1, more)) if there]
    if page or not free:   # typing is the exception: for the first page too, take this condition away
        rows.append([{"text": "⌨️ Own time", "callback_data": f"v2.timetype:{ref}"}])
    return text, [*rows, *([turn] if turn else []), _back(db, target, "← Back")]


def type_it(db: Any, target: dict[str, Any], now: datetime, lead: str = "") -> tuple[str, Rows]:
    """⌨️ Own time: the operator's next message is the time, for ten minutes."""
    back = [[{"text": "🕐 Choose a time", "callback_data": f"v2.time:{target['ref']}"}], _back(db, target, "✖ Not now")]
    head = (f"✋ {html.escape(lead)}\n\n" if lead else "") + f"⌨️ <b>Own time</b>\n{_head(db, target)}\n\n"
    if _review_waits(db, now):
        return head + "The review waits for your text. Finish it first, then come back.", back
    db.set_setting("awaiting_reply", json.dumps([WAIT, now.timestamp() + WAIT_SECONDS, target["ref"]]))
    return head + f"Type the day and time, in your own time zone ({strftime(local(now), '%Z')}): {EXAMPLES}.", back


def ask(db: Any, target: dict[str, Any], words: str, now: datetime) -> tuple[str, Rows]:
    """The time said back with everything it changes, and the one-use Yes. `words`: a button's minutes or NOW, else
    what was typed. A time that cannot be used is refused, and asked for again."""
    from .control import issue_consent
    from .posting_view import targets_words
    tapped, at_once = bool(re.fullmatch(r"\d{8}", words)), words == NOW and target["kind"] == "carousel"
    try:
        at = (now.replace(second=0, microsecond=0) if at_once else
              datetime.fromtimestamp(int(words) * 60, UTC) if tapped else read(words, now))
        why = refusal(db, target, at, now, at_once)
        if not why and tapped and at not in _choices(db, target, now):
            why = "That time is not free any more. Choose another one. Nothing was changed."
    except (ValueError, OverflowError) as exc:
        why = str(exc)
    if why:
        return (choose if tapped or at_once else type_it)(db, target, now, why)
    held = _binding(db, target, at, at_once)
    token = issue_consent(db, CONSENT, target["run"]["run_id"], held, exclusive=True)
    if not held or not token or not held["targets"]:
        return (f"✋ <b>Not offered for posting</b>\n{_head(db, target)}\n\n"
                + ("No posting account is set up." if token else "Its files cannot be read, so it cannot be checked.")
                + " Nothing was changed.", [_back(db, target, "← Episode")])
    where = [t for t in held["targets"] if t != "youtube-short"] if target["kind"] == "reel" else []
    text = (f"🕐 <b>{'Post it now?' if at_once else 'Post it then?'}</b>\n{_head(db, target)}\n\n"
            + ("It goes out <b>within a minute</b>. This can't be undone once it is sent." if at_once else
               f"It goes out <b>{_said(at)}</b>" + (f" on {targets_words(where)}." if where else ".")) + "\n\n"
            + "\n".join(f"• {html.escape(line)}" for line in _effects(db, target, at, now))
            + "\n\nThe final checks (rights, the copy you approved, the files) still decide then.")
    yes = {"text": "✅ Yes, post it now" if at_once else "✅ Yes, book this time",
           "callback_data": f"v2.timeok:{target['ref']}:{NOW if at_once else int(at.timestamp() // 60)}:{token}"}
    return text, [[yes], [{"text": "🕐 Choose again", "callback_data": f"v2.time:{target['ref']}"}],
                  _back(db, target, "✖ Not now")]


def book(db: Any, target: dict[str, Any], when: str, token: str, promote: Callable[..., str] | None,
         now: datetime) -> tuple[str, bool]:
    """The Yes: books the time once, exactly as it was confirmed. (What happened, in HTML; whether it was booked.)"""
    from .control import AlreadyTaken, take_consent
    run_id, post, at_once = target["run"]["run_id"], target["post"], when == NOW
    at = now.replace(second=0, microsecond=0) if at_once else datetime.fromtimestamp(int(when) * 60, UTC)
    stale = (take_consent(db, CONSENT, run_id, token,
                          lambda: _binding(db, _target(db, target["ref"]), at, at_once))
             or refusal(db, target, at, now, at_once))
    if isinstance(stale, AlreadyTaken):
        return f"ℹ️ {stale}", True
    if stale:
        return f"Not booked. {stale}", False
    done = "🕐 " + ("It goes out within a minute, after its checks." if at_once else
                   f"Booked: it goes out <b>{_said(at)}</b>.")
    if post:
        return (done, True) if _told(db, now, lambda: move(db, target, at)) else (CHANGED, False)
    if promote is None:
        return "Not booked: that works while the bot is running.", False
    said = _told(db, now, lambda: promote(run_id, at=at))
    booked = next((p for p in db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"), None)
    if not booked:
        return said, True   # its own words: the release checks refused it
    with db._conn() as conn:
        _remember(conn, booked["id"], {"after": [[booked["id"], booked["status"], booked["due_at"]]]})
    return done, True


def answer(db: Any, command: str, args: str, actions: dict[str, Any], now: datetime | None = None) -> tuple[str, Rows]:
    """The buttons of an own time (v2.time, v2.timetype, v2.timeat, v2.timeok, v2.timeundo), and typed words
    (v2.timeat)."""
    from .posting_page import panel as posting_panel
    from .posting_view import booking_revision, posting_episode
    now = now or datetime.now(UTC)
    ref, _, rest = args.strip().partition(":")
    target, said = _target(db, ref), f"🕐 {CHANGED}"
    if target and command == "v2.time":
        return choose(db, target, now, page=int(rest) if rest.isdigit() else 0)
    if target and command == "v2.timetype":
        return type_it(db, target, now)
    if target and command == "v2.timeat":
        return ask(db, target, rest.strip(), now)
    try:
        when, _, token = rest.partition(":")
        if target and command == "v2.timeok" and (when.isdigit() or when == NOW):
            said, booked = book(db, target, when, token, actions.get("promote"), now)
            if not booked and (again := _target(db, ref)):
                return choose(db, again, now, said)   # the list as it is now
        elif target and target["post"] and command == "v2.timeundo":
            said = (_told(db, now, lambda: undo(db, target, actions.get("cancelpost"), now))
                    if rest == booking_revision(target["post"]["due_at"]) else
                    "↩️ That button is from an older page. Nothing was changed.")
    except ValueError as exc:   # decided in the write itself: the time was taken, or a sensitive topic is too close
        if target and command == "v2.timeok":
            return choose(db, target, now, str(exc))
        said = f"↩️ Not undone: {html.escape(str(exc))}"
    with db._conn() as conn:
        row = conn.execute("SELECT p.run_id, p.status, r.status AS run FROM scheduled_posts p JOIN runs r ON "
                           "r.run_id = p.run_id WHERE p.id = ?", (ref[1:],)).fetchone() if ref[:1] == "b" else None
    if row and not target and (stands := STANDS.get("posting" if row["run"] == "publishing" else row["status"])):
        said = f"🕐 {stands} Nothing was changed."
    run_id = row["run_id"] if row else db.resolve_run(ref[1:])
    text, rows = posting_episode(db, run_id) if db.get_run(run_id) else posting_panel(db)
    return f"{said}\n\n{text}", rows
