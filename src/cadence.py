"""One or two Reels a day (rc92).

One a day, until you allow two (🗓 Slots, 🎬 Reels a day). Then two a day start by themselves while TWO_FROM topics are
ready (topic_intake.state, the intake gate's own answer, counted each night) and end under ONE_UNDER. With one a day
nothing here changes a booking, a slot or a run. With two:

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

# What is left must hold this many episodes for each day still to come, and two more: the second one and a dear one
A_DAY, MORE = 1.2, 2
NOT_KNOWN = f"what an episode costs is known from {RECORD_EPISODES} episodes on"
COMPARE_DAYS, COMPARE_FROM = 14, 3   # days at two a day before its reach is compared, and Reels measured on each side

STATE = "reels_per_day"            # {"allowed": 1 (as installed) or 2; "two", "since", "one_since", "ready",
#                                    "at", "unread", and what was "said" and "compared"}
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
    state = _setting(source, STATE)
    return state.get("two") is True and state.get("allowed") == 2   # as Slots says it


def set_allowed(db: Any, most: str) -> None:
    """Your switch. One a day holds at once; up to two takes effect at the next nightly count, and changes nothing
    while two a day is on."""
    if most == "1":
        _change(db, allowed=1, two=False, since="",
                **({"one_since": datetime.now(UTC).isoformat()} if two(db) else {}))
    elif most == "2":
        _change(db, allowed=2)


def ready_topics(db: Any, known: dict[str, Any] | None = None) -> tuple[int, int]:
    """(the topics ready to be made, those whose record could not be read): what two a day and Keep the queue full
    (idea_pool.fill) both count. The stock: a topic that only waits for a clear day between two sensitive ones is in it
    (spaced_topics), one whose review, stopped run or editorial hold keeps it is not. Home and Queue count
    what can be made now. `known`: the topics' states, when a page has them already (control.intakes); without it each
    set is read again, as a decision of the night needs it."""
    from .topic_intake import UNREADABLE, state as intake
    holds = db.topic_holds(lasting=True)
    kinds = [(known or {}).get(t["id"]) or intake(t) for t in db.list_all_topics()
             if t.get("status") == "queued" and t["id"] not in holds]
    return sum(k.ready for k in kinds), sum(k.kind == UNREADABLE for k in kinds)


def spaced_topics(db: Any, known: dict[str, Any] | None = None) -> int:
    """How many of ready_topics only wait for a clear day, so that the pages say why their number is smaller."""
    from .topic_intake import state as intake
    waits = set(db.topic_holds()) - set(db.topic_holds(lasting=True))
    return sum(((known or {}).get(t["id"]) or intake(t)).ready for t in db.list_all_topics()
               if t["id"] in waits and t.get("status") == "queued")


def check(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> None:
    """The nightly count of ready topics: two a day from TWO_FROM, one a day under ONE_UNDER, said when it changes."""
    from .notifications import say
    state, now = _setting(db, STATE), now or datetime.now(UTC)
    day = post_schedule.day_slots(now.astimezone(post_schedule.tz()).date())
    if state.get("allowed") != 2 or len(day) < 2:
        return
    ready, unread = ready_topics(db)
    if _setting(db, STATE).get("allowed") != 2:   # tapped while the topics were counted
        return
    before = state.get("two") is True
    # a record that could not be read tonight is no topic lost: two a day goes on until it can be
    after = ready >= TWO_FROM or (before and ready + unread >= ONE_UNDER)
    _change(db, two=after, ready=ready, at=now.isoformat())
    if after == before:
        if after:
            _compare(db, notify, now)
        return
    _change(db, **({"since": now.isoformat()} if after else {"since": "", "one_since": now.isoformat()}))
    rest = spaced_topics(db)
    apart = f" ({rest} of them wait{'s' if rest == 1 else ''} for a clear day)" if rest else ""
    text = (f"🎬 <b>Two Reels a day from today</b>: {ready} topics are ready{apart}. It goes back to "
            f"one a day under {ONE_UNDER}." if after else
            f"🎬 <b>One Reel a day again</b>: {ready} topic{' is' if ready == 1 else 's are'} ready{apart}. Two a day "
            f"come back at {TWO_FROM}. Booked Reels keep their times.") + moved(db)
    say(notify, text, group="info", key="reels-per-day", replace=True,
        actions=[{"text": "🎬 Reels a day", "callback_data": "v2.reels:"}])


def moved(db: Any) -> str:
    """Said when one or two a day changes: the waiting carousels take other slots then ("": none waits)."""
    n = sum(p["kind"] == "carousel" for p in db.list_scheduled_posts(("waiting",)))
    who = "carousel moves" if n == 1 else "carousels move"
    return f" {n} waiting {who} to other times: The week, under Posting, shows them." if n else ""


def _compare(db: Any, notify: Callable[..., Any], now: datetime) -> None:
    """The project's rule: more often only while the reach of each post holds. From COMPARE_DAYS at two a day, once and
    quietly, how reach (or views, where a platform gives no reach) and watch time compare with the days at one a day
    before, at most COMPARE_DAYS of them, each Reel one day after it posted. While no platform has enough Reels on both
    sides it is tried again each night. It is for you to read: nothing switches by it."""
    from statistics import median

    from . import audience
    from .notifications import say
    state = _setting(db, STATE)
    since, one = post_schedule._parse(state.get("since")), post_schedule._parse(state.get("one_since"))
    span = timedelta(days=COMPARE_DAYS)
    if since is None or state.get("compared") == state["since"] or now < since + span + timedelta(days=2):
        return
    start = max(since - span, one) if one else since - span
    posted = audience.published_at(db)
    found: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for run, platform, measured in audience.first_day(db):
        at = posted.get(run)
        if at is not None and at >= start:
            found.setdefault((platform, at >= since), []).append(measured)
    lines, compared = [], False
    for platform in ("instagram", "facebook", "youtube"):
        def side(key: str, two: bool, platform: str = platform) -> list[float]:
            return [m[key] for m in found.get((platform, two), []) if m.get(key) is not None]
        parts = []
        for keys, unit in ((("reach", "views"), ""), (("avg_s",), " s")):
            for key in keys:
                was, is_ = side(key, False), side(key, True)
                if min(len(was), len(is_)) >= COMPARE_FROM:
                    before, after = (audience.compact(median(v), unit) for v in (was, is_))
                    parts.append(f"{'watched' if key == 'avg_s' else key} {before} before ({_reels(was)}), {after} now "
                                 f"({_reels(is_)})")
                    break
        n = [max(len(side("reach", two)), len(side("views", two))) for two in (False, True)]
        compared = compared or bool(parts)
        lines.append(f"• {audience.PLATFORM_NAMES[platform]}: " + (
            "; ".join(parts) or (f"too few Reels measured ({n[0]} before, {n[1]} now)" if any(n) else "no figures")))
    if not compared:
        return
    _change(db, compared=state["since"])
    say(notify, f"🎬 <b>{(now - since).days} days at two Reels a day</b>, against the {_days((since - start).days)} "
                "at one a day before. The middle Reel, one day after it posted:\n\n" + "\n".join(lines)
        + "\n\nTwo a day is worth it only while each Reel's reach holds.", group="info", key="reels-compared",
        silent=True, replace=True, actions=[{"text": "🎬 Reels a day", "callback_data": "v2.reels:"}])


def _reels(values: list[float]) -> str:
    return f"{len(values)} Reel{'' if len(values) == 1 else 's'}"


def _days(n: int) -> str:
    return f"{n} day{'' if n == 1 else 's'}"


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
    day, and on any later day a Reel was booked at the carousel's own time (two a day then, or your own time)."""
    pair = two(db)
    held = set() if pair else _moments(db.list_scheduled_posts(("pending", "published")))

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


