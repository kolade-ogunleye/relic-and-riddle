"""
src/claude_first.py
===================
"Claude first": Claude answers the language-model work, and Gemini takes over by itself (operator, 2026-12-27).

Off at install. It is switched on in the bot (📊 Status · 🧠 Claude first), where the cap and the day the billing cycle
starts are set too. They are kept in the database, so a change holds at the next call, in every process, with no
restart. Before anything is chosen: SCRIPT_ENGINE=claude-first means on, CLAUDE_MONTHLY_BUDGET_USD is the cap
(DEFAULT_CAP when it is 0) and the cycle is the calendar month. Chosen or not, it stays off without FACT_RECORD_KEY
(`without_key`): the bot runs on as with SCRIPT_ENGINE=free, and says which key is missing.

The order of one call: Claude, free Gemini, billed Gemini (its own caps), OpenAI if it is set up; with OpenAI switched
on (src/openai_tier.py, rc104) a text call that Claude is out for goes to OpenAI before Gemini. The evidence, the
prompts and the records are the free engine's whoever answers (Wikipedia and its cited pages, quoted in the prompt, no
paid web search), so a run may change provider between two calls, and a resume or a cache never notices.

- ROUTES says per task what Claude takes. Pictures stay with Gemini unless the task's row says otherwise: their
  verdicts feed limits measured on Gemini's answers (THRESHOLDS_ON_GEMINI).
- The scripts are written by CLAUDE_FIRST_WRITER's models in their order (`write`), everything else by CLAUDE_MODEL's.
- A failed call goes to Gemini. A checker's "no" is an answer and is never asked again elsewhere.
- After a clear sign that Claude is out, nobody waits for it for a while: the small calls and the large ones rest apart,
  longer each time (_FIRST_REST), and Claude is asked again by itself. A call you wait for (an /issue's
  sorting) starts no rest. What a slow Claude costs one run is counted: past RUN_PATIENCE that run goes on with Gemini.
- The money: `hold` reserves the most a request may cost before it is sent, and the real cost takes its place after it
  (llm._record). A request that told no usage, and one whose process died, is booked at the most. Two limits: the cap of
  the billing cycle and the brake of the day. They count what this database has seen: development and production each
  count their own, and the credit is one. Small tasks stop at RESERVE_AT of the cap.
- Whoever wrote is never the only provider that checked: trace_check.evidence_check has the order.
"""
from __future__ import annotations

import calendar
import contextvars
import html
import json
import logging
import re
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config
from .llm import LLMError, same_model

log = logging.getLogger(__name__)

ENGINE = "claude-first"               # SCRIPT_ENGINE's value for it, and the mark in a script's llm_models["order"]
SWITCH, CAP, DAY = "claude_first:switch", "claude_first:cap_usd", "claude_first:cycle_day"
BRAKE = "claude_first:brake_usd"
STATE, NOTICES, HOLD = "claude_first:state", "claude_first:notices", "claude_first:hold:"
DEFAULT_CAP = {"production": 170.0}   # by RELIC_ENVIRONMENT; the credit is shared, so development starts low
ELSEWHERE_CAP = 20.0
CAP_RANGE = (5, 1000)
DEFAULT_BRAKE, BRAKE_RANGE = 12.0, (3, 200)   # dollars a day; with less no script would fit under it
RESERVE_AT = 0.70                     # of the cap: from here on the small tasks go to Gemini
NOTICES_KEPT = 10                     # lines kept while none can be sent
USED_UP = 1.0                         # dollars: with less than this left, a limit counts as reached
WITHOUT_KEY = ("Claude first is chosen but stays off: FACT_RECORD_KEY is missing in the settings, or shorter than 32 "
               "characters. Without it no fact check can be signed. Everything else runs on, and Gemini writes and "
               "checks as before. Set the key and restart.")
HOLD_MINUTES = 25                     # a hold outlives any request; one older belongs to a process that died
LIGHT_TIMEOUT, HEAVY_TIMEOUT = 90.0, 300.0   # seconds a request may take before Gemini is asked
RUN_PATIENCE = 600.0                  # seconds a slow or silent Claude may cost one run in all
SLOW_AFTER = 150.0                    # of an answer that came: only what is above this counts as waiting
# Claude's thinking counts in max_tokens, and the callers' numbers are sized for the visible answer
LIGHT_THINKING, HEAVY_THINKING, MOST_TOKENS = 4_000, 16_000, 64_000
CACHE_FROM_CHARS = 2_000              # about 512 tokens, the least Opus 5.5 and Sonnet 5.5 cache
# The end of the part of a prompt that stays the same from one draft or check of a topic to the next
_STABLE_ENDS = ("\n</verified_facts>", "\n</fact_sheet>")


# ------------------------------------------------------------------ which task goes where
@dataclass(frozen=True)
class Route:
    claude: bool = True
    pictures: bool = False            # Claude may take it with pictures in the prompt
    to_the_end: bool | None = None    # keeps Claude past RESERVE_AT; None: heavy tasks do, light ones do not
    thinking: int | None = None       # tokens for thinking beside the visible answer; None: LIGHT or HEAVY_THINKING
    light: bool | None = None         # LIGHT_TASK_MODELS rather than CLAUDE_MODEL; None: as the caller's task class
    why: str = ""


