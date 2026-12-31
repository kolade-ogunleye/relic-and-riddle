"""
src/openai_tier.py
==================
What stands around every OpenAI call (rc104, operator 2026-12-29): which tasks OpenAI may take, which model answers
which task, what it may spend, and when nobody waits for it. The requests themselves are src/openai_llm.py's.

Off at install. OPENAI_FALLBACK in the settings allows it, and the bot's switch has three places:
- never set (an install, and a host that had rc-openai's last tier): OpenAI is the last tier only, behind Gemini and
  the Claude fallback, and OPENAI_MODEL answers every call it takes, as in rc103. The day's brake, a rest after a
  failure and the cheaper models are not part of it (`limited`). What differs from rc103 in this place, all of it:
  1. `refused`: a prompt with a picture, a task whose limits were set on Gemini's answers, a task that searches the
     web and a task that is not on the list of text tasks are not given to OpenAI (rc103 gave it any call).
  2. `hold`: the most a request may cost is set aside against the month's cap before it is sent, together with the
     requests under way, and one that might pass the cap is not sent (rc103 sent until the cap was spent, and could
     pass it). A cap below one request's hold serves no such request: the page says so (`lines`). With it: a hold
     whose process died or whose answer lacks trustworthy usage is booked at the full reservation.
     An unreadable spending record blocks further paid requests.
  3. An OPENAI_MODEL the price table does not know is not asked (rc103 asked it and counted the dearest price).
  4. A job's own stop (a cancel, its limit of money or time: llm.before_request) is asked before the request.
  5. A script any OpenAI model wrote is not checked by OpenAI (openai_llm.wrote; rc103 looked at OPENAI_MODEL only).
  6. What does not change a run: a failure is kept for the page, the page and its switch exist, and a measurement
     the operator starts on the development bot may ask OpenAI inside a limit of its own.
- "on", set only by the confirmed question on its page (`may_switch_on`: the settings allow it, every model has a
  price, and the newest writer comparison holds a PASS for the models that would write): second in line. With Claude
  first on, the order of one text call is Claude, OpenAI, free Gemini, billed Gemini: OpenAI takes a call when Claude
  is out of credit, capped, rate-limited or unavailable (src/free_llm.call), and TASK_MODELS says which model answers.
  The models it was confirmed for are kept with the switch: with other models in the settings, or once the newest
  comparison that decided for them is no PASS, it is the last tier only again and the page says why (`not_second`).
- "off": no call of a run goes to it.

- ALLOWED says which tasks OpenAI may take: text only. A prompt with a picture in it, a task whose limits were set on
  Gemini's answers (claude_first.THRESHOLDS_ON_GEMINI) and a task that searches the web never go to it, in either
  position (`refused`). A task enters PICTURES_MEASURED only after /openai pictures passed for it; the web-search tasks
  have no OpenAI call in the pipeline at all. LAST_TIER_ONLY are text tasks it takes as the last tier and never as the
  second.
- TASK_MODELS says which model answers which task once it is switched on: the top one writes and checks facts, a
  cheaper one takes the small tasks. A name the price table does not know keeps the tier off (`unknown_models`): its
  cost could not be counted.
- The money, as Claude's: `hold` reserves the most a request may cost before it is sent, in one transaction with what
  every other process holds, and the real cost takes its place. Two limits: the cap of the calendar month
  (OPENAI_MONTHLY_BUDGET_USD, 0 = never call) and, once switched on, the brake of the day. A request whose process
  died is booked at the most it may have cost. The measurements (src/openai_eval.py, /openai compare) each have a
  limit of their own, so the day's brake does not count them; the month's cap does.
- Once switched on: after a clear sign that OpenAI is out nobody waits for it for a while (`note_failure`): small and
  large calls rest apart, longer each time, and it is asked again by itself. A call somebody waits for starts no rest.
"""
from __future__ import annotations

import contextvars
import html
import json
import logging
import math
import re
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import config
from .llm import BudgetExceeded, LLMError

log = logging.getLogger(__name__)

SWITCH, BRAKE, STATE, HOLD = "openai:switch", "openai:brake_usd", "openai:state", "openai:hold:"
SWITCHED_FOR = "openai:switched_on_for"   # the writing models and the ideas model shown in the question
# Dollars a day. The least is above what one writing request of the top model is held at (`writing_hold`: $1.64 and its
# input at the prices of 2026-12-08), so no brake that can be chosen serves none of them; the page says so should a
# dearer model ever make it too small (`lines`).
BRAKE_RANGE = (2, 50)
WRITER_TOKENS = 16_000                # the visible answer a writing request may ask for (free_llm's default)
HOLD_MINUTES = 25                   # a hold outlives any request; one older belongs to a process that died
USED_UP = 0.25                        # dollars: with less than this left, a limit counts as reached
LIGHT_TIMEOUT, HEAVY_TIMEOUT, WAITED_TIMEOUT = 90.0, 300.0, 45.0   # seconds before Gemini is asked, as Claude's
OF_THE_DAY = "brake for the day"
LIGHT, HEAVY, WAITED_FOR = "light", "heavy", "interactive"
# The first rest of a class, doubled each time it fails again without an answer between, at most LONGEST_REST
_FIRST_REST = {"outage": timedelta(minutes=10), "busy": timedelta(minutes=2)}
LONGEST_REST = timedelta(hours=1)
# The same for every model and every size of call, so they rest together
_FOR_ALL = {"credit": timedelta(hours=1), "limit": timedelta(hours=1), "key": timedelta(hours=1)}
# A model OpenAI said it does not have rests by its own name: the calls of the other models go on
MODEL, MODEL_REST = "model:", timedelta(hours=1)
ERROR_CHARS = 160                     # of the last error, as the screen shows it