def claim(db: Any, chosen: dict[str, str], *, connection=None) -> None:
    db.set_setting(SECOND, json.dumps({**chosen, "day": _today(datetime.now(UTC)).isoformat(),
                                       "at": datetime.now(UTC).isoformat()}),
                   **({"connection": connection} if connection is not None else {}))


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
    # An open review, and an approved Reel that is not booked yet (your Undo time, then its booking), each still need
    # one of today's slots that a booking made after the Undo time still reaches; the last one is the second's.
    unbooked = [r[0] for r in _query(db, "SELECT a.topic_id FROM approvals a JOIN runs r ON r.run_id = a.run_id WHERE "
                "a.decision = 'approved' AND r.status IN ('pending_approval', 'approved') AND NOT EXISTS (SELECT 1 "
                "FROM scheduled_posts p WHERE p.run_id = a.run_id AND p.kind = 'reel')")]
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
    unread = today.isoformat() if why is None else ""
    if _setting(db, STATE).get("unread", "") != unread:
        _change(db, unread=unread)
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
        _skip(db, today, "no ready topic fits beside today's other Reels (it needs another region and theme, and a "
                         "sensitive topic a clear day from another sensitive one)")
        return None
    return {"topic": topic["id"], "slot": slot.isoformat()}


def _skip(db: Any, today: date, why: str, notify: Callable[..., Any] | None = None) -> None:
    log.info("No second episode today: %s.", why)
    db.set_setting(SECOND, json.dumps({"day": today.isoformat(), "why": why}))
    state = _setting(db, STATE)
    said = f"{today:%Y-%m} {why.split(':')[0]}"
    if notify and state.get("said") != said:   # once a month for each cap; the screen says it every day
        from .notifications import say
        _change(db, said=said)
        say(notify, f"🎬 <b>No second episode for now</b>: {why}. The first one of each day goes on as usual.",
            group="info", key="second-episode", replace=True,
            actions=[{"text": "🎬 Reels a day", "callback_data": "v2.reels:"}])