DEFAULT = Route()
ROUTES: dict[str, Route] = {
    "script_writing": Route(to_the_end=True),       # its light calls are the copy edit and the shortening
    "fact_sheet": Route(to_the_end=True),
    "trace_check": Route(to_the_end=True),
    "trace_check_act": Route(to_the_end=True),
    # which photo goes with which sentence: it picks numbers, no limit is measured on it, and every pick is looked at
    # again by picture_check
    "scene_plan": Route(pictures=True, light=True),
    # sentences against their sources before a review (src/source_warn.py): a warning, so the last of the cap is not
    # its; with the visible answer 12,000 tokens in all, as it was measured, so that its own limit can hold each request
    "own_quotes": Route(to_the_end=False, thinking=7_000),
    # who may give the second fact check depends on who wrote: trace_check.evidence_check asks them in its own order
    "evidence_check": Route(False, why="the second fact check has an order of its own"),
    # the second look at an idea that Gemini wrote (idea_pool.second_models); episodes keep the last of the cap
    "idea_check": Route(to_the_end=False),
    "topic_proposals": Route(False, why="the idea search has its own price and limit, set for Gemini"),
    "photo_callouts": Route(False, why="its three passes and spread limits were measured on Gemini"),
    "photo_callout_verify": Route(False, why="its agreement limits were measured on Gemini"),
}
# Every limit that reads a picture verdict and was set on Gemini's answers. A row leaves here, and its task gets
# pictures=True above, only after both providers were measured on the same pictures.
THRESHOLDS_ON_GEMINI: dict[str, str] = {
    "picture_check": "shows, burned_in_text and text_box: beat_images.TEXT_CROP_MAX 0.15 and OBJECT_TRY_BANDS, the "
                     "line fit's yes or no, the detail crop's grade (picture_coverage.crop_look)",
    "crop_choice": "one of the lettered windows, or none",
    "photo_focus": "boxes as shares of the picture: photo_focus.CUT_MIN 0.03, picture_coverage.DETAIL_MAX_IOU 0.25",
    "still_vision": "the list of faults a drawn still is sent back for",
    "photo_callouts": "confidence high in 3 passes: callouts.SPREAD_A 24 px, SPREAD_MAX 60 px, EXTENT_MAX_SHARE 0.35",
    "photo_callout_verify": "blind box agreement, confidence high, the decoy question",
    "image_review": "role and quality tiers behind the counts of a ready photo set",
    "illustration_rubric": "the descriptor checklist, all must pass",
    "illustration_reference": "likeness: image_gen.REFERENCE_MIN_CONFIDENCE",
    "then_now_check": "confidence high",
    "then_now_viewpoint": "same structure, similar camera, confidence high",
    "video_qa": "mismatch and scale findings that hold a release",
    "fb_photo_card_subject": "the photo shows the card's subject",
    "other": "picture_coverage.locate_feature (confidence high, LOCATE_MARGIN 1.6), clips.look",
}


# ------------------------------------------------------------------ what was chosen
def _db() -> Any:
    from .db import PipelineDatabase
    return PipelineDatabase()


def _read(key: str, db: Any = None) -> str | None:
    """One setting. Without `db` it is read from the database file as it is: a question asked on every call never
    creates or migrates one."""
    if db is not None:
        return db.get_setting(key)
    from . import db as database
    path = database.DB_PATH
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10.0)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as e:
        log.debug("Claude first: %s could not be read (%s).", key, e)
        return None
    return row[0] if row else None


_forced: contextvars.ContextVar[bool | None] = contextvars.ContextVar("claude_first_forced", default=None)
_writer: contextvars.ContextVar[str] = contextvars.ContextVar("claude_first_writer", default="")


@contextmanager
def forced(value: bool, writer: str = "") -> Iterator[None]:
    """This thread's calls as if it were on or off, the scripts written by the Claude model `writer` when one is named
    (src/claude_compare.py)."""
    token, wrote = _forced.set(value), _writer.set(writer)
    try:
        yield
    finally:
        _forced.reset(token)
        _writer.reset(wrote)


@contextmanager
def forced_order() -> Iterator[None]:
    """The checks inside follow the order of Claude first (trace_check.evidence_check) also when it was switched off
    since: what Claude wrote is not checked by Claude because of that."""
    token = _forced.set(True)
    try:
        yield
    finally:
        _forced.reset(token)


def chosen(db: Any = None) -> bool:
    """What the bot's switch says, or SCRIPT_ENGINE before it was ever used."""
    switch = _read(SWITCH, db)
    return switch == "on" if switch in ("on", "off") else config.SCRIPT_ENGINE == ENGINE


def without_key(db: Any = None) -> str:
    """Why it stays off although it is chosen, or "": what Claude wrote needs a signed check of another provider."""
    from .record_signing import key_problem
    return WITHOUT_KEY if chosen(db) and key_problem() else ""


def on(db: Any = None) -> bool:
    if _forced.get() is not None:
        return bool(_forced.get())
    return chosen(db) and not without_key(db)


def cap(db: Any = None) -> float:
    start = (config.CLAUDE_MONTHLY_BUDGET_USD if config.CLAUDE_MONTHLY_BUDGET_USD > 0
             else DEFAULT_CAP.get(config.RELIC_ENVIRONMENT, ELSEWHERE_CAP))
    try:
        return float(_read(CAP, db) or 0) or start
    except ValueError:
        return start


def brake(db: Any = None) -> float:
    try:
        return float(_read(BRAKE, db) or 0) or DEFAULT_BRAKE
    except ValueError:
        return DEFAULT_BRAKE


def cycle_day(db: Any = None) -> int:
    raw = _read(DAY, db) or ""
    return min(31, max(1, int(raw))) if raw.isdecimal() else 1


def cycle(now: datetime | None = None, db: Any = None) -> tuple[datetime, datetime]:
    """The billing cycle `now` is in, [start, end), each at 00:00 UTC. A month without the day starts on its last."""
    now, day = (now or datetime.now(UTC)).astimezone(UTC), cycle_day(db)

    def begins(months: int) -> datetime:
        year, month = months // 12, months % 12 + 1
        return datetime(year, month, min(day, calendar.monthrange(year, month)[1]), tzinfo=UTC)
    this = now.year * 12 + now.month - 1
    if now < begins(this):
        this -= 1
    return begins(this), begins(this + 1)


# ------------------------------------------------------------------ the money
def _spent_since(conn: sqlite3.Connection, since: datetime) -> float:
    return float(conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE model LIKE 'claude%' AND "
                              "created_at >= ?", (since.astimezone(UTC).isoformat(),)).fetchone()[0])


