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
as told. What the models cost counts towards the week's limit, as a real draft's does. Each day is kept as soon as it
is done, so a cancel loses nothing that was paid for, and a test that writes nothing leaves the drafts of the test
before it where they are.
"""
from __future__ import annotations

import html
import json
import logging
import secrets
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import fb_text_post as ft, fb_text_supply as supply, feed_budget, feed_reader, feed_switch, history_dates
from . import post_schedule
from .operator_jobs import JobCancelled, Refusal, checkpoint

log = logging.getLogger(__name__)

MOST = 3
ASK, GO = "v2.weektest", "v2.weektestgo"
RESOURCE = "fb-test-drafts"        # the job's kind (job_names.KINDS)
# {"made_at", "drafts": each day of the last test, "kept": {"made_at", "drafts"} the written drafts of the test before
# it, while the last one wrote none}; nothing else reads it
STORE = "fb_week_test"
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
        return (db.current_dry_run is True and db.current_promoted_only is True
                and db.get_setting(RUNS_DRY_KEY) == "true" and db.get_setting(POSTS_ONLY_PROMOTED_KEY) == "true")
    except Exception as e:  # noqa: BLE001 - not known: no leave
        log.debug("Whether this bot's runs are dry runs is not known: %s", e)
        return False


def held_up(db: Any, now: datetime) -> str:
    """Why no test draft may be written now, or "": asked before the question, the start and each draft."""
    from .control import is_paused
    if not allowed(db):
        return DRY_ONLY
    if is_paused(db):
        return "the bot is paused"
    return feed_budget.test_cost_problem(db, now) or feed_budget.braked(db, now)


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
    used = feed_budget.spent(db, now)
    left = max(0.0, feed_budget.WEEKLY_USD - used)
    token = secrets.token_urlsafe(6)
    initialize(db)
    put(db, CONSENT_NS, token, {"until": time.time() + CONSENT_SECONDS, "week": feed_budget.week_of(now)})
    lines = [
        f"🧪 <b>Write {n} test draft{'' if n == 1 else 's'} now?</b>", "",
        f"Up to {n} Facebook text post{'' if n == 1 else 's'}, one for each of the next days, by the same writer and "
        "through the same checks as a real draft. For this test the episodes of dry runs count as published, a day "
        "need not be a day of your plan, and each day with a date in history tells it.", "",
        "They are a test: shown here marked TEST, never offered for approval, never booked, never posted. They take no "
        "day from a real draft.", "",
        "Cost: each draft asks a writer, two fact checks and a second reader, and again where it is rewritten. A "
        f"draft that fails the checks is tried again from another topic, up to {ft.TRIES} drafts for a day: {n} "
        f"day{'' if n == 1 else 's'} can cost up to {n * ft.TRIES} drafts. It counts towards this week's limit for "
        f"writing posts and costs at most what is left of it, ${left:.2f} (${used:.2f} of "
        f"${feed_budget.WEEKLY_USD:.2f} used), and the draft being written when the limit is reached: the test stops "
        "there. This confirmation ends when the week ends. A new week needs a new confirmation.", "",
        "A video being made goes first. You can cancel it in Jobs: the days that are finished are kept."]
    rows = [[{"text": "✅ Write the test drafts", "callback_data": f"{GO}:{token}"}]]
    if _to_see(_stored(db)):
        rows.append([SEE])
    return "\n".join(lines), [*rows, [BACK]]


def answer(db: Any, command: str, args: str, start: Callable[[str], Any] | None, now: datetime | None = None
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
    if kept.get("week") != feed_budget.week_of(now):
        return _no("the week changed. Tap Draft now (test) again to check the new cost")
    if start is None:
        return _no("this bot cannot start the job")
    start(kept["week"])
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


_spending: dict[str, float] = {}   # {database: what the job running on it has cost so far, at list prices}


def reset_spend(db: Any) -> None:
    """A new job has no spend, including while its starting screen is drawn."""
    _spending[str(db.db_path)] = 0.0


def spent_by(db: Any) -> float:
    """What the test drafts' job of this process has cost so far, the draft being written included: its own model
    calls at the prices the week's limit counts them at (feed_budget.equivalent), so it is what the job has added to
    that counter. Its calls are booked to the feed's run, which the jobs' own figure leaves out (db.spend_since)."""
    return round(_spending.get(str(db.db_path), 0.0), 4)


def _charge(db: Any, usd: float | None) -> None:
    import math
    if usd is not None and math.isfinite(usd) and usd >= 0:
        key = str(db.db_path)
        _spending[key] = _spending.get(key, 0.0) + usd


def _count(db: Any) -> Callable[[str, int, int], None]:
    def count(model: str, tokens_in: int, tokens_out: int) -> None:
        try:
            _charge(db, feed_budget.equivalent(model, tokens_in, tokens_out))
        except Exception as e:  # noqa: BLE001 - a figure for the Cancel question never stops a model call
            log.debug("A test draft's model call was not counted: %s", e)
    return count


def job(db: Any, now: datetime | Callable[[], datetime] | None = None, *, confirmed_week: str | None = None) -> Screen:
    """Writes the test drafts and keeps each day in STORE as soon as it is done. Returns the result's screen. `now`:
    the time, or a clock: the days are those ahead when it begins, and each draft asks the time anew (a wait for a
    video can last past Monday, when a new confirmation is needed)."""
    from .ops import on_llm_call

    def clock() -> datetime:
        return now() if callable(now) else now or datetime.now(UTC)
    began = clock()
    week = feed_budget.week_of(began)
    if confirmed_week is not None and confirmed_week != week:
        raise Refusal("The week changed. Tap Draft now (test) again to check the new cost.")
    if why := held_up(db, began):
        raise Refusal(why[:1].upper() + why[1:])
    made_at = datetime.now(UTC).isoformat()
    reset_spend(db)
    drafts: list[dict[str, Any]] = []
    with supply.dry_runs_count(), on_llm_call(_count(db), charge=lambda usd: _charge(db, usd)):
        days = _days(db, began)
        made = supply.told(db)
        planned = _offers(db, days, made) if days else []
        tried: list[supply.Told] = []   # what this test wrote or failed on: no row says it, so the next tries are told
        for n, (slot, offer, only_here) in enumerate(planned):
            later = [supply.virtual(o, s) for s, o, _ in planned[n + 1:] if o]
            day = _one(db, slot, offer, clock, tried, later, week)
            if not offer:
                day["why"] = _nothing(db, slot, [*made, *tried, *later])
            elif only_here:
                day["only_here"] = only_here
            drafts.append(day)
            _keep(db, made_at, drafts)   # a cancel from here on loses nothing that was paid for
    if not drafts:
        _keep(db, made_at, drafts)
    written = sum(bool(d.get("text")) for d in drafts)
    log.info("Facebook test drafts: %s day(s) looked at, %s written, none of them a post.", len(drafts), written)
    return result(db)


def _keep(db: Any, made_at: str, days: list[dict[str, Any]]) -> None:
    """Keeps this test's days so far. While it has written no draft, the written drafts of the test before it stay
    ("kept"); its first written draft takes their place."""
    held = _stored(db)
    before = held.get("kept")
    if held.get("made_at") != made_at and (mine := [d for d in held.get("drafts") or [] if d.get("text")]):
        before = {"made_at": held.get("made_at"), "drafts": mine}
    out: dict[str, Any] = {"made_at": made_at, "drafts": days}
    if before and not any(d.get("text") for d in days):
        out["kept"] = before
    db.set_setting(STORE, json.dumps(out))


# Why an episode in turn gives a day nothing, in the order they are said (S4: each told apart)
HOLD, SPACED, NO_SHEET, TOLD, NO_NAME, NO_LEAD, NO_FORMAT = "hold", "spaced", "sheet", "told", "name", "lead", "format"
NOTHING = {
    HOLD: "on hold",
    SPACED: "a sensitive subject too close to another sensitive post",
    NO_SHEET: "without a fact sheet",
    TOLD: "with no fact left that no Reel or post has told",
    NO_NAME: "with untold facts whose sources' records name no publisher for a post to give",
    NO_LEAD: "with untold facts, none of them carried by a top source or two independent ones, as a post's first "
             "fact must be",
    NO_FORMAT: "with untold facts that fit no format",
}


def _why_not(db: Any, episode: supply.Episode, slot: datetime, day: date, told: list[supply.Told]) -> str:
    """Why this episode gives the day nothing (a key of NOTHING): asked of the supply's own rules, which it does not
    change."""
    if (db.get_topic_by_id(episode.topic_id) or {}).get("hold"):
        return HOLD
    sheet = supply.sheet_of(episode.topic_id)
    if not sheet.get("facts"):
        return NO_SHEET
    if supply.kept_off(db, episode, slot, told):
        return SPACED
    untold = ft.fresh_facts(db, episode.topic_id, sheet, supply.used_ids(db, episode, sheet, told, day), named=False)
    fresh = [f for f in untold if ft.source_names(f, sheet)]
    if not fresh:
        return NO_NAME if untold else TOLD
    return NO_FORMAT if any(ft.well_sourced(f) for f in fresh) else NO_LEAD


def _nothing(db: Any, slot: datetime, told: list[supply.Told]) -> str:
    """Why the supply has nothing for a day: no episode, every topic told lately, or what each episode in turn lacks
    (NOTHING), and what the calendar has for the day."""
    day = slot.astimezone(post_schedule.tz()).date()
    try:
        date = (", and the calendar's date in history for this day was told before or is a sensitive subject too "
                "close to another") if history_dates.on_day(day) else (
            ", and the calendar has no usable date in history for this day")
        if not supply.episodes(db):
            return "no episode is finished" + date
        turn = supply.rotation(db, day, told)
        if not turn:
            return (f"every finished episode's topic is told within {supply.TOPIC_DAYS} days of this day or is the "
                    "subject of a date told near it") + date
        found = Counter(_why_not(db, e, slot, day, told) for e in turn)
    except Exception as e:   # noqa: BLE001 - the plain reason stands
        log.debug("Why nothing fits %s is not known: %s", day, e)
        return "nothing left fits"
    if len(turn) == 1:
        return f"the one episode in turn cannot be told ({NOTHING[next(iter(found))]})" + date
    parts = ", ".join(f"{found[key]} {words}" for key, words in NOTHING.items() if found.get(key))
    return f"none of the {len(turn)} episodes in turn can be told ({parts})" + date


def _one(db: Any, slot: datetime, offer: Any, clock: Callable[[], datetime], tried: list[supply.Told],
         later: list[supply.Told], week: str) -> dict[str, Any]:
    """One day's test draft, or why it has none: up to fb_text_post.TRIES topics, as the planner tries them. Each try
    asks the time anew for the week's limit, once it is its turn to write."""
    out: dict[str, Any] = {"slot": slot.astimezone(UTC).isoformat(), "why": "nothing left fits"}
    for _ in range(ft.TRIES):
        if offer is None:
            break
        _video_first(db)
        sel, run, sheet, note = offer
        try:
            with _turn():
                at = clock()
                if feed_budget.week_of(at) != week:
                    return {**out, "why": "the week changed and a new cost confirmation is needed"}
                if why := held_up(db, at):
                    return {**out, "why": why}
                with feed_budget.metered(db, at, trial=True) as check_cost:
                    def before_call() -> None:
                        checkpoint()
                        check_cost()
                        if feed_budget.week_of(clock()) != week:
                            raise feed_budget.WeekChanged
                    with ft.heard_between(before_call):
                        text, _, problems, scores = ft.write_copy(db, sel, sheet, run, POST_KEY)
        except feed_budget.WeekChanged as exc:
            raise Refusal("The week changed. Confirm the cost for the new week before trying again.") from exc
        except feed_budget.CostUncertain as exc:
            raise Refusal("The test stopped. Check the last draft’s cost before trying again.") from exc
        except JobCancelled:   # heard while it waited for its turn or between a draft's steps: never an outage
            raise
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
            out.pop("problems", None)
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


