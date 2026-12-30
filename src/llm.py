"""
src/llm.py
==========
Thin wrapper around the Anthropic SDK.

Grounded calls run in two phases:
  1. research()        - Claude with the server-side web search tool, plain-text answer.
                         Sources are the URLs the search actually returned (from
                         web_search_tool_result blocks, plus any citation metadata),
                         never from model-written text. With web_search_20260209 the
                         results pass through dynamic filtering, and the final text
                         often carries no citations, so result blocks are the main source.
  2. structured_call() - no tools; the answer is constrained to a Pydantic schema.
Keeping web search (whose citations are always on) separate from structured output
avoids combining two features in one request, and gives callers a trustworthy set of
retrieved URLs to check model-reported sources against.

Resilience and cost control:
  - Model chain: CLAUDE_MODEL first, then CLAUDE_FALLBACK_MODELS when a model is
    overloaded, unavailable or rate-limited. (Credit is per account, so an exhausted
    balance fails every Claude model; that is reported as CreditExhausted.)
  - Every call's token and search usage is priced and recorded (see configure_usage).
  - Optional monthly budget: once reached, use CLAUDE_BUDGET_MODEL, or stop if unset.
"""

import contextvars
import logging
import re
import time
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from typing import Any, Callable, List, Optional, Tuple, Type, TypeVar

import anthropic
from pydantic import BaseModel

from .config import (
    ANTHROPIC_API_KEY,
    CLAUDE_BUDGET_MODEL,
    CLAUDE_FALLBACK_MODELS,
    CLAUDE_MODEL,
    CLAUDE_MONTHLY_BUDGET_USD,
    is_configured,
)
from .models import Source
from .operator_jobs import Refusal

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Server-side refusal fallback: on a policy decline the API re-runs the request on a
# fallback model chosen by refusal category, inside the same call. Not every model
# supports it (Claude Haiku 5.5 has none), so it is only sent where accepted. Not for claude-opus-5-6, which would
# accept it: config.CLAUDE_FIRST_WRITER says who writes after it, and "default" chooses by itself.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_REFUSAL_FALLBACK_MODELS = ("claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-fable-5", "claude-sonnet-5-5")
_MAX_CONTINUATIONS = 5

# USD per million tokens (input, output); web search is $10 per 1,000 searches. With CACHE_READ and LONG_PROMPT from
# platform.claude.com/docs/en/about-claude/pricing, read 2026-12-27. Writing the 5-minute cache costs 1.25 x the input.
MODEL_PRICES = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-fable-5-1": (10.00, 50.00),
    "claude-opus-5-6": (4.00, 20.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
CACHE_READ = {"claude-fable-5-2": 0.025, "claude-fable-5-1": 0.025, "claude-opus-5-6": 0.05, "claude-opus-5-5": 0.05,
              "claude-sonnet-5-6": 0.05, "claude-sonnet-5-5": 0.05}   # of the input price; every other model 0.1
LONG_PROMPT = {"claude-haiku-5-5": (100_000, 0.50, 2.50)}   # a longer prompt pays these prices for all its tokens
WEB_SEARCH_PRICE = 0.01


class LLMError(RuntimeError):
    pass


class Declined(LLMError):
    """The model answered without doing it (stop_reason "refusal", or "schema_enforcement_failed", which Claude Opus
    5.6 has: its answer did not keep to the form): another model may."""


class LLMRefusal(LLMError, Refusal):
    """rc86 fix round 2, F1: an LLMError whose message is a sentence written for the operator (no key, a rejected
    key, spent credit, the monthly budget), so a job or command it stops shows it (operator_jobs.refusal_of). Marked
    where it is raised: an LLMError that carries the SDK's or a server's text stays a plain LLMError, and its text
    stays in the log. Still an LLMError, so every `except LLMError` catches it as before."""


class CreditExhausted(LLMRefusal):
    pass


class BudgetExceeded(LLMRefusal):
    pass


class ProviderUnavailable(LLMError):
    """Every model tier asked for this call was quota-refused (429), overloaded (503/529), failing on its side (5xx)
    or not answering: a provider outage, never the topic's problem (L-3, U-12). `providers` names the tiers that were
    asked, e.g. ("Gemini", "Claude"); a run that stops on one keeps its topic queued and offers Try again."""

    def __init__(self, *args, providers: tuple[str, ...] = ()):
        super().__init__(*args)
        self.providers = tuple(providers)

    def who(self) -> str:
        """The tiers that were unavailable as the operator reads them: "Gemini and Claude", "Gemini"."""
        names = list(dict.fromkeys(self.providers)) or ["The AI provider"]
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    def headline(self) -> str:
        """The outage in a few words: "Gemini and Claude were unavailable", "Gemini was unavailable"."""
        return f"{self.who()} {'were' if len(set(self.providers)) > 1 else 'was'} unavailable"


class IndependentCheckUnavailable(LLMRefusal):
    """The second, independent fact check has no model to run on but the ones that wrote the draft (L-2): a matter of
    configuration (SECOND_CHECK_MODELS, the writer chain, a Gemini key) or of which model wrote it, never a provider
    outage (RC-LLMFAIL S1): it is said in plain words, the run stops as any failure does, and it never feeds the
    outage path (Try again, the topic kept queued, the outage count). It never checks its own writing."""


def writer_models(payload: dict | None) -> list[str]:
    """The models that answered a draft's writer calls (script_engine records them in payload["llm_models"])."""
    models = ((payload or {}).get("llm_models") or {}).get("writer") or []
    return [str(m) for m in models if m]


def may_have_written(payload: dict | None) -> list[str]:
    """writer_models, and with Claude first on, where nobody recorded who wrote, every model Claude may have written
    with: an unknown writer is never taken for somebody else."""
    from . import claude_first, config
    found = writer_models(payload)
    if found or not claude_first.on():
        return found
    return list(dict.fromkeys([*claude_first.writers(), config.CLAUDE_MODEL, *config.CLAUDE_FALLBACK_MODELS,
                               *config.LIGHT_TASK_MODELS]))


def independent_models(candidates, payload: dict | None) -> list[str]:
    """`candidates` (in order, once each) without the Claude models that wrote this draft (L-2): the second check
    never runs on the model that wrote what it checks. Only Claude models are candidates; the Gemini checker is
    compared where it is asked (trace_check, idea_pool)."""
    wrote = {base_model(m) for m in may_have_written(payload) if m.startswith("claude")}
    return [m for m in dict.fromkeys(c for c in candidates if c) if base_model(m) not in wrote]


def second_check_pool(first, payload: dict | None) -> list[str]:
    """The Claude models a second check of this draft may run on, best first (L-2, RC-LLMFAIL S1): `first`
    (SECOND_CHECK_MODELS), then the writer chain (CLAUDE_MODEL, CLAUDE_FALLBACK_MODELS), without any model that
    wrote the draft. The web second opinion and the evidence check use the same pool."""
    from . import config
    return independent_models([*first, config.CLAUDE_MODEL, *config.CLAUDE_FALLBACK_MODELS], payload)


def provider_outage(error: BaseException | None) -> ProviderUnavailable | None:
    """The ProviderUnavailable that `error` is, or was explicitly raised from (`raise ... from`, its __cause__ chain),
    or None: a run's failure is an outage only when the error that stopped it came from one. An error merely raised
    while an outage was being handled (__context__) is its own failure, not the outage's; an independent check with
    no model to run on is a configuration matter, never an outage, whatever preceded it (RC-LLMFAIL S1)."""
    seen = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, IndependentCheckUnavailable):
            return None
        if isinstance(error, ProviderUnavailable):
            return error
        seen.add(id(error))
        error = error.__cause__
    return None