def spent(db: Any = None, since: datetime | None = None) -> float:
    """What Claude cost in this cycle, or since `since`: Claude's own rows."""
    db = db or _db()
    with db._conn() as conn:
        return _spent_since(conn, since or cycle(db=db)[0])


def _today(now: datetime | None = None) -> datetime:
    """Your midnight before `now`."""
    from .autopilot import _midnight
    return _midnight(now or datetime.now(UTC)).astimezone(UTC)


def _spent_today(conn: sqlite3.Connection, now: datetime) -> float:
    """Since your midnight, without the comparisons (src/claude_compare.py): each had a limit of its own."""
    return float(conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE model LIKE 'claude%' AND "
                              "created_at >= ? AND COALESCE(run_id, '') NOT LIKE 'compare_%'",
                              (_today(now).isoformat(),)).fetchone()[0])


def _held(conn: sqlite3.Connection, now: datetime) -> float:
    """What the requests now under way may cost. One whose process died, or whose cost could not be written, is booked
    at the most it may have cost."""
    total = 0.0
    for key, value in conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (HOLD + "%",)).fetchall():
        usd, _, until = str(value).partition("|")
        if until > now.isoformat():
            total += float(usd)
            continue
        from .cost_ledger import account
        conn.execute("INSERT INTO llm_usage (model, input_tokens, output_tokens, web_searches, cost_usd, created_at, "
                     "task, account) VALUES ('claude (never told its cost)', 0, 0, 0, ?, ?, 'other', ?)",
                     (float(usd), now.isoformat(), account("claude")))
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    return total


def _full(used: float, limit: float, of: str = "cap for this billing cycle") -> Exception:
    from .llm import BudgetExceeded
    if used < limit - min(USED_UP, limit / 10):   # a large request beside others under way: the next one may fit
        return DoesNotFit(f"This request might pass Claude's {of} (${used:.2f} of ${limit:.2f}).")
    return BudgetExceeded(f"Claude's {of} is reached (${used:.2f} of ${limit:.2f}).")


OF_THE_DAY = "brake for the day"


def check_cap() -> None:
    """Raises llm.BudgetExceeded when nothing is left (llm.model_chain)."""
    hold(0.0)


def hold(usd: float) -> str:
    """Reserves `usd` for one request, or raises llm.BudgetExceeded when it might not fit any more. Decided in one
    transaction with what every other process holds. 0: only asks."""
    db, now = _db(), datetime.now(UTC)
    limit, day_limit, since, key = cap(db), brake(db), cycle(now, db)[0], HOLD + uuid.uuid4().hex
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        under_way = _held(conn, now)   # before the sums: it may book one
        used, today = _spent_since(conn, since), _spent_today(conn, now)
        fits = used + under_way + usd <= limit and used < limit
        braked = _forced.get() is None and (today + under_way + usd > day_limit or today >= day_limit)
        if fits and not braked and usd:
            conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                         (key, f"{usd:.6f}|{(now + timedelta(minutes=HOLD_MINUTES)).isoformat()}", now.isoformat()))
    if not fits:   # raised after the commit, so what was booked stays booked
        raise _full(used, limit)
    if braked:
        raise _full(today, day_limit, OF_THE_DAY)
    return key


class DoesNotFit(LLMError):
    """What is left covers not the most this one request may cost: Gemini takes this call, and Claude the next."""


def release(key: str) -> None:
    """Ends a hold: its request was recorded, or was never served. Never raises: a lost hold ends by itself."""
    try:
        with _db()._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    except sqlite3.Error as e:
        log.debug("Claude first: a hold stays until it runs out (%s).", e)


def settle(key: str, model: str, tokens_in: int, usd: float) -> None:
    """A request that came back with no usage (timed out, dropped, or an answer that could not be read) may have been
    billed: `usd`, the most it may have cost, is written as its cost."""
    from .llm import current_task
    try:
        _db().record_llm_usage(f"{model} (estimate)", tokens_in, 0, 0, round(usd, 6), task=current_task())
    except sqlite3.Error as e:
        log.warning("Could not record Claude usage: %s", e)
        return   # the hold still counts it, until it runs out
    release(key)


def tokens_of(system: Any, messages: Any) -> int:
    """A high guess at a request's input: 2.5 characters a token, 1,400 for a picture (at most 1,024 px a side is sent:
    37 x 37 patches of 28 px), 1,500 for the answer's schema."""
    chars = pictures = 0

    def add(part: Any) -> None:
        nonlocal chars, pictures
        if isinstance(part, str):
            chars += len(part)
        elif isinstance(part, list | tuple):
            for x in part:
                add(x)
        elif isinstance(part, dict) and part.get("type") == "image":
            pictures += 1
        elif isinstance(part, dict):
            add(part.get("text") or part.get("content") or "")
        else:   # a block of a paused answer, sent back as it came
            chars += len(str(part))
    add(system)
    add(messages)
    return int(chars / 2.5) + 1_400 * pictures + 1_500


# ------------------------------------------------------------------ out, and back
LIGHT, HEAVY, WAITED_FOR = "light", "heavy", "interactive"
# The first rest of a class, doubled each time it fails again without an answer between, at most LONGEST_REST
_FIRST_REST = {"outage": timedelta(minutes=10), "busy": timedelta(minutes=2)}
LONGEST_REST = timedelta(hours=1)
_FOR_ALL = {"credit": timedelta(hours=1), "limit": timedelta(hours=1), "key": timedelta(hours=1)}   # with cap and day
STRIKES, STRIKES_WITHIN = 2, 900.0    # a small call's timeouts that make an outage, and within how many seconds
GRANT_WITHIN = timedelta(days=2)      # a cycle's credit comes some hours after the plan's payment on its first day
SAY_AGAIN = timedelta(hours=6)        # an outage is said once, and again when it lasts this long
_waited: dict[str, float] = {}        # seconds a slow Claude has cost each run of this process