def _kept(held: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """(when, the written drafts) of the test before the last one, while they are kept."""
    kept = held.get("kept")
    if not isinstance(kept, dict) or not isinstance(kept.get("drafts"), list):
        return "", []
    return str(kept.get("made_at") or ""), [d for d in kept["drafts"] if isinstance(d, dict) and d.get("text")]


def _to_see(held: dict[str, Any]) -> bool:
    """Whether See has anything to show: a draft, or a day without one whose failed rules or facts are named."""
    return bool(_kept(held)[1]) or any(d.get("text") or d.get("problems") or d.get("facts")
                                       for d in held.get("drafts") or [])


BRIEF, BRIEF_CHARS = 2, 90   # the failed rules a result's line names, and how much of each


def _brief(draft: dict[str, Any]) -> str:
    """The rules a day's last draft failed, in few words, for the result's line; See has them whole."""
    problems = [" ".join(str(p).split()) for p in draft.get("problems") or []]
    said = [p if len(p) <= BRIEF_CHARS else p[:BRIEF_CHARS - 1].rstrip() + "…" for p in problems[:BRIEF]]
    more = len(problems) - len(said)
    return (": " + "; ".join(said) + (f"; and {more} more" if more else "")) if said else ""


def result(db: Any) -> Screen:
    """The job's last screen: each day in a line (a day without a draft with the rules it failed), and the way to the
    drafts and to the reasons word for word."""
    from .telegram_ui import HOME
    held = _stored(db)
    drafts = held.get("drafts") or []
    n = sum(bool(d.get("text")) for d in drafts)
    lines = [f"🧪 <b>Test drafts: {n} written</b>", "A test: never offered for approval, booked or posted.", ""]
    for d in drafts:
        said = f"passed {len(d['checks'])} checks" if d.get("text") else (
            f"no draft, because {html.escape(d['why'] + _brief(d))}")
        lines.append(f"TEST · {_when(d['slot'])} · {_name(db, d) or 'nothing'} · {said}")
        if d.get("only_here"):
            lines.append(f"The planner would not have written it: {html.escape(d['only_here'])}.")
    if not drafts:
        lines.append("The text posts have no time in the settings.")
    when, kept = _kept(held)
    if kept:
        lines += ["", f"The {len(kept)} test draft{'' if len(kept) == 1 else 's'} written {_when(when)} "
                      f"{'is' if len(kept) == 1 else 'are'} kept."]
    # The job uses its own resource, so the bot delivers this keyboard directly.
    return "\n".join(lines), [*([[SEE]] if _to_see(held) else []), [BACK], [HOME]]


def _card(db: Any, d: dict[str, Any]) -> list[str]:
    """One day of a test, word for word: its draft with the checks it passed, or why it has none with the rules its
    last draft failed; either way what the second reader said, which model it was, and the facts with their sources."""
    lines = ["", f"<b>🧪 TEST · {_when(d['slot'])}</b>"]
    if name := _name(db, d):
        lines.append(f"📝 {name}")
    if d.get("text"):
        lines.append(ft._block(d["text"]))
        if d.get("only_here"):
            lines.append(f"In this test only. The planner would not have written it: {html.escape(d['only_here'])}.")
        lines.append("Passed: " + html.escape("; ".join(d["checks"])) + ".")
    else:
        lines.append(f"No draft, because {html.escape(d['why'])}.")
        lines += [f"• {html.escape(str(p))}" for p in d.get("problems") or []]
    lines += ft.read_lines(d)   # the second reader's scores, another format's reason, what needs care
    if d.get("reader"):         # its three answers and its model, as kept with the scores: nothing is assumed
        lines += [html.escape(x) for x in (feed_reader.flag_words(d["reader"]), feed_reader.model_words(d["reader"]))
                  if x]
    return lines + ft.fact_lines(d)


def shown(db: Any) -> Screen:
    """The last test, word for word, each day marked TEST; below it the drafts kept from the test before, if any."""
    held = _stored(db)
    if not held or not (held["drafts"] or _kept(held)[1]):
        return "🧪 <b>Test drafts</b>\n\nNone was written yet.", [[BACK]]
    lines = ["🧪 <b>TEST drafts</b>", f"Written {_when(held.get('made_at'))}. Not posts: never offered for approval, "
             "booked or posted."]
    for d in held["drafts"]:
        lines += _card(db, d)
    when, kept = _kept(held)
    if kept:
        lines += ["", f"<b>Kept from the test of {_when(when)}</b>"]
        for d in kept:
            lines += _card(db, d)
    return "\n".join(lines), [*([[BUTTON]] if allowed(db) else []), [BACK]]
