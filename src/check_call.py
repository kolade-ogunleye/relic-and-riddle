"""
src/check_call.py
=================
How the source checks ask a model (rc103): on a model that did not write what it checks, inside a limit of money and of
time that belongs to one episode, and never hanging.

Every call goes through the LLM layer that is there (free_llm.call, llm.structured_call), so its budget guards, its
fallbacks and its records hold. A Purse counts what the ledger (llm_usage) booked for this work since it was opened, and
refuses a request before it is made when the most it may cost no longer fits, a fallback's and a second try's too; a
request the ledger never heard of again counts at that most. Whatever keeps an answer from coming is a
NotChecked: the caller leaves the fact as it was and says so.
"""
from __future__ import annotations

import contextvars
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from . import config

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")
T2 = TypeVar("T2")
STAGE = "sources"           # the cost stage its calls are booked under (src/run_cost.py)
VISIBLE_TOKENS = 5000       # what one question's answer may take without the thinking
CALL_SECONDS = 180.0        # one model call; a slower one is given up and its facts stay as they were


ONLY_THE_WRITER = "only the model that wrote them could be asked"


class NotChecked(RuntimeError):
    """No verdict: a service gave no answer, the limit is reached, or the answer cannot be used. Its text is written
    for the operator. Never a pass and never a fault."""


class _Requests:
    """What one call may cost while it runs: llm.before_request, asked before every request that call makes, also those
    its fallbacks and second tries make. A request that has no room, or that would start after the call was given up,
    is not made. `single`: a declined request is not sent on to another model."""

    single = True

    def __init__(self, purse: Purse, what: str):
        from .llm import before_request
        self._purse, self._what, self._outer = purse, what, before_request.get()
        self._rows, self._lost = purse.paid_rows(), 0.0
        self.over = threading.Event()
        self.told, self._last = False, 0.0     # the last request's most, until the ledger has a row of it

    def __call__(self, usd: float) -> None:
        if self._outer is not None:
            self._outer(usd)
        if self.over.is_set():
            raise NotChecked(f"{self._what}: this call was given up")
        self.told = True
        if usd <= 0:
            return
        self._purse.make_room(usd, self._what)
        self._lost, self._rows, self._last = self.unbooked(), self._purse.paid_rows(), usd
        self._purse.tell()

    def refused(self) -> None:
        """The last request was turned away: it costs nothing."""
        self._last = 0.0

    def unbooked(self) -> float:
        """The most that those requests may have cost which the ledger has no row of: still under way, given up, or
        answered with what could not be read. A request may have more than one row (its answer, and what was cut off
        before it), so each is looked for on its own."""
        return self._lost + (self._last if self._last and self._purse.paid_rows() == self._rows else 0.0)

    def all(self) -> float:
        return self._lost + self._last


class Purse:
    """What one piece of checking may cost and take. `models`: Claude models named for this work alone (the evaluation
    script), asked directly; else the engine's own order. `stop`: says when the work was cancelled. `note`: told what
    may have been spent beside the ledger, before each request and after each call."""

    def __init__(self, max_usd: float, seconds: float, models: Sequence[str] = (), *,
                 stop: Callable[[], bool] | None = None, note: Callable[[float], None] | None = None):
        self.max_usd, self.models = float(max_usd), list(models)
        self._stop, self._note = stop, note
        self._ends, self._started = time.monotonic() + seconds, time.monotonic()
        self._unseen = 0.0           # requests the ledger has no row of, at the most they may cost
        self._now: _Requests | None = None
        self._run, self._from = "", 0
        self.answered: list[str] = []
        self.last = ""               # the model that gave the last answer
        self.left_out = self.still_out = 0      # items an answer had no verdict for, and those asked again in vain

    @contextmanager
    def open(self, name: str) -> Iterator[Purse]:
        """Counts from here on. The ledger's rows are told apart by the run they are booked under and by the stage
        STAGE; work outside a run gets a name of its own."""
        from .run_cost import current_run_id, run_context, stage_context
        self._run = current_run_id() or f"sources:{name[:60]}:{secrets.token_hex(4)}"
        self._from = int(_ledger("SELECT MAX(id) FROM llm_usage", ()))
        with run_context(self._run), stage_context(STAGE):
            yield self

    def _sum(self, what: str) -> float:
        return _ledger(f"SELECT {what} FROM llm_usage WHERE id > ? AND run_id = ? AND stage = ?",
                       (self._from, self._run, STAGE))

    def paid_rows(self) -> int:
        return int(self._sum("SUM(cost_usd > 0)"))

    def in_doubt(self) -> float:
        """What may have been spent that the ledger does not have."""
        return self._unseen + (self._now.unbooked() if self._now is not None else 0.0)

    def spent(self) -> float:
        return self.in_doubt() + float(self._sum("SUM(cost_usd)"))

    def tell(self) -> None:
        if self._note is not None:
            self._note(self.in_doubt())

    def owe(self, usd: float) -> None:
        """A cost the ledger does not have (a search's own fee)."""
        self._unseen += usd

    def seconds(self) -> float:
        return time.monotonic() - self._started

    def left(self) -> float:
        return self._ends - time.monotonic()

    def room(self) -> float:
        return self.max_usd - self.spent()

    def fits(self, most: float) -> bool:
        return self.left() > 5 and most <= self.room()

    def make_room(self, most: float, what: str) -> None:
        if most > self.room():
            raise NotChecked(f"{what}: the limit of ${self.max_usd:.2f} for this check would be passed")

    def run(self, call: Callable[[], R], most: float, what: str, seconds: float = CALL_SECONDS) -> R:
        """`call`, when the most its first request may cost still fits, given up after `seconds` or when the time is
        over. Every further request it makes is asked about on its own (_Requests)."""
        from .llm import before_request
        from .operator_jobs import JobCancelled, checkpoint
        checkpoint()
        if self._stop is not None and self._stop():
            raise JobCancelled("Cancelled by operator")
        if self.left() <= 5:
            raise NotChecked(f"{what}: the time for this check is over")
        self.make_room(most, what)
        self._now = now = _Requests(self, what)
        token = before_request.set(now)
        try:
            return within(min(seconds, self.left()), call)
        except TimeoutError:
            now.over.set()
            if not now.told:             # it never said what it asks
                self._unseen += most
            raise NotChecked(f"{what}: no answer in time") from None
        except Exception as e:
            raise _reason(e, what) from e
        finally:
            now.over.set()
            before_request.reset(token)
            self._settle(now)

    def _settle(self, now: _Requests) -> None:
        """Ends a call: what the ledger has no row of stays counted at the most it may have cost."""
        try:
            missing = now.unbooked()
        except NotChecked:
            missing = now.all()
        self._now = None
        self._unseen += missing
        self.tell()


