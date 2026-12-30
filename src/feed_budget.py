"""
src/feed_budget.py
==================
What the Facebook text posts and photo cards may ask of the models, and when they ask again (review of rc100).

  brake      WEEKLY_USD a week (Monday to Sunday, the audience's), counted at the models' list prices whoever pays: free
             quota counts at the price its paid tier has. At the brake no new draft is written until Monday; what waits
             for you and what you approved is not touched
  back off   a slot whose draft could not be finished because a model did not answer is asked again after BACKOFF, at
             most TRIES_A_DAY times a day
  kept       the draft written before the outage is kept, with the checks it has passed: only the missing one is asked
             again (`Unfinished`, kept in this process: a restart writes it anew, inside the same tries)

Nothing is asked while the bot is paused or the kind is off (fb_text_post.may_write).
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import post_schedule

log = logging.getLogger(__name__)

WEEKLY_USD = 8.0
TRIES_A_DAY = 3
BACKOFF = (timedelta(hours=1), timedelta(hours=3))   # after the first and the second failure of a day
SPENT = "facebook_feed:spent"      # {"week": its Monday, "usd": so far}
PENDING_TEST = "facebook_feed:pending_test_cost"
TRIED = "facebook_feed:tried"      # {what: {"day", "n", "next"}}
RUN = "facebook-feed"              # the usage records' run id of these calls: they belong to no episode's run


class Unfinished(RuntimeError):
    """A model did not answer while a draft was written or checked. `state`: the draft and what it has passed, or None
    when nothing was written yet."""

    def __init__(self, cause: Exception, state: dict[str, Any] | None = None) -> None:
        super().__init__(str(cause))
        self.state = state


_kept: dict[tuple[str, str], tuple[Any, dict[str, Any]]] = {}   # (database, what) -> (its offer, the state)


def what(kind: str, slot: datetime, replaces: int | None = None) -> str:
    """The name of one draft to write: its day's, or its swap's."""
    return f"swap:{replaces}" if replaces is not None else (
        f"{kind}|{slot.astimezone(post_schedule.tz()).date().isoformat()}")


def keep(db: Any, name: str, offer: Any, state: dict[str, Any] | None) -> None:
    if state:
        _kept[str(db.db_path), name] = (offer, state)


def kept(db: Any, name: str) -> tuple[Any, dict[str, Any]] | None:
    return _kept.get((str(db.db_path), name))


def take(db: Any, name: str, offer: Any) -> dict[str, Any] | None:
    """The state kept for this very offer, once."""
    held = _kept.pop((str(db.db_path), name), None)
    return held[1] if held and held[0] is offer else None


# ------------------------------------------------------------------ the brake
def equivalent(model: str, tokens_in: int, tokens_out: int) -> float:
    """What a call costs at list price, in USD."""
    from .free_llm import paid_price
    from .llm import MODEL_PRICES
    from .openai_llm import PRICES
    if model in PRICES:
        (price_in, _, price_out, *_), _ = PRICES[model]
    else:
        price_in, price_out = MODEL_PRICES.get(model) or paid_price(model)
    return tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out


def _monday(now: datetime) -> date:
    day = now.astimezone(post_schedule.tz()).date()
    return day - timedelta(days=day.weekday())


def _read(db: Any, key: str) -> dict[str, Any]:
    try:
        value = json.loads(db.get_setting(key) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def week_of(now: datetime) -> str:
    return _monday(now).isoformat()


def test_cost_problem(db: Any, now: datetime, *, recording: bool = False) -> str:
    """A trial needs a readable counter and no unfinished write from an earlier test."""
    try:
        if not recording and db.get_setting(PENDING_TEST):
            return "a test draft cost still needs to be reconciled before another test"
        saved = db.get_setting(SPENT)
        if saved is None:
            return ""
        held = json.loads(saved)
        if isinstance(held, dict) and isinstance(held.get("week"), str):
            week = date.fromisoformat(held["week"])
            paid = held.get("usd")
            if (week.weekday() == 0 and week.isoformat() == held["week"] and week <= _monday(now)
                    and isinstance(paid, (int, float)) and not isinstance(paid, bool)
                    and math.isfinite(paid) and paid >= 0):
                return ""
    except (ValueError, TypeError, OverflowError):
        pass
    return "the weekly cost cannot be read safely"


class WeekChanged(RuntimeError):
    """A draft outlasted the week for which it was authorized."""


class CostUncertain(RuntimeError):
    """Stop before buying another draft while the previous charge is unresolved."""


def spent(db: Any, now: datetime) -> float:
    held = _read(db, SPENT)
    return float(held.get("usd") or 0) if held.get("week") == _monday(now).isoformat() else 0.0


def braked(db: Any, now: datetime) -> str:
    """Why no draft may be written this week any more, or ""."""
    return "" if spent(db, now) < WEEKLY_USD else (
        f"this week's limit for writing them is reached (${WEEKLY_USD:.0f}); it opens again on Monday")


@contextmanager
def metered(db: Any, now: datetime, *, trial: bool = False) -> Iterator[Callable[[], None]]:
    """Counts each model call. A test also checks for an unknown price before each subsequent call."""
    from .ops import on_llm_call
    from .run_cost import run_context
    costs: list[float] = []
    uncertain = False

    def charge(usd: float | None) -> None:
        nonlocal uncertain
        if usd is None or not math.isfinite(usd) or usd < 0:
            uncertain = True
            return
        costs.append(usd)

    def count(model: str, tokens_in: int, tokens_out: int) -> None:
        nonlocal uncertain
        if not trial:
            costs.append(equivalent(model, tokens_in, tokens_out))
            return
        try:
            charge(equivalent(model, tokens_in, tokens_out))
        except Exception as exc:  # noqa: BLE001 - a paid call must not be taken for a provider outage
            uncertain = True
            log.warning("A test draft price could not be counted (%s).", type(exc).__name__)

    def check_cost() -> None:
        if uncertain:
            raise CostUncertain("The cost of a test call is unknown.")

    if trial:
        try:
            db.set_setting(PENDING_TEST, week_of(now))
        except Exception as exc:
            raise CostUncertain("Could not record the start of this test draft.") from exc
    try:
        with run_context(RUN), on_llm_call(count, charge=charge if trial else None):
            yield check_cost
    finally:
        try:
            check_cost()
            if any(costs):
                if trial and (test_cost_problem(db, now, recording=True) or not math.isfinite(sum(costs))):
                    raise CostUncertain("The test draft cost could not be added.")
                db.set_setting(SPENT, json.dumps({"week": week_of(now),
                                                  "usd": round(spent(db, now) + sum(costs), 4)}))
            if trial:
                db.set_setting(PENDING_TEST, "")
        except Exception as exc:
            if trial:
                raise CostUncertain("The test draft cost could not be recorded.") from exc
            raise


# ------------------------------------------------------------------ the tries
def waits(db: Any, name: str, now: datetime) -> bool:
    """Whether this draft may not be asked for yet: a model did not answer lately, or too often today."""
    held = _read(db, TRIED).get(name) or {}
    today = now.astimezone(post_schedule.tz()).date().isoformat()
    return held.get("day") == today and (int(held.get("n") or 0) >= TRIES_A_DAY or now.isoformat() < str(
        held.get("next") or ""))


def failed(db: Any, name: str, now: datetime) -> int:
    """Notes that a model did not answer for this draft; how often that was today."""
    today = now.astimezone(post_schedule.tz()).date().isoformat()
    kept_names = {n: v for n, v in _read(db, TRIED).items() if v.get("day") == today}   # yesterday's tries are over
    n = int((kept_names.get(name) or {}).get("n") or 0) + 1
    later = now.astimezone(UTC) + BACKOFF[min(n, len(BACKOFF)) - 1]
    db.set_setting(TRIED, json.dumps({**kept_names, name: {"day": today, "n": n, "next": later.isoformat()}}))
    return n
