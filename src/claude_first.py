"""
src/claude_first.py
===================
"Claude first": Claude answers the language-model work, and Gemini takes over by itself (operator, 2026-12-27).

Off at install. It is switched on in the bot (📊 Status · 🧠 Claude first), where the cap and the day the billing cycle
starts are set too. They are kept in the database, so a change holds at the next call, in every process, with no
restart. Before anything is chosen: SCRIPT_ENGINE=claude-first means on, CLAUDE_MONTHLY_BUDGET_USD is the cap
(DEFAULT_CAP when it is 0) and the cycle is the calendar month.

The order of one call: Claude, free Gemini, billed Gemini (its own caps), OpenAI if it is set up. The evidence, the
prompts and the records are the free engine's whoever answers (Wikipedia and its cited pages, quoted in the prompt, no
paid web search), so a run may change provider between two calls, and a resume or a cache never notices.

- ROUTES says per task what Claude takes. Pictures stay with Gemini unless the task's row says otherwise: their
  verdicts feed limits measured on Gemini's answers (THRESHOLDS_ON_GEMINI).
- A failed call goes to Gemini. A checker's "no" is an answer and is never asked again elsewhere.
- After a clear sign that Claude is out (_REST) nobody waits for it for a while; it is asked again by itself.
- The money: `hold` reserves what a request may cost before it is sent, and the real cost takes its place after it
  (llm._record, or `settle` for a request that told no usage), across processes, so parallel calls cannot pass the cap
  together. Small tasks stop at RESERVE_AT of it.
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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config

log = logging.getLogger(__name__)

ENGINE = "claude-first"               # SCRIPT_ENGINE's value for it, and the mark in a script's llm_models["order"]
SWITCH, CAP, DAY = "claude_first:switch", "claude_first:cap_usd", "claude_first:cycle_day"
STATE, NOTICES, HOLD = "claude_first:state", "claude_first:notices", "claude_first:hold:"
DEFAULT_CAP = 170.0
CAP_RANGE = (5, 1000)
RESERVE_AT = 0.70                     # of the cap: from here on the small tasks go to Gemini
HOLD_MINUTES = 25                     # a hold outlives any request; one older belongs to a process that died
LIGHT_TIMEOUT, HEAVY_TIMEOUT = 90.0, 480.0   # seconds a request may take before Gemini is asked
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
    "evidence_check": Route(False, why="the second fact check stays with another provider than the writer"),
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


@contextmanager
def forced(value: bool) -> Iterator[None]:
    """This thread's calls as if it were on or off (scripts/compare_claude_first.py runs both ways)."""
    token = _forced.set(value)
    try:
        yield
    finally:
        _forced.reset(token)


def on(db: Any = None) -> bool:
    if _forced.get() is not None:
        return bool(_forced.get())
    chosen = _read(SWITCH, db)
    return chosen == "on" if chosen in ("on", "off") else config.SCRIPT_ENGINE == ENGINE


def cap(db: Any = None) -> float:
    start = config.CLAUDE_MONTHLY_BUDGET_USD if config.CLAUDE_MONTHLY_BUDGET_USD > 0 else DEFAULT_CAP
    try:
        return float(_read(CAP, db) or 0) or start
    except ValueError:
        return start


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
    """What Claude cost in this cycle, or since `since`: Claude's own rows (db.claude_cap_spend counts Gemini's too)."""
    db = db or _db()
    with db._conn() as conn:
        return _spent_since(conn, since or cycle(db=db)[0])


def _held(conn: sqlite3.Connection, now: datetime) -> float:
    total = 0.0
    for key, value in conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (HOLD + "%",)).fetchall():
        usd, _, until = str(value).partition("|")
        if until <= now.isoformat():
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            total += float(usd)
    return total


def _full(used: float, limit: float) -> Exception:
    from .llm import BudgetExceeded
    return BudgetExceeded(f"Claude's cap for this billing cycle is reached (${used:.2f} of ${limit:.2f}).")


def check_cap() -> None:
    """Raises llm.BudgetExceeded when nothing is left (llm.model_chain)."""
    db = _db()
    used, limit = spent(db), cap(db)
    if used >= limit:
        raise _full(used, limit)


