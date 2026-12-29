"""
src/free_llm.py
===============
Zero-cost text model for script research, writing and fact checks: Gemini on the free tier.

It uses GEMINI_FREE_API_KEY, which must come from a Google project with billing turned off. When the
free daily quota is used up (or the free model stays overloaded), a call may fall back to the billed
GEMINI_API_KEY, but only for task classes with a monthly cap above zero and only while that month's
paid spend for the class is under it: PAID_FALLBACK_LIGHT_MONTHLY_USD (photo review, sound plan) and
PAID_FALLBACK_HEAVY_MONTHLY_USD (scripts, fact sheets, fact checks). Each paid call's cost is
recorded (llm_usage, task "paid-fallback:<class>"). Otherwise calls fail with FreeQuotaUnavailable.
Temporary overloads (HTTP 503) are retried with jittered exponential backoff when nothing stands behind the free
key; when the capped billed key can take the call, the first 503 or timeout moves it there
(CAPACITY_FAILURES_BEFORE_BILLED, operator 2026-12-08), a heavy text request on the free key is given up after
FREE_HEAVY_REQUEST_TIMEOUT, and the free model is then skipped for FREE_SLOW_COOLDOWN_SECONDS. Fail over fast (L-1,
2026-12-07): a provider that has said it is overloaded or out of quota is waited on for at most
FAILOVER_WAIT_SECONDS in all, a Retry-After over SHORT_RETRY_AFTER_SECONDS is not waited on, and a billed key that
answers 429/503, or does not answer in time (2026-12-08), is not asked again when Claude stands behind it (call()):
the call moves to the next tier at once. A call every tier refused this way raises llm.ProviderUnavailable (an
outage, not the topic's problem). Every request's key, status and seconds go into the call's llm_calls.jsonl line
("attempts"). Free-tier prompts may be used by Google to improve its products: only public research material
is sent.
"""

import contextvars
import logging
import random
import re
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Type, TypeVar

from pydantic import BaseModel

from . import claude_first, config, cost_ledger, gemini, slowdown
from .llm import (BudgetExceeded, CreditExhausted, LLMError, LLMRefusal, ProviderUnavailable, base_model,
                  before_request, current_task, note_served, served_count)

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")


class FreeQuotaUnavailable(LLMRefusal):
    """No free key, or its free quota is used up for now. Its message is written here for the operator (why the free
    key did not take the call and why no billed key could), so it is shown as it is (rc86 fix round 2, F1)."""


class PaidFallbackFailed(LLMError):
    """The billed key was tried (twice when the failure was transient) and failed: asking again at once repeats
    the same wait (a picture look that failed this way cost about 250 s before its own retry, run audit 2026-10-29)."""


class GeminiQuotaOutage(FreeQuotaUnavailable, ProviderUnavailable):
    """The free model refused (429) or stayed overloaded (503) and no billed key could take the call: an outage, so
    asking again later can work (temporary, rc86 fix round 3). A FreeQuotaUnavailable raised for no free key, for
    FREE_TIER_HEAVY=false, or for the billed key's spent cap or credit is not: the operator or the month changes it;
    the same cap or credit after the free key's own outage is temporary on its instance (_billed_closed)."""

    temporary = True

    def __init__(self, *args, providers=("Gemini",)):
        super().__init__(*args, providers=providers)


class PaidFallbackUnavailable(PaidFallbackFailed, ProviderUnavailable):
    """The billed key was quota-refused, overloaded, failing on its side or not answering too: an outage."""

    def __init__(self, *args, providers=("Gemini",)):
        super().__init__(*args, providers=providers)


class GeminiUnavailable(ProviderUnavailable):
    """The free model's connection kept dropping, or an operator-facing call timed out: an outage."""

    def __init__(self, *args, providers=("Gemini",)):
        super().__init__(*args, providers=providers)


def enabled() -> bool:
    """The free engine's way of working: Wikipedia and its cited pages as evidence, every call through this module.
    Claude first (src/claude_first.py) is that too, with Claude asked before Gemini."""
    return config.SCRIPT_ENGINE in ("free", claude_first.ENGINE) or claude_first.on()


def available() -> bool:
    return config.is_configured(config.GEMINI_FREE_API_KEY)


# Paid-tier prices, USD per million tokens (input, output with the thinking), from the Gemini pricing page (read
# 2026-12-28). A model that Google routes to another costs what that one does (llm.ROUTED_TO); one not listed costs as
# much as the dearest listed. The introductory prices of 3.6 and 3.8 Flash end with 2026.
PAID_PRICES = {"gemini-3.8-flash": (0.75, 3.75), "gemini-3.6-flash": (0.75, 3.75),
               "gemini-3.5-flash-lite": (0.30, 2.50)}
PAID_PRICES_FROM_2027 = {**PAID_PRICES, "gemini-3.8-flash": (1.50, 7.50), "gemini-3.6-flash": (1.50, 7.50)}
PRICE_RISE = date(2027, 1, 1)


def _today() -> date:
    return datetime.now(UTC).date()


def paid_price(model: str) -> tuple[float, float]:
    """(input, output) in USD per million tokens on today's date: what the spending caps count."""
    prices = PAID_PRICES_FROM_2027 if _today() >= PRICE_RISE else PAID_PRICES
    return prices.get(base_model(model)) or max(prices.values())


ALLOW_PAID_FALLBACK = True  # evals switch this off: a test should never spend
# Free quota only for the calls made inside free_only(), on this thread: the improvement loop's rule draft runs
# beside a production run, and switching the module-wide flag off for it would take the paid fallback away
# from that run's calls too (audit, 2026-10-28)
_free_only: contextvars.ContextVar = contextvars.ContextVar("free_llm_free_only", default=False)


def paid_fallback_allowed() -> bool:
    return ALLOW_PAID_FALLBACK and not _free_only.get()


class free_only:
    """with free_only(): the calls inside use the free quota only; other threads are not affected."""

    def __enter__(self):
        self._token = _free_only.set(True)
        return self

    def __exit__(self, *exc):
        _free_only.reset(self._token)
        return False


# Set by a caller that hands a failed Gemini call to Claude (call(), the evidence re-check, the picture look): only
# then does a billed key that timed out, refused or was overloaded skip its second try (rc-failover review F1). A
# direct caller with no Claude path (still_vision, picture_coverage, image_quarantine) keeps it: in the dev records
# both billed timeouts were answered by the second try.
_claude_behind: contextvars.ContextVar = contextvars.ContextVar("free_llm_claude_behind", default=False)


class claude_behind:
    """with claude_behind(): the caller gives a call that fails on Gemini to Claude when Claude is ready."""

    def __enter__(self):
        self._token = _claude_behind.set(True)
        return self

    def __exit__(self, *exc):
        _claude_behind.reset(self._token)
        return False


def _claude_takes_over() -> bool:
    return _claude_behind.get() and claude_fallback_ready()


def _paid_cap(task_class: str) -> float:
    return config.PAID_FALLBACK_LIGHT_MONTHLY_USD if task_class == "light" else config.PAID_FALLBACK_HEAVY_MONTHLY_USD


