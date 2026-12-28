"""
src/check_call.py
=================
How the source checks ask a model (rc103): on a model that did not write what it checks, inside a limit of money and of
time that belongs to one episode, and never hanging.

Every call goes through the LLM layer that is there (free_llm.call, llm.structured_call), so its budget guards, its
fallbacks and its records hold. A Purse counts what the ledger (llm_usage) booked for this work since it was opened, and
refuses a call before it is made when the most it may cost no longer fits. Whatever keeps an answer from coming is a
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
VISIBLE_TOKENS = 5000       # what one question's answer may take without the thinking
CALL_SECONDS = 180.0        # one model call; a slower one is given up and its facts stay as they were
CHARS_A_TOKEN = 3.0         # guessed low, so that a call's cost is guessed high


class NotChecked(RuntimeError):
    """No verdict: a service gave no answer, the limit is reached, or the answer cannot be used. Its text is written
    for the operator. Never a pass and never a fault."""


class Purse:
    """What one piece of checking may cost and take. `models`: Claude models named for this work alone (the evaluation
    script), asked directly; else the engine's own order."""

    def __init__(self, max_usd: float, seconds: float, models: Sequence[str] = ()):
        self.max_usd, self.models = float(max_usd), list(models)
        self._ends, self._started = time.monotonic() + seconds, time.monotonic()
        self._unseen = 0.0           # calls given up while they ran, at the most they may cost
        self._run, self._from = "", 0
        self.answered: list[str] = []
        self.last = ""               # the model that gave the last answer
        self.left_out = self.still_out = 0      # items an answer had no verdict for, and those asked again in vain

    @contextmanager
    def open(self, name: str) -> Iterator[Purse]:
        """Counts from here on. The ledger's rows are told apart by the run they are booked under; work outside a run
        gets a name of its own."""
        from .run_cost import current_run_id, run_context
        self._run = current_run_id() or f"sources:{name[:60]}:{secrets.token_hex(4)}"
        self._from = self._last_row()
        with run_context(self._run):
            yield self

    def _rows(self, sql: str, args: tuple[Any, ...]) -> float:
        from .db import PipelineDatabase
        try:
            with PipelineDatabase()._conn() as conn:
                return conn.execute(sql, args).fetchone()[0] or 0
        except sqlite3.Error as e:      # what was spent is not known: nothing more is asked
            raise NotChecked("what it has cost cannot be read just now") from e

    def _last_row(self) -> int:
        return int(self._rows("SELECT MAX(id) FROM llm_usage", ()))

    def spent(self) -> float:
        return self._unseen + float(self._rows("SELECT SUM(cost_usd) FROM llm_usage WHERE id > ? AND run_id = ?",
                                               (self._from, self._run)))

    def owe(self, usd: float) -> None:
        """A cost the ledger does not have (a search's own fee)."""
        self._unseen += usd

    def seconds(self) -> float:
        return time.monotonic() - self._started

    def left(self) -> float:
        return self._ends - time.monotonic()

    def fits(self, most: float) -> bool:
        return self.left() > 5 and self.spent() + most <= self.max_usd

    def run(self, call: Callable[[], R], most: float, what: str, seconds: float = CALL_SECONDS) -> R:
        """`call`, when the most it may cost still fits, given up after `seconds` or when the time is over."""
        from .operator_jobs import checkpoint
        checkpoint()
        if self.left() <= 5:
            raise NotChecked(f"{what}: the time for this check is over")
        if self.spent() + most > self.max_usd:
            raise NotChecked(f"{what}: the limit of ${self.max_usd:.2f} for this check would be passed")
        try:
            return within(min(seconds, self.left()), call)
        except TimeoutError:
            self._unseen += most     # it may still be billed
            raise NotChecked(f"{what}: no answer in time") from None
        except Exception as e:
            raise _reason(e, what) from e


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


def price(models: Sequence[str], asked_directly: bool) -> tuple[float, float]:
    """The dearest (input, output) price per million tokens among those that may answer."""
    from . import claude_first, free_llm
    from .llm import MODEL_PRICES, base_model
    found = [] if asked_directly else [free_llm.paid_price(config.FREE_CHECKER_MODEL)]
    if models and (asked_directly or claude_first.on() or free_llm.claude_engine() or free_llm.claude_fallback_ready()):
        found.append(MODEL_PRICES.get(base_model(models[0]), max(MODEL_PRICES.values())))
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
    has room for a model's thinking; Claude first adds its own room, so there it is the visible answer alone."""
    from contextlib import nullcontext

    from . import claude_first, free_llm
    from .llm import base_model, structured_call, watch_served
    models = claude_models(purse, wrote)
    direct = bool(purse.models)
    if not models and (direct or not free_llm.enabled()):
        raise NotChecked(f"{what}: no model is set for it but the one that wrote the facts")
    rate = price(models, direct)
    first = claude_first.on() and not direct
    max_tokens = min(max_tokens, VISIBLE_TOKENS) if first else max_tokens
    answer = max_tokens + claude_first.HEAVY_THINKING if first else max_tokens
    most = (len(system) + len(prompt)) / CHARS_A_TOKEN / 1e6 * rate[0] + answer / 1e6 * rate[1]

    def call() -> tuple[T, list[str]]:
        with watch_served() as by:
            if direct:
                out = structured_call(system, prompt, schema, effort="medium", max_tokens=max_tokens, models=models)
            else:
                # every Claude model may have written it: then Gemini is asked, and never one of them by default
                with claude_first.gemini() if first and not models else nullcontext():
                    out = free_llm.call(system, prompt, schema, role="checker", effort="medium",
                                        max_tokens=max_tokens, models=models or None)
        return out, list(by)
    out, by = purse.run(call, most, what)
    if {base_model(m) for m in by} & {base_model(m) for m in wrote}:
        raise NotChecked(f"{what}: only the model that wrote the facts answered")
    if direct and by and not {base_model(m) for m in by} & {base_model(m) for m in models}:
        raise NotChecked(f"{what}: another model than the one asked for answered ({by[-1]})")
    purse.last = by[-1] if by else purse.last
    purse.answered += [m for m in by if m not in purse.answered]
    return out