def hold(usd: float) -> str:
    """Reserves `usd` for one request, or raises llm.BudgetExceeded when it might not fit any more. Decided in one
    transaction with what every other process holds."""
    db, now = _db(), datetime.now(UTC)
    limit, since, key = cap(db), cycle(now, db)[0], HOLD + uuid.uuid4().hex
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        used = _spent_since(conn, since)
        if used + _held(conn, now) + usd > limit:
            raise _full(used, limit)
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                     (key, f"{usd:.6f}|{(now + timedelta(minutes=HOLD_MINUTES)).isoformat()}", now.isoformat()))
    return key


def release(key: str) -> None:
    """Ends a hold: its request was recorded, or was never served. Never raises: a lost hold ends by itself."""
    try:
        with _db()._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    except sqlite3.Error as e:
        log.debug("Claude first: a hold stays until it runs out (%s).", e)


def settle(key: str, model: str, tokens_in: int, usd: float) -> None:
    """A request that came back with no usage (timed out, or an answer that could not be read) may have been billed:
    its estimate is written as its cost."""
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
_REST = {"outage": timedelta(minutes=10), "busy": timedelta(minutes=2), "credit": timedelta(hours=1),
         "limit": timedelta(hours=1), "key": timedelta(hours=1)}   # the cap: until the cycle or the amount changes
GRANT_WITHIN = timedelta(days=2)      # a cycle's credit comes some hours after the plan's payment on its first day
SAY_AGAIN = timedelta(hours=6)        # an outage that comes and goes is one matter for this long


def _cause(e: BaseException) -> str:
    """Why Claude did not answer, as it matters for the next call; "" for a matter of this one request."""
    import anthropic

    from .llm import BudgetExceeded, CreditExhausted, LLMRefusal, ProviderUnavailable
    at = e.__cause__ if isinstance(e.__cause__, anthropic.APIStatusError) else e
    status = int(getattr(at, "status_code", 0) or 0)
    if isinstance(e, BudgetExceeded):
        return "cap"
    if status == 402:
        return "credit"
    if status == 429:   # the usage tier's monthly spend cap comes as a 429 too
        return "limit" if "enforced_spend_limit_reached" in json.dumps(at.body, default=str) else "busy"
    if isinstance(e, CreditExhausted):
        return "limit" if "usage limit" in str(e) else "credit"
    if status == 400 and re.search(r"\b(?:usage|spend(?:ing)?) limits?\b", str(at), re.IGNORECASE):
        return "limit"   # the organisation's own limit, per calendar month
    if status in (401, 403) or isinstance(e, LLMRefusal):
        return "key"
    if status >= 500 or isinstance(e, ProviderUnavailable | anthropic.APIConnectionError):
        return "outage"
    return ""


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


def resting(db: Any = None, now: datetime | None = None) -> str:
    """The cause while Claude is not asked at all, else ""."""
    state = _state(db)
    if state.get("cause") == "cap":
        same = state.get("cap") == cap(db) and state.get("cycle") == cycle(now, db)[0].isoformat()
        return "cap" if same else ""
    return state.get("cause", "") if state.get("until", "") > (now or datetime.now(UTC)).isoformat() else ""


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
        "credit": f"Claude's credit is empty before your cap: ${used:.2f} of ${limit:.0f} is spent. Gemini writes and "
                  f"checks until there is credit again (the new cycle: {ends}).",
        "limit": f"Your organisation's own limit at Anthropic is reached (${used:.2f} of your ${limit:.0f} here). "
                 "Gemini writes and checks until it opens again, at the latest with the new calendar month.",
        "key": "Claude refuses the key (ANTHROPIC_API_KEY). Gemini writes and checks until it works again.",
        "outage": "Claude does not answer. Gemini writes and checks until it is back.",
    }.get(cause, "")


def note_failure(e: BaseException) -> str:
    """Keeps why Claude is out, so the next calls do not wait for it, and one line for you, once per cause."""
    cause = _cause(e)
    if not cause:
        return ""
    db, now = _db(), datetime.now(UTC)
    words, limit, began = _words(cause, db), cap(db), cycle(now, db)[0].isoformat()
    with _changing(db) as (state, lines):
        said = state.get("said") or {}
        new = state.get("cause") != cause or (
            cause == "cap" and (state.get("cycle"), state.get("cap")) != (began, limit))
        recent = cause == "outage" and said.get(cause, "") > (now - SAY_AGAIN).isoformat()
        state.update(cause=cause, at=time.time(), cap=limit, cycle=began,
                     until="" if cause == "cap" else (now + _REST[cause]).isoformat())
        if words and new and not recent:
            lines.append(f"🔁 {words}")
            state["said"], state["told"] = {**said, cause: now.isoformat()}, True
    if cause == "cap":
        from . import provider_status
        provider_status.note_capped("claude", "its cap for this billing cycle is used up",
                                    until=cycle(now, db)[1].isoformat())
    return cause