def _topic(db: Any, others: list[dict[str, Any]], slot: datetime) -> dict[str, Any] | None:
    from . import topic_intake
    from .anniversaries import season_day
    from .db import QueueEmpty
    try:
        ranked = db.ranked_topics()
    except QueueEmpty:
        return None

    day = slot.astimezone(post_schedule.tz()).date()   # it posts today: one planned for a later day is left for it

    def unlike(t: dict[str, Any], key: str) -> bool:
        return str(t.get(key) or "").casefold() not in {str(o.get(key) or "").casefold() for o in others}
    states = topic_intake.states([t for t in ranked if unlike(t, "region_group") and unlike(t, "sub_theme") and not (
        t.get("sensitivity") and any(o.get("sensitivity") for o in others)) and season_day(t, day) in (None, day)])
    return next((t for t in topic_intake.in_order([t for t in ranked if t["id"] in states], states)
                 if states[t["id"]].ready and not db.topic_problem(t["id"], slot, spacing_only=True)), None)


# ------------------------------------------------------------------ money
def _too_dear(db: Any, quota: Callable[[], Any], now: datetime, a_day: float = A_DAY) -> str | None:
    """Why a second episode would leave too little for the first ones of the coming days ("" when it would not), from
    what the last RECORD_DAYS days cost for each episode reviewed, everything around them included but the checking of
    ideas, which is no episode's cost (rc93). None: not known. `a_day`: the episodes a day money is kept for."""
    from .db import CLAUDE_CAP_ROWS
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
             CLAUDE_CAP_ROWS, ()),
            ("the OpenAI cap", config.OPENAI_MONTHLY_BUDGET_USD, "llm_usage", "SUM(cost_usd)",
             "task LIKE 'openai-fallback:%'", ()),
            ("the AI pictures and motion cap", config.MEDIA_MONTHLY_BUDGET_USD, "media_usage", "SUM(cost_usd)", media,
             (*MEDIA_CAP_EXCLUDED_PROVIDERS, *MEDIA_CAP_EXCLUDED_STAGES))]
    from . import claude_first
    if claude_first.on(db):   # at its cap Gemini goes on, so it keeps no episode back
        caps = [c for c in caps if c[0] != "the Claude cap"]
    caps, voice = [c for c in caps if c[1] > 0], quota()
    if voice is None:
        return None
    since = (now - timedelta(days=RECORD_DAYS)).isoformat()
    episodes = _query(db, "SELECT COUNT(DISTINCT topic_id) FROM approvals WHERE created_at >= ?", (since,))[0][0]
    if (caps or voice) and episodes < RECORD_EPISODES:
        return NOT_KNOWN
    month = now.astimezone(UTC).strftime("%Y-%m")
    left = calendar.monthrange(now.astimezone(UTC).year, now.astimezone(UTC).month)[1] - now.astimezone(UTC).day
    for name, cap, table, cost, where, args in caps:
        total = f"SELECT COALESCE({cost}, 0) FROM {table} WHERE {where} AND "
        episode = "COALESCE(stage, '') <> 'ideas' AND created_at >= ?"
        each = _query(db, total + episode, (*args, since))[0][0] / episodes
        spent = _query(db, total + "substr(created_at, 1, 7) = ?", (*args, month))[0][0]
        need = each * (a_day * left + MORE)
        if each and spent + need > cap:
            return (f"{name}: ${spent:.2f} of ${cap:.2f} is spent this month, and ${need:.2f} is kept for "
                    + _kept(left, "left"))
    if voice:
        each = _query(db, "SELECT COALESCE(SUM(units), 0) FROM media_usage WHERE provider LIKE 'elevenlabs%' AND "
                          "created_at >= ?", (since,))[0][0] / episodes
        resets = float(voice.get("resets") or now.timestamp() + 31 * 86400)   # not said: as far off as it can be
        days = max(0, math.ceil((resets - now.timestamp()) / 86400))
        free = int(voice.get("limit") or 0) - int(voice.get("used") or 0)
        need = each * (a_day * days + MORE)
        if each and free < need:
            return (f"the voice plan: {max(0, free):,} credits are left, and {need:,.0f} are kept for "
                    + _kept(days, "until it resets"))
    return ""