# ------------------------------------------------------------------ which model answers which task
TOP, MID, SMALL = "top", "mid", "small"
# task: (its large calls, its small calls). Writing and every fact check are the top model's. What is not here is the
# top model's too: a task gets a cheaper one only by a row of its own.
TASK_MODELS: dict[str, tuple[str, str]] = {
    "script_writing": (TOP, SMALL),          # the drafts; its small calls are the copy edit and the shortening
    "fact_sheet": (TOP, TOP),
    "trace_check": (TOP, TOP),
    "trace_check_act": (TOP, TOP),
    "evidence_check": (TOP, TOP),
    "second_check": (TOP, TOP),
    "own_quotes": (TOP, TOP),
    "idea_check": (MID, SMALL),
    "feed_reader": (MID, SMALL),
    "prevoice_lines": (SMALL, SMALL),
    "sound_plan": (SMALL, SMALL),
    "music_mood": (SMALL, SMALL),
    "chapter_retitle": (SMALL, SMALL),
    "beat_queries": (SMALL, SMALL),
    "beat_gap_queries": (SMALL, SMALL),
}


def _names(top: str = "") -> dict[str, str]:
    top = top or config.OPENAI_MODEL
    return {TOP: top, MID: config.OPENAI_MID_MODEL or top, SMALL: config.OPENAI_LIGHT_MODEL or top}


def model_for(task: str = "", task_class: str = "heavy", top: str = "") -> str:
    """The model TASK_MODELS names for `task`'s call of this size. `top`: another model in the top one's place (a
    comparison's arm that measures it there)."""
    large, small = TASK_MODELS.get(task, (TOP, TOP))
    return _names(top)[small if task_class == "light" else large]


def model_now(task: str = "", task_class: str = "heavy", db: Any = None) -> str:
    """The model that answers this call of a run now. Switched on: the one its row names, the routing the writer
    comparison passed. Not switched on (the last tier, as rc103 had it): OPENAI_MODEL for every call, so no cheaper
    model answers anything before it was measured and confirmed."""
    return model_for(task, task_class) if second(db) else config.OPENAI_MODEL


def writing_models(top: str = "") -> dict[str, str]:
    """Who writes a script's large and small calls: what a comparison's arm writes with, what its PASS stands for."""
    return {size: model_for("script_writing", size, top) for size in (HEAVY, LIGHT)}


def unknown_models(top_only: bool = False) -> list[str]:
    """The configured models the price table has no price for. Any of them keeps the tier off. `top_only`: of
    OPENAI_MODEL alone, the one model asked while OpenAI is not switched on."""
    from .openai_llm import PRICES
    names = [config.OPENAI_MODEL] if top_only else list(dict.fromkeys(_names().values()))
    return [m for m in names if m and m not in PRICES]


# ------------------------------------------------------------------ which task may go to OpenAI
# Text tasks. UNNAMED is a call nobody gave a name (an /issue's sorting, a topic's subjects; the records call it
# "other"): as text it may go, with a picture in it it is refused like any other.
UNNAMED = ("", "other")
ALLOWED = frozenset({*UNNAMED, "script_writing", "fact_sheet", "trace_check", "trace_check_act", "evidence_check",
                     "second_check", "own_quotes", "idea_check", "feed_reader", "prevoice_lines", "sound_plan",
                     "music_mood", "chapter_retitle", "beat_queries", "beat_gap_queries"})
# Their evidence is what a search brought, with its own price and limit, set for Gemini's Google Search
WEB_SEARCH = frozenset({"topic_proposals", "policy_watch", "fact_check", "idea_search"})
# A picture task enters here, and leaves claude_first.THRESHOLDS_ON_GEMINI, only after both providers were measured on
# the same pictures against answers a person fixed (/openai pictures) and the pass mark held
PICTURES_MEASURED: frozenset[str] = frozenset()
# Text tasks OpenAI takes as the last tier, as rc103 did, and never as the second. An intended exclusion from the
# second position: a Facebook text post is published as written, its writer was not part of the writer comparison
# (which measures scripts), and Gemini has written every one so far. It enters ALLOWED only with a measurement of
# its own.
LAST_TIER_ONLY = frozenset({"fb_text_post"})


def refused(task: str, pictures: bool = False, second: bool = False) -> str:
    """Why OpenAI does not take this call in the pipeline, "" when it may. `second`: asked as the second in line,
    behind Claude and before Gemini; else as the last tier."""
    from .claude_first import THRESHOLDS_ON_GEMINI
    if task in WEB_SEARCH:
        return "tasks that search the web stay with Gemini until OpenAI's search was measured"
    if task in PICTURES_MEASURED:
        return ""
    if pictures:
        return "pictures stay with Gemini until both were measured"
    if task in THRESHOLDS_ON_GEMINI and task not in UNNAMED:   # an unnamed look at a picture was refused above
        return "its limits were set on Gemini's answers"
    if task in LAST_TIER_ONLY:
        return "it goes to OpenAI as the last tier only, never before Gemini" if second else ""
    if task not in ALLOWED:
        return "it is not one of the text tasks OpenAI may take"
    return ""


# ------------------------------------------------------------------ a measurement, and a comparison's writer
_measuring: contextvars.ContextVar[bool] = contextvars.ContextVar("openai_measuring", default=False)
_writer: contextvars.ContextVar[str] = contextvars.ContextVar("openai_writer", default="")
_written: contextvars.ContextVar[list[dict[str, str]] | None] = contextvars.ContextVar("openai_written", default=None)


