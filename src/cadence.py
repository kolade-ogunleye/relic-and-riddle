"""One or two Reels a day (rc92).

Two a day start by themselves while TWO_FROM topics are ready (topic_intake.state, the intake gate's own answer, counted
each night) and end under ONE_UNDER; you can hold it at one (🗓 Slots, 🎬 Reels a day). With one a day nothing
here changes a booking, a slot or a run. With two:

  the day      both REEL_POST_TIMES hold a Reel, and the day's two carousels post between them (carousel_pair)
  the second   run starts after the daily run of the day, once, only while a slot of today is left for it beside every
               booked Reel and every open review, and its longest run and your review end before that slot. That slot is
               kept for it while it is made and reviewed, so a late approval of the first takes the next free one
  its topic    ready, and of another region and theme than the day's other Reels; never two sensitive ones
  money        no second episode while a monthly cap, or the voice plan, would not last for the first episodes of the
               coming days as well

Everything is kept in two settings; a booking is a row like any other, so a release before this one reads them all."""
from __future__ import annotations

import calendar
import json
import logging
import math
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import config, post_schedule

log = logging.getLogger(__name__)

TWO_FROM = 14    # a week of two a day
ONE_UNDER = 7    # a week of one a day: what is left when it goes back
REVIEW_TIME = timedelta(hours=2)   # kept for your review, after the longest a run may take (RUN_DEADLINE_MINUTES)
BOOKING_TIME = timedelta(minutes=10)   # from the end of the Undo time to the booking, with room
RECORD_DAYS, RECORD_EPISODES = 30, 3   # what an episode costs: these last days, from at least this many episodes

# What is left must hold this many episodes for each day still to come, and two more: the second one itself, and a dear one
A_DAY, MORE = 1.2, 2

STATE = "reels_per_day"            # {"allowed": your switch, 1 or 2, "two", "ready", "at", "said"}
SECOND = "second_episode"          # the day's second episode: {"day", "topic", "slot", "at"}, or {"day", "why"}
_OPEN = ("producing", "pending_approval", "approved", "regenerate")


def _query(source: Any, sql: str, args: tuple = ()) -> list[Any]:
    """`source`: the database, or a connection a caller already holds."""
    if hasattr(source, "_conn"):
        with source._conn() as conn:
            return conn.execute(sql, args).fetchall()
    return source.execute(sql, args).fetchall() if hasattr(source, "execute") else []


def _setting(source: Any, key: str) -> dict[str, Any]:
    try:
        rows = _query(source, "SELECT value FROM settings WHERE key = ?", (key,))
        value = json.loads(rows[0][0] or "{}") if rows else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def _today(now: datetime) -> date:
    from .local_time import zone
    return now.astimezone(zone()).date()


def _change(db: Any, **fields: Any) -> None:
    """Writes these fields of the state over what it holds now, so a tap and the nightly count never undo each other."""
    db.set_setting(STATE, json.dumps({**_setting(db, STATE), **fields}))


# ------------------------------------------------------------------ one or two
def two(source: Any) -> bool:
    return _setting(source, STATE).get("two") is True


def set_allowed(db: Any, most: str) -> None:
    """Your switch. One a day holds at once; up to two takes effect at the next nightly count, and changes nothing
    while two a day is on."""
    if most == "1":
        _change(db, allowed=1, two=False)
    elif most == "2":
        _change(db, allowed=2)