def _cause(e: BaseException) -> str:
    """Why Claude did not answer, as it matters for the next call; "" for a matter of this one request."""
    import anthropic

    from .llm import BudgetExceeded, CreditExhausted, LLMRefusal, ProviderUnavailable
    at = e.__cause__ if isinstance(e.__cause__, anthropic.APIStatusError) else e
    status = int(getattr(at, "status_code", 0) or 0)
    if isinstance(e, BudgetExceeded):
        return "day" if OF_THE_DAY in str(e) else "cap"
    if status and status < 400:   # said in the middle of an answer that had begun (a stream's error event)
        status = {"overloaded_error": 529, "api_error": 500, "timeout_error": 504, "rate_limit_error": 429,
                  "billing_error": 402}.get(str(getattr(at, "type", "") or ""), 0)
    if status == 402:
        return "credit"
    if status == 429:   # the usage tier's monthly spend cap comes as a 429 too
        said = json.dumps(getattr(at, "body", None), default=str)
        return "limit" if "enforced_spend_limit_reached" in said else "busy"
    if isinstance(e, CreditExhausted):
        return "limit" if "usage limit" in str(e) else "credit"
    if status == 400 and re.search(r"\b(?:usage|spend(?:ing)?) limits?\b", str(at), re.IGNORECASE):
        return "limit"   # the organisation's own limit, per calendar month
    if status in (401, 403) or isinstance(e, LLMRefusal):
        return "key"
    if status >= 500 or isinstance(e, ProviderUnavailable | anthropic.APIConnectionError):
        return "outage"
    return ""


def _timed_out(e: BaseException) -> bool:
    import anthropic
    return isinstance(e, anthropic.APITimeoutError) or isinstance(e.__cause__, anthropic.APITimeoutError)


def _state(db: Any = None) -> dict[str, Any]:
    try:
        got = json.loads(_read(STATE, db) or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


@contextmanager
def _changing(db: Any) -> Iterator[tuple[dict[str, Any], list[str]]]:
    """The state and the lines that wait to be sent, changed together by one process at a time."""
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        kept = {k: v for k, v in conn.execute("SELECT key, value FROM settings WHERE key IN (?, ?)", (STATE, NOTICES))}
        state, lines = json.loads(kept.get(STATE) or "{}"), json.loads(kept.get(NOTICES) or "[]")
        yield state, lines
        for key, value in ((STATE, state), (NOTICES, lines)):
            conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE "
                         "SET value = excluded.value, updated_at = excluded.updated_at",
                         (key, json.dumps(value), datetime.now(UTC).isoformat()))


def _bound(cause: str, db: Any, now: datetime | None) -> dict[str, Any]:
    """What a reached limit of money was reached on: it holds until one of these is another."""
    if cause == "day":
        return {"day": _today(now).isoformat(), "limit": brake(db)}
    return {"cycle": cycle(now, db)[0].isoformat(), "limit": cap(db)}


def resting(db: Any = None, now: datetime | None = None, kind: str = HEAVY) -> str:
    """The cause while calls of this kind (LIGHT, HEAVY, WAITED_FOR) do not ask Claude at all, else ""."""
    state = _state(db)
    everyone = state.get("all") or {}
    cause = everyone.get("cause", "")
    if cause in ("cap", "day"):
        if everyone.get("bound") == _bound(cause, db, now) and not (cause == "day" and _forced.get() is not None):
            return cause
    elif cause and everyone.get("until", "") > (now or datetime.now(UTC)).isoformat():
        return cause
    own = state.get(kind) or {}
    return own.get("cause", "") if own.get("until", "") > (now or datetime.now(UTC)).isoformat() else ""


def _date(at: datetime) -> str:
    return at.strftime("%d %b").lstrip("0")


def _words(cause: str, db: Any) -> str:
    used, limit, (began, end) = spent(db), cap(db), cycle(db=db)
    ends = _date(end)
    if cause == "credit" and datetime.now(UTC) - began < GRANT_WITHIN:   # an ordinary hand-over
        return ("The new cycle's Claude credit is not there yet: it comes some hours after your plan is paid. Gemini "
                "works until then.")
    return {
        "cap": f"Claude's cap is used up (${used:.2f} of ${limit:.0f}). Gemini writes and checks until the new cycle "
               f"on {ends}.",
        "day": f"Today's brake of ${brake(db):.0f} for Claude is reached. Gemini writes and checks until midnight.",
        "credit": f"Claude's credit is empty before your cap: ${used:.2f} of ${limit:.0f} is spent here. Gemini writes "
                  f"and checks until there is credit again (the new cycle: {ends}).",
        "limit": f"Your organisation's own limit at Anthropic is reached (${used:.2f} of your ${limit:.0f} here). "
                 "Gemini writes and checks until it opens again, at the latest with the new calendar month.",
        "key": "Claude refuses the key (ANTHROPIC_API_KEY). Gemini writes and checks until it works again.",
        "outage": "Claude does not answer. Gemini writes and checks until it is back.",
    }.get(cause, "")