@contextmanager
def measuring(writer: str = "") -> Iterator[list[dict[str, str]]]:
    """The calls inside belong to a measurement with a limit of its own: OpenAI may be asked while it is not switched
    on (nothing goes live before it was measured), the day's brake and a rest do not count, the month's cap does.
    `writer`: the OpenAI model that stands in the top one's place for the scripts written inside, by OpenAI alone
    (src/claude_compare.py); each call is sent to the model the live routing would send it to (`arm_model`). Gives the
    list of those calls as they are written: [{"class": "heavy" or "light", "model": its name}]."""
    calls: list[dict[str, str]] = []
    token, wrote, noted = _measuring.set(True), _writer.set(writer), _written.set(calls)
    try:
        yield calls
    finally:
        _measuring.reset(token)
        _writer.reset(wrote)
        _written.reset(noted)


def measured_now() -> bool:
    return _measuring.get()


def writer() -> str:
    """The OpenAI model in the top one's place for this thread's scripts in a comparison, else ""."""
    return _writer.get()


def arm_model(task_class: str = "heavy") -> str:
    """The model that writes this call of a comparison's OpenAI arm: the one `model_for` names for script_writing, as
    it would be live, with the arm's model in the top one's place. The call is noted for the result."""
    model = model_for("script_writing", task_class, top=_writer.get())
    if (calls := _written.get()) is not None:
        calls.append({"class": LIGHT if task_class == LIGHT else HEAVY, "model": model})
    return model


# ------------------------------------------------------------------ what was chosen
def _db() -> Any:
    from . import openai_llm
    return openai_llm._db()


def allowed() -> bool:
    """The settings allow it: OPENAI_FALLBACK, a key, a top model and a cap above zero."""
    from .openai_llm import available
    return bool(config.OPENAI_FALLBACK and cap() > 0 and config.OPENAI_MODEL
                and available())


def switch(db: Any = None) -> str:
    """The bot's switch: "on", "off", or "" while nobody has set it."""
    value = str((db or _db()).get_setting(SWITCH) or "").strip().lower()
    return value if value in ("on", "off") else ""


def switched_for(db: Any = None) -> dict[str, str]:
    """The exact model choices enabled by the operator."""
    try:
        got = json.loads((db or _db()).get_setting(SWITCHED_FOR) or "{}")
    except ValueError:
        return {}
    return {str(k): str(v) for k, v in got.items()} if isinstance(got, dict) else {}


def _writers(models: dict[str, str]) -> str:
    return f"{models.get(HEAVY) or 'no model'}, and {models.get(LIGHT) or 'no model'} for the small calls"


def not_second(db: Any = None) -> str:
    """Why OpenAI is switched on and still not second in line, "" when it is or when it is not switched on: the models
    that would write are not the ones the confirmed question showed, or the newest writer comparison that decided for
    them is no PASS any more. Written for the page: what happened, and how it is put right."""
    db = db or _db()
    if switch(db) != "on" or not allowed():
        return ""
    was, now = switched_for(db), {**writing_models(), MID: _names()[MID]}
    if was and was.get(MID) != now[MID]:
        return ("The ideas model changed after confirmation. Tap Turn OpenAI on to review the models again.")
    if was != now:
        other = (f"It was switched on for {_writers(was)}" if was else "The models it was switched on for are not kept")
        fix = ("put the old names back in the settings and restart, or tap Turn OpenAI on to confirm the new ones"
               if not writer_pass() else
               "put the old names back in the settings and restart, or measure the new ones (/claude openai compare "
               "on the test bot) and then tap Turn OpenAI on")
        return f"{other}; the settings now name {_writers(now)}, which nobody confirmed. To put it right: {fix}."
    if why := writer_pass():
        return (f"{why} To put it right: run /claude openai compare on the test bot; once its newest result is a "
                "PASS for these models OpenAI is second again by itself.")
    return ""


def second(db: Any = None) -> bool:
    """Second in line behind Claude: allowed in the settings, switched on in the bot by the confirmed question and
    nothing else, and still what was confirmed (`not_second`: the same writing models, and the newest writer
    comparison that decided for them a PASS). A host that only has OPENAI_FALLBACK=true is not: its switch was never
    set. A switch or a record that cannot be read is not on."""
    db = db or _db()
    return allowed() and switch(db) == "on" and not not_second(db)


def limited(db: Any = None) -> bool:
    """Whether the day's brake and the rests count for the call under way: only once the operator switched OpenAI on
    (the stored switch, whatever its place in line is now), never in a measurement. With a switch nobody set OpenAI
    is asked as rc103 asked it: the month's cap is its one limit."""
    return not _measuring.get() and switch(db) == "on"


def on(db: Any = None) -> bool:
    """Switched on: `second`. The name the page and its tests use."""
    return second(db)





def comparison_folder() -> Path:
    """Where the writer comparison with OpenAI's arms keeps each result (src/claude_compare.py)."""
    return config.DATA_DIR / "evals" / "openai_compare"


PASS_RECORD = "pass_mark.json"           # in a comparison's folder: each OpenAI arm against the pass mark
# A comparison's folder is named by its UTC start (claude_compare.job), so the newest sorts last. Any other folder
# beside them (a copy, a backup) is no record: by its name it would sort wherever its letters put it.
RECORD_FOLDER = re.compile(r"[0-9]{8}T[0-9]{6}Z")