def _paid_spend(task_class: str) -> float:
    from datetime import datetime, timezone
    from .db import PipelineDatabase
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    with PipelineDatabase()._conn() as conn:
        row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE task = ? AND substr(created_at, 1, 7) = ?",
                           (f"paid-fallback:{task_class}", month)).fetchone()
    return float(row[0])


HOLD_WAIT_SECONDS, HOLD_LOOK_SECONDS = 60.0, 2.0


def _hold(task_class: str, usd: float) -> str:
    """A hold on the class's cap for a call that may cost `usd` (cost_ledger.hold). Where only the calls under way leave
    no room, it waits for them, at most HOLD_WAIT_SECONDS (less where somebody waits for this call): most cost far less
    than they hold. A ledger that cannot be written is an outage of a moment, never sqlite's own error."""
    cap = _paid_cap(task_class)
    looks = int(min(HOLD_WAIT_SECONDS, _request_timeout.get() or HOLD_WAIT_SECONDS) / HOLD_LOOK_SECONDS)
    for look in range(looks + 1):
        try:
            return cost_ledger.hold(task_class, usd, cap, lambda: _paid_spend(task_class))
        except cost_ledger.DoesNotFit as e:
            if look == looks or e.spent + usd > cap:
                raise
        except sqlite3.Error as e:
            raise GeminiQuotaOutage("The cost of a billed Gemini call could not be noted just now, so nothing was "
                                    "asked. Try again.") from e
        if (before := before_request.get()) is not None:   # a cancelled job, a limit of time: not waited past
            before(0.0)
        time.sleep(HOLD_LOOK_SECONDS)
    raise AssertionError("unreachable")


def _thinking(level: str) -> dict:
    """The thinking keyword only when a level was asked for (a stub without it keeps working)."""
    return {"thinking": level} if level else {}


_thinking_level: contextvars.ContextVar = contextvars.ContextVar("free_llm_thinking", default=None)
# A per-request time limit on the free and the billed key alike (structured(request_timeout=...)): a one-picture
# look waited 120 s per billed try (run audit 2026-10-29). None: each call's own default.
_request_timeout: contextvars.ContextVar = contextvars.ContextVar("free_llm_request_timeout", default=None)


def _limit(timeout) -> dict:
    """The timeout keyword only when one was set (a stub without it keeps working)."""
    return {"timeout": timeout} if timeout else {}


# Each request of the current structured() call, in order: {"key", "status", "seconds"} and "waited" (the
# backoff slept before it). The run record kept only a call's final outcome, so the 2026-11-10 writer failures
# had to be inferred from their total time (WRITER-TIMEOUT diagnosis, finding 4).
_attempts: contextvars.ContextVar = contextvars.ContextVar("free_llm_attempts", default=None)
_waited: contextvars.ContextVar = contextvars.ContextVar("free_llm_waited", default=0.0)


def _overloaded(e: Exception) -> bool:
    return "overloaded" in str(e).lower() or "503" in str(e)


def _server_side(e: Exception) -> bool:
    """Overloaded (503), or another failure on the provider's side (HTTP 500, 502, 504): capacity, not the request."""
    return _overloaded(e) or bool(re.search(r"\bHTTP 5\d\d\b", str(e)))


def _status(e: Exception) -> str:
    """A failed request's status as recorded in llm_calls.jsonl."""
    if isinstance(e, gemini.QuotaExhausted):
        return "429"
    if isinstance(e, gemini.CreditExhausted):
        return "402"
    if isinstance(e, gemini.RequestTimedOut):
        return "timeout"
    if isinstance(e, gemini.ConnectionDropped):
        return "dropped"
    if isinstance(e, gemini.EmptyReply):
        return "empty"
    if _overloaded(e):
        return "503"
    if _server_side(e):
        return "5xx"
    return "error" if isinstance(e, gemini.GeminiError) else type(e).__name__


def _ask(key_name: str, *args, **kwargs):
    """gemini.structured, with the request's key ("free", "spare", "billed"), status and seconds noted."""
    gemini._set_usage(0, 0)   # what is booked after it is this request's own, also when `before` stops it
    if (before := before_request.get()) is not None:   # the most a billed answer may cost, its thinking included
        before(_most(kwargs.get("model") or "", *args[:2]) if key_name == "billed" else 0.0)
    started = time.perf_counter()
    status = "ok"
    try:
        return gemini.structured(*args, **kwargs)
    except Exception as e:
        status = _status(e)
        if key_name == "billed" and status in ("429", "402", "503", "5xx"):
            from .llm import request_refused
            request_refused()
        raise
    finally:
        attempts = _attempts.get()
        if attempts is not None:
            entry = {"key": key_name, "status": status, "seconds": round(time.perf_counter() - started, 2)}
            if _waited.get():
                entry["waited"] = round(_waited.get(), 2)
                _waited.set(0.0)
            attempts.append(entry)


def _most(model: str, system="", prompt="") -> float:
    return cost_ledger.most(model or config.GEMINI_MODEL, claude_first.tokens_of(system, prompt))


def _ask_billed(system, prompt, schema: type[T], model: str, task_class: str, **kwargs) -> T:
    """One request on the billed key: held against the cap at the most it may cost, and booked at what it did cost,
    also when nothing usable came back. Raises cost_ledger.DoesNotFit, before anything is asked."""
    key, answered = _hold(task_class, _most(model, system, prompt)), False
    try:
        result = _ask("billed", system, prompt, schema, model=model, key=config.GEMINI_API_KEY, **kwargs)
        answered = True
        return result
    finally:
        cost_ledger.book(model, "paid fallback", task_class, answered, ends=key)


def _wait(seconds: float) -> None:
    """Sleep before the next request; the time is noted on that request's attempt."""
    time.sleep(seconds)
    _waited.set(_waited.get() + seconds)


# The time this structured() call has slept on providers that said they were overloaded or out of quota (L-1): at
# most FAILOVER_WAIT_SECONDS before the call moves to the next tier (timeouts and dropped connections keep their rules)
_capacity_waited: contextvars.ContextVar = contextvars.ContextVar("free_llm_capacity_waited", default=0.0)


def _capacity_pause(e: Exception, default: float | None) -> float | None:
    """The pause before asking a provider that refused (429) or was overloaded (5xx) again, or None: move on now.
    A Retry-After the reply names is honoured when it is at most SHORT_RETRY_AFTER_SECONDS (a longer one means
    switch); without one, `default` (None: do not ask again), cut to what is left of FAILOVER_WAIT_SECONDS: the call
    never waits past it in all, and with less than MIN_CAPACITY_PAUSE left it moves on."""
    left = FAILOVER_WAIT_SECONDS - _capacity_waited.get()
    asked = getattr(e, "retry_after", None)
    if asked is not None:
        return float(asked) if asked <= SHORT_RETRY_AFTER_SECONDS and asked <= left else None
    if default is None or left < MIN_CAPACITY_PAUSE:
        return None
    return min(float(default), left)


def _capacity_wait(seconds: float) -> None:
    _wait(seconds)
    _capacity_waited.set(_capacity_waited.get() + seconds)