def note_failure(e: BaseException, kind: str = HEAVY) -> str:
    """Keeps why Claude is out, so the next calls of this kind do not wait for it, and one line for you. A call you
    wait for (WAITED_FOR) starts no rest: it had the shortest patience. Neither does one timeout of a small call."""
    cause = _cause(e)
    if not cause or (kind == WAITED_FOR and cause not in ("cap", "day")):
        return cause
    db, now = _db(), datetime.now(UTC)
    words, bound = _words(cause, db), _bound(cause, db, now)
    with _changing(db) as (state, lines):
        if cause in _FIRST_REST:
            own = state.get(kind) or {}
            if kind == LIGHT and _timed_out(e):
                late = [t for t in own.get("late") or [] if t > time.time() - STRIKES_WITHIN] + [time.time()]
                state[kind] = own = {**own, "late": late}
                if len(late) < STRIKES:
                    return ""
            times = int(own.get("times") or 0)
            rest = min(_FIRST_REST[cause] * 2 ** min(times, 6), LONGEST_REST)
            state[kind] = {"cause": cause, "until": (now + rest).isoformat(), "at": time.time(), "times": times + 1}
            new = True
        else:
            was = state.get("all") or {}
            new = was.get("cause") != cause or (cause in ("cap", "day") and was.get("bound") != bound)
            state["all"] = {"cause": cause, "at": time.time(), "bound": bound,
                            "until": (now + _FOR_ALL[cause]).isoformat() if cause in _FOR_ALL else ""}
        said = state.get("said") or {}
        if words and new and not (cause == "outage" and said.get(cause, "") > (now - SAY_AGAIN).isoformat()):
            lasts = cause == "outage" and state.get("told")
            lines.append(f"🔁 {words.replace('does not answer', 'still does not answer') if lasts else words}")
            state["said"], state["told"] = {**said, cause: now.isoformat()}, True
    if cause == "cap":
        from . import provider_status
        provider_status.note_capped("claude", "its cap for this billing cycle is used up",
                                    until=cycle(now, db)[1].isoformat())
    return cause


def note_success(started: float, kind: str = HEAVY) -> None:
    """Claude answered a request sent at `started`: a rest noted before that is over, and that is said when it was."""
    seen, db = _state(), _db()
    over = [k for k in ("all", kind) if seen.get(k) and float((seen[k] or {}).get("at") or 0) <= started]
    marks = _milestones(db, seen)
    if not over and not marks:   # an answer to a request from before the outage proves nothing
        return
    with _changing(db) as (state, lines):
        for k in over:
            state.pop(k, None)
        still = any((state.get(k) or {}).get("cause") for k in ("all", LIGHT, HEAVY))
        if over and not still and state.pop("told", False):
            lines.append("✅ Claude is back: it writes and checks again.")
        warned = state.get("warned") or {}
        for mark, words in marks.items():
            if warned.get(mark) != cycle(db=db)[0].isoformat():
                warned[mark] = cycle(db=db)[0].isoformat()
                lines.append(words)
        state["warned"] = warned


def _milestones(db: Any, state: dict[str, Any], now: datetime | None = None) -> dict[str, str]:
    """What is said once a cycle about the money: 70% spent, and a pace that passes the cap before the cycle ends."""
    now = now or datetime.now(UTC)
    start, _ = cycle(now, db)
    used, limit, warned = spent(db, start), cap(db), state.get("warned") or {}
    out = {}
    if used >= RESERVE_AT * limit and warned.get("reserve") != start.isoformat():
        out["reserve"] = (f"💵 Claude: {RESERVE_AT:.0%} of the cap is spent (${used:.2f} of ${limit:.0f}). Small tasks "
                          "go to Gemini now; writing and checking stay.")
    ahead = projected(db, now) if now - start >= timedelta(days=3) else None
    if ahead is not None and ahead > limit and warned.get("pace") != start.isoformat():
        reached = start + (now - start) * (limit / used)
        out["pace"] = f"📈 Claude: at this pace the cap of ${limit:.0f} is reached on {_date(reached)}."
    return out


def _count_waiting(seconds: float, answered: bool) -> None:
    """What this call cost its run in waiting."""
    from .run_cost import current_run_id
    if run := current_run_id():
        _waited[run] = _waited.get(run, 0.0) + (max(0.0, seconds - SLOW_AFTER) if answered else seconds)


def _patience() -> float:
    """The seconds this run may still wait for Claude."""
    from .run_cost import current_run_id
    return RUN_PATIENCE - _waited.get(current_run_id() or "", 0.0)


def _note_key(db: Any) -> None:
    """The missing key is one line for you, by whichever process sees it first, and again only after it was there."""
    words = without_key(db)
    if _state(db).get("no_key", "") == words:
        return
    with _changing(db) as (state, lines):
        if (said := state.get("no_key", "")) != words:
            state["no_key"] = words
            lines[:] = [x for x in lines if x != f"⚠️ {said}"] + ([f"⚠️ {words}"] if words else [])


def announce(db: Any, bot: Any) -> int:
    """Sends the lines that wait (daemon and bot, every two minutes). What could not be sent stays for next time."""
    _note_key(db)
    if not json.loads(_read(NOTICES, db) or "[]"):
        return 0
    with _changing(db) as (_, lines):   # taken in one step: two processes never send the same line
        waiting, lines[:] = list(lines), []
    sent = False
    try:   # one item, the newest line last: a switch to Gemini and back in between reads as both
        sent = bot.notify("🧠 <b>Claude first</b>\n" + "\n".join(html.escape(x, quote=False) for x in waiting),
                          group="info", key="claude-first") is not False
    finally:
        if not sent:
            with _changing(db) as (_, lines):
                lines[:] = [*waiting, *lines][-NOTICES_KEPT:]
    return len(waiting) if sent else 0


# ------------------------------------------------------------------ one call
_call: contextvars.ContextVar[dict[str, bool] | None] = contextvars.ContextVar("claude_first_call", default=None)


@contextmanager
def one_call() -> Iterator[None]:
    """One routed call: inside it Claude is asked at most once."""
    if _call.get() is not None:
        yield
        return
    token = _call.set({"asked": False})
    try:
        yield
    finally:
        _call.reset(token)


@contextmanager
def gemini() -> Iterator[None]:
    """The calls inside are Gemini's whatever the routes say: a check of what Claude wrote, a draft by the other one."""
    token = _call.set({"asked": True})
    try:
        yield
    finally:
        _call.reset(token)


def asked() -> bool:
    return bool((_call.get() or {}).get("asked"))


def was_out() -> bool:
    """Whether Claude did not take this call because it is out: resting after a failure, too slow in this run, or
    failed just now on credit, a cap, a rate limit or an outage. Never for a task that is not Claude's, a picture, or
    the part of the cap kept for writing: those are Gemini's by choice, and stay Gemini's (free_llm.call)."""
    return bool((_call.get() or {}).get("out"))


