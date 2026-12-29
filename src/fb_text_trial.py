"""
src/fb_text_trial.py
====================
🧪 Draft now (test), on 📝 Facebook week of a bot whose runs are dry runs. Never on a bot that posts (`allowed`).

A dry-run bot publishes nothing, so none of its episodes is ever "published" and the planner
(fb_text_post.plan_drafts) finds nothing to tell: its screens stay empty and nobody sees what a draft looks like. The
test writes up to MOST text posts, one for each of the next days:

  the same supply   fb_text_supply.offer, with every rule of the rotation, the facts, the dates' own checks and the
                    care; for this job alone a finished dry run counts as a published episode
                    (fb_text_supply.dry_runs_count)
  every day         the days need not be days of your plan, and each day the calendar has a usable date for tells it:
                    the planner's own days and its dates-a-week rule (feed_switch.PLANS, fb_text_supply.DATES_A_WEEK)
                    are not changed and not applied here. Each draft the planner would not have written says so, with
                    the reason
  the same writer   fb_text_post.write_copy: the writer and every check of a real draft, so a rule added there holds
                    here too. Each draft names the checks it passed (fb_text_post.CHECKS), or what it failed on
  the same holds    nothing while the bot is paused or the week's limit is reached (feed_budget), one writer at a time
                    (fb_text_post._planning), and a video being made goes first. It does not ask whether text posts
                    are on: it writes no post

What it writes is no post. It is kept in a setting (STORE), never in scheduled_posts and never in the content ledger:
nothing that offers, books, swaps or posts can find it, it takes no day from a real draft, and none of its facts counts
as told. What the models cost counts towards the week's limit, as a real draft's does.
"""
from __future__ import annotations

import html
import json
import logging
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import fb_text_post as ft, fb_text_supply as supply, feed_budget, feed_switch, history_dates, post_schedule
from .operator_jobs import Refusal, checkpoint

log = logging.getLogger(__name__)

MOST = 3
ASK, GO = "v2.weektest", "v2.weektestgo"
RESOURCE = "fb-test-drafts"        # the job's kind (job_names.KINDS)
STORE = "fb_week_test"             # {"made_at", "drafts"}: the last test, and nothing else reads it
CONSENT_NS = "fbweek-test"         # telegram_state: one confirmation, used once
CONSENT_SECONDS = 300
AHEAD = timedelta(days=14)         # how far the next days of the plan are looked for
LOOK_AGAIN = 20.0                  # seconds between two looks whether the video that goes first is finished
POST_KEY = "fbtext:test"           # the ledger's name for a draft that is never recorded there
BUTTON = {"text": "🧪 Draft now (test)", "callback_data": f"{ASK}:"}
SEE = {"text": "🧪 See the test drafts", "callback_data": f"{ASK}:show"}
BACK = {"text": "← Back to the posts", "callback_data": "v2.week:"}
DRY_ONLY = "test drafts are written only on a bot whose runs are dry runs"
ONE_DATE = ("the planner tells one date a week, a second one only when it is a round anniversary or has more checked "
            "facts than a post needs, and one that fits the page loosely only in a week without another")
NO_PLAN_DAY = "it is not a day your plan has a text post on"
Screen = tuple[str, list[list[dict[str, str]]]]


def allowed(db: Any) -> bool:
    """Whether the runs of this bot are dry runs and it posts only what was promoted: never so on a bot that posts.
    Both are read as the bot or daemon recorded them at its start, and each must say so in so many words: one that is
    missing or unreadable is no leave (a database whose start could not write them is not known to be a dry-run
    bot's), and the bot's own setting (BOT_RUNS_DRY, dry by default) is not asked instead."""
    from .control import RUNS_DRY_KEY
    from .posting_view import POSTS_ONLY_PROMOTED_KEY
    try:
        return db.get_setting(RUNS_DRY_KEY) == "true" and db.get_setting(POSTS_ONLY_PROMOTED_KEY) == "true"
    except Exception as e:  # noqa: BLE001 - not known: no leave
        log.debug("Whether this bot's runs are dry runs is not known: %s", e)
        return False


def held_up(db: Any, now: datetime) -> str:
    """Why no test draft may be written now, or "": asked before the question, the start and each draft."""
    from .control import is_paused
    if not allowed(db):
        return DRY_ONLY
    return "the bot is paused" if is_paused(db) else feed_budget.braked(db, now)