def _kept(days: int, which: str) -> str:
    if not days:
        return "today's own episodes"
    return f"the first episode{'' if days == 1 else 's'} of the {_days(days)} {which}"


# ------------------------------------------------------------------ the screen
def screen(db: Any) -> tuple[str, list[list[dict[str, str]]]]:
    from .local_time import show
    state, second = _setting(db, STATE), _setting(db, SECOND)
    most = 2 if state.get("allowed") == 2 else 1
    lines = ["🎬 <b>Reels a day</b>", "", f"Now: <b>{'two' if two(db) else 'one'}</b> · you allow "
             + ("one." if most == 1 else "up to two.")]
    if most == 2:
        lines += ["", f"Two a day start by themselves when {TWO_FROM} topics are ready, and one a day comes back under "
                      f"{ONE_UNDER}. The ready topics are counted each night, with the sensitive ones that "
                      "only wait for a clear day."]
        if state.get("at"):
            lines.append(f"Last count: {state.get('ready')} ready ({show(state['at'], '%a %d %b %H:%M %Z')}).")
        if second.get("day") == _today(datetime.now(UTC)).isoformat() and second.get("why"):
            lines += ["", f"No second episode today: {second['why']}."]
        elif state.get("unread") == _today(datetime.now(UTC)).isoformat():
            lines += ["", "No second episode yet today: the voice plan cannot be read. It is asked again every 10 "
                          "minutes."]
    row = [{"text": ("✅ " if most == n else "") + words, "callback_data": f"v2.reelset:{n}"}
           for n, words in ((1, "One a day"), (2, "Up to two"))]
    return "\n".join(lines), [row]