def note_success(started: float) -> None:
    """Claude answered a request sent at `started`: a rest noted before that is over, and that is said when it was."""
    seen = _state()
    if not seen.get("cause") or float(seen.get("at") or 0) > started:
        return   # an answer to a request from before the outage proves nothing
    with _changing(_db()) as (state, lines):
        if state.pop("cause", None) and state.pop("told", False):
            lines.append("✅ Claude is back: it writes and checks again.")


def announce(db: Any, bot: Any) -> int:
    """Sends the lines that wait (main's daemon, each minute). What could not be sent waits for the next time."""
    waiting = json.loads(_read(NOTICES, db) or "[]")
    if waiting:   # one item, the newest line last: a switch to Gemini and back within the minute reads as both
        bot.notify("🧠 <b>Claude first</b>\n" + "\n".join(html.escape(x, quote=False) for x in waiting), group="info",
                   key="claude-first")
        with _changing(db) as (_, lines):
            del lines[:len(waiting)]
    return len(waiting)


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


def has_pictures(prompt: Any) -> bool:
    return isinstance(prompt, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in prompt)


def closed(task: str, task_class: str = "heavy", pictures: bool = False) -> str:
    """Why this call goes to Gemini, "" when Claude is asked. Only while Claude first is on."""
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
    if cause := resting():
        return f"Claude is out ({cause})"
    to_the_end = route.to_the_end if route.to_the_end is not None else (task_class == "heavy" and not route.light)
    if not to_the_end and spent() >= RESERVE_AT * cap():
        return f"the last {1 - RESERVE_AT:.0%} of the cap is kept for writing and checking"
    return ""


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


def ask(system: str, prompt: Any, schema: Any, *, task_class: str = "heavy", effort: str | None = None,
        max_tokens: int | None = None, models: list[str] | None = None, timeout: float | None = None) -> Any:
    """Claude's answer, or None when Gemini takes this call: not Claude's task, or Claude could not (why is kept)."""
    import anthropic

    from .llm import LLMError, current_task, structured_call
    if asked() or not on():
        return None
    task = current_task()
    if why := closed(task, task_class, has_pictures(prompt)):
        log.debug("Claude first: %s goes to Gemini (%s).", task, why)
        return None
    if (call := _call.get()) is not None:
        call["asked"] = True
    light = ROUTES.get(task, DEFAULT).light
    light = task_class == "light" if light is None else light
    room = (max_tokens or (4_000 if light else 16_000)) + (LIGHT_THINKING if light else HEAVY_THINKING)
    started = time.time()
    try:
        got = structured_call(system_blocks(system), prompt_blocks(prompt), schema,
                              effort=effort or ("low" if light else "medium"), max_tokens=min(room, MOST_TOKENS),
                              models=models or (config.LIGHT_TASK_MODELS if light else None),
                              request_timeout=timeout or (LIGHT_TIMEOUT if light else HEAVY_TIMEOUT))
    except (LLMError, anthropic.AnthropicError) as e:
        cause = note_failure(e)
        log.warning("Claude could not take %s (%s); Gemini takes it.%s", task, e,
                    f" Claude rests: {cause}." if cause else "")
        return None
    note_success(started)
    return got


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
    return f"🧠 Models: {said}"


# ------------------------------------------------------------------ the screen
def projected(db: Any, now: datetime) -> float | None:
    """What the cycle will have cost at its end if it goes on like this; None in its first day."""
    start, end = cycle(now, db)
    gone = (now - start).total_seconds()
    return spent(db, start) * (end - start).total_seconds() / gone if gone >= 86_400 else None


def _set(db: Any, key: str, value: str, words: str) -> None:
    db.set_setting(key, value)
    with _changing(db) as (state, _):   # a new amount, cycle or switch: Claude is asked again at once
        for old in ("cause", "until", "at", "told"):
            state.pop(old, None)
    from . import provider_status
    provider_status.clear("claude")
    db.record_audit_event("", username="", action="setting", payload=f"Claude first: {words}")   # shown as "operator"
    log.info("Claude first: %s.", words)