def _days(db: Any, now: datetime) -> list[date]:
    """The next days a text post has a time on, whether or not your plan names them or a real draft waits for them:
    the test takes no day."""
    first = now.astimezone(post_schedule.tz()).date()
    days = (first + timedelta(days=n) for n in range(AHEAD.days))
    return [d for d in days if (at := ft.slot_at(d, db)) and at >= now + post_schedule.LEAD][:MOST]


_EVERY = dict(item.upper().split(":") for item in feed_switch.PLANS[feed_switch.EVERY])   # {"MON": "F1", ...}


def _offers(db: Any, days: list[date], made: list[supply.Told]) -> list[tuple[datetime, Any, str]]:
    """[(slot, what the day carries or None, why the planner would not have written it or "")]: a date wherever the
    calendar has one, else the format of the day in your plan, of the plan of every day, or a detail."""
    mine = ft.slot_days(db)
    out: list[tuple[datetime, Any, str]] = []
    so_far = list(made)
    writes, dates = _planner_s(db, days, made)
    for day in days:
        slot = supply._slot(db, day)
        name = post_schedule.WEEKDAYS[day.weekday()]
        entry = next((e for fit in history_dates.FITS if (e := supply.date_for(db, day, slot, so_far, fit))), None)
        offer = supply.offer(db, slot, mine.get(name) or _EVERY.get(name.upper(), ft.FALLBACK), so_far, entry)
        if offer:
            so_far.append(supply.virtual(offer, slot))
        out.append((slot, offer, "" if not offer else NO_PLAN_DAY if day not in writes else ONE_DATE if (
            offer[0].entry and day not in dates) else ""))
    return out


def _planner_s(db: Any, days: list[date], made: list[supply.Told]) -> tuple[set[date], set[date]]:
    """(the days of these days' weeks the planner writes a text post on, those of them it tells a date on):
    fb_text_supply.plan's own two steps, asked and never changed."""
    mine = ft.slot_days(db)
    weeks = {d - timedelta(days=d.weekday()) + timedelta(days=n) for d in days for n in range(7)}
    writes = {d for d in weeks if d >= days[0] and ft.slot_at(d, db) and (
        post_schedule.WEEKDAYS[d.weekday()] in mine or len(mine) >= supply.EVERY_DAY)}
    return writes, set(supply.week_dates(db, sorted(writes), made))


def _no(why: str) -> Screen:
    return f"🧪 <b>No test drafts now</b>\n\n{html.escape(why[:1].upper() + why[1:])}.", [[BACK]]


# ------------------------------------------------------------------ the question
def ask(db: Any, now: datetime) -> Screen:
    """What the test does and what it costs, with its confirmation."""
    from .telegram_state import initialize, put
    if why := held_up(db, now):
        return _no(why)
    days = _days(db, now)
    if not days:
        return _no("the text posts have no time in the settings, so there is no day to write for")
    n = len(days)
    token = secrets.token_urlsafe(6)
    initialize(db)
    put(db, CONSENT_NS, token, {"until": time.time() + CONSENT_SECONDS})
    lines = [
        f"🧪 <b>Write {n} test draft{'' if n == 1 else 's'} now?</b>", "",
        f"Up to {n} Facebook text post{'' if n == 1 else 's'}, one for each of the next days, by the same writer and "
        "through the same checks as a real draft. For this test the episodes of dry runs count as published, a day "
        "need not be a day of your plan, and each day with a date in history tells it.", "",
        "They are a test: shown here marked TEST, never offered for approval, never booked, never posted. They take no "
        "day from a real draft.", "",
        f"Cost: the model calls of {n} real draft{'' if n == 1 else 's'} (a writer, two fact checks and a second "
        "reader each; a rewrite asks again). It counts towards this week's limit for writing posts: "
        f"${feed_budget.spent(db, now):.2f} of ${feed_budget.WEEKLY_USD:.2f} used so far, and the test stops at the "
        "limit.", "",
        "A video being made goes first. You can cancel it in Jobs."]
    rows = [[{"text": "✅ Write the test drafts", "callback_data": f"{GO}:{token}"}]]
    if _stored(db):
        rows.append([SEE])
    return "\n".join(lines), [*rows, [BACK]]