# Hooks wired by the application (main.py) to the database.
_record_usage: Optional[Callable[..., None]] = None
_month_spend: Optional[Callable[[str], float]] = None


# Which pipeline task the current calls belong to (e.g. "second_check"), for cost per task.
_task: contextvars.ContextVar[str] = contextvars.ContextVar("llm_task", default="other")


@contextmanager
def task(name: str):
    """Labels every Claude call inside the block with `name` in the usage records."""
    token = _task.set(name)
    try:
        yield
    finally:
        _task.reset(token)


# The model that actually answered each call made inside watch_served() (the photo callouts' audit records it: a
# budget swap, a refusal fallback or the free engine's Claude last resort serves another model than configured).
_served: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("llm_served", default=None)
_named: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("llm_named", default=None)
_searched: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("llm_searched", default=None)


@contextmanager
def watch_served():
    """Collects, in order, the model that answered each structured call made inside the block."""
    got: list[str] = []
    token = _served.set(got)
    try:
        yield got
    finally:
        _served.reset(token)


@contextmanager
def watch_answered():
    """Collects every model that answered inside the block, the web searches' too (rc93: an idea's writer and its
    second checker are compared by these, never by the configured names)."""
    got: list[str] = []
    served, searched = _served.set(got), _searched.set(got)
    try:
        yield got
    finally:
        _served.reset(served)
        _searched.reset(searched)


def note_searched(model: Any) -> None:
    """Records the model that answered a web search (only inside watch_answered)."""
    got = _searched.get()
    if got is not None and isinstance(model, str) and model:
        got.append(model)


# Names that Google answers with another model (ai.google.dev/gemini-api/docs/changelog and /deprecations, read
# 2026-12-28): the 3.x ones since 8 October 2026, the 2.5 ones since 1 December. The one table of it.
ROUTED_TO = {"gemini-3.7-flash": "gemini-3.8-flash", "gemini-3.5-flash": "gemini-3.6-flash",
             "gemini-2.5-pro": "gemini-3.8-flash", "gemini-2.5-flash": "gemini-3.5-flash-lite"}


def undated(model: str) -> str:
    """The name a dated snapshot id ("claude-sonnet-5-5-20261001") carries."""
    return re.sub(r"-\d{8}$", "", str(model).strip())


def base_model(model: str) -> str:
    """The model that answers to `model`: without a snapshot's date, and the one its name is routed to. Two names are
    two models only when this differs."""
    return ROUTED_TO.get(undated(model), undated(model))


OWN_MODEL = ", the writer's own model"   # beside a second checker's name when no other model could be asked


def same_model(writers: list[str], checkers: list[str]) -> bool:
    """Whether a model that gave a part of the second check also wrote."""
    return bool({base_model(m) for m in writers} & {base_model(m) for m in checkers})


def note_served(model: str | None, key: str = "") -> None:
    """Records `model` as the one that answered (only inside watch_served), and for watch_named the Gemini `key` it
    answered on ("free", "spare", "billed"; "" for a model with one way of being paid)."""
    got = _served.get()
    if got is not None and model:
        got.append(str(model))
    named = _named.get()
    if named is not None and model:
        named.append(f"{model} ({'billed' if key == 'billed' else 'free tier'})" if key else str(model))


def pass_on(models: list[str]) -> None:
    """Tells an outer watch_served what an inner one saw. watch_named saw each of them already."""
    got = _served.get()
    if got is not None:
        got.extend(models)


@contextmanager
def watch_named():
    """Collects, in order, every model that answered inside the block as a person should read it: with the key that
    paid for it ("gemini-3.8-flash (billed)"). A watch around this one sees them too."""
    outer, got = _named.get(), []
    token = _named.set(got)
    try:
        yield got
    finally:
        _named.reset(token)
        if outer is not None:
            outer += got


def served_count() -> int:
    got = _served.get()
    return len(got) if got is not None else 0


def configure_usage(record: Callable[..., None], month_spend: Callable[[str], float]) -> None:
    global _record_usage, _month_spend
    _record_usage, _month_spend = record, month_spend


def claude_available() -> bool:
    return is_configured(ANTHROPIC_API_KEY)