def _backoff(delay: float) -> float:
    """The wait before a retry: the exponential step times a random factor in [1 - BACKOFF_JITTER,
    1 + BACKOFF_JITTER]. Google's troubleshooting guide asks for exponential backoff with jitter on 503, so
    callers that met the same overload do not all ask again at the same moment."""
    return delay * random.uniform(1 - BACKOFF_JITTER, 1 + BACKOFF_JITTER)


def _billed_closed(why: str, billed: str, outage: bool) -> FreeQuotaUnavailable:
    """The refusal when the billed key cannot take a call the free key did not: its cap is spent or its credit is
    (`billed` says which). With `outage` the cause is the free key's own quota or overload, which passes: the next
    call asks the free key again, so it is temporary on this instance and says to try again later (rc86 fix round 4).
    Its class stays FreeQuotaUnavailable: a GeminiQuotaOutage is a ProviderUnavailable (the outage, hold and standby
    paths). Without `outage` (no free key, FREE_TIER_HEAVY=false) the operator or the month changes it."""
    if not outage:
        return FreeQuotaUnavailable(f"{why} {billed}")
    error = FreeQuotaUnavailable(f"{why.rstrip('.')}. {billed} Try again later, when the free model can take it again.")
    error.temporary = True
    return error


def _paid_fallback(system, prompt, schema: type[T], model: str, task_class: str, why: str,
                   outage: bool = False) -> T:
    """The capped billed key for a call the free key could not take. `outage`: the free key refused it (429) or stayed
    overloaded, so a call no billed key can take either is a GeminiQuotaOutage (L-3), not a configuration matter."""
    thinking = _thinking_level.get()
    request_timeout = _request_timeout.get()
    # A light, text-only task first tries the second free model (when enabled after measurement).
    if task_class == "light" and isinstance(prompt, str) and config.GROQ_LIGHT_FALLBACK:
        from . import groq
        if groq.available():
            try:
                result = groq.structured(system, prompt, schema, **_thinking(thinking))   # the effort too (QF-99)
                note_served(f"groq:{config.GROQ_MODEL}")
                log.info("Free Gemini unavailable (%s); answered by the free Groq model.", why)
                return result
            except groq.GroqError as e:
                log.info("Free Groq model unavailable too (%s).", e)
    unavailable = GeminiQuotaOutage if outage else FreeQuotaUnavailable
    if not (paid_fallback_allowed() and config.is_configured(config.GEMINI_API_KEY) and _paid_cap(task_class) > 0):
        raise unavailable(why)
    if config.GEMINI_API_KEY == config.GEMINI_FREE_API_KEY:
        raise unavailable(why + " (GEMINI_API_KEY is the free key, so there is no paid fallback)")
    spent, cap = _paid_spend(task_class), _paid_cap(task_class)
    if spent >= cap:
        from . import provider_status
        provider_status.note_capped("gemini-billed", f"the ${cap:.2f} monthly cap for {task_class} tasks is spent",
                                    until=provider_status.next_month())
        raise _billed_closed(why, f"The paid fallback for {task_class} tasks has reached its ${cap:.2f} monthly cap "
                                  f"(${spent:.2f} spent).", outage)
    # Said once per reason (a configured FREE_TIER_HEAVY=false put this line on every call: 66 of them in
    # production's log); later calls are logged at debug with the running spend.
    level = logging.DEBUG if why in _announced else logging.INFO
    _announced.add(why)
    log.log(level, "Free Gemini unavailable (%s); using the billed key for this %s task ($%.2f of $%.2f this month).",
            why, task_class, spent, cap)
    # Two tries on the billed key (operator, 2026-10-25) before the task leaves Gemini for the Claude standby:
    # a timeout, a dropped connection or an empty reply is sent once more; spent credit or the key's own quota is
    # not, as a second try cannot change it. An overloaded or refusing billed key (429/5xx) is asked again only
    # after a short Retry-After it names, or, with no Claude behind it, once after BILLED_RETRY_SECONDS; with Claude
    # ready behind the caller (claude_behind) the call moves there at once (L-1, operator 2026-12-07: the Nazca run
    # lost 23 minutes to such waits), as it does after a billed timeout (2026-12-08).
    for billed_try in (1, 2):
        try:
            result = _ask_billed(system, prompt, schema, model, task_class, **_thinking(thinking),
                                 **_limit(request_timeout))
            break
        except cost_ledger.DoesNotFit as e:
            waits = e.spent + e.usd <= cap   # only the calls under way leave no room
            if not waits:   # nothing is there to be given back: what is left stays unused this month
                from . import provider_status
                provider_status.note_capped("gemini-billed", f"what is left of the ${cap:.2f} monthly cap for "
                                            f"{task_class} tasks does not cover another request",
                                            until=provider_status.next_month())
            raise _billed_closed(why, f"The paid fallback for {task_class} tasks might pass its ${cap:.2f} monthly cap "
                                      f"({e}).", outage or waits) from e
        except gemini.CreditExhausted as e:  # prepaid credit spent: the same wait as the cap, until the operator tops up
            from . import provider_status
            provider_status.note_capped("gemini-billed", "its prepaid credit is depleted (HTTP 402); top up the project's "
                                        "billing in Google AI Studio")
            raise _billed_closed(why, f"The paid fallback cannot run either: {e}", outage) from e
        except gemini.GeminiError as e:  # the billed key failed too (its own quota, an outage)
            # A reply with no output (EmptyReply) is sent once more too: another sample usually answers.
            capacity = isinstance(e, gemini.QuotaExhausted) or _server_side(e)
            passing = isinstance(e, (gemini.RequestTimedOut, gemini.ConnectionDropped, gemini.EmptyReply))
            unanswered = isinstance(e, (gemini.RequestTimedOut, gemini.ConnectionDropped))
            failed = PaidFallbackUnavailable if capacity or unanswered else PaidFallbackFailed
            if billed_try == 2 or not (capacity or passing):
                raise failed(f"{why} The paid fallback also failed: {e}") from e
            if isinstance(e, gemini.RequestTimedOut) and _tier_behind_ready():   # rc-openai: Claude or OpenAI
                # Operator, 2026-12-08: with Claude behind it, a billed key that did not answer in time is not waited
                # on a second time; the caller gives the call to Claude (Gemini is not asked again in this call).
                raise failed(f"{why} The paid fallback also failed: {e}") from e
            if capacity:
                refused = isinstance(e, gemini.QuotaExhausted)
                again = None if refused or _tier_behind_ready() else BILLED_RETRY_SECONDS
                pause = _capacity_pause(e, again)
                if pause is None:   # the next tier takes it now (call()), or the call fails fast
                    raise failed(f"{why} The paid fallback also failed: {e}") from e
                log.info("Billed Gemini %s (HTTP %s); asking once more in %.0f s.",
                         "refused the call" if refused else "is overloaded", _status(e), pause)
                _capacity_wait(pause)
                continue
            log.info("Billed Gemini call failed (%s); trying once more.", type(e).__name__)
            _wait(BILLED_RETRY_SECONDS)
    from . import provider_status
    provider_status.clear("gemini-billed")  # a billed call went through: a depleted-credit notice is over
    return result


# A direct call's prompt is inside its `ask`, so its size is guessed high; a search asks at most three times
# (gemini.research: twice, then through the other interface)
DIRECT_PROMPT_TOKENS, SEARCH_REQUESTS = 50_000, 3