def _note_out() -> None:
    if (call := _call.get()) is not None:
        call["out"] = True


def has_pictures(prompt: Any) -> bool:
    """Whether `prompt` holds a picture block: in a list, a tuple or any other sequence of blocks."""
    if isinstance(prompt, str | bytes) or not isinstance(prompt, Sequence):
        return False
    return any(isinstance(b, dict) and b.get("type") == "image" for b in prompt)


def closed(task: str, task_class: str = "heavy", pictures: bool = False, kind: str = "") -> str:
    """Why this call goes to Gemini, "" when Claude is asked. Only while Claude first is on. `kind`: LIGHT, HEAVY or
    WAITED_FOR, for its rest; as the task's own when not said."""
    from . import free_llm
    from .llm import claude_available
    route = ROUTES.get(task, DEFAULT)
    if not route.claude:
        return route.why
    if pictures and not route.pictures:
        return "pictures stay with Gemini until both were measured"
    if not free_llm.paid_fallback_allowed():
        return "only free calls here"
    if not claude_available():
        return "ANTHROPIC_API_KEY is not configured"
    if cause := resting(kind=kind or (LIGHT if _light(route, task_class) else HEAVY)):
        return f"Claude is out ({cause})"
    if _patience() < 30:
        return "Claude was too slow in this run"
    to_the_end = route.to_the_end if route.to_the_end is not None else (task_class == "heavy" and not route.light)
    if not to_the_end and spent() >= RESERVE_AT * cap():
        return f"the last {1 - RESERVE_AT:.0%} of the cap is kept for writing and checking"
    return ""


def _light(route: Route, task_class: str) -> bool:
    return task_class == "light" if route.light is None else route.light


def alone() -> bool:
    """Whether each side writes alone (a comparison): no draft is asked of the other provider."""
    return _forced.get() is not None


def stands_in() -> bool:
    """Claude may answer a call that was Gemini's and that Gemini could not take: never one Claude failed already."""
    from .llm import claude_available
    return not asked() and claude_available() and not resting()


def _cached(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}


def system_blocks(system: str) -> Any:
    """The fixed instructions with a cache mark, when they are long enough to be cached."""
    return [_cached(system)] if len(system) >= CACHE_FROM_CHARS else system


def prompt_blocks(prompt: Any) -> Any:
    """A text prompt cut after its facts, which every draft and check of the topic repeats; its words are unchanged."""
    if isinstance(prompt, str):
        for mark in _STABLE_ENDS:
            head, end, tail = prompt.partition(mark)
            if end and tail.strip() and len(head) >= CACHE_FROM_CHARS:
                return [_cached(head + end), {"type": "text", "text": tail}]
    return prompt


def writers() -> list[str]:
    """The Claude models that write the scripts, in order; in a comparison the named one alone, since another model's
    script would be no comparison."""
    return [_writer.get()] if _writer.get() else list(config.CLAUDE_FIRST_WRITER)


def _another_model_may(e: BaseException) -> bool:
    """Whether the next writer is asked after this failure: it declined, or this model is not to be had (unknown, not
    allowed, refused as a request, overloaded). Never after one that kept its caller waiting, nor for a matter of money
    or of the key, which is the same for every model."""
    import anthropic

    from .llm import Declined
    status = int(getattr(e.__cause__, "status_code", 0) or 0)
    if isinstance(e, Declined) or status in (403, 404):
        return True
    return (_cause(e) in ("busy", "outage") or (status == 400 and not _cause(e))) and not isinstance(
        e.__cause__, anthropic.APIConnectionError)


def _in_order(send: Callable[[list[str] | None], Any], chains: Sequence[list[str] | None]) -> Any:
    """The answer of the first of `chains` that takes the request; the last failure is raised."""
    import anthropic

    from .llm import LLMError
    for chain in chains[:-1]:
        try:
            return send(chain)
        except (LLMError, anthropic.AnthropicError) as e:
            if not _another_model_may(e) or _patience() < 30:
                raise
            log.warning("%s could not write (%s); the next writer is asked.", ", ".join(chain or []), e)
    return send(chains[-1])


def write(system: Any, prompt: Any, schema: Any, **kwargs: Any) -> Any:
    """A draft by the writers in their order, for the caller that asks Claude itself (script_engine._other_writer)."""
    from .llm import structured_call
    return _in_order(lambda chain: structured_call(system, prompt, schema, **{**kwargs, "models": chain}),
                     [[m] for m in writers()])


def ask(system: str, prompt: Any, schema: Any, *, task_class: str = "heavy", effort: str | None = None,
        max_tokens: int | None = None, models: list[str] | None = None, timeout: float | None = None,
        waited_for: bool = False) -> Any:
    """Claude's answer, or None when Gemini takes this call: not Claude's task, or Claude could not (why is kept)."""
    import anthropic

    from .llm import current_task, structured_call
    if asked() or not on():
        return None
    task = current_task()
    route = ROUTES.get(task, DEFAULT)
    light = _light(route, task_class)
    kind = WAITED_FOR if waited_for else LIGHT if light else HEAVY
    try:
        why = closed(task, task_class, has_pictures(prompt), kind)
    except sqlite3.Error as e:   # what Claude has cost cannot be read: it is not asked
        why = f"its ledger cannot be read ({e})"
    if why:
        log.debug("Claude first: %s goes to Gemini (%s).", task, why)
        if why.startswith(("Claude is out", "Claude was too slow")):
            _note_out()
        return None
    if (call := _call.get()) is not None:
        call["asked"] = True
    room = (max_tokens or (4_000 if light else 16_000)) + (
        route.thinking or (LIGHT_THINKING if light else HEAVY_THINKING))
    chains = ([[m] for m in writers()] if task == "script_writing" and not light else
              [models or (config.LIGHT_TASK_MODELS if light else None)])

    def send(chain: list[str] | None) -> Any:
        began, answered = time.time(), False
        try:
            answer = structured_call(system_blocks(system), prompt_blocks(prompt), schema,
                                     effort=effort or ("low" if light else "medium"),
                                     max_tokens=min(room, MOST_TOKENS), models=chain, stream=kind == HEAVY,
                                     request_timeout=min(timeout or (LIGHT_TIMEOUT if light else HEAVY_TIMEOUT),
                                                         _patience()))
            answered = True
            return answer
        except sqlite3.Error:   # before the request: nobody waited
            began = time.time()
            raise
        finally:
            _count_waiting(time.time() - began, answered)
    started = time.time()
    try:
        got = _in_order(send, chains)
    except sqlite3.Error as e:   # before the request: no hold, no request
        log.warning("Claude is not asked for %s: its ledger cannot be written (%s).", task, e)
        return None
    except (LLMError, anthropic.AnthropicError) as e:
        cause = _quietly(note_failure, e, kind) or ""
        if _cause(e) or isinstance(e, DoesNotFit):
            _note_out()
        log.warning("Claude could not take %s (%s); Gemini takes it.%s", task, e,
                    f" Claude rests: {cause}." if cause else "")
        return None
    _quietly(note_success, started, kind)
    return got