def _client() -> anthropic.Anthropic:
    if not claude_available():
        raise LLMRefusal("ANTHROPIC_API_KEY is not configured.")
    # Retries are counted here, not inside the SDK (operator, 2026-10-25: Opus twice, then Sonnet once).
    return anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, max_retries=0)


def _single() -> bool:
    """Whether the job's own limit (before_request's `single`) counts one model a request: a declined request is then
    not sent on to another one, which would cost as much again."""
    return bool(getattr(before_request.get(), "single", False))


def request_refused() -> None:
    """Tells a job with its own limit that the request it was asked about last was never served, so costs nothing."""
    if callable(refused := getattr(before_request.get(), "refused", None)):
        refused()


def _told(send: Callable[[str], object], system, prompt, max_tokens: int) -> Callable[[str], object]:
    """`send` for a job that counts each request itself (`single`): asked before each one also while Claude first is
    off, and told of one that was refused."""
    if not _single():
        return send
    from . import claude_first

    def told(model: str):
        before = before_request.get()
        if before is not None and not claude_first.on():
            tokens = claude_first.tokens_of(system, prompt)
            in_price, out_price = _prices(model, tokens)
            before((tokens * 1.25 * in_price + max_tokens * out_price) / 1e6)
        try:
            return send(model)
        except anthropic.APIStatusError as e:
            if e.status_code >= 400:
                request_refused()
            raise
    return told


def _prices(model: str, tokens_in: int = 0) -> tuple[float, float]:
    model = base_model(model)
    longer = LONG_PROMPT.get(model)
    if longer and tokens_in > longer[0]:
        return longer[1:]
    return MODEL_PRICES.get(model) or max(MODEL_PRICES.values(), key=lambda p: p[1])   # one not listed: the dearest


def _input_parts(usage) -> tuple[int, int, int]:
    """(plain, written to the cache, read from it): together a request's whole input."""
    return tuple(int(getattr(usage, f"{part}input_tokens", 0) or 0) for part in ("", "cache_creation_", "cache_read_"))


def _attempts(model: str, usage) -> list[tuple[str, Any]]:
    """(model, usage) of each attempt inside one request, priced apart: a declined one and the model that took over
    (usage.iterations). The top-level figures alone where the answer lists none."""
    found = getattr(usage, "iterations", None)
    if not isinstance(found, list) or not found:
        return [(model, usage)]
    return [(getattr(i, "model", None) or model, i) for i in found]


def call_cost(model: str, usage) -> float:
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    return sum(_attempt_cost(m, u) for m, u in _attempts(model, usage)) + searches * WEB_SEARCH_PRICE


def _attempt_cost(model: str, usage) -> float:
    plain, written, read = _input_parts(usage)
    in_price, out_price = _prices(model, plain + written + read)
    inputs = plain + written * 1.25 + read * CACHE_READ.get(base_model(model), 0.1)
    return inputs / 1e6 * in_price + (getattr(usage, "output_tokens", 0) or 0) / 1e6 * out_price


# "Claude first" (src/claude_first.py): what the request being answered may cost is held against the cap until _record
# puts its real cost there: (the hold, the model asked, its input guessed high, the most it costs).
_hold: contextvars.ContextVar[tuple[str, str, int, float] | None] = contextvars.ContextVar("llm_hold", default=None)
_TAKES_OVER = (5.00, 25.00)   # the dearest model a declined request may be sent on to (claude-opus-4-8)


# Asked before every request to a model, with the most it may cost (0 where that is not worked out): it may raise to
# stop the work. Nobody sets it but a job with a limit of its own (src/claude_compare.py).
before_request: contextvars.ContextVar[Callable[[float], None] | None] = contextvars.ContextVar(
    "llm_before_request", default=None)


# A job can withdraw permission between requests, including retries and switches of model. This check never
# reserves money. It is independent of before_request, which can be replaced by a particular checker's budget.
model_checkpoint: contextvars.ContextVar[Callable[[], None]] = contextvars.ContextVar(
    "llm_checkpoint", default=lambda: None)


def check_dispatch() -> None:
    model_checkpoint.get()()


class _StoppedBeforeSend(Exception):
    """A local stop, distinguishable from a connection that failed after a possible charge."""

    def __init__(self, reason: Exception):
        super().__init__(str(reason))
        self.reason = reason


def _before_send() -> None:
    try:
        check_dispatch()
    except Exception as exc:
        raise _StoppedBeforeSend(exc) from exc


def _metered(send: Callable[[str], object], system, messages, max_tokens: int, searches: int = 0
             ) -> Callable[[str], object]:
    """`send`, with each request's most possible cost held against the cap before it goes out. While Claude first is
    off nothing is held, and a request that ended without a readable answer is booked at the most it may have cost, as
    an estimate. `messages` is read at each send (a paused answer makes it longer)."""
    from . import claude_first
    if not claude_first.on():
        def estimated(model: str):
            check_dispatch()
            started = time.monotonic()
            try:
                return send(model)
            except _StoppedBeforeSend as stop:
                if _single():
                    request_refused()
                raise stop.reason from None
            except (anthropic.APIConnectionError, ValueError) as e:
                # A connection that failed at once never reached Anthropic; one that timed out, broke off later or
                # brought an answer nobody could read may have been billed
                if not _never_sent(e) and (isinstance(e, (anthropic.APITimeoutError, ValueError))
                                           or time.monotonic() - started > _AT_ONCE_SECONDS):
                    tokens = claude_first.tokens_of(system, messages) + searches * 15_000
                    in_price, out_price = _prices(model, tokens)
                    _record_estimate(model, tokens, tokens / 1e6 * in_price * 1.25 + searches * WEB_SEARCH_PRICE
                                     + max_tokens / 1e6 * out_price)
                raise
        return estimated

    def metered(model: str):
        check_dispatch()
        tokens = claude_first.tokens_of(system, messages) + searches * 15_000   # what a search puts in the prompt
        in_price, out_price = _prices(model, tokens)
        read = tokens / 1e6 * in_price * 1.25 + searches * WEB_SEARCH_PRICE
        most = read + max_tokens / 1e6 * out_price
        both = most + (tokens * 1.25 * _TAKES_OVER[0] + max_tokens * _TAKES_OVER[1]) / 1e6 * (
            model in _REFUSAL_FALLBACK_MODELS and not _single())
        if (before := before_request.get()) is not None:
            before(both)
        try:
            key = claude_first.hold(both)
        except BaseException:
            request_refused()
            raise
        try:
            _before_send()  # the reservation may have waited
            response = send(model)
        except _StoppedBeforeSend as stop:
            claude_first.release(key)
            request_refused()
            raise stop.reason from None
        except anthropic.APIStatusError as e:   # refused before it began: not billed; in its middle: it was
            if e.status_code >= 400:
                claude_first.release(key)
            else:
                _record_estimate(model, tokens, most, held=key)
            raise
        except BaseException as e:
            if _never_sent(e):   # nothing reached Anthropic, so nothing was billed
                claude_first.release(key)
                raise
            # no answer in time, a connection that dropped, or an answer that cannot be read (most often one that ran
            # on to its last token): it may all have been billed
            _record_estimate(model, tokens, most, held=key)
            raise
        _hold.set((key, model, tokens, most))
        return response
    return metered