def _dated(folder: str) -> bool:
    if not RECORD_FOLDER.fullmatch(folder):
        return False
    try:
        datetime.strptime(folder, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return False
    return True


def writer_pass() -> str:
    """Why no passed writer comparison stands for the models that would write now, "" when one does. Of the recorded
    comparisons, the newest that decided for these models (PASS or FAIL) counts: a later FAIL takes an earlier PASS
    away, one that decided nothing (too few topics, stopped early, a script set aside) changes nothing. A verdict is
    for the models it was written with, large and small calls, so another OPENAI_MODEL or OPENAI_LIGHT_MODEL needs a
    comparison of its own. The record is on the machine that measured: it has to be on this one."""
    found = sorted((p for p in comparison_folder().glob(f"*/{PASS_RECORD}")
                    if _dated(p.parent.name)), reverse=True)
    now = writing_models()
    models = _writers(now)
    start = "/claude openai compare on the test bot measures it"
    if not found:
        return (f"No writer comparison with OpenAI is recorded on this machine ({start}; its record is "
                f"data/evals/openai_compare/<time>/{PASS_RECORD}).")
    for record in found:
        try:
            arms = json.loads(record.read_text(encoding="utf-8"))["outcome"].values()
            verdicts = {a.get("verdict") for a in arms if a.get("models") == now}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return f"A writer comparison's record cannot be read ({record.parent.name}); {start} again."
        if "fail" in verdicts:
            return f"The writer comparison {record.parent.name} ended in a FAIL for {models}."
        if "pass" in verdicts:
            return ""
    return (f"No recorded writer comparison decided for the models that would write now ({models}): {start}, with "
            "enough topics and to its end.")


def may_switch_on(db: Any = None) -> str:
    """Why OpenAI may not be switched on (second in line), "" when it may: the settings allow it, every model has a
    price, and a recorded writer comparison passed for the models that would write."""
    if not allowed():
        return ("The settings do not allow it: OPENAI_FALLBACK must be true, with OPENAI_API_KEY and "
                "OPENAI_MONTHLY_BUDGET_USD above 0. Then restart.")
    if brake(db) <= 0:
        return "The daily brake is invalid. Set a whole number from 2 to 50 in OpenAI."
    if unknown := unknown_models():
        return f"No price is known for {', '.join(unknown)}."
    return writer_pass()


def cap() -> float:
    amount = float(config.OPENAI_MONTHLY_BUDGET_USD)
    return amount if math.isfinite(amount) and amount > 0 else 0.0


def brake(db: Any = None) -> float:
    """A damaged override may not silently raise the operator's spending limit."""
    saved = (db or _db()).get_setting(BRAKE)
    try:
        value = float(config.OPENAI_DAILY_BRAKE_USD if saved is None else saved)
    except (ValueError, TypeError, OverflowError):
        return 0.0
    return value if value.is_integer() and BRAKE_RANGE[0] <= value <= BRAKE_RANGE[1] else 0.0


# ------------------------------------------------------------------ the money
def _month(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m")


def _spent_month(conn: sqlite3.Connection, now: datetime) -> float:
    from .openai_llm import TASK_PREFIX
    return float(conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE task LIKE ? AND "
                              "substr(created_at, 1, 7) = ?", (f"{TASK_PREFIX}:%", _month(now))).fetchone()[0])


def _spent_today(conn: sqlite3.Connection, now: datetime) -> float:
    """Since your midnight, without the measurements: each had a limit of its own."""
    from .claude_first import _today
    from .openai_llm import TASK_PREFIX
    return float(conn.execute(
        "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE task LIKE ? AND created_at >= ? AND "
        "COALESCE(run_id, '') NOT LIKE 'compare_%' AND COALESCE(run_id, '') NOT LIKE 'eval_%'",
        (f"{TASK_PREFIX}:%", _today(now).isoformat())).fetchone()[0])


def spent(db: Any = None, now: datetime | None = None) -> tuple[float, float]:
    """(this calendar month's OpenAI cost, today's without the measurements), as this database has seen them."""
    with (db or _db())._conn() as conn:
        return _spent_month(conn, now or datetime.now(UTC)), _spent_today(conn, now or datetime.now(UTC))


def _amount(key: str, value: Any) -> tuple[float, str]:
    """(dollars, until when) of one hold's row. NotAsked when it cannot be read: what is under way is then unknown,
    so nothing more is sent, and the call ends as if OpenAI had not been ready."""
    usd, _, until = str(value).partition("|")
    try:
        amount = float(usd)
        stop = datetime.fromisoformat(until)
        if not math.isfinite(amount) or amount <= 0 or stop.tzinfo is None:
            raise ValueError
        return amount, stop.astimezone(UTC).isoformat()
    except (ValueError, OverflowError):
        raise NotAsked(f"OpenAI is not asked: a hold in its ledger cannot be read ({key}).") from None


def _reservations(conn: sqlite3.Connection) -> Iterator[tuple[str, float, str, str]]:
    """Older keys contain only the UUID. New keys carry the owner even after the process stops."""
    for key, value in conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (HOLD + "%",)).fetchall():
        amount, until = _amount(key, value)
        yield key, amount, until, key[len(HOLD):].partition(":")[2]


def remaining(db: Any) -> float:
    """Read the monthly balance including outstanding requests before any provider is asked."""
    from .operator_jobs import Refusal
    try:
        with db._conn() as conn:
            conn.execute("BEGIN")
            held = sum(amount for _, amount, _, _ in _reservations(conn))
            return max(0.0, cap() - _spent_month(conn, datetime.now(UTC)) - held)
    except (NotAsked, sqlite3.Error) as exc:
        raise Refusal("The OpenAI spending ledger cannot be read. No comparison was started.") from exc


def job_reservations(conn: sqlite3.Connection, prefix: str) -> float:
    """Include pending calls in the comparison that made them, even when the response omitted usage."""
    rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (HOLD + "%",)).fetchall()
    return sum(_amount(k, value)[0] for k, value in rows if k[len(HOLD):].partition(":")[2].startswith(prefix))


def _held(conn: sqlite3.Connection, now: datetime) -> tuple[float, float]:
    """Count reservations once. An expired one keeps its job when it becomes a booked cost."""
    from .cost_ledger import account
    from .openai_llm import TASK_PREFIX
    total = day = 0.0
    for key, usd, until, owner in _reservations(conn):
        if until > now.isoformat():
            total += usd
            if not owner.startswith(("compare_", "eval_")):
                day += usd
            continue
        conn.execute("INSERT INTO llm_usage (model, input_tokens, output_tokens, web_searches, cost_usd, created_at, "
                     "task, account, run_id) VALUES ('gpt (OpenAI, never told its cost)', 0, 0, 0, ?, ?, ?, ?, ?)",
                     (usd, now.isoformat(), f"{TASK_PREFIX}:heavy", account("gpt"), owner or None))
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    return total, day