def _ledger(sql: str, args: tuple[Any, ...]) -> float:
    """One number of the ledger. NotChecked when it cannot be read: what was spent is not known, so nothing more is
    asked."""
    from .db import PipelineDatabase
    try:
        with PipelineDatabase()._conn() as conn:
            return conn.execute(sql, args).fetchone()[0] or 0
    except sqlite3.Error as e:
        raise NotChecked("what it has cost cannot be read just now") from e


def booked(run_id: str) -> float:
    """What this kind of checking has cost a run so far, whoever answered and whichever process asked."""
    return float(_ledger("SELECT SUM(cost_usd) FROM llm_usage WHERE run_id = ? AND (stage = ? OR task = 'own_quotes')",
                         (run_id, STAGE)))


def within(seconds: float, call: Callable[[], R]) -> R:
    """`call` on a thread of its own, given up after `seconds` (TimeoutError). The thread left behind ends with its own
    request's timeout; what it returns is not used."""
    box: dict[str, Any] = {}
    context = contextvars.copy_context()

    def go() -> None:
        try:
            box["out"] = context.run(call)
        except BaseException as e:  # noqa: BLE001 - raised again on the caller's thread
            box["error"] = e
    thread = threading.Thread(target=go, name="source-check", daemon=True)
    thread.start()
    thread.join(max(0.0, seconds))
    if thread.is_alive():
        raise TimeoutError
    if "error" in box:
        raise box["error"]
    return box["out"]


def _reason(e: Exception, what: str) -> Exception:
    """A failure in words. What stops the whole run (a cancel, the run's deadline) goes through as it is."""
    from .operator_jobs import JobCancelled
    if isinstance(e, (NotChecked, JobCancelled)):
        return e
    from .fact_evidence import _no_verdict_words
    return NotChecked(_no_verdict_words(what, e))


def writers(payload: dict[str, Any] | None = None) -> list[str]:
    """The models that wrote what is checked: as recorded, else every one that may have (llm.may_have_written)."""
    from . import free_llm
    from .llm import may_have_written
    return may_have_written(payload) or (
        [config.FREE_WRITER_MODEL] if free_llm.enabled() else [config.CLAUDE_MODEL])


def claude_models(purse: Purse, wrote: Sequence[str]) -> list[str]:
    from .llm import base_model
    own = {base_model(m) for m in wrote}
    return [m for m in (purse.models or config.SOURCE_CHECK_MODELS) if base_model(m) not in own]


def _claude_may(asked_directly: bool) -> bool:
    from . import claude_first, free_llm
    return asked_directly or claude_first.on() or free_llm.claude_engine() or free_llm.claude_fallback_ready()


def _gemini_may(wrote: Sequence[str]) -> bool:
    """Whether Gemini's checking model is another one than wrote: Google answers some names with another model
    (llm.ROUTED_TO), so two names are not two models."""
    from . import free_llm
    from .llm import same_model
    return free_llm.enabled() and not same_model(list(wrote), [config.FREE_CHECKER_MODEL])


def anybody(wrote: Sequence[str]) -> bool:
    """Whether a model that did not write may be asked at all, as things are set now."""
    return _gemini_may(wrote) or bool(claude_models(Purse(0, 0), wrote)) and _claude_may(False)