def missing() -> str:
    from .llm import claude_available
    if not claude_available():
        return "There is no Claude key in the settings (ANTHROPIC_API_KEY)."
    if not (config.is_configured(config.GEMINI_FREE_API_KEY) or config.is_configured(config.GEMINI_API_KEY)):
        return "There is no Gemini key in the settings, so nothing could take over."
    return ""


def _figures(db: Any, now: datetime) -> list[str]:
    limit, (start, end) = cap(db), cycle(now, db)
    used, ahead = spent(db, start), projected(db, now)
    lines = ["", f"💵 ${used:.2f} of ${limit:.0f} spent, ${max(0.0, limit - used):.2f} left",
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
    is_on, limit, day = on(db), cap(db), cycle_day(db)
    lines = ["🧠 <b>Claude first</b>", *(["", note] if note else []), "", f"Now: <b>{'on' if is_on else 'off'}</b>", "",
             "Claude writes, checks and plans. When its cap is used up or it does not answer, Gemini takes over by "
             "itself." if is_on else "Gemini does the work, as before."]
    lines += _figures(db, now or datetime.now(UTC)) if is_on else [
        "", f"Set for when it is on: ${limit:.0f} a billing cycle, from day {day} of the month"]
    lines += ["", f"<i>From {RESERVE_AT:.0%} of the cap on, small tasks go to Gemini. Looks at pictures stay with "
                  "Gemini. Credit you do not use ends with the cycle: set the day your plan is billed.</i>"]
    rows = [[{"text": "⏹ Turn it off", "callback_data": "v2.claudeset:off"} if is_on else
             {"text": "▶️ Turn it on", "callback_data": "v2.claudeask:"}],
            [{"text": f"{'➖' if n < limit else '➕'} Cap ${n}", "callback_data": f"v2.claudeset:cap {n}"}
             for n in (int(limit) - 10, int(limit) + 10) if CAP_RANGE[0] <= n <= CAP_RANGE[1]],
            [{"text": f"{'◀' if n < day else '▶'} From day {n}", "callback_data": f"v2.claudeset:day {n}"}
             for n in (day - 1, day + 1) if 1 <= n <= 31]]
    if day != config.CLAUDE_CREDIT_DAY:
        rows.insert(1, [{"text": f"📅 From day {config.CLAUDE_CREDIT_DAY}, as your credit",
                         "callback_data": f"v2.claudeset:day {config.CLAUDE_CREDIT_DAY}"}])
    return "\n".join(lines), rows


def answer(db: Any, command: str, args: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The screen, its question and its settings (control.make_command_handler)."""
    what, _, number = args.strip().lower().partition(" ")
    if command == "v2.claudeset" and what == "off":
        if not on(db):
            return screen(db, "Already off.")
        _set(db, SWITCH, "off", "off")
        return screen(db, "⏹ Turned off. The next call is Gemini's.")
    if command == "v2.claudeset" and what in ("cap", "day"):
        low, high = CAP_RANGE if what == "cap" else (1, 31)
        if not (number.strip().isdecimal() and low <= int(number) <= high):
            return screen(db, f"⚠️ Not changed: {'the cap' if what == 'cap' else 'the day'} is a whole number from "
                              f"{low} to {high}.")
        words = f"cap ${int(number)}" if what == "cap" else f"cycle from day {int(number)}"
        _set(db, CAP if what == "cap" else DAY, str(int(number)), words)
        return screen(db, f"✅ Set: {words}.")
    if command in ("v2.claudeask", "v2.claudeon"):
        if on(db):
            return screen(db, "Already on. Nothing changed.")
        if why := missing():
            return screen(db, f"⚠️ Not turned on. {why}")
        if command == "v2.claudeask":
            other = ("" if cycle_day(db) == config.CLAUDE_CREDIT_DAY else
                     f" Your credit is renewed on day {config.CLAUDE_CREDIT_DAY}: set that first.")
            return (f"🧠 <b>Turn Claude first on?</b>\n\nClaude then writes, checks and plans, for at most "
                    f"${cap(db):.0f} in a billing cycle, which starts on day {cycle_day(db)} of the month.{other} "
                    "Gemini takes over by itself when that is used up or Claude does not answer.\n\nIt starts with the "
                    "next call, also in a run that is being made.",
                    [[{"text": "✅ Yes, turn it on", "callback_data": "v2.claudeon:"}],
                     [{"text": "✖ Not now", "callback_data": "v2.claude:"}]])
        _set(db, SWITCH, "on", "on")
        return screen(db, "✅ Turned on.")
    return screen(db)