class OpenAIBudgetExceeded(BudgetExceeded):
    """OpenAI's cap of the month or brake of the day is reached: the next tier takes the call."""


class DoesNotFit(LLMError):
    """What is left covers not the most this one request may cost: the next tier takes this call, OpenAI the next."""


class NotAsked(LLMError):
    """The request was not sent for a reason already known and kept (a model OpenAI said it does not have, a picture
    outside a measurement): nothing new to note, the next tier takes the call."""


def _full(used: float, limit: float, of: str) -> Exception:
    if used < limit - min(USED_UP, limit / 10):   # a large request beside others under way: the next one may fit
        return DoesNotFit(f"This request might pass OpenAI's {of} (${used:.2f} of ${limit:.2f}).")
    return OpenAIBudgetExceeded(f"OpenAI's {of} is reached (${used:.2f} of ${limit:.2f}).")


def hold(usd: float) -> str:
    """Reserves `usd` for one request, or raises when it might not fit any more (OpenAIBudgetExceeded, DoesNotFit;
    NotAsked when a hold cannot be read). Decided in one transaction with what every other process holds, so calls
    side by side cannot pass the cap together. The day's brake counts only once OpenAI was switched on (`limited`): a
    switch nobody set has the month's cap alone, as rc103. 0: only asks."""
    if not math.isfinite(usd) or usd < 0:
        raise NotAsked("The request has no valid cost.")
    from .run_cost import current_run_id

    db, now = _db(), datetime.now(UTC)
    limit, day_limit, key, by_day = cap(), brake(db), HOLD + uuid.uuid4().hex, limited(db)
    if owner := current_run_id():
        key += ":" + owner
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        under_way, day = _held(conn, now)   # before the sums: it may book one
        used, today = _spent_month(conn, now), _spent_today(conn, now)
        fits = used + under_way + usd <= limit and used < limit
        braked = by_day and (today + day + usd > day_limit or today >= day_limit)
        if fits and not braked and usd:
            conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                         (key, f"{usd:.12g}|{(now + timedelta(minutes=HOLD_MINUTES)).isoformat()}", now.isoformat()))
    if not fits:   # raised after the commit, so what was booked stays booked
        raise _full(used, limit, "cap for this month")
    if braked:
        raise _full(today, day_limit, OF_THE_DAY)
    return key


def release(key: str) -> None:
    """Ends a hold: its request was recorded, or was never served. Never raises: a lost hold ends by itself."""
    try:
        with _db()._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    except sqlite3.Error as e:
        log.debug("OpenAI: a hold stays until it runs out (%s).", e)


def most(model: str, tokens_in: int, tokens_out: int, searches: int = 0) -> float:
    """The most one request may cost: its input and all the output it may use at the list price, and its searches."""
    from .openai_llm import UNVERIFIED_WEB_SEARCH_PRICE, _prices
    price = _prices(model, tokens_in)
    # Cache writes can cost more than plain input. Include the largest possible input rate in the hold.
    return (tokens_in * max(price[0], price[1], price[3], price[4]) + tokens_out * price[2]) / 1e6 + (
        searches * UNVERIFIED_WEB_SEARCH_PRICE)


def writing_hold() -> float:
    """What one writing request of the top model is held at before its input is counted: all the output it may use
    (WRITER_TOKENS and the reasoning reserve). A day's brake below it serves no such request. 0 when the model has no
    price (the tier is off then, and says so)."""
    from .openai_llm import REASONING_RESERVE_TOKENS, UnknownModel
    try:
        return most(config.OPENAI_MODEL, 0, WRITER_TOKENS + REASONING_RESERVE_TOKENS)
    except UnknownModel:
        return 0.0


# ------------------------------------------------------------------ out, and back
def _cause(e: BaseException) -> str:
    """Why OpenAI did not answer, as it matters for the next call; "" for a matter of this one request."""
    from .llm import CreditExhausted, LLMRefusal, ProviderUnavailable
    from .openai_llm import NoSuchModel, UnknownModel
    if isinstance(e, BudgetExceeded):
        return "day" if OF_THE_DAY in str(e) else "cap"
    if isinstance(e, CreditExhausted):
        return "limit" if "limit" in str(e) else "credit"
    if isinstance(e, LLMRefusal) and "OPENAI_API_KEY" in str(e):
        return "key"
    if isinstance(e, UnknownModel | NoSuchModel):
        return "model"
    if isinstance(e, ProviderUnavailable):
        return "busy" if "HTTP 429" in str(e) else "outage"
    return ""


def _state(db: Any = None) -> dict[str, Any]:
    try:
        got = json.loads((db or _db()).get_setting(STATE) or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


@contextmanager
def _changing(db: Any) -> Iterator[dict[str, Any]]:
    """The state, changed by one process at a time."""
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (STATE,)).fetchone()
        try:
            state = json.loads(row[0]) if row else {}
        except ValueError:
            state = {}
        state = state if isinstance(state, dict) else {}
        yield state
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE "
                     "SET value = excluded.value, updated_at = excluded.updated_at",
                     (STATE, json.dumps(state), datetime.now(UTC).isoformat()))


def resting(kind: str = HEAVY, db: Any = None, now: datetime | None = None) -> str:
    """The cause while calls of this kind do not ask OpenAI at all, else ""."""
    state, at = _state(db), (now or datetime.now(UTC)).isoformat()
    for part in ("all", kind):
        rest = state.get(part) or {}
        if rest.get("cause") and rest.get("until", "") > at:
            return str(rest["cause"])
    return ""