def _quietly(note: Any, *args: Any) -> Any:
    """What is noted beside an answer never costs it."""
    try:
        return note(*args)
    except sqlite3.Error as e:
        log.warning("Claude first: could not be noted (%s).", e)
        return None


# ------------------------------------------------------------------ the review card
def card_line(models: dict[str, Any]) -> str:
    """Who wrote and who checked, for a script made while this was on."""
    writer = [str(m) for m in models.get("writer") or []]
    checks = list(dict.fromkeys(str(m) for k in ("first_check", "second_check") for m in models.get(k) or []))
    said = "; ".join(x for x in (f"written by {', '.join(writer)}" if writer else "",
                                 f"checked by {' and '.join(checks)}" if checks else "") if x)
    if not said:
        return ""
    claude = [m for m in writer if m.startswith("claude")]
    if writer and not claude:
        said += " (Gemini stood in for Claude)" if writer[0].startswith("gemini") else " (standing in for Claude)"
    elif len(claude) < len(writer):
        said += " (Claude was out for a part of it)"
    if one_provider(writer, [str(m) for m in models.get("second_check") or []]):
        said += STILL_MISSING
    elif same_model(writer, [str(m) for m in models.get("second_check") or []]):
        said += CHECKED_ITSELF
    return f"🧠 Models: {said}"


CHECKED_ITSELF = ". ⚠️ The second check is by the model that wrote it: no other one could be asked"
STILL_MISSING = (". ⏳ Second check still missing: only Claude has checked what Claude wrote. Gemini's check is made "
                 "up by itself; nothing of it posts before that")


def provider(model: str) -> str:
    """The company behind a model's name as the records have it."""
    from .openai_llm import is_openai_model
    name = str(model).strip().lower()
    return ("claude" if name.startswith("claude") else "openai" if name.startswith("gpt") or is_openai_model(name)
            else name.split("-")[0].split(":")[0])


def one_provider(writers: list[str], checkers: list[str]) -> bool:
    """Whether Claude wrote (or may have: a writer nobody recorded) and gave a part of the second check too. Each
    checker stands for the sentences it was asked about, so one of Claude's leaves some with nobody else's look.
    Where Gemini alone wrote and nobody else could be asked, its own check stands and the card says so
    (CHECKED_ITSELF)."""
    wrote = {provider(m) for m in writers} or {"claude"}
    return "claude" in wrote and any(provider(m) == "claude" for m in checkers)


# ------------------------------------------------------------------ the screen
def projected(db: Any, now: datetime) -> float | None:
    """What the cycle will have cost at its end if it goes on like this; None in its first day."""
    start, end = cycle(now, db)
    gone = (now - start).total_seconds()
    return spent(db, start) * (end - start).total_seconds() / gone if gone >= 86_400 else None


def _set(db: Any, key: str, value: str, words: str) -> None:
    db.set_setting(key, value)
    with _changing(db) as (state, _):   # a new amount, cycle or switch: Claude is asked again at once
        for old in ("all", LIGHT, HEAVY, "told"):
            state.pop(old, None)
    from . import provider_status
    provider_status.clear("claude")
    db.record_audit_event("", username="", action="setting", payload=f"Claude first: {words}")   # shown as "operator"
    log.info("Claude first: %s.", words)


def missing() -> str:
    from .llm import claude_available
    if not claude_available():
        return "There is no Claude key in the settings (ANTHROPIC_API_KEY)."
    if not config.is_configured(config.GEMINI_FREE_API_KEY):   # without it nothing writes here (free_llm.available)
        return "There is no free Gemini key in the settings (GEMINI_FREE_API_KEY), so nothing could take over."
    return ""


def not_ready() -> str:
    """Why it cannot be switched on, "" when it can: missing(), or no key to sign the checks with. What Claude wrote and
    only Claude checked waits for a signed check of another provider, which would then never count."""
    from .record_signing import key_problem
    return missing() or ("There is no key to sign the fact checks with (FACT_RECORD_KEY), so what Claude writes could "
                         "never post." if key_problem() else "")


def _spent_day(db: Any, now: datetime) -> float:
    with db._conn() as conn:
        return _spent_today(conn, now)


def counts_here() -> str:
    """Said wherever the cap is shown or chosen: the credit is one, and each database counts only its own."""
    here = "production" if config.RELIC_ENVIRONMENT == "production" else "development"
    other = "development" if here == "production" else "production"
    return f"This counts {here} only. {other.capitalize()} spends the same credit and has a cap of its own."