_AT_ONCE_SECONDS = 5.0


def _never_sent(e: BaseException) -> bool:
    """A connection that was never made: the SDK calls a connect timeout a timeout too, and names it as the cause."""
    import httpx2
    return isinstance(e.__cause__, httpx2.ConnectTimeout | httpx2.ConnectError | httpx2.PoolTimeout)


def _record_estimate(model: str, tokens_in: int, usd: float, *, held: str | None = None) -> None:
    from .ops import record_llm_charge
    record_llm_charge(round(usd, 6))
    if held is not None:
        from . import claude_first
        claude_first.settle(held, model, tokens_in, usd)
        return
    if _record_usage is None:
        return
    try:
        _record_usage(model=f"{model} (estimate)", input_tokens=tokens_in, output_tokens=0, web_searches=0,
                      cost_usd=round(usd, 6), task=_task.get())
    except Exception as e:  # accounting must never break a run
        log.warning("Could not record Claude usage: %s", e)


def _record(response):
    """Book the response before summary logging. Return usable counts for the call record."""
    from .ops import incomplete_usage
    usage = getattr(response, "usage", None)
    if usage is not None and any(
            incomplete_usage(getattr(part, "input_tokens", None), getattr(part, "output_tokens", None),
                             getattr(part, "cache_creation_input_tokens", None),
                             getattr(part, "cache_read_input_tokens", None))
            for _, part in _attempts(getattr(response, "model", CLAUDE_MODEL), usage)):
        usage = None
    held, written = _hold.get(), _record_answer(response, usage)
    if held is None:
        return usage
    from . import claude_first
    _hold.set(None)
    key, model, tokens, most = held
    if written:
        claude_first.release(key)
    elif usage is None:   # an answer that tells no usage: the most it may have cost
        _record_estimate(model, tokens, most, held=key)
    # else the ledger could not be written: the hold stays, and is booked at the most when it runs out
    return usage


def _record_answer(response, usage) -> bool:
    """Whether the answer's cost is in the ledger."""
    from .ops import record_llm_charge
    record = _record_usage
    if record is None and _hold.get():   # a process that wired no ledger (a script): the cap still counts it
        from .db import PipelineDatabase
        record = PipelineDatabase().record_llm_usage
    if usage is None:
        if not _hold.get():  # a held request without usage is settled at its estimate by _record
            record_llm_charge(None)
        return False
    model = getattr(response, "model", CLAUDE_MODEL)
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    try:
        price = round(call_cost(model, usage), 6)
    except Exception as e:  # an unreadable price must stop a trial without replacing the provider's response
        record_llm_charge(None)
        log.warning("Could not price Claude usage: %s", type(e).__name__)
        return False
    record_llm_charge(price)
    if record is None:
        return False
    try:
        parts = [u for _, u in _attempts(model, usage)]
        record(model=model, input_tokens=sum(sum(_input_parts(u)) for u in parts),
               output_tokens=sum(getattr(u, "output_tokens", 0) or 0 for u in parts),
               web_searches=searches, cost_usd=price, task=_task.get())
    except Exception as e:  # accounting must never break a run
        log.warning("Could not record Claude usage: %s", e)
        return False
    return True


def month_spent() -> float:
    """What Claude cost this month (UTC), as the monthly cap counts it."""
    return _month_spend(datetime.now(timezone.utc).strftime("%Y-%m")) if _month_spend is not None else 0.0


def model_chain(models: Optional[List[str]] = None) -> List[str]:
    """Models to try, best first (or `models` if given), honouring the monthly budget."""
    chain = list(models) if models else [CLAUDE_MODEL] + [m for m in CLAUDE_FALLBACK_MODELS if m != CLAUDE_MODEL]
    from . import claude_first
    if claude_first.on():   # its own cap and cycle; at the cap Gemini takes over, not another Claude model
        claude_first.check_cap()
        return chain
    if CLAUDE_MONTHLY_BUDGET_USD > 0 and _month_spend is not None:
        spent = month_spent()
        if spent >= CLAUDE_MONTHLY_BUDGET_USD:
            if not CLAUDE_BUDGET_MODEL:
                raise BudgetExceeded(f"Monthly Claude budget reached (${spent:.2f} of ${CLAUDE_MONTHLY_BUDGET_USD:.2f}).")
            log.warning("Monthly budget reached ($%.2f); using %s.", spent, CLAUDE_BUDGET_MODEL)
            chain = [CLAUDE_BUDGET_MODEL]
    return chain


# Legacy models without the effort parameter (a budget or fallback model may be one of these).
_NO_EFFORT_PREFIXES = ("claude-3", "claude-haiku-4-5")