def resting_model(model: str, db: Any = None, now: datetime | None = None) -> str:
    """The cause while this one model is not asked (OpenAI said it has none of that name), else ""."""
    rest = _state(db).get(MODEL + model) or {}
    return str(rest.get("cause") or "") if rest.get("until", "") > (now or datetime.now(UTC)).isoformat() else ""


def note_failure(e: BaseException, kind: str = HEAVY) -> str:
    """Keeps why OpenAI is out, so the next calls of this kind do not wait for it, and its words for the screen. A call
    somebody waits for starts no rest: it had the shortest patience. Never raises."""
    from .ops import SecretMasker
    cause = _cause(e)
    try:
        now = datetime.now(UTC)
        with _changing(_db()) as state:
            state["last"] = {"at": now.isoformat(), "cause": cause,
                             "words": SecretMasker().mask(str(e))[:ERROR_CHARS] or type(e).__name__}
            if cause in _FIRST_REST and kind != WAITED_FOR:
                times = int((state.get(kind) or {}).get("times") or 0)
                rest = min(_FIRST_REST[cause] * 2 ** min(times, 6), LONGEST_REST)
                state[kind] = {"cause": cause, "until": (now + rest).isoformat(), "at": time.time(),
                               "times": times + 1}
            elif cause == "model" and (name := str(getattr(e, "model", "") or "")):   # that model only
                state[MODEL + name] = {"cause": cause, "until": (now + MODEL_REST).isoformat(), "at": time.time()}
            elif cause in _FOR_ALL:
                state["all"] = {"cause": cause, "until": (now + _FOR_ALL[cause]).isoformat(), "at": time.time()}
    except (sqlite3.Error, ValueError) as error:
        log.warning("OpenAI: its failure could not be noted (%s).", error)
    return cause


def note_success(started: float, kind: str = HEAVY) -> None:
    """OpenAI answered a request sent at `started`: a rest noted before that is over. Never raises."""
    try:
        seen = _state()
        over = [k for k in ("all", kind) if seen.get(k) and float((seen[k] or {}).get("at") or 0) <= started]
        if not over:   # an answer to a request from before the outage proves nothing
            return
        with _changing(_db()) as state:
            for k in over:
                state.pop(k, None)
    except (sqlite3.Error, ValueError) as error:
        log.warning("OpenAI: its answer could not be noted (%s).", error)


def not_now(kind: str = HEAVY, db: Any = None) -> str:
    """Why OpenAI takes no call of this kind at the moment although the settings allow it, "" when it may: switched
    off in the bot, a model without a price, the cap, and once it was switched on (`limited`) the brake and a rest. A
    measurement asks only for the model and the cap, and so does a switch nobody set, as rc103: there only
    OPENAI_MODEL is ever asked, so only its price is. A ledger that cannot be read keeps it shut."""
    measured = _measuring.get()
    try:
        db = db or _db()
        if not measured and switch(db) == "off":
            return "switched off in the bot"
        if unknown := unknown_models(top_only=not measured and switch(db) != "on"):
            return (f"no price is known for {', '.join(unknown)} (OPENAI_MODEL, OPENAI_MID_MODEL, OPENAI_LIGHT_MODEL): "
                    "its cost could not be counted")
        month, today = spent(db)
        if month >= cap():
            from . import provider_status
            provider_status.note_capped("openai", f"the ${cap():.2f} monthly cap is spent (${month:.2f})",
                                        until=provider_status.next_month())
            return f"the ${cap():.2f} monthly cap is spent"
        if not limited(db):
            return ""
        if brake(db) <= 0:
            return "the daily brake is invalid. Set a whole number from 2 to 50 in OpenAI"
        if today >= brake(db):
            return f"today's brake of ${brake(db):.2f} is reached"
        if cause := resting(kind, db):
            return f"OpenAI is out ({cause})"
    except Exception as e:  # noqa: BLE001 - an unreadable ledger keeps the paid tier shut
        log.warning("OpenAI spend could not be read (%s); the OpenAI tier stays off.", type(e).__name__)
        return "its ledger cannot be read"
    return ""