def answer(db: Any, command: str, args: str, start: Callable[[], Any] | None, now: datetime | None = None
           ) -> Screen | None:
    """The question, the last test's drafts ("show") and the confirmation. None: the job draws its own screen."""
    from .telegram_state import initialize, take
    now = now or datetime.now(UTC)
    if command != GO:
        return shown(db) if args.strip() == "show" else ask(db, now)
    if why := held_up(db, now):
        return _no(why)
    initialize(db)
    kept = take(db, CONSENT_NS, args.strip()) if args.strip() else None
    if not isinstance(kept, dict) or time.time() >= float(kept.get("until") or 0):
        return _no("this confirmation was used or ran out. Tap Draft now (test) again")
    if start is None:
        return _no("this bot cannot start the job")
    start()
    return None


# ------------------------------------------------------------------ the job
def _video_first(db: Any) -> None:
    checkpoint()
    while db.get_active_progress() is not None:
        time.sleep(LOOK_AGAIN)
        checkpoint()


@contextmanager
def _turn() -> Iterator[None]:
    """One writer of drafts at a time (the planner's passes, the swaps, this): waited for where a cancel is heard."""
    while not ft._planning.acquire(timeout=1.0):
        checkpoint()
    try:
        yield
    finally:
        ft._planning.release()


def job(db: Any, now: datetime | None = None) -> Screen:
    """Writes the test drafts and keeps them in STORE. Returns the result's screen."""
    now = now or datetime.now(UTC)
    if why := held_up(db, now):
        raise Refusal(why[:1].upper() + why[1:])
    drafts: list[dict[str, Any]] = []
    with supply.dry_runs_count():
        days = _days(db, now)
        made = supply.told(db)
        planned = _offers(db, days, made) if days else []
        tried: list[supply.Told] = []   # what this test wrote or failed on: no row says it, so the next tries are told
        for n, (slot, offer, only_here) in enumerate(planned):
            later = [supply.virtual(o, s) for s, o, _ in planned[n + 1:] if o]
            drafts.append(_one(db, slot, offer, now, tried, later))
            if not offer:
                drafts[-1]["why"] = _nothing(db, slot, [*made, *tried, *later])
            elif only_here:
                drafts[-1]["only_here"] = only_here
    db.set_setting(STORE, json.dumps({"made_at": datetime.now(UTC).isoformat(), "drafts": drafts}))
    written = sum(bool(d.get("text")) for d in drafts)
    log.info("Facebook test drafts: %s day(s) looked at, %s written, none of them a post.", len(drafts), written)
    return result(db)


def _nothing(db: Any, slot: datetime, told: list[supply.Told]) -> str:
    """Why the supply has nothing for a day, as far as it can be told apart."""
    day = slot.astimezone(post_schedule.tz()).date()
    date = ", and the calendar has no usable date in history for the day that was not told"
    try:
        if not supply.episodes(db):
            return "no episode is finished" + date
        if not supply.rotation(db, day, told):
            return f"every episode's topic is told within {supply.TOPIC_DAYS} days of it or kept off it" + date
    except Exception as e:   # noqa: BLE001 - the plain reason stands
        log.debug("Why nothing fits %s is not known: %s", day, e)
        return "nothing left fits"
    return ("no episode in turn has a fact left that fits a format and that no Reel or post has told (a first fact "
            "needs a top source or two independent ones)" + date)