def _model_kwargs(model: str, effort: str) -> dict:
    """Per-model request options. Effort is sent explicitly: Claude Opus 5.5 defaults to medium, so a
    task asking for high would otherwise run at medium (and low tasks would spend more than asked)."""
    kw: dict = {}
    if not model.startswith(_NO_EFFORT_PREFIXES):
        kw["output_config"] = {"effort": effort}
    if model in _REFUSAL_FALLBACK_MODELS and not _single():
        kw.update(betas=[_FALLBACK_BETA], fallbacks="default")
    return kw


PRIMARY_TRIES = 2         # Opus (CLAUDE_MODEL): two tries
FALLBACK_TRIES = 1        # then each fallback model (Sonnet) once, as the last try
RETRY_PAUSE_SECONDS = 5


# A model that is overloaded (529 OverloadedError, 503 ServiceUnavailableError: in this SDK neither is an
# InternalServerError, so a 529 used to leave _first_request as a raw SDK error), rate-limited, failing on its side or
# unreachable: the next model is tried, and when every one failed this way the call is a ProviderUnavailable.
_CAPACITY_ERRORS: tuple[type, ...] = tuple(
    c for c in (anthropic.InternalServerError, anthropic.RateLimitError, anthropic.APIConnectionError,
                getattr(anthropic, "OverloadedError", None), getattr(anthropic, "ServiceUnavailableError", None),
                getattr(anthropic, "DeadlineExceededError", None))
    if isinstance(c, type))


def _send_again(send: Callable[[str], object], model: str):
    """A continuation on the same model (a pause_turn): one more try if the connection or server fails. A second
    such failure is said as the first request's would be (RC-LLMFAIL S5): overloaded, rate-limited, failing on its
    side or unreachable twice is a ProviderUnavailable (a 529 escaped as a raw SDK error, and the run set its topic
    aside as a content failure)."""
    try:
        return send(model)
    except _CAPACITY_ERRORS:
        time.sleep(RETRY_PAUSE_SECONDS)
    try:
        return send(model)
    except _CAPACITY_ERRORS as e:
        raise ProviderUnavailable(f"{model} failed twice continuing its answer; last error: {e}",
                                  providers=("Claude",)) from e


_IN_THE_MIDDLE = ("overloaded_error", "api_error", "timeout_error", "rate_limit_error")   # of an answer that had begun


def _own_error(e: Exception, model: str) -> LLMError:
    """An SDK error nobody else names: no caller meets the SDK's own classes (a 403 or a broken stream passed every
    `except LLMError` and ended the run)."""
    status = int(getattr(e, "status_code", 0) or 0)
    if status == 402:
        return CreditExhausted("Anthropic refused the call for billing reasons (HTTP 402); see the Claude Console.")
    if status == 403:
        return LLMRefusal("ANTHROPIC_API_KEY may not use this model (HTTP 403).")
    if status >= 500 or (status < 400 and str(getattr(e, "type", "") or "") in _IN_THE_MIDDLE):
        return ProviderUnavailable(f"{model} failed ({type(e).__name__}).", providers=("Claude",))
    return LLMError(f"Claude refused the request ({type(e).__name__}, HTTP {status or '-'}): {str(e)[:200]}")


def _first_request(send: Callable[[str], object], models: Optional[List[str]] = None) -> Tuple[object, str]:
    """Sends the first request down the model chain. Returns (response, model used)."""
    last: Optional[Exception] = None
    failures: list[Exception] = []
    from . import claude_first, provider_status
    chain = model_chain(models)
    for position, model in enumerate(chain):
        tries = PRIMARY_TRIES if position == 0 else FALLBACK_TRIES
        for attempt in range(1, tries + 1):
            try:
                response = send(model)
                provider_status.clear("claude")
                return response, model
            except anthropic.BadRequestError as e:
                if "credit" in str(e).lower():
                    provider_status.note_capped("claude", "the credit balance is too low; add credit in the Claude Console")
                    raise CreditExhausted("Anthropic credit balance is too low; add credit in the Claude Console.") from e
                if "usage limit" in str(e).lower():
                    provider_status.note_capped("claude", "the API usage limit set in the Claude Console is reached; "
                                                "raise it under Limits", until=provider_status.until_from(str(e)))
                    # the SDK's own text names when access returns: that date is said, the text stays in the log
                    until = provider_status.until_from(str(e))
                    log.warning("Claude refused the call at the account's usage limit: %s", e)
                    raise CreditExhausted("The Anthropic account's API usage limit is reached (set in the Claude Console "
                                          "under Limits); raise it to continue."
                                          + (f" Access returns {until[:16].replace('T', ' ')} UTC." if until else "")
                                          ) from e
                raise LLMError(f"Claude rejected the request: {e}") from e
            except anthropic.NotFoundError as e:  # the model itself is not available: straight to the next one
                log.warning("%s unavailable (%s); trying the next model.", model, type(e).__name__)
                last = e
                failures.append(e)
                break
            except _CAPACITY_ERRORS as e:
                last = e
                failures.append(e)
                if isinstance(e, anthropic.APIConnectionError) and claude_first.on():
                    # Gemini stands behind it: a request that waited its time, or broke off, is not sent again
                    raise ProviderUnavailable(f"{model} did not answer ({type(e).__name__}).",
                                              providers=("Claude",)) from e
                if attempt < tries:
                    log.warning("%s failed (%s); trying it once more.", model, type(e).__name__)
                    time.sleep(RETRY_PAUSE_SECONDS)
                    continue
                log.warning("%s unavailable (%s); trying the next model.", model, type(e).__name__)
            except anthropic.AuthenticationError as e:
                raise LLMRefusal("ANTHROPIC_API_KEY was rejected.") from e
            except anthropic.AnthropicError as e:   # every other error of the SDK, as this pipeline's own
                raise _own_error(e, model) from e
    if failures and all(isinstance(f, _CAPACITY_ERRORS) for f in failures):
        # every model was overloaded, rate-limited, failing on its side or unreachable: an outage (L-3)
        raise ProviderUnavailable(f"All Claude models failed; last error: {last}", providers=("Claude",)) from last
    raise LLMError(f"All Claude models failed; last error: {last}") from last