# ------------------------------------------------------------------ the screen
def _ago(at: str, now: datetime) -> str:
    try:
        minutes = int((now - datetime.fromisoformat(at)).total_seconds() // 60)
    except ValueError:
        return ""
    return (f"{minutes} min ago" if minutes < 90 else f"{minutes // 60} h ago" if minutes < 2880
            else f"{minutes // 1440} days ago")


def _requests(n: int) -> str:
    return f"{n} more large writing request{'s' * (n != 1)}"


def room(db: Any, now: datetime | None = None) -> tuple[int, int | None]:
    """How many whole writing requests of the top model still fit: (in what is left of the month's cap, under what is
    left of the day's brake; None while the brake does not count, `limited`). Counted as `hold` decides, with what is
    under way and without a request's input, so each number is the most that can fit."""
    try:
        return _room(db, now)
    except NotAsked:
        return 0, 0 if limited(db) else None


def _room(db: Any, now: datetime | None) -> tuple[int, int | None]:
    now = now or datetime.now(UTC)
    one = writing_hold()
    with db._conn() as conn:
        month, today = _spent_month(conn, now), _spent_today(conn, now)
        pending = list(_reservations(conn))

    def fit(limit: float, used: float, daily: bool = False) -> int:
        held = sum(v for _, v, _, run in pending if not daily or not run.startswith(("compare_", "eval_")))
        return max(int((limit - used - held + 1e-9) // one), 0) if one > 0 and used < limit else 0
    return fit(cap(), month), fit(brake(db), today, True) if limited(db) else None


def lines(db: Any, now: datetime | None = None) -> list[str]:
    """OpenAI's state in a few lines, for its own screen and for Claude's: its place, the month, the day, what the
    cap and the brake still leave room for, the last error, and why it is not second in line although switched on."""
    now = now or datetime.now(UTC)
    month, today = spent(db, now)
    stale, by_day = not_second(db), limited(db)
    if not config.OPENAI_FALLBACK:
        state = "off (OPENAI_FALLBACK is false in the settings)"
    elif not allowed():
        state = "off (no key, no model or a cap of 0 in the settings)"
    elif switch(db) == "off":
        state = "off (switched off here)"
    else:
        why = not_now(db=db)
        state = ("on" if second(db) else "switched on, but the last tier only for now" if stale else
                 "not switched on: the last tier only, behind Gemini and Claude") + (
            f", but not asked now: {html.escape(why, quote=False)}" if why else "")
    last = _state(db).get("last") or {}
    said = (f"Last error, {_ago(str(last.get('at') or ''), now)}: "
            f"{html.escape(str(last.get('words') or ''), quote=False)}" if last.get("words") else "Last error: none")
    out = [f"Now: <b>{state}</b>", f"💵 This month: ${month:.2f} of ${cap():.2f}",
           f"Today: ${today:.2f} of ${brake(db):.2f}" if by_day else
           f"Today: ${today:.2f} (the day's brake counts only once it is switched on)", said]
    if stale:
        out.append(f"⚠️ {html.escape(stale, quote=False)}")
    held, stop, limit = writing_hold(), brake(db), cap()
    if not allowed() or switch(db) == "off" or held <= 0:
        return out
    try:
        in_month, in_day = _room(db, now)
    except NotAsked:
        return [*out, "⚠️ Room this month is unknown. A spending hold cannot be read. "
                "No more OpenAI requests can start until its record is repaired."]
    aside = f"each is set aside at ${held:.2f} and its input before it is sent"
    if in_month == 0 and month < limit:   # also a cap below one hold, switched on or not: never refused in silence
        out.append(f"⚠️ No large writing request fits in what is left of this month's cap (${limit - month:.2f} of "
                   f"${limit:.2f}): {aside}, so none goes to OpenAI and the call ends as if OpenAI were not there. "
                   "Small requests may still fit. A higher OPENAI_MONTHLY_BUDGET_USD in the settings makes room.")
    elif month < limit:
        out.append(f"Room this month for at most {_requests(in_month)}: {aside}.")
    if by_day and stop < held:
        out.append(f"⚠️ The day's brake of ${stop:.2f} is less than one writing request of "
                   f"{html.escape(config.OPENAI_MODEL)} is held at (${held:.2f} and its input): none of them is "
                   "served, the next tier takes each. Raise the brake.")
    elif by_day and today < stop:
        starts = f"a new one starts only while ${stop - held:.2f} or less of the ${stop:.2f} is spent or under way"
        out.append(f"Room today for at most {_requests(in_day)}: {starts}, so that none can pass the brake."
                   if in_day else
                   f"⚠️ No large writing request fits under today's brake any more: {starts}. The next tier takes "
                   "each. A higher brake makes room.")
    return out


def _priced(model: str) -> str:
    """A model with its list prices, a million tokens in and out."""
    from .openai_llm import PRICES
    price = PRICES.get(model)
    return html.escape(model) + (f", ${price[0][0]:.2f} in and ${price[0][2]:.2f} out" if price else ", no price known")


def screen(db: Any, note: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    stop, is_on, chosen = brake(db), second(db), switch(db)
    names = _names() if is_on else dict.fromkeys((TOP, MID, SMALL), config.OPENAI_MODEL)
    why, stale = "" if is_on else may_switch_on(db), not_second(db)
    text = ["🤖 <b>OpenAI</b>", *(["", note] if note else []), "", *lines(db), "",
            "Switched on, with Claude first on: when Claude is out of credit, capped, busy or not answering, OpenAI "
            "takes the text work before Gemini does. Not switched on, it is only the last tier, asked when Gemini and "
            "Claude both failed. Looks at pictures and web searches stay with Gemini.",
            "", f"Writing and fact checks: {html.escape(names[TOP])}", f"Small tasks: {html.escape(names[SMALL])}",
            *([] if is_on or (stale and why) else [   # switched on and not second: `lines` said why, and the way out
                "", f"⚠️ It cannot be switched on yet. {html.escape(why, quote=False)}" if why else
                "It can be switched on: the newest writer comparison passed for these models."]),
            "", "<i>The cap is OPENAI_MONTHLY_BUDGET_USD in the settings, a calendar month. This counts "
                f"{'production' if config.RELIC_ENVIRONMENT == 'production' else 'development'} only.</i>"]
    turn_on = {"text": "▶️ Turn OpenAI on", "callback_data": "v2.openaiask:"}
    turn_off = {"text": "⏹ Turn OpenAI off", "callback_data": "v2.openaiset:off"}
    rows = [[turn_off] if is_on else [turn_on] if chosen == "off" else [turn_on, turn_off],
            [{"text": f"{'➖' if n < stop else '➕'} ${n} a day", "callback_data": f"v2.openaiset:brake {n}"}
             for n in (int(stop) - 1, int(stop) + 1) if BRAKE_RANGE[0] <= n <= BRAKE_RANGE[1]],
            *([[{"text": "↩️ Last tier only", "callback_data": "v2.openaiset:last"}]] if chosen else []),
            [{"text": "🧠 Claude first", "callback_data": "v2.claude:"}]]
    return "\n".join(text), rows


def _terms(db: Any) -> dict[str, Any]:
    """All three jobs, including the ideas model, and the rates and limits in the question."""
    from .openai_llm import PRICES

    names = _names()
    return {"models": names, "prices": {name: [list(tier) for tier in PRICES.get(model, ())]
                                        for name, model in names.items()},
            "monthly": cap(), "daily": brake(db), "environment": config.RELIC_ENVIRONMENT,
            "switch": switch(db), "writing_hold": writing_hold()}


def _confirmed(db: Any, token: str) -> bool:
    """Consume the question once, checking the terms again after any application restart."""
    from .telegram_state import get_record, initialize, take
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        return False
    initialize(db)
    latest = get_record(db, "openai-switch", "pending")
    if not latest or latest.get("token") != token or take(db, "openai-switch", "pending") != latest:
        return False
    until, now = latest.get("until"), time.time()
    return (isinstance(until, (int, float)) and now < until <= now + 300
            and latest.get("terms") == _terms(db))


def ask(db: Any) -> tuple[str, list[list[dict[str, str]]]]:
    """The question before OpenAI is switched on: the models, their list prices, the cap, the brake. Nothing changes
    before its button."""
    from .telegram_state import initialize, put
    initialize(db)
    token = uuid.uuid4().hex
    terms = _terms(db)
    put(db, "openai-switch", "pending", {"token": token, "until": time.time() + 300, "terms": terms})
    names = terms["models"]
    here = "production" if terms["environment"] == "production" else "development"
    return ("🤖 <b>Turn OpenAI on?</b>\n\nWith Claude first on, a text call that Claude is out for then goes to OpenAI "
            "before Gemini. Looks at pictures, web searches and Facebook text posts stay with Gemini.\n\n"
            "<b>Models and list prices</b>, dollars a million tokens\n"
            f"• Writing and fact checks: {_priced(names[TOP])}\n"
            f"• Ideas and the post reader: {_priced(names[MID])}\n"
            f"• Small tasks: {_priced(names[SMALL])}\n\n"
            f"At most <b>${terms['monthly']:.2f}</b> a calendar month and <b>${terms['daily']:.2f}</b> a day. "
            "Each request reserves the highest applicable input rate, including cache writes, plus its output. "
            f"That puts a writing request at ${terms['writing_hold']:.2f} and its input.\n\n"
            "The newest writer comparison passed for these models.\n\nIt starts with the next call, also in a run "
            f"that is being made. This counts {here} only.",
            [[{"text": "✅ Yes, turn it on", "callback_data": f"v2.openaion:{token}"}],
             [{"text": "✖ Not now", "callback_data": f"v2.openai:dismiss {token}"}]])


def _set(db: Any, key: str, value: str, words: str) -> None:
    _dismiss(db)
    db.set_setting(key, value)
    with _changing(db) as state:   # a new switch or amount: OpenAI is asked again at once
        for old in ("all", LIGHT, HEAVY, *(k for k in list(state) if k.startswith(MODEL))):
            state.pop(old, None)
    from . import provider_status
    provider_status.clear("openai")
    db.record_audit_event("", username="", action="setting", payload=f"OpenAI: {words}")   # shown as "operator"
    log.info("OpenAI: %s.", words)


def _dismiss(db: Any) -> None:
    from .telegram_state import drop, initialize
    initialize(db)
    drop(db, "openai-switch", "pending")


def answer(db: Any, command: str, args: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The screen, its question and its settings (control.make_command_handler): /claude openai · on (asks first) ·
    off · last · brake N."""
    what, _, number = args.strip().lower().partition(" ")
    if command == "v2.openai" and what == "cancel":
        from . import openai_eval
        openai_eval.dismiss(db, args.partition(" ")[2])
        return screen(db)
    if command == "v2.openai" and what == "dismiss":
        _confirmed(db, number)
        return screen(db)
    confirmed_now = command == "v2.openaion" and _confirmed(db, args)
    if command in ("v2.openaiask", "v2.openaion") or (command == "v2.openaiset" and what == "on"):
        if second(db):
            return screen(db, "Already on. Nothing changed.")
        if why := may_switch_on(db):   # also when it is switched on and not second: the page says the way out
            return screen(db, f"⚠️ Not turned on. {html.escape(why, quote=False)}")
        if command != "v2.openaion":   # typed or tapped: the question comes first, only its own button switches
            return ask(db)
        if not confirmed_now:
            return screen(db, "Not turned on. This question expired, was used or its terms changed. Review it again.")
        confirmed = {**writing_models(), MID: _names()[MID]}
        db.set_setting(SWITCHED_FOR, json.dumps(confirmed, sort_keys=True))
        _set(db, SWITCH, "on", f"on, second in line behind Claude, for {_writers(writing_models())}")
        return screen(db, "✅ Turned on. It takes text work when Claude is out.")
    if command != "v2.openaiset" or not what:
        return screen(db)
    if what == "off":
        if switch(db) == "off":
            _dismiss(db)
            return screen(db, "Already off.")
        _set(db, SWITCH, "off", "off")
        return screen(db, "⏹ Turned off. No call of a run goes to OpenAI from now on. A measurement you start on the "
                          "test bot still asks it, inside its own limit and the monthly cap.")
    if what == "last":
        if not switch(db):
            _dismiss(db)
            return screen(db, "Already so. Nothing changed.")
        _set(db, SWITCH, "", "the last tier only")
        return screen(db, "↩️ Set: OpenAI is the last tier only, asked when Gemini and Claude both failed.")
    if what == "brake":
        low, high = BRAKE_RANGE
        if not (number.strip().isdecimal() and low <= int(number) <= high):
            return screen(db, f"⚠️ Not changed: the brake is a whole number from {low} to {high}.")
        _set(db, BRAKE, str(int(number)), f"at most ${int(number)} a day")
        return screen(db, f"✅ Set: at most ${int(number)} a day.")
    return screen(db, "⚠️ Not understood. /claude openai on, off, last or brake 5.")