def billed(ask: Callable[[], R], what: str, task_class: str = "heavy", model: str = "", requests: int = 1) -> R:
    """A direct call on the billed key (`ask`: gemini.research or gemini.structured, which leave what they used in
    gemini.used), inside the class's monthly cap and written to llm_usage as every paid fallback is, also when it
    fails after it was paid for. `requests`: how many it may make. FreeQuotaUnavailable, before anything is asked, once
    the cap is zero, is spent or might be passed. With one key for both (a free one) it costs nothing and has no cap."""
    model = model or config.GEMINI_MODEL
    if config.GEMINI_API_KEY == config.GEMINI_FREE_API_KEY and config.is_configured(config.GEMINI_API_KEY):
        gemini._set_usage(0, 0)
        try:
            return ask()
        finally:
            _record_free(model, *gemini.last_usage(), task_class)
    spent, cap = _paid_spend(task_class), _paid_cap(task_class)
    if cap <= 0:
        raise FreeQuotaUnavailable(f"This is switched off: the monthly limit for {task_class} AI tasks is $0. "
                                   "Nothing was asked.")
    if spent >= cap:
        raise FreeQuotaUnavailable(f"The ${cap:.2f} monthly cap for {task_class} AI tasks is reached (${spent:.2f} "
                                   "spent). Nothing was asked; it opens again next month.")
    usd = cost_ledger.most(model, DIRECT_PROMPT_TOKENS, requests)
    if (before := before_request.get()) is not None:
        before(usd)
    try:
        key = _hold(task_class, usd)
    except cost_ledger.DoesNotFit as e:
        refusal = FreeQuotaUnavailable(f"This might pass the ${cap:.2f} monthly cap for {task_class} AI tasks ({e}). "
                                       "Nothing was asked.")
        refusal.temporary = e.spent + e.usd <= cap   # only the calls under way leave no room
        raise refusal from e
    gemini._set_usage(0, 0)
    answered = False
    try:
        result = ask()
        answered = True
        return result
    finally:
        if any(gemini.used()) or any(gemini.last_usage()):
            cost_ledger.book(model, what, task_class, answered, ends=key)
        else:
            cost_ledger.release(key)


def direct(system: str, prompt: str, schema: type[T], what: str, *, key: str, thinking: str | None = None) -> T:
    """One small Gemini request on `key`, with no other tier behind it, booked as any other: free on the free key,
    inside the light tasks' monthly cap on the billed one."""
    if key != config.GEMINI_FREE_API_KEY:
        return billed(lambda: gemini.structured(system, prompt, schema, key=key, thinking=thinking), what, "light")
    result = gemini.structured(system, prompt, schema, key=key, thinking=thinking)
    _record_free(config.GEMINI_MODEL, *gemini.last_usage(), "light")
    return result


_announced: set = set()  # reasons for using the billed key already said in this process's log
SPARE_COOLDOWN_SECONDS = 3600
_spare_down_until = 0.0  # monotonic time before which a failed spare key is not tried again
# After the free key's 429 on a model, light calls on that model skip it for a while, as the spare key is skipped
# after it fails: every light call hit the free 429 first and then the billed key (run audit 2026-10-29). Heavy
# calls still ask the free key first: a free script or fact check is worth the wait of a refused request.
FREE_COOLDOWN_SECONDS = 600
_free_down_until: dict = {}  # (free key, model) -> monotonic time before which light calls skip the free key


# After the free model timed out or was overloaded (503), the run's next calls on that model (light and heavy) skip it
# for FREE_SLOW_COOLDOWN_SECONDS when the billed key can take them (operator, 2026-12-08); a permitted spare key is
# still asked first. An operator-facing call neither starts the skip nor obeys it; another 5xx (one request's 500)
# does not start it, nor does a 429: a refusal costs about a second, and the light-call 429 cooldown above covers it. Across the dev runs' records,
# 45 of the 49 failed free requests that followed such a failure on the same model in the same run came within
# 10 minutes of it, and the 15 free successes in that window took 31-270 s (median 135 s), against the billed key's
# median of 26 s (p90 101 s) on heavy calls.
FREE_SLOW_COOLDOWN_SECONDS = 600
_free_slow_until: dict = {}  # (free key, model) -> monotonic time before which calls skip the slow free model


def free_cooling(model: str) -> bool:
    """Whether the free key refused `model` (HTTP 429) within FREE_COOLDOWN_SECONDS."""
    return time.monotonic() < _free_down_until.get((config.GEMINI_FREE_API_KEY, model), 0.0)


def free_slow(model: str) -> bool:
    """Whether the free model `model` timed out or was overloaded within FREE_SLOW_COOLDOWN_SECONDS."""
    return time.monotonic() < _free_slow_until.get((config.GEMINI_FREE_API_KEY, model), 0.0)


def _note_slow(model: str) -> None:
    _free_slow_until[(config.GEMINI_FREE_API_KEY, model)] = time.monotonic() + FREE_SLOW_COOLDOWN_SECONDS


def _billed_ready(task_class: str) -> bool:
    """Whether the billed key may take a `task_class` call (its monthly spend is checked when it does): only then
    is the free key skipped while it cools down; with nothing behind it, the free key is still asked."""
    return (paid_fallback_allowed() and config.is_configured(config.GEMINI_API_KEY)
            and config.GEMINI_API_KEY != config.GEMINI_FREE_API_KEY and _paid_cap(task_class) > 0)


def _billed_can_take(task_class: str) -> bool:
    """_billed_ready and room for one more request under this month's cap: only then does an overloaded free model give
    the call to the billed key early; otherwise the free key keeps its retries (a spent cap would only fail sooner)."""
    return _billed_ready(task_class) and (_paid_spend(task_class) + cost_ledger.under_way(task_class) + _most("")
                                          <= _paid_cap(task_class))


def _tally(busy: int, timed_out: int) -> str:
    """What the free key's capacity failures were, e.g. "(2 attempts): 1 busy (HTTP 503), 1 timed out"."""
    parts = ([f"{busy} busy (HTTP 503)"] if busy else []) + ([f"{timed_out} timed out"] if timed_out else [])
    return f"({busy + timed_out} attempts): " + ", ".join(parts)


def _spare_key() -> str:
    """The spare free key, only while explicitly permitted (see config) and never the billed key."""
    key = config.GEMINI_FREE_API_KEY_SPARE
    if (config.GEMINI_SPARE_KEY_PERMITTED and config.is_configured(key)
            and key not in (config.GEMINI_FREE_API_KEY, config.GEMINI_API_KEY)):
        return key
    return ""