def check(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> None:
    """The nightly count of ready topics: two a day from TWO_FROM, one a day under ONE_UNDER, said when it changes."""
    from .notifications import say
    from .topic_intake import state as intake
    state, now = _setting(db, STATE), now or datetime.now(UTC)
    day = post_schedule.day_slots(now.astimezone(post_schedule.tz()).date())
    if state.get("allowed") == 1 or len(day) < 2:
        return
    ready = sum(t.get("status") == "queued" and not t.get("hold") and intake(t).ready for t in db.list_all_topics())
    before = state.get("two") is True
    after = ready >= (ONE_UNDER if before else TWO_FROM)
    db.set_setting(STATE, json.dumps({**state, "two": after, "ready": ready, "at": now.isoformat()}))
    if after == before:
        return
    text = (f"🎬 <b>Two Reels a day from today</b>: {ready} topics are ready. It goes back to one a day under "
            f"{ONE_UNDER}." if after else
            f"🎬 <b>One Reel a day again</b>: {ready} topic{' is' if ready == 1 else 's are'} ready. Two a day come "
            f"back at {TWO_FROM}. Nothing booked changes.")
    say(notify, text, group="info", key="reels-per-day", replace=True,
        actions=[{"text": "🎬 Reels a day", "callback_data": "v2.reels:"}])


# ------------------------------------------------------------------ the slots
def _second(source: Any) -> tuple[str, datetime] | None:
    """(its topic, its slot) while the day's second episode is made or reviewed, so its slot is kept for it."""
    kept = _setting(source, SECOND)
    if not kept.get("slot"):
        return None
    run = _query(source, "SELECT status FROM runs WHERE topic_id = ? AND created_at >= ? ORDER BY rowid DESC LIMIT 1",
                 (kept["topic"], kept["at"]))
    if run:
        making = run[0][0] in _OPEN
    else:   # with no run after half an hour its worker never began one
        making = datetime.now(UTC) - datetime.fromisoformat(kept["at"]) < timedelta(minutes=30)
    return (kept["topic"], datetime.fromisoformat(kept["slot"])) if making else None


def taken(source: Any, posts: Iterable[dict[str, Any]], topic_id: str = "") -> set[Any]:
    """What the booked Reels among `posts` leave no room for, for a Reel of `topic_id`: their days (post_schedule.
    booked_reel_days), or with two a day their moments and the slot kept for the day's second episode. That episode
    takes the slot kept for it, never the other one of its day."""
    if not two(source):
        return post_schedule.booked_reel_days(posts)
    held: set[Any] = {post_schedule.TWO_A_DAY, *_moments(posts)}
    second = _second(source)
    if second:
        topic, slot = second
        day = post_schedule.day_slots(slot.astimezone(post_schedule.tz()).date())
        held |= {s for s in day if s != slot} if topic == topic_id else {slot}
    return held


def _moments(posts: Iterable[dict[str, Any]]) -> set[datetime]:
    found = (post_schedule._parse(p.get("due_at")) for p in posts if p.get("kind") == "reel")
    return {m for m in found if m}


def carousel_slots(db: Any) -> Callable[[date], list[datetime]]:
    """The carousel slots of a day: its one slot (post_schedule.carousel_time), or carousel_pair's two with two Reels a
    day, and on any later day a Reel was booked at the carousel's own time."""
    pair = two(db)
    held = _moments(db.list_scheduled_posts(("pending", "published"))) if not pair and _setting(db, STATE) else set()

    def slots(day: date) -> list[datetime]:
        one = post_schedule.carousel_time(day)
        if not one:
            return []
        return post_schedule.carousel_pair(day) if pair or one in held else [one]
    return slots


def second_words(db: Any, topic_id: str, slot: datetime) -> str:
    """Beside the slot on its review card, so two waiting reviews are told apart."""
    second = _second(db) if two(db) else None
    return "the day's second Reel" if second == (topic_id, slot) else ""


# ------------------------------------------------------------------ the second episode
def is_second(db: Any, topic_id: str) -> bool:
    kept = _setting(db, SECOND)
    return kept.get("topic") == topic_id and kept.get("day") == _today(datetime.now(UTC)).isoformat()


def claim(db: Any, chosen: dict[str, str]) -> None:
    db.set_setting(SECOND, json.dumps({**chosen, "day": _today(datetime.now(UTC)).isoformat(),
                                       "at": datetime.now(UTC).isoformat()}))


def plan_second(db: Any, notify: Callable[..., Any], quota: Callable[[], Any], now: datetime | None = None
                ) -> dict[str, str] | None:
    """The day's second episode, {"topic", "slot"}, when it may start now; else None. Called while nothing runs.
    `quota`: the voice plan's use (AudioEngine.voice_quota; None: unreadable), False with no such plan."""
    now = now or datetime.now(UTC)
    today = _today(now)
    if not two(db) or _setting(db, SECOND).get("day") == today.isoformat():
        return None
    # after the day's own run: one that began at or after the daily time, however it ended
    from .local_time import zone
    hour, minute = (int(x) for x in config.DAILY_RUN_TIME.split(":"))
    daily = datetime(today.year, today.month, today.day, hour, minute, tzinfo=zone()).astimezone(UTC)
    first = _query(db, "SELECT topic_id FROM runs WHERE created_at >= ?", (daily.isoformat(),))
    if now < daily or not first:
        return None
    # An open review, and an approved Reel that is not booked yet (your Undo time, then its booking), each still need one
    # of today's slots, and only one that a booking made after the Undo time still reaches; the last is the second's.
    unbooked = [r[0] for r in _query(db, "SELECT a.topic_id FROM approvals a JOIN runs r ON r.run_id = a.run_id WHERE "
                "a.decision = 'approved' AND r.status IN ('pending_approval', 'approved') AND NOT EXISTS (SELECT 1 FROM "
                "scheduled_posts p WHERE p.run_id = a.run_id AND p.kind = 'reel')")]
    bookable = now + timedelta(minutes=config.REVIEW_UNDO_MINUTES) + BOOKING_TIME
    free, held = [], {post_schedule.TWO_A_DAY, *_moments(db.list_scheduled_posts(("pending",)))}
    while slot := post_schedule.free_slot(today, bookable, held):
        free.append(slot)
        held.add(slot)
    from .publishable import is_documentary
    reviews = [r for r in db.list_pending_approvals() if not is_documentary(r["script_payload"])]
    if len(free) <= len(reviews) + len(unbooked):
        return None
    slot = free[-1]
    if slot - now < timedelta(minutes=config.RUN_DEADLINE_MINUTES) + REVIEW_TIME:
        return None
    why = _too_dear(db, quota, now)
    if why is None:
        return None   # not known now: asked again at the next pass
    if why:
        _skip(db, today, why, notify)
        return None
    others = {r[0] for r in first} | {r["topic_id"] for r in reviews} | set(unbooked) | {
        (db.get_run(p["run_id"]) or {}).get("topic_id") for p in db.list_scheduled_posts(("pending", "published"))
        if p["kind"] == "reel" and (due := post_schedule._parse(p.get("due_at")))
        and due.astimezone(post_schedule.tz()).date() == today}
    topic = _topic(db, [t for t in (db.get_topic_by_id(o) for o in others if o) if t], slot)
    if not topic:
        _skip(db, today, "no ready topic is of another region and theme than today's first Reel")
        return None
    return {"topic": topic["id"], "slot": slot.isoformat()}


def _skip(db: Any, today: date, why: str, notify: Callable[..., Any] | None = None) -> None:
    log.info("No second episode today: %s.", why)
    db.set_setting(SECOND, json.dumps({"day": today.isoformat(), "why": why}))
    state = _setting(db, STATE)
    said = f"{today:%Y-%m} {why.split(':')[0]}"
    if notify and state.get("said") != said:   # once a month for each cap; the screen says it every day
        from .notifications import say
        db.set_setting(STATE, json.dumps({**state, "said": said}))
        say(notify, f"🎬 <b>No second episode for now</b>: {why}. The first one of each day goes on as usual.",
            group="info", key="second-episode", replace=True,
            actions=[{"text": "🎬 Reels a day", "callback_data": "v2.reels:"}])


def _topic(db: Any, others: list[dict[str, Any]], slot: datetime) -> dict[str, Any] | None:
    from . import topic_intake
    from .db import QueueEmpty
    try:
        ranked = db.ranked_topics()
    except QueueEmpty:
        return None

    def unlike(t: dict[str, Any], key: str) -> bool:
        return str(t.get(key) or "").casefold() not in {str(o.get(key) or "").casefold() for o in others}
    states = topic_intake.states([t for t in ranked if unlike(t, "region_group") and unlike(t, "sub_theme") and not (
        t.get("sensitivity") and any(o.get("sensitivity") for o in others))])
    return next((t for t in topic_intake.in_order([t for t in ranked if t["id"] in states], states)
                 if states[t["id"]].ready and not db.topic_problem(t["id"], slot, spacing_only=True)), None)


# ------------------------------------------------------------------ money
def _too_dear(db: Any, quota: Callable[[], Any], now: datetime) -> str | None:
    """Why a second episode would leave too little for the first ones of the coming days ("" when it would not), from
    what the last RECORD_DAYS days cost for each episode reviewed, everything around them included. None: not known."""
    from .free_llm import PRICE_RISE
    from .run_cost import MEDIA_CAP_EXCLUDED_PROVIDERS, MEDIA_CAP_EXCLUDED_STAGES
    rise = PRICE_RISE.isoformat()   # Gemini's price doubles: what it cost before counts double after
    twice = 2 if now.date() >= PRICE_RISE else 1
    paid = f"SUM(cost_usd * CASE WHEN created_at < '{rise}' THEN {twice} ELSE 1 END)"
    media = " AND ".join([f"provider NOT IN ({','.join('?' * len(MEDIA_CAP_EXCLUDED_PROVIDERS))})",
                          f"COALESCE(stage, '') NOT IN ({','.join('?' * len(MEDIA_CAP_EXCLUDED_STAGES))})"])
    caps = [("the billed AI cap for writing and checks", config.PAID_FALLBACK_HEAVY_MONTHLY_USD, "llm_usage", paid,
             "task = 'paid-fallback:heavy'", ()),
            ("the billed AI cap for photos and sound", config.PAID_FALLBACK_LIGHT_MONTHLY_USD, "llm_usage", paid,
             "task = 'paid-fallback:light'", ()),
            ("the Claude cap", config.CLAUDE_MONTHLY_BUDGET_USD, "llm_usage", "SUM(cost_usd)",
             "COALESCE(task, '') NOT LIKE 'openai-fallback:%'", ()),
            ("the OpenAI cap", config.OPENAI_MONTHLY_BUDGET_USD, "llm_usage", "SUM(cost_usd)",
             "task LIKE 'openai-fallback:%'", ()),
            ("the AI pictures and motion cap", config.MEDIA_MONTHLY_BUDGET_USD, "media_usage", "SUM(cost_usd)", media,
             (*MEDIA_CAP_EXCLUDED_PROVIDERS, *MEDIA_CAP_EXCLUDED_STAGES))]
    caps, voice = [c for c in caps if c[1] > 0], quota()
    if voice is None:
        return None
    since = (now - timedelta(days=RECORD_DAYS)).isoformat()
    episodes = _query(db, "SELECT COUNT(DISTINCT topic_id) FROM approvals WHERE created_at >= ?", (since,))[0][0]
    if (caps or voice) and episodes < RECORD_EPISODES:
        return f"what an episode costs is known from {RECORD_EPISODES} episodes on"
    month = now.astimezone(UTC).strftime("%Y-%m")
    left = calendar.monthrange(now.astimezone(UTC).year, now.astimezone(UTC).month)[1] - now.astimezone(UTC).day
    for name, cap, table, cost, where, args in caps:
        total = f"SELECT COALESCE({cost}, 0) FROM {table} WHERE {where} AND "
        each = _query(db, total + "created_at >= ?", (*args, since))[0][0] / episodes
        spent = _query(db, total + "substr(created_at, 1, 7) = ?", (*args, month))[0][0]
        need = each * (A_DAY * left + MORE)
        if each and spent + need > cap:
            return (f"{name}: ${spent:.2f} of ${cap:.2f} is spent this month, and ${need:.2f} is kept for the first "
                    f"episodes of the {left} days left")
    if voice:
        each = _query(db, "SELECT COALESCE(SUM(units), 0) FROM media_usage WHERE provider LIKE 'elevenlabs%' AND "
                          "created_at >= ?", (since,))[0][0] / episodes
        days = max(0, math.ceil((float(voice.get("resets") or 0) - now.timestamp()) / 86400))
        free = int(voice.get("limit") or 0) - int(voice.get("used") or 0)
        need = each * (A_DAY * days + MORE)
        if each and free < need:
            return (f"the voice plan: {max(0, free):,} credits are left, and {need:,.0f} are kept for the first "
                    f"episodes of the {days} days until it resets")
    return ""


# ------------------------------------------------------------------ the screen
def screen(db: Any) -> tuple[str, list[list[dict[str, str]]]]:
    from .local_time import show
    state, second = _setting(db, STATE), _setting(db, SECOND)
    most = 1 if state.get("allowed") == 1 else 2
    lines = ["🎬 <b>Reels a day</b>", "", f"Now: <b>{'two' if two(db) else 'one'}</b> · you allow "
             + ("one." if most == 1 else "up to two.")]
    if most == 2:
        lines += ["", f"Two a day start by themselves when {TWO_FROM} topics are ready, and one a day comes back under "
                      f"{ONE_UNDER}. The ready topics are counted each night."]
        if state.get("at"):
            lines.append(f"Last count: {state.get('ready')} ready ({show(state['at'], '%a %d %b %H:%M %Z')}).")
        if second.get("day") == _today(datetime.now(UTC)).isoformat() and second.get("why"):
            lines += ["", f"No second episode today: {second['why']}."]
    row = [{"text": ("✅ " if most == n else "") + words, "callback_data": f"v2.reelset:{n}"}
           for n, words in ((1, "One a day"), (2, "Up to two"))]
    return "\n".join(lines), [row]