def price(models: Sequence[str], asked_directly: bool) -> tuple[float, float]:
    """The dearest (input, output) price per million tokens among those that may answer."""
    from . import free_llm
    from .llm import _prices
    found = [] if asked_directly else [free_llm.paid_price(config.FREE_CHECKER_MODEL)]
    if models and _claude_may(asked_directly):
        found += [_prices(m) for m in models]
    return max(p[0] for p in found), max(p[1] for p in found)


class _Labelled(Protocol):
    id: str


L = TypeVar("L", bound=_Labelled)


def by_place(rows: Sequence[L], asked: int) -> dict[int, L]:
    """{place from 0: its row}. Items are asked about as 1, 2, 3 ... : a row is found by its number, however it is
    written ("2", "2.", "item 2"). Rows whose numbers cannot be read count by their order when there is one for each."""
    out: dict[int, L] = {}
    for row in rows:
        m = re.search(r"\d+", row.id)
        if m and 1 <= int(m[0]) <= asked:
            out.setdefault(int(m[0]) - 1, row)
    if len(out) < asked == len(rows):
        return dict(enumerate(rows))
    return out


def complete(items: Sequence[R], once: Callable[[Sequence[R]], dict[int, T2]], purse: Purse, what: str
             ) -> dict[int, T2]:
    """`once` for all items, and once more for exactly those that got no usable verdict. A second question that fails
    leaves the first one's answers standing."""
    out = once(items)
    missing = [n for n in range(len(items)) if n not in out]
    if not missing:
        return out
    purse.left_out += len(missing)
    try:
        again = once([items[n] for n in missing])
    except NotChecked as e:
        log.warning("%s: the second question was not answered (%s).", what, e)
        again = {}
    out |= {missing[n]: found for n, found in again.items()}
    still = sum(n not in out for n in missing)
    purse.still_out += still
    log.warning("%s: %d of %d items got no usable verdict and were asked again; %d are still without one.", what,
                len(missing), len(items), still)
    return out


def ask(system: str, prompt: str, schema: type[T], *, purse: Purse, wrote: Sequence[str], what: str,
        max_tokens: int = 12000) -> T:
    """One structured answer by a model that did not write what it checks. NotChecked when there is none. `max_tokens`
    has room for a model's thinking; Claude first adds its own room, so there it is the visible answer alone. A model
    of which one request no longer fits is left out. OpenAI is not asked: it says no request's cost beforehand."""
    from contextlib import nullcontext

    from . import claude_first, cost_ledger, free_llm
    from .llm import _prices, base_model, structured_call, watch_served
    models = claude_models(purse, wrote)
    direct = bool(purse.models)
    if not models and (direct or not free_llm.enabled()):
        raise NotChecked(f"{what}: no model is set for it but the one that wrote the facts")
    gemini = not direct and _gemini_may(wrote)
    if not direct and not gemini and not (models and _claude_may(False)):
        raise NotChecked(ONLY_THE_WRITER)       # before anything is asked or paid
    first = claude_first.on() and not direct
    answer = max_tokens
    if first:
        max_tokens = min(max_tokens, VISIBLE_TOKENS)
        answer = max_tokens + (claude_first.ROUTES["own_quotes"].thinking or claude_first.HEAVY_THINKING)
    tokens = claude_first.tokens_of(system, prompt)
    # of the first request; each one after it is held at its own model's price (_Requests)
    most = cost_ledger.most(config.FREE_CHECKER_MODEL, tokens)
    if models and _claude_may(direct):
        cost = {m: (tokens * 1.25 * _prices(m, tokens)[0] + answer * _prices(m, tokens)[1]) / 1e6 for m in models}
        room = purse.room()     # the best one decides: a lesser model does not finish what it began
        models = [m for m in models if cost[m] <= room] if cost[models[0]] <= room else models[:1]
        most = cost[models[0]] if direct or first or not gemini else min(most, cost[models[0]])

    def call() -> tuple[T, list[str]]:
        with watch_served() as by:
            if direct or not gemini and not first:
                out = structured_call(system, prompt, schema, effort="medium", max_tokens=max_tokens, models=models)
            elif not gemini:       # Claude alone: were it out, the writer would check itself
                with claude_first.one_call():
                    out = claude_first.ask(system, prompt, schema, effort="medium", max_tokens=max_tokens,
                                           models=models)
                if out is None:
                    raise NotChecked(ONLY_THE_WRITER)
            else:
                # every Claude model may have written it: then Gemini is asked, and never one of them by default
                with claude_first.gemini() if first and not models else nullcontext():
                    out = free_llm.call(system, prompt, schema, role="checker", effort="medium",
                                        max_tokens=max_tokens, models=models or None, openai_ok=False)
        return out, list(by)
    out, by = purse.run(call, most, what)
    if {base_model(m) for m in by} & {base_model(m) for m in wrote}:
        raise NotChecked(f"{what}: only the model that wrote the facts answered")
    if direct and by and not {base_model(m) for m in by} & {base_model(m) for m in models}:
        raise NotChecked(f"{what}: another model than the one asked for answered ({by[-1]})")
    purse.last = by[-1] if by else purse.last
    purse.answered += [m for m in by if m not in purse.answered]
    return out