def structured(system: str, prompt, schema: Type[T], role: str = "writer", attempts: int = 4,
               task_class: str = "heavy", timeout: float = None, thinking: str = None,
               request_timeout: float = None) -> T:
    """Schema-constrained output from the free model ("writer") or the different checking model ("checker").
    task_class "light" (photo review, sound plan) or "heavy" (writing, checking) picks the paid-fallback cap.
    `timeout`: an operator is waiting (a timeout gives way, never reaches the billed key). `request_timeout`: each
    request's limit on the free and the billed key, the usual fallbacks unchanged (a one-picture look: 45 s).
    Every call is recorded in the current run's llm_calls.jsonl (src/ops.py) with its length and tokens."""
    from .llm import current_task
    from .ops import record_llm_call
    with claude_first.one_call():   # Claude first, where the task is Claude's; call() asked it already
        got = claude_first.ask(system, prompt, schema, task_class=task_class, effort=thinking,
                               timeout=request_timeout or timeout, waited_for=bool(timeout))
    if got is not None:
        return got
    model = config.FREE_CHECKER_MODEL if role == "checker" else config.FREE_WRITER_MODEL
    if task_class == "light" and isinstance(prompt, str) and config.FREE_LIGHT_MODEL:
        model = config.FREE_LIGHT_MODEL  # its own free limits; photo review (images) stays on the main models
    started = time.perf_counter()
    token = _thinking_level.set(thinking)
    # an operator-facing call's own limit holds on the billed key too, never Gemini's 300 s default (review F2)
    limit_token = _request_timeout.set(request_timeout or timeout)
    tried = []
    attempts_token, waited_token = _attempts.set(tried), _waited.set(0.0)
    capacity_token = _capacity_waited.set(0.0)
    noted, answered = served_count(), ""
    try:
        result = _structured_on(model, system, prompt, schema, role, attempts, task_class, timeout, thinking)
        answered = next((a["key"] for a in reversed(tried) if a["status"] == "ok"), "")
        if served_count() == noted:   # a Gemini key answered (free, spare or billed: all on `model`)
            note_served(model, answered)
    except Exception as e:
        tokens_in, tokens_out = gemini.last_usage() if tried else (0, 0)   # an answer nobody could use was paid for too
        record_llm_call(current_task(), model, time.perf_counter() - started, outcome=type(e).__name__, role=role,
                        tokens_in=tokens_in or 0, tokens_out=tokens_out or 0, attempts=tried)
        raise
    finally:
        _thinking_level.reset(token)
        _request_timeout.reset(limit_token)
        _attempts.reset(attempts_token)
        _waited.reset(waited_token)
        _capacity_waited.reset(capacity_token)
    tokens_in, tokens_out = gemini.last_usage()
    if answered in ("free", "spare"):
        _record_free(model, tokens_in, tokens_out, task_class, key=answered)
    record_llm_call(current_task(), model, time.perf_counter() - started, tokens_in=tokens_in or 0,
                    tokens_out=tokens_out or 0, role=role, attempts=tried)
    return result


def _record_free(model: str, tokens_in: int, tokens_out: int, task_class: str, key: str = "free") -> None:
    """A free call's tokens in the ledger, at no cost (operator, 2026-12-27: only the billed calls were known, so what
    all the work would cost elsewhere could not be said). Never raises."""
    try:
        from .db import PipelineDatabase
        spare = {"account": cost_ledger.account(model, "free-spare")} if key == "spare" else {}
        PipelineDatabase().record_llm_usage(f"{model} (free tier)", tokens_in or 0, tokens_out or 0, 0, 0.0,
                                            task=f"free:{task_class}", **spare)
    except Exception as e:  # noqa: BLE001 - accounting never breaks a run
        log.warning("Could not record a free call's tokens: %s", type(e).__name__)