def _figures(db: Any, now: datetime) -> list[str]:
    limit, (start, end) = cap(db), cycle(now, db)
    used, ahead = spent(db, start), projected(db, now)
    lines = ["", f"💵 ${used:.2f} of ${limit:.0f} spent, ${max(0.0, limit - used):.2f} left",
             f"Today: ${_spent_day(db, now):.2f} of ${brake(db):.0f}",
             f"Cycle: {_date(start)} to {_date(end)}",
             f"At this pace: about ${ahead:.0f} by its end" if ahead is not None else "Its end: too early to say"]
    if ahead is not None and used < limit < ahead:
        lines.append(f"The cap would be reached on {_date(start + (now - start) * (limit / used))}.")
    if cause := resting(db, now):
        said = _words(cause, db) or "Claude is busy. Gemini takes the calls for two minutes."
        lines += ["", f"🔁 {html.escape(said, quote=False)}"]
    elif used >= RESERVE_AT * limit:
        lines.append("The rest is kept for writing and checking: small tasks go to Gemini.")
    return lines


def screen(db: Any, note: str = "", now: datetime | None = None) -> tuple[str, list[list[dict[str, str]]]]:
    is_on, limit, day, stop = on(db), cap(db), cycle_day(db), brake(db)
    held = without_key(db)
    lines = ["🧠 <b>Claude first</b>", *(["", note] if note else []), "", f"Now: <b>{'on' if is_on else 'off'}</b>", "",
             "Claude writes, checks and plans. When its cap is used up or it does not answer, Gemini takes over by "
             "itself." if is_on else f"⚠️ {held}" if held else "Gemini does the work, as before."]
    if is_on:
        lines += ["", f"Scripts: {html.escape(', else '.join(writers()))}, else Gemini"]
    lines += _figures(db, now or datetime.now(UTC)) if is_on else [
        "", f"Set for when it is on: ${limit:.0f} a billing cycle, from day {day} of the month, at most "
        f"${brake(db):.0f} a day"]
    lines += ["", counts_here()]
    lines += ["", f"<i>From {RESERVE_AT:.0%} of the cap on, small tasks go to Gemini. Looks at pictures stay with "
                  "Gemini; which photo goes with which sentence is Claude's. Credit you do not use ends "
                  "with the cycle: set the day your plan is billed.</i>"]
    rows = [[{"text": "⏹ Turn it off", "callback_data": "v2.claudeset:off"} if is_on or held else
             {"text": "▶️ Turn it on", "callback_data": "v2.claudeask:"}],
            [{"text": f"{'➖' if n < limit else '➕'} Cap ${n}", "callback_data": f"v2.claudeset:cap {n}"}
             for n in (int(limit) - 10, int(limit) + 10) if CAP_RANGE[0] <= n <= CAP_RANGE[1]],
            [{"text": f"{'➖' if n < stop else '➕'} ${n} a day", "callback_data": f"v2.claudeset:brake {n}"}
             for n in (int(stop) - 2, int(stop) + 2) if BRAKE_RANGE[0] <= n <= BRAKE_RANGE[1]],
            [{"text": f"{'◀' if n < day else '▶'} From day {n}", "callback_data": f"v2.claudeset:day {n}"}
             for n in (day - 1, day + 1) if 1 <= n <= 31]]
    if day != config.CLAUDE_CREDIT_DAY:
        rows.insert(1, [{"text": f"📅 From day {config.CLAUDE_CREDIT_DAY}, as your credit",
                         "callback_data": f"v2.claudeset:day {config.CLAUDE_CREDIT_DAY}"}])
    from . import openai_tier   # rc104: who takes the text work when Claude is out, and what it spent
    try:
        lines += ["", "🤖 <b>OpenAI</b>, next in line for text when Claude is out", *openai_tier.lines(db, now)]
    except sqlite3.Error as e:   # its figures never cost Claude's page
        log.warning("OpenAI's figures could not be read (%s).", e)
    rows.append([{"text": "🤖 OpenAI", "callback_data": "v2.openai:"}])
    return "\n".join(lines), rows


_SETTINGS = {"cap": (CAP, CAP_RANGE, "the cap", "cap ${}"), "day": (DAY, (1, 31), "the day", "cycle from day {}"),
             "brake": (BRAKE, BRAKE_RANGE, "the brake", "at most ${} a day")}


def answer(db: Any, command: str, args: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The screen, its question and its settings (control.make_command_handler)."""
    what, _, number = args.strip().lower().partition(" ")
    if command == "v2.claudeset" and what == "off":
        if not chosen(db):
            return screen(db, "Already off.")
        _set(db, SWITCH, "off", "off")
        return screen(db, "⏹ Turned off. The next call is Gemini's.")
    if command == "v2.claudeset" and what in _SETTINGS:
        key, (low, high), name, words = _SETTINGS[what]
        if not (number.strip().isdecimal() and low <= int(number) <= high):
            return screen(db, f"⚠️ Not changed: {name} is a whole number from {low} to {high}.")
        words = words.format(int(number))
        _set(db, key, str(int(number)), words)
        return screen(db, f"✅ Set: {words}.")
    if command in ("v2.claudeask", "v2.claudeon"):
        if on(db):
            return screen(db, "Already on. Nothing changed.")
        if why := not_ready():
            return screen(db, f"⚠️ Not turned on. {why}")
        if command == "v2.claudeask":
            other = ("" if cycle_day(db) == config.CLAUDE_CREDIT_DAY else
                     f" Your credit is renewed on day {config.CLAUDE_CREDIT_DAY}: set that first.")
            return (f"🧠 <b>Turn Claude first on?</b>\n\nClaude then writes, checks and plans, for at most "
                    f"${cap(db):.0f} in a billing cycle, which starts on day {cycle_day(db)} of the month, and "
                    f"${brake(db):.0f} a day.{other} {counts_here()}\n\nGemini takes over by "
                    "itself when that is used up or Claude does not answer.\n\nIt starts with the next call, also in "
                    "a run that is being made.",
                    [[{"text": "✅ Yes, turn it on", "callback_data": "v2.claudeon:"}],
                     [{"text": "✖ Not now", "callback_data": "v2.claude:"}]])
        _set(db, SWITCH, "on", "on")
        return screen(db, "✅ Turned on.")
    return screen(db)