def _check_stop(response) -> None:
    log.info("Claude %s: stop_reason=%s, request_id=%s", response.model, response.stop_reason,
             getattr(response, "_request_id", None))   # a streamed answer has none
    if response.stop_reason == "refusal":
        raise Declined(f"Claude declined the request ({getattr(response.stop_details, 'category', None)}).")
    if response.stop_reason == "schema_enforcement_failed":
        raise Declined("Claude's answer did not keep to the form it was asked in.")
    if response.stop_reason == "max_tokens":
        raise LLMError("Claude hit max_tokens before finishing.")


_MUST_SEARCH = (
    "\n\nAlways use the web search tool before answering, even for well-known topics; "
    "do not answer from memory alone."
)


def _collect_sources(blocks, sources: List[Source], seen: set) -> None:
    """Adds every URL the search returned (result blocks) or the text cited."""
    for block in blocks:
        btype = getattr(block, "type", None)
        if btype == "web_search_tool_result" and isinstance(getattr(block, "content", None), list):
            items = [(getattr(r, "url", None), getattr(r, "title", "")) for r in block.content]
        elif btype == "text":
            items = [(getattr(c, "url", None), getattr(c, "title", "")) for c in (block.citations or [])]
        else:
            continue
        for url, title in items:
            if url and url not in seen:
                seen.add(url)
                sources.append(Source(title=title or url, url=url))


class _CallRecord:
    """One line in the run's llm_calls.jsonl for a web-searching call, whose turn may be several requests
    (pause_turn continuations): their tokens are summed and the searches counted. Until 2026-10-24 only
    structured calls were recorded, and the second opinion's 180-300k-token search request was invisible
    in a run's evidence while it was the run's largest cost."""

    def __init__(self):
        import time as _time
        self.started, self.tokens_in, self.tokens_out, self.searches = _time.perf_counter(), 0, 0, 0

    def add(self, response) -> None:
        usage = getattr(response, "usage", None)
        self.tokens_in += sum(_input_parts(usage))
        self.tokens_out += int(getattr(usage, "output_tokens", 0) or 0)
        self.searches += int(getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0)

    def done(self, model: str, outcome: str = "ok") -> None:
        import time as _time
        from .ops import record_llm_call
        record_llm_call(current_task(), model, _time.perf_counter() - self.started, tokens_in=self.tokens_in,
                        tokens_out=self.tokens_out, outcome=outcome, searches=self.searches, metered_attempts=True)


def research(system: str, prompt: str, *, web_search_uses: int, effort: str = "high",
             max_tokens: int = 16000, models: Optional[List[str]] = None) -> Tuple[str, List[Source]]:
    """Web-search-grounded answer. Returns (text, sources the search actually returned)."""
    client = _client()
    system = system + _MUST_SEARCH
    messages = [{"role": "user", "content": prompt}]
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": web_search_uses}]
    sources: List[Source] = []
    seen: set = set()

    def send(model: str):
        kw = _model_kwargs(model, effort)
        try:
            _before_send()
            return client.beta.messages.create(
                model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools,
                **kw,
            )
        except TypeError as e:
            if "fallbacks" in str(e):
                kw.pop("fallbacks", None)
                _before_send()
                return client.beta.messages.create(
                    model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools,
                    **kw,
                )
            raise

    send = _metered(send, system, messages, max_tokens, web_search_uses)
    record, model = _CallRecord(), "claude"
    try:
        response, model = _first_request(send, models)
        for _ in range(_MAX_CONTINUATIONS):
            _record(response)
            record.add(response)
            _collect_sources(response.content, sources, seen)
            if response.stop_reason == "pause_turn":
                # Long server-tool turn: resume on the same model with the partial turn unchanged.
                messages.append({"role": "assistant", "content": response.content})
                response = _send_again(send, model)
                continue
            _check_stop(response)
            note_searched(getattr(response, "model", None) or model)

            text = "".join(b.text for b in response.content if b.type == "text").strip()
            if not text:
                raise LLMError("Research returned no text.")
            record.done(model)
            return text, sources
        raise LLMError("Claude did not finish after repeated pause_turn continuations.")
    except Exception as e:  # the run's record says what failed and how long it took
        record.done(model, outcome=type(e).__name__)
        raise


def research_with_evidence(system: str, prompt: str, *, web_search_uses: int, effort: str = "high",
                           max_tokens: int = 16000, models: Optional[List[str]] = None
                           ) -> Tuple[str, List[Source], List[dict]]:
    """Like research(), plus every citation's exact quoted passage: [{"url", "title", "quote"}].
    The quotes are the evidence a fact sheet is built on (text the search actually returned)."""
    client = _client()
    system = system + _MUST_SEARCH
    messages = [{"role": "user", "content": prompt}]
    # The basic search tool: its answers carry citations with the quoted passage (cited_text). The newer
    # dynamic-filtering tool (web_search_20260209) returned empty citation lists in testing (2026-10-12).
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": web_search_uses}]
    sources: List[Source] = []
    seen: set = set()
    quotes: List[dict] = []
    seen_quotes: set = set()

    def send(model: str):
        kw = _model_kwargs(model, effort)
        try:
            _before_send()
            return client.beta.messages.create(
                model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools,
                **kw,
            )
        except TypeError as e:
            if "fallbacks" in str(e):
                kw.pop("fallbacks", None)
                _before_send()
                return client.beta.messages.create(
                    model=model, max_tokens=max_tokens, system=system, messages=messages, tools=tools,
                    **kw,
                )
            raise

    send = _metered(send, system, messages, max_tokens, web_search_uses)
    record, model = _CallRecord(), "claude"
    try:
        response, model = _first_request(send, models)
        for _ in range(_MAX_CONTINUATIONS):
            _record(response)
            record.add(response)
            _collect_sources(response.content, sources, seen)
            for block in response.content:
                if getattr(block, "type", None) != "text":
                    continue
                for c in block.citations or []:
                    quote = (getattr(c, "cited_text", "") or "").strip()
                    url = getattr(c, "url", None)
                    if url and quote and (url, quote) not in seen_quotes:
                        seen_quotes.add((url, quote))
                        quotes.append({"url": url, "title": getattr(c, "title", "") or url, "quote": quote})
            if response.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": response.content})
                response = _send_again(send, model)
                continue
            _check_stop(response)
            note_searched(getattr(response, "model", None) or model)
            text = "".join(b.text for b in response.content if b.type == "text").strip()
            if not text:
                raise LLMError("Research returned no text.")
            record.done(model)
            return text, sources, quotes
        raise LLMError("Claude did not finish after repeated pause_turn continuations.")
    except Exception as e:
        record.done(model, outcome=type(e).__name__)
        raise