def _structured_on(model: str, system: str, prompt, schema: Type[T], role: str, attempts: int,
                   task_class: str, timeout: float, thinking: str = None) -> T:
    if not available():
        return _paid_fallback(system, prompt, schema, model, task_class,
                              "GEMINI_FREE_API_KEY is not set (create it in a Google project without billing).")
    if task_class == "heavy" and not config.FREE_TIER_HEAVY:
        return _paid_fallback(system, prompt, schema, model, task_class,
                              "heavy tasks use the billed key here (FREE_TIER_HEAVY=false)")
    limit = timeout or _request_timeout.get()
    if not limit and task_class == "heavy" and isinstance(prompt, str) and _billed_can_take(task_class):
        # the free key only, and only with the billed key there to take over; the billed key keeps its own limit,
        # and a free-only call (cap spent, no billed key, free_only()) keeps Gemini's default (review F3)
        limit = FREE_HEAVY_REQUEST_TIMEOUT
    wait = _limit(limit)

    def refused(e, why: str = "") -> T:   # the free key's quota: the spare key (while it answers), then the billed key
        global _spare_down_until
        spare = _spare_key()
        if spare and time.monotonic() >= _spare_down_until:
            try:
                return _ask("spare", system, prompt, schema, model=model, key=spare, **_thinking(thinking), **wait)
            except gemini.GeminiError as e2:
                # Skipped for a while after failing: production lost 5 minutes on every call to a spare
                # key that never answered before reaching the billed key.
                _spare_down_until = time.monotonic() + SPARE_COOLDOWN_SECONDS
                log.info("Spare free key unavailable too (%s); not tried again for %d min.",
                         e2, SPARE_COOLDOWN_SECONDS // 60)
        return _paid_fallback(system, prompt, schema, model, task_class,
                              why or f"The free Gemini quota is used up for now ({model}): {e}", outage=True)

    spare_up = bool(_spare_key()) and time.monotonic() >= _spare_down_until
    if task_class == "light" and free_cooling(model) and (spare_up or _billed_ready(task_class)):
        # Said once per reason by _paid_fallback; the free key is asked again when the cooldown is over.
        return refused(f"refused within the last {FREE_COOLDOWN_SECONDS // 60} min (HTTP 429), not asked again yet")
    if not timeout and free_slow(model) and _billed_can_take(task_class):
        # An operator-facing call (`timeout`) still asks the free key: its timeouts never reach the billed key. The
        # skip is in the call's attempts, so a run audit tells it from a refusal; a permitted spare key is asked first.
        attempts_seen = _attempts.get()
        if attempts_seen is not None:
            attempts_seen.append({"key": "free", "status": "skipped", "seconds": 0.0})
        return refused(None, f"The free model {model} timed out or was overloaded within the last "
                             f"{FREE_SLOW_COOLDOWN_SECONDS // 60} min, not asked again yet")
    delay = 15.0
    # Consecutive capacity failures (503 or timeout) and the totals of each: the hand-over to the billed key counted
    # attempts, so one 503 and then one timeout gave up as "2 attempts" after a single timeout (2026-11-10).
    streak = busy = timed_out = 0
    for attempt in range(1, attempts + 1):
        try:
            result = _ask("free", system, prompt, schema, model=model, key=config.GEMINI_FREE_API_KEY,
                          **_thinking(thinking), **wait)
            _free_slow_until.pop((config.GEMINI_FREE_API_KEY, model), None)   # it answered: no longer skipped
            return result
        except gemini.QuotaExhausted as e:
            if task_class == "light" and (spare_up or _billed_ready(task_class)):   # only with a key to go to
                log.info("Free Gemini quota refused %s (HTTP 429); light calls use the %s key for %d min.",
                         model, "spare" if spare_up else "billed", FREE_COOLDOWN_SECONDS // 60)
                _free_down_until[(config.GEMINI_FREE_API_KEY, model)] = time.monotonic() + FREE_COOLDOWN_SECONDS
            return refused(e)
        except gemini.ConnectionDropped as e:
            # A dropped connection (Richat's documentary check died on one after 8 minutes): send again.
            # It is not a quota or capacity problem, so it never moves the work to the billed key.
            streak = 0
            if attempt == attempts:
                raise GeminiUnavailable(f"Free model {model} failed: {e}") from e
            pause = _backoff(delay)
            log.info("Free model %s connection dropped (attempt %d); retrying in %.0fs.", model, attempt, pause)
            slowdown.note("the free AI model's connection dropped, retrying")
            _wait(pause)
            delay *= 2
        except gemini.RequestTimedOut as e:
            # No answer in time (production's 2026-10-23 run lost its script to one 300 s timeout). Sent
            # again with backoff; an operator-facing call (its own short timeout) gives way instead, and a
            # long task that keeps timing out is treated like an overloaded model: the capped billed key.
            # After TIMEOUTS_BEFORE_BILLED timeouts, not all `attempts`: each costs about five minutes, and a
            # development run spent 18 minutes on one step waiting through them (operator, 2026-10-25). With
            # the billed key able to take it, the first timeout is enough (CAPACITY_FAILURES_BEFORE_BILLED, 2026-12-08:
            # a Nazca writer call waited 2 x 300 s on the free key before the billed key answered).
            streak, timed_out = streak + 1, timed_out + 1
            if timeout:   # an operator-facing call's own short limit: not a reason to skip the free model later
                if attempt == attempts:
                    raise GeminiUnavailable(f"Free model {model} failed: {e}") from e
            else:
                _note_slow(model)
            if not timeout and (attempt == attempts or timed_out >= TIMEOUTS_BEFORE_BILLED
                                or (streak >= CAPACITY_FAILURES_BEFORE_BILLED and _billed_can_take(task_class))):
                return _paid_fallback(system, prompt, schema, model, task_class,
                                      f"The free model {model} did not answer in time {_tally(busy, timed_out)}",
                                      outage=True)
            pause = _backoff(delay)
            log.info("Free model %s timed out (attempt %d); retrying in %.0fs.", model, attempt, pause)
            slowdown.note("the free AI model is slow to answer, retrying")
            _wait(pause)
            delay *= 2
        except gemini.GeminiError as e:
            if not _server_side(e):
                raise LLMError(f"Free model {model} failed: {e}") from e
            # Overloaded (HTTP 503, or another 5xx): free capacity is short, often for every request at once
            # (2026-11-10: the free tier answered 503 to a one-line request while the billed key served the writer's).
            # The first hands the call to the capped billed key when it can take it; with nothing behind the free
            # key, it keeps its retries, but only within FAILOVER_WAIT_SECONDS in all and never after a long
            # Retry-After (L-1): then the call moves on (or fails) at once.
            streak, busy = streak + 1, busy + 1
            if _overloaded(e) and not timeout:   # capacity, not a request-specific 500; never an operator call's
                _note_slow(model)
            pause = _capacity_pause(e, _backoff(delay))
            if (attempt == attempts or pause is None
                    or (streak >= CAPACITY_FAILURES_BEFORE_BILLED and _billed_can_take(task_class))):
                return _paid_fallback(system, prompt, schema, model, task_class,
                                      f"The free model {model} stayed overloaded {_tally(busy, timed_out)}",
                                      outage=True)
            log.info("Free model %s busy (attempt %d); retrying in %.0fs.", model, attempt, pause)
            slowdown.note("the free AI model is busy, retrying")
            _capacity_wait(pause)
            delay *= 2
    raise LLMError("unreachable")


INTERACTIVE_TIMEOUT = 45  # seconds; someone is waiting in Telegram
TIMEOUTS_BEFORE_BILLED = 2  # a long task's free-model timeouts before the capped billed key takes it
# 503s or timeouts in a row before a task goes to the capped billed key, when that key can take it (QF-98; one since
# the operator's 2026-12-08 ruling: across the dev runs, a free retry after a 503 or a timeout failed again in 7 of 8
# light and 21 of 26 heavy calls, and the 5 heavy retries that answered took 87-270 s)
CAPACITY_FAILURES_BEFORE_BILLED = 1
# A free-key text request of a heavy task (writing, checking) is given up after this many seconds (Gemini's own
# default is 300). From the dev runs' llm_calls.jsonl (2026-12-08): the 20 successful free heavy requests took
# p50 130 s, p90 212 s, p95 247 s, max 270 s; the p95 plus about 10 %. The billed and Claude tiers keep their limits.
FREE_HEAVY_REQUEST_TIMEOUT = 270
BACKOFF_JITTER = 0.5  # each retry wait is its exponential step (15, 30, 60 s) times a factor in [0.5, 1.5]
# L-1 (operator, 2026-12-07): the most one call waits, in all, on providers that said they are overloaded or out of
# quota before it moves to the next tier (or fails, with none); a Retry-After longer than SHORT_RETRY_AFTER_SECONDS
# is never waited on; the billed key's one more try after a 503 with nothing behind it waits BILLED_RETRY_SECONDS
FAILOVER_WAIT_SECONDS = 30.0
SHORT_RETRY_AFTER_SECONDS = 10.0
BILLED_RETRY_SECONDS = 10.0
MIN_CAPACITY_PAUSE = 1.0   # less than this left of FAILOVER_WAIT_SECONDS: no wait worth making, move on


def call(system: str, prompt, schema: Type[T], role: str = "writer", task_class: str = "heavy",
         interactive: bool = False, openai_ok: bool = True, **claude_kwargs) -> T:
    """The free model when SCRIPT_ENGINE=free, otherwise Claude (llm.structured_call with claude_kwargs).
    interactive: an operator is waiting (issue triage): one retry and a short request timeout, so a
    stalled free model gives way to the caller's fallback in about a minute instead of five. A timeout is
    not a quota error, so it never triggers the billed fallback. rc-openai: OpenAI, when ready, is the last tier
    behind Gemini and Claude (and behind Claude on the Claude engine); `openai_ok` False keeps it out of a call (a
    check that must not run on the model that wrote what it checks). With Claude first on, Claude is asked before all of
    them, for the tasks that are its (claude_first.ROUTES), and at most once. rc104: a text call Claude could not take
    because it is out (credit, cap, rate limit, outage) goes to OpenAI next, when OpenAI was switched on in the bot
    (openai_tier.second: never by OPENAI_FALLBACK alone), and to Gemini when OpenAI cannot take it either; OpenAI too
    is asked at most once in a call."""
    from . import openai_tier
    if openai_tier.writer() and current_task() == "script_writing":   # a comparison's OpenAI arm: it writes alone
        from . import openai_llm
        kind = openai_tier.LIGHT if task_class == "light" else openai_tier.HEAVY
        # the model, the effort and the patience this call would have live (_openai_second): what passes is what runs
        return openai_llm.structured(system, prompt, schema, role=role, task_class=task_class,
                                     model=openai_tier.arm_model(task_class),
                                     **_openai_asks(task_class, kind, claude_kwargs))
    if not claude_first.on():
        return _call(system, prompt, schema, role, task_class, interactive, openai_ok, claude_kwargs)
    with claude_first.one_call():
        got = claude_first.ask(system, prompt, schema, task_class=task_class, effort=claude_kwargs.get("effort"),
                               max_tokens=claude_kwargs.get("max_tokens"), models=claude_kwargs.get("models"),
                               timeout=INTERACTIVE_TIMEOUT if interactive else None, waited_for=interactive)
        if got is not None:
            return got
        if openai_ok and claude_first.was_out():
            kind = (openai_tier.WAITED_FOR if interactive else
                    openai_tier.LIGHT if task_class == "light" else openai_tier.HEAVY)
            if openai_fallback_ready(prompt, kind, second=True):
                got = _openai_second(system, prompt, schema, role, task_class, kind, claude_kwargs)
                if got is not None:
                    return got
                openai_ok = False   # asked once: the same call never comes back to it behind Gemini
        return _call(system, prompt, schema, role, task_class, interactive, openai_ok, claude_kwargs)


def _openai_asks(task_class: str, kind: str, claude_kwargs: dict) -> dict:
    """How OpenAI is asked as the second in line, and so in a comparison's arm: the caller's effort (a small call
    low, a large one high when it names none), its room, and Claude's patience: a small call 90 s, a large one 300 s,
    one somebody waits for 45 s."""
    from . import openai_tier
    limit = {openai_tier.WAITED_FOR: openai_tier.WAITED_TIMEOUT, openai_tier.LIGHT: openai_tier.LIGHT_TIMEOUT}.get(
        kind, openai_tier.HEAVY_TIMEOUT)
    return {"effort": claude_kwargs.get("effort") or ("low" if task_class == "light" else "high"),
            "max_tokens": claude_kwargs.get("max_tokens") or openai_tier.WRITER_TOKENS, "request_timeout": limit,
            "kind": kind}


def _job_stops() -> tuple[type[BaseException], ...]:
    """What ends the job a call belongs to and is never a provider's failure: a cancel, and a job's own limit of money
    or time (llm.before_request). None of them moves a call on to the next tier."""
    from .check_call import NotChecked
    from .operator_jobs import JobCancelled, Spent
    return JobCancelled, Spent, NotChecked


def _openai_second(system: str, prompt, schema: type[T], role: str, task_class: str, kind: str,
                   claude_kwargs: dict) -> T | None:
    """rc104: OpenAI's answer to a call Claude could not take, or None when Gemini takes it: any failure of OpenAI's
    moves the call on, as Claude's does, and what it means for the next calls is kept (openai_tier.note_failure, by
    openai_llm). Any failure: also one that is no LLMError (an answer class its strict schema cannot hold, a database
    error after the answer came), since Gemini can still answer; only what ends the job itself goes up (_job_stops)."""
    from . import openai_llm, openai_tier
    stops = _job_stops()
    try:
        model = openai_tier.model_for(current_task(), task_class)
        log.warning("Claude is out; OpenAI (%s) takes this %s call before Gemini.", model, role)
        return openai_llm.structured(system, prompt, schema, role=role, task_class=task_class, model=model,
                                     **_openai_asks(task_class, kind, claude_kwargs))
    except stops:
        raise
    except Exception as e:  # noqa: BLE001 - whatever went wrong on OpenAI's side, Gemini is asked
        log.warning("OpenAI could not take this %s call (%s: %s); Gemini takes it.", role, type(e).__name__, e,
                    exc_info=not isinstance(e, LLMError))
        return None


def _call(system: str, prompt, schema: type[T], role: str, task_class: str, interactive: bool, openai_ok: bool,
          claude_kwargs: dict) -> T:
    """call() from Gemini on."""
    from .llm import structured_call
    openai_ok = openai_ok and not _openai_refuses(prompt)   # rc104: text tasks only (openai_tier.refused)
    if enabled():
        if interactive:
            return structured(system, prompt, schema, role=role, task_class=task_class, attempts=2,
                              timeout=INTERACTIVE_TIMEOUT, thinking=claude_kwargs.get("effort"))
        try:
            # Claude takes the call below when Gemini fails; OpenAI too (rc-openai) unless openai_ok is False
            with claude_behind(), openai_behind(openai_ok):
                return structured(system, prompt, schema, role=role, task_class=task_class,
                                  thinking=claude_kwargs.get("effort"))
        except LLMError as e:
            gemini_out = isinstance(e, ProviderUnavailable)
            if not claude_fallback_ready():
                if openai_ok and openai_fallback_ready(prompt):   # rc-openai: OpenAI stands behind Gemini
                    return _openai_takes(system, prompt, schema, role, task_class, [("Gemini", e)], claude_kwargs)
                if gemini_out:   # nothing behind Gemini: said once, the call fails fast (L-1)
                    log.warning("Gemini unavailable (%s); no further tier takes this %s call (the Claude fallback is "
                                "off or uncapped).", e, role)
                raise
            # Last resort, only when switched on (CLAUDE_FALLBACK) and within CLAUDE_MONTHLY_BUDGET_USD,
            # which structured_call enforces: the free and billed Gemini paths both failed. One line per switch,
            # naming the tier that took over (L-1).
            chain = ", then ".join(claude_kwargs.get("models")
                                   or dict.fromkeys([config.CLAUDE_MODEL, *config.CLAUDE_FALLBACK_MODELS]))
            log.warning("Gemini %s (%s); Claude (%s) takes this %s call.", "unavailable" if gemini_out else "failed",
                        e, chain, role)
            try:
                return structured_call(system, prompt, schema, **claude_kwargs)
            except _TIER_FAILURES as c:   # rc-openai: Claude's cap or credit too, when OpenAI stands behind it
                if openai_ok and openai_fallback_ready(prompt):
                    return _openai_takes(system, prompt, schema, role, task_class, [("Gemini", e), ("Claude", c)],
                                         claude_kwargs)
                _raise_without_openai([("Gemini", e), ("Claude", c)])
    try:
        return structured_call(system, prompt, schema, **claude_kwargs)
    except _TIER_FAILURES as c:   # rc-openai: on the Claude engine, OpenAI stands behind Claude
        if not (openai_ok and openai_fallback_ready(prompt)):
            raise
        return _openai_takes(system, prompt, schema, role, task_class, [("Claude", c)], claude_kwargs)


# --- rc-openai: OpenAI, the last tier (src/openai_llm.py) ---------------------------------------------------------
# A tier moves the call on to OpenAI when it was unavailable (ProviderUnavailable: 429, 5xx, timeout, unreachable) or
# its cap or credit was reached; Gemini moves it on for any failure, as it does to Claude. The call never loops back.
_TIER_FAILURES = (ProviderUnavailable, BudgetExceeded, CreditExhausted)
# What a tier that could not serve the call failed with: an outage, or its cap or credit reached
_UNSERVED = (ProviderUnavailable, BudgetExceeded, CreditExhausted, FreeQuotaUnavailable)


# rc-openai: set with claude_behind() by a caller that hands a failed Gemini call to OpenAI too (call() unless
# openai_ok is False; the evidence re-check when OpenAI did not write the draft). A direct caller sets neither.
_openai_behind: contextvars.ContextVar = contextvars.ContextVar("free_llm_openai_behind", default=False)


class openai_behind:
    """with openai_behind(allowed): the caller gives a call that fails on Gemini (and Claude) to OpenAI when ready."""

    def __init__(self, allowed: bool = True):
        self.allowed = bool(allowed)

    def __enter__(self):
        self._token = _openai_behind.set(self.allowed)
        return self

    def __exit__(self, *exc):
        _openai_behind.reset(self._token)
        return False


def _tier_behind_ready() -> bool:
    """A tier stands behind billed Gemini for this caller (rc-failover's claude_behind with Claude ready, or
    openai_behind with OpenAI ready): a billed key that timed out, refused or is overloaded is not asked again, the
    caller hands the call on at once (L-1). A direct caller keeps the billed key's second try."""
    return _claude_takes_over() or (_openai_behind.get() and openai_fallback_ready())


def _openai_refuses(prompt=None, second: bool = False) -> str:
    """rc104: why the task under way never goes to OpenAI, "" when it may: a picture in `prompt`, a task whose limits
    were set on Gemini's answers, a task that searches the web, or one that is not on the list of its text tasks
    (openai_tier.refused). `second`: asked as the second in line, which fewer tasks are (openai_tier.LAST_TIER_ONLY)."""
    from . import openai_tier
    return openai_tier.refused(current_task(), claude_first.has_pictures(prompt), second)


def openai_fallback_ready(prompt=None, kind: str = "heavy", second: bool = False) -> bool:
    """OpenAI may take the call under way: OPENAI_FALLBACK on, a key, a model, a monthly cap above zero and not spent,
    not switched off, under the day's brake and not resting (openai_llm.ready), paid fallbacks allowed (not inside
    free_only() or an eval), and the task one of its text tasks, with no picture in `prompt` (rc104). `second`: as the
    second in line, behind Claude and before Gemini, which also needs the bot's switch on (openai_tier.second): a host
    with OPENAI_FALLBACK=true and a switch nobody set keeps OpenAI as the last tier only. Never raises."""
    if not (config.OPENAI_FALLBACK and paid_fallback_allowed()):
        return False
    if why := _openai_refuses(prompt, second):
        log.debug("OpenAI is not asked for %s: %s.", current_task() or "this call", why)
        return False
    from . import openai_llm, openai_tier
    if second:
        try:
            if not openai_tier.second():
                return False
        except Exception as e:  # noqa: BLE001 - a switch that cannot be read is not on
            log.warning("OpenAI's switch could not be read (%s); Gemini takes the call.", type(e).__name__)
            return False
    return openai_llm.ready(kind)


def _raise_without_openai(failed: list):
    """Raises what the call ends with when no tier stands behind those in `failed` ([(name, error)], in order): the
    one tier's own error; of Gemini and Claude, Claude's cap or credit as it is, an outage naming both when both were
    unavailable (rc-llmfail's hold), and otherwise a plain LLMError."""
    if len(failed) == 1:
        raise failed[0][1]
    (_, e), (_, c) = failed
    if not isinstance(c, ProviderUnavailable):
        raise c
    if isinstance(e, ProviderUnavailable):   # every tier refused or overloaded: an outage (L-3)
        raise ProviderUnavailable(f"Gemini and Claude were unavailable. Gemini: {e} Claude: {c}",
                                  providers=("Gemini", "Claude")) from c
    # Gemini failed for another reason: not an outage of every tier
    raise LLMError(f"Gemini failed ({e}); Claude was unavailable: {c}") from None


def _openai_takes(system, prompt, schema: type[T], role: str, task_class: str, failed: list, claude_kwargs: dict) -> T:
    """OpenAI answers the call every tier in `failed` ([(name, error)], in order) could not. When OpenAI is
    unavailable too, the call is an outage (ProviderUnavailable naming every tier, rc-llmfail's hold) only if each
    tier before it was unavailable or capped and at least one was unavailable; otherwise a plain LLMError. When OpenAI
    is not asked at all for a reason of its own (its cap or day's brake, a request that does not fit under them, a
    model without a price or one it does not have), the call ends as if OpenAI had not been ready: with the error of
    the tiers before it (_raise_without_openai), so their outage stays an outage and a run's hold still sees it."""
    from . import openai_llm, openai_tier
    if why := _openai_refuses(prompt):   # every caller asks openai_fallback_ready first; this holds if one forgets
        raise LLMError(f"OpenAI does not take this call: {why}.")
    names = [name for name, _ in failed]
    said = " ".join(f"{name}: {error}" for name, error in failed)
    log.warning("%s could not take this %s call (%s); OpenAI (%s) takes it.", " and ".join(names), role, said,
                openai_tier.model_now(current_task(), task_class))
    try:
        return openai_llm.structured(system, prompt, schema, role=role, task_class=task_class,
                                     effort=claude_kwargs.get("effort") or "high",
                                     max_tokens=claude_kwargs.get("max_tokens") or 16000)
    except (openai_tier.DoesNotFit, openai_tier.NotAsked, openai_tier.OpenAIBudgetExceeded,
            openai_llm.UnknownModel) as o:
        log.warning("OpenAI does not take this %s call (%s).", role, o)
        if not failed:   # asked by itself (a second check's own order): its caller reads the reason
            raise
        _raise_without_openai(failed)
    except ProviderUnavailable as o:
        errors = [error for _, error in failed] + [o]
        tiers = [*names, "OpenAI"]
        if all(isinstance(x, _UNSERVED) for x in errors):   # never only caps: OpenAI's own failure is an outage
            raise ProviderUnavailable(f"{', '.join(tiers[:-1])} and OpenAI were unavailable. {said} OpenAI: {o}",
                                      providers=tuple(tiers)) from o
        raise LLMError(f"{' and '.join(names)} failed ({said}); OpenAI was unavailable: {o}") from None


def claude_fallback_ready() -> bool:
    """Claude may stand in for a failed Gemini call: switched on, a key, and a monthly cap above zero
    (a cap of 0 means "no cap" to structured_call, so it never enables an uncapped fallback). With Claude first on it
    may whenever it is not out, under that mode's cap; for a task whose limits were measured on Gemini's answers
    (claude_first.THRESHOLDS_ON_GEMINI) still only with CLAUDE_FALLBACK."""
    if claude_first.on():
        from .llm import current_task
        return (paid_fallback_allowed() and claude_first.stands_in()
                and (config.CLAUDE_FALLBACK or current_task() not in claude_first.THRESHOLDS_ON_GEMINI))
    if not (config.CLAUDE_FALLBACK and config.CLAUDE_MONTHLY_BUDGET_USD > 0 and paid_fallback_allowed()):
        return False
    from .llm import claude_available
    return claude_available()


def claude_engine() -> bool:
    """Claude is used only when SCRIPT_ENGINE=claude (and a key exists). Having an Anthropic key is not
    a reason to use it: on the free engine every task goes through this module and its capped fallback."""
    if enabled():
        return False
    from .llm import claude_available
    return claude_available()


def ready() -> bool:
    """Can script work run at all on the configured engine?"""
    if enabled():
        return available() or (claude_first.on() and claude_first.stands_in())
    from .llm import claude_available
    return claude_available()