def _one(db: Any, slot: datetime, offer: Any, now: datetime, tried: list[supply.Told], later: list[supply.Told]
         ) -> dict[str, Any]:
    """One day's test draft, or why it has none: up to fb_text_post.TRIES topics, as the planner tries them."""
    out: dict[str, Any] = {"slot": slot.astimezone(UTC).isoformat(), "why": "nothing left fits"}
    for _ in range(ft.TRIES):
        if offer is None:
            break
        _video_first(db)
        if why := held_up(db, now):
            return {**out, "why": why}
        sel, run, sheet, note = offer
        try:
            with _turn(), feed_budget.metered(db, now):
                text, _, problems, scores = ft.write_copy(db, sel, sheet, run, POST_KEY)
        except Exception as e:   # noqa: BLE001 - an outage costs this day; the others go on
            log.exception("A Facebook test draft for %s could not be written.", slot.isoformat())
            return {**out, "why": ft.why_not_written(e)}
        told = supply.virtual(offer, slot)
        out.update(format=sel.format.code, run_id=sel.run_id, topic_id=sel.topic_id, format_note=note, care=sel.care,
                   reader=scores, facts=[{k: f.get(k) for k in ft.KEPT_OF_A_FACT} for f in sel.facts])
        if sel.entry:
            out["entry"] = {k: sel.entry.get(k) for k in ft.KEPT_OF_A_DATE}
        if text:
            tried.append(told)
            out.pop("why")
            return {**out, "text": text, "checks": [c for c in ft.CHECKS if not (sel.entry and c == ft.EVIDENCE)]}
        told.status = ft.SKIPPED   # a draft that failed the checks keeps its topic off the day (fb_text_supply._failed)
        tried.append(told)
        out.update(why="the writer's drafts failed the checks", problems=problems[:8])
        offer = ft.another(db, slot, offer, [*tried, *later])
    return out


# ------------------------------------------------------------------ what it wrote
def _stored(db: Any) -> dict[str, Any]:
    try:
        held = json.loads(db.get_setting(STORE) or "{}")
    except ValueError:
        return {}
    return held if isinstance(held, dict) and isinstance(held.get("drafts"), list) else {}


def _when(iso: Any) -> str:
    at = post_schedule._parse(iso)
    return html.escape(post_schedule.fmt(at)) if at else "?"


def _name(db: Any, draft: dict[str, Any]) -> str:
    from .fb_text_week import about
    fmt = ft.ALL_FORMATS.get(draft.get("format") or "")
    return html.escape(f"{fmt.name}: {about(db, draft)}") if fmt and draft.get("run_id") else ""


def result(db: Any) -> Screen:
    """The job's last screen: each day in a line, and the way to the drafts."""
    held = _stored(db)
    drafts = held.get("drafts") or []
    n = sum(bool(d.get("text")) for d in drafts)
    lines = [f"🧪 <b>Test drafts: {n} written</b>", "A test: never offered for approval, booked or posted.", ""]
    for d in drafts:
        said = f"passed {len(d['checks'])} checks" if d.get("text") else f"no draft, because {html.escape(d['why'])}"
        lines.append(f"TEST · {_when(d['slot'])} · {_name(db, d) or 'nothing'} · {said}")
        if d.get("only_here"):
            lines.append(f"The planner would not have written it: {html.escape(d['only_here'])}.")
    if not drafts:
        lines.append("The text posts have no time in the settings.")
    return "\n".join(lines), [*([[SEE]] if n else []), [BACK]]


def shown(db: Any) -> Screen:
    """The last test's drafts, word for word, each marked TEST with the checks it passed."""
    held = _stored(db)
    if not held:
        return "🧪 <b>Test drafts</b>\n\nNone was written yet.", [[BACK]]
    lines = ["🧪 <b>TEST drafts</b>", f"Written {_when(held.get('made_at'))}. Not posts: never offered for approval, "
             "booked or posted."]
    for d in held["drafts"]:
        lines += ["", f"<b>🧪 TEST · {_when(d['slot'])}</b>"]
        if name := _name(db, d):
            lines.append(f"📝 {name}")
        if not d.get("text"):
            lines.append(f"No draft, because {html.escape(d['why'])}.")
            lines += [f"• {html.escape(str(p))}" for p in d.get("problems") or []]
            continue
        lines.append(ft._block(d["text"]))
        if d.get("only_here"):
            lines.append(f"In this test only. The planner would not have written it: {html.escape(d['only_here'])}.")
        lines.append("Passed: " + html.escape("; ".join(d["checks"])) + ".")
        lines += ft.read_lines(d)   # the second reader's scores, another format's reason, what needs care
        if d.get("reader"):   # a draft that holds something back or calls an open question settled does not pass
            lines.append(f"The second reader also says: humour {'yes' if d['reader'].get('humour') else 'no'}; holds "
                         "something back no; calls an open question settled no.")
        lines += ft.fact_lines(d)
    return "\n".join(lines), [*([[BUTTON]] if allowed(db) else []), [BACK]]