def image_block(path, max_side: int = 512) -> dict:
    """A small JPEG of `path` as a base64 image content block (keeps vision calls cheap)."""
    import base64
    import io

    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(buf.getvalue()).decode("ascii")}}


def _streamed(endpoint, within: float, **kw):
    """One request as a stream, whole within `within` seconds or not at all: the clock is outside the stream, so neither
    pings nor a trickle of words keep it open. An answer that ends without saying why it ended broke off. Raises the
    SDK's own errors, also for what breaks off in the middle of an answer."""
    import threading

    import httpx2
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")   # what the SDK's errors name
    box: dict[str, Any] = {}
    over = threading.Event()

    def read() -> None:
        try:
            _before_send()
            with endpoint.stream(**{**kw, "timeout": anthropic.Timeout(min(90.0, within), connect=10.0)}) as stream:
                box["stream"] = stream
                box["answer"] = stream.get_final_message()
        except BaseException as e:  # noqa: BLE001 - raised again on the caller's thread
            box["error"] = e
        finally:
            over.set()
    context = contextvars.copy_context()
    threading.Thread(target=context.run, args=(read,), name="claude-stream", daemon=True).start()
    if not over.wait(within):
        if (stream := box.get("stream")) is not None:
            with suppress(Exception):   # the thread ends with it
                stream.close()
        raise anthropic.APITimeoutError(request=request)
    error = box.get("error")
    if isinstance(error, httpx2.TimeoutException):
        raise anthropic.APITimeoutError(request=request) from error
    if isinstance(error, httpx2.HTTPError):
        raise anthropic.APIConnectionError(request=request) from error
    if error is not None:
        raise error
    if box["answer"].stop_reason is None:
        raise anthropic.APIConnectionError(message="The answer broke off before its end.", request=request)
    return box["answer"]


def structured_call(system: str | list, prompt: str | list, schema: Type[T], *, effort: str = "high",
                    max_tokens: int = 16000, models: Optional[List[str]] = None,
                    request_timeout: float | None = None, stream: bool = False) -> T:
    """One request whose answer must validate against `schema` (no tools).
    `prompt` may be a string or a list of content blocks (e.g. images then text), `system` too (a cache mark)."""
    client = _client()

    parse_fn = client.beta.messages.parse

    def send(model: str):
        kw = _model_kwargs(model, effort)
        if request_timeout:
            kw["timeout"] = request_timeout
        if stream and request_timeout and hasattr(client.beta.messages, "stream"):
            return _streamed(client.beta.messages, request_timeout, model=model, max_tokens=max_tokens, system=system,
                             messages=[{"role": "user", "content": prompt}], output_format=schema, **kw)
        try:
            _before_send()
            return parse_fn(
                model=model, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": prompt}],
                output_format=schema, **kw,
            )
        except TypeError as e:
            if "fallbacks" in str(e):
                kw.pop("fallbacks", None)
                _before_send()
                return parse_fn(
                    model=model, max_tokens=max_tokens, system=system,
                    messages=[{"role": "user", "content": prompt}],
                    output_format=schema, **kw,
                )
            raise

    from .ops import record_llm_call
    import time as _time
    send = _metered(_told(send, system, prompt, max_tokens), system, prompt, max_tokens)
    started = _time.perf_counter()
    for attempt in (1, 2):
        try:
            response, model_used = _first_request(send, models)
            break
        except ValueError as e:
            # The SDK could not parse the answer (pydantic's ValidationError is a ValueError): a truncated or
            # degenerate body, as when a trace check repeated "ok." until max_tokens (writer trial, 2026-10-24).
            # One more sample usually parses; after that the caller gets an LLMError, not a crash.
            record_llm_call(current_task(), "claude", _time.perf_counter() - started, outcome=type(e).__name__,
                            metered_attempts=True)
            if attempt == 2:
                raise LLMError(f"Claude's structured answer did not parse twice: {str(e)[:200]}") from e
            log.warning("Claude's structured answer did not parse (%s); asking once more.", str(e)[:120])
            started = _time.perf_counter()
        except Exception as e:  # the run's record says what failed and how long it took
            record_llm_call(current_task(), "claude", _time.perf_counter() - started, outcome=type(e).__name__,
                            metered_attempts=True)
            raise
    usage = _record(response)
    record_llm_call(current_task(), model_used, _time.perf_counter() - started, metered_attempts=True,
                    tokens_in=sum(_input_parts(usage)), tokens_out=int(getattr(usage, "output_tokens", 0) or 0))
    _check_stop(response)
    if response.parsed_output is None:
        raise LLMError(f"No structured output returned (stop_reason={response.stop_reason}).")
    # the response names the model that answered: a refusal fallback's, or the budget model on a budget swap
    served = getattr(response, "model", None)
    note_served(served if isinstance(served, str) and served else model_used)
    return response.parsed_output


def current_task() -> str:
    """The task label of the model call in progress (llm.task), or ''."""
    try:
        return _task.get() or ""
    except LookupError:
        return ""


# A model's own working notes left in a verdict's reason (production Derinkuyu, 2026-10-29: "Wait, make sure no
# control tokens or formatting errors inside JSON." was logged as a picture check's reason). A sentence that talks
# to itself or about the answer's format is not a reason; the verdict it came with stands.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
# Run audit 2026-10-29 (production Derinkuyu): "Well alright, let's wrap this up...", "Done well done perfectly
# done..." also came back as reasons; a sentence that opens by winding the answer up is working notes too.
_SELF_TALK = re.compile(
    r"^\W*(?:wait\b|hmm+\b|let me\b|double[- ]check|re-?check\b|make sure\b|note to self|self[- ]correction|"
    r"on second thought|(?:ok(?:ay)?|alright|so|now),?\s+(?:let me|wait)\b|"
    r"(?:well,?\s+)?(?:ok(?:ay)?|alright|all right|so|now)[,.!]?\s+let'?s\b|well,?\s+(?:alright|all right|ok(?:ay)?)\b|"
    r"let'?s\s+(?:wrap|finish|double|re-?check|make sure|output|write|format)\b|done\b[\s,.!]*(?:well|perfectly|done)\b)",
    re.IGNORECASE)
_FORMAT_TALK = re.compile(r"\b(?:json|control tokens?|formatting errors?|output format)\b|```", re.IGNORECASE)
_FIELD_NAME = re.compile(r"\b[a-z]+_[a-z_]+\b")   # "text_edge", "shows_subject": the answer's own fields named
REASON_MAX_CHARS = 300   # a one-sentence reason; longer is a model running on (Richat's cached 21,768-character one)
_ECHO_WORDS = 8          # this many words in a row from the question: the question repeated, not a reason


def _reason_words(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", str(text or "").lower())


def _repeat_at(words: List[str], n: int = 3, times: int = 3) -> int:
    """Where a degenerate repetition starts: the index of the second occurrence of the first `n`-word run that
    occurs `times` times, or -1. A run said twice is ordinary prose; three times is a model looping."""
    seen: dict = {}
    for i in range(len(words) - n + 1):
        seen.setdefault(tuple(words[i:i + n]), []).append(i)
    looping = [spots for spots in seen.values() if len(spots) >= times]
    return min(spots[1] for spots in looping) if looping else -1


_COMMON = {"the", "a", "an", "of", "and", "or", "in", "on", "at", "to", "is", "it", "its", "this", "that", "with",
           "not", "no", "as", "by", "for", "from", "are", "be", "which", "photo", "picture", "image", "shows"}


def _repetitive(words: List[str]) -> bool:
    """A reason that loops: a three-word run three times, or one word making a fifth of five or more words
    ("Done well done perfectly done")."""
    if _repeat_at(words) >= 0:
        return True
    content = [w for w in words if w not in _COMMON and len(w) > 2]
    if len(words) < 5 or not content:
        return False
    top = max(content.count(w) for w in set(content))
    return top >= 3 and top / len(words) >= 0.2


def degenerate_reason(text: str, prompt: str = "") -> str:
    """Why `text`, a model's one-line reason, cannot be trusted as an answer at all, or "" when it can: it runs
    past REASON_MAX_CHARS, repeats itself, holds the model's working notes ("Wait, ...", "Well alright, let's
    ..."), names the answer's fields, or repeats `prompt` (the question it was asked) _ECHO_WORDS words at a time.
    A caller asks again rather than keep such an answer (run audit 2026-10-29: these were cached as verdicts)."""
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    if len(text) > REASON_MAX_CHARS:
        return f"its reason runs to {len(text)} characters"
    words = _reason_words(text)
    if _repetitive(words):
        return "its reason repeats itself"
    if any(_SELF_TALK.match(s) or _FORMAT_TALK.search(s) for s in _SENTENCE_SPLIT.split(text)):
        return "its reason holds the model's working notes"
    if _FIELD_NAME.search(text):
        return "its reason names the answer's fields"
    asked = _reason_words(prompt)
    if len(words) >= _ECHO_WORDS and len(asked) >= _ECHO_WORDS:
        runs = {tuple(asked[i:i + _ECHO_WORDS]) for i in range(len(asked) - _ECHO_WORDS + 1)}
        if any(tuple(words[i:i + _ECHO_WORDS]) in runs for i in range(len(words) - _ECHO_WORDS + 1)):
            return "its reason repeats the question"
    return ""


def verdict_reason(text: str) -> str:
    """`text` (a model's one-line reason for a verdict) without its stray reasoning: only clearly meta sentences,
    the model talking to itself ("Wait, ...", "Let me ...", "make sure ...", "Well alright, let's ...") or about
    the answer's format (JSON, control tokens), a sentence said again, and a loop (a three-word run said a third
    time: cut where it starts repeating); at most REASON_MAX_CHARS, cut at a word. A reason that starts "OK," or
    "I think" is a reason and stays. The verdict is never changed here; "" when nothing is left. Applied to cached
    reasons too, so an old run-on is not logged whole."""
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    kept, said = [], set()
    for s in _SENTENCE_SPLIT.split(text):
        key = " ".join(_reason_words(s))
        if s.strip() and not _SELF_TALK.match(s) and not _FORMAT_TALK.search(s) and key not in said:
            kept.append(s)
            said.add(key)
    out = " ".join(kept).strip()
    words = out.split()
    loop = _repeat_at([" ".join(_reason_words(w)) for w in words])
    if loop >= 0:
        out = " ".join(words[:loop]).rstrip(" ,;:") + "…"
    if len(out) > REASON_MAX_CHARS:
        out = out[:REASON_MAX_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return out


def format_sources(sources: List[Source]) -> str:
    return "\n".join(f"- {s.title}: {s.url}" for s in sources) or "(none)"
