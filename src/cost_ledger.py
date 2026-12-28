"""
src/cost_ledger.py
==================
What a Gemini call is held at before it is sent and booked at after it, and whose bill a cost row belongs to (28
December 2026: Google billed twice what was booked, since the thinking of every text call was left out).

- A row holds what the provider bills: thinking as output, what came from Google's cache at its lower price, and each
  Google search above the free ones of the month. An answer nobody could use was billed too, so it has a row of its own.
- A request that was cut off without an answer may have been billed; Google does not say. It is booked as an estimate,
  and its row says "estimate".
- `hold` reserves the most a billed call may cost, its thinking included, so calls under way side by side cannot pass
  the monthly cap together. A hold whose process died is booked at that amount when it runs out.
- `account` names the bill of a row (production or development, and which key), never a key.
- Nothing booked before is changed: `complete_since` is the moment this way of counting began in this database.
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config, gemini

log = logging.getLogger(__name__)

SINCE = "costs_complete_since"
HOLD, HOLD_MINUTES = "gemini:hold:", 25   # a hold outlives any request; one older belongs to a process that died
CACHED = 0.1                              # of the input price, for what a prompt read from Google's cache
# Google counts these for the whole account and all its models; this database knows its own alone
SEARCHES_FREE, SEARCH_USD = 5_000, 0.014
ANSWERED, UNUSABLE = "", ", no usable answer"
UNANSWERED = ", no answer: estimate"


# ------------------------------------------------------------------ whose bill
def account(model: str, key: str = "") -> str:
    """"production/gemini-paid": the environment, and the key that pays for `model`'s calls. `key`: the Gemini key when
    the caller knows it; otherwise read from the row's own words."""
    from .claude_first import provider
    where = "production" if config.RELIC_ENVIRONMENT == "production" else "development"
    name = str(model).strip().lower()
    if name.startswith(("gemini", "ai-images", "imagen", "veo")):   # pictures and Veo's clips are on the same key
        paid_by = "gemini-" + (key or ("free" if "(free tier" in name else "paid"))
    elif "(groq" in name:
        paid_by = "groq-free"
    else:
        paid_by = provider(name.split(" ")[0]) or "other"
    return f"{where}/{paid_by}"


def mark_start(conn: sqlite3.Connection) -> None:
    """Notes, once, when a database with older costs began to count them in full; a new one never counted otherwise."""
    if (conn.execute("SELECT 1 FROM settings WHERE key = ?", (SINCE,)).fetchone()
            or not conn.execute("SELECT 1 FROM llm_usage WHERE account IS NULL LIMIT 1").fetchone()):
        return
    now = datetime.now(UTC).isoformat()
    conn.execute("INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)", (SINCE, now, now))


def since_line(db: Any) -> str:
    """Status' line: from which day the costs are complete ("" where all of them are)."""
    from .local_time import show
    try:
        began = datetime.fromisoformat(db.get_setting(SINCE) or "")
    except (AttributeError, TypeError, ValueError):
        return ""
    return (f"AI costs are complete from {show(began, '%d %b %Y')} on. Those before it are too low: Gemini's thinking "
            "was not counted")


# ------------------------------------------------------------------ what a call costs
def price(model: str, tokens_in: int, tokens_out: int, cached: int = 0) -> float:
    from .free_llm import paid_price
    price_in, price_out = paid_price(model)
    cached = min(cached, tokens_in)
    return ((tokens_in - cached + cached * CACHED) * price_in + tokens_out * price_out) / 1e6


def most(model: str, tokens_in: int, requests: int = 1) -> float:
    """The most `requests` of `tokens_in` tokens each may cost: the model may think and write to its limit."""
    return requests * price(model, tokens_in, gemini.MOST_OUTPUT_TOKENS)


def _month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def _search_fee(conn: sqlite3.Connection, searches: int) -> float:
    """The fee of `searches` more, after those this month has: only what is above the free ones costs anything."""
    if not searches:
        return 0.0
    before = int(conn.execute("SELECT COALESCE(SUM(web_searches), 0) FROM llm_usage WHERE model LIKE 'gemini%' AND "
                              "substr(created_at, 1, 7) = ?", (_month(),)).fetchone()[0])
    return (max(0, before + searches - SEARCHES_FREE) - max(0, before - SEARCHES_FREE)) * SEARCH_USD


def book(model: str, what: str, task_class: str, answered: bool = True, ends: str = "") -> bool:
    """Writes what this thread's last Gemini call used on the billed key, whether its answer could be used or not, and
    an estimate for what was cut off, and ends the hold `ends` with them: all of it or nothing. Never raises. False: it
    could not be written, so the hold stays."""
    from .db import PipelineDatabase
    tokens_in, tokens_out = gemini.last_usage()
    used, rows = gemini.used(), []
    try:
        db = PipelineDatabase()
        if answered or tokens_in or tokens_out or used.searches:
            fee = 0.0
            if used.searches:
                with db._conn() as conn:
                    fee = _search_fee(conn, used.searches)
            rows.append((f"{model} ({what}{ANSWERED if answered else UNUSABLE})", tokens_in, tokens_out, used.searches,
                         round(price(model, tokens_in, tokens_out, used.cached) + fee, 6)))
        if used.unanswered_in or used.unanswered_out:
            rows.append((f"{model} ({what}{UNANSWERED})", used.unanswered_in, used.unanswered_out, 0,
                         round(price(model, used.unanswered_in, used.unanswered_out), 6)))
        if rows or ends:
            db.record_llm_usages(rows, task=f"paid-fallback:{task_class}", ends=ends)
    except Exception as e:  # noqa: BLE001 - accounting never costs an answer that was paid for
        log.warning("Could not record what a Gemini call cost: %s", type(e).__name__)
        return False
    return True


# ------------------------------------------------------------------ the cap
class DoesNotFit(RuntimeError):
    """What is left of the cap does not cover the most this call may cost."""

    def __init__(self, spent: float, under_way: float, usd: float):
        super().__init__(f"${spent:.2f} spent, ${under_way:.2f} held by calls under way, up to ${usd:.2f} for this one")
        self.spent, self.under_way, self.usd = spent, under_way, usd


def hold(task_class: str, usd: float, cap: float, spent: Callable[[], float]) -> str:
    """Reserves `usd` of the class's cap for one call, or raises DoesNotFit. The hold is written before the sums are
    read, so of two calls side by side each sees the other."""
    from .db import PipelineDatabase
    now, prefix = datetime.now(UTC), f"{HOLD}{task_class}:"
    key, under_way = prefix + uuid.uuid4().hex, 0.0
    with PipelineDatabase()._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        held_now = conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (prefix + "%",)).fetchall()
        for other, value in held_now:
            held, _, until = str(value).partition("|")
            if until > now.isoformat():
                under_way += float(held)
                continue
            label = "gemini (never told its cost: estimate)"
            conn.execute("INSERT INTO llm_usage (model, input_tokens, output_tokens, web_searches, cost_usd, "
                         "created_at, task, account) VALUES (?, 0, 0, 0, ?, ?, ?, ?)",
                         (label, float(held), now.isoformat(), f"paid-fallback:{task_class}", account(label)))
            conn.execute("DELETE FROM settings WHERE key = ?", (other,))
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                     (key, f"{usd:.6f}|{(now + timedelta(minutes=HOLD_MINUTES)).isoformat()}", now.isoformat()))
    try:
        used = spent()
    except BaseException:
        release(key)
        raise
    if used + under_way + usd > cap:
        release(key)
        raise DoesNotFit(used, under_way, usd)
    return key


def under_way(task_class: str) -> float:
    """What the class's calls under way hold of its cap."""
    from .db import PipelineDatabase
    now = datetime.now(UTC).isoformat()
    with PipelineDatabase()._conn() as conn:
        held = conn.execute("SELECT value FROM settings WHERE key LIKE ?", (f"{HOLD}{task_class}:%",)).fetchall()
    return sum(float(usd) for usd, _, until in (str(v[0]).partition("|") for v in held) if until > now)


def release(key: str) -> None:
    """Ends a hold. Never raises: a lost one ends by itself."""
    from .db import PipelineDatabase
    try:
        with PipelineDatabase()._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    except sqlite3.Error as e:
        log.debug("A hold on the Gemini cap stays until it runs out (%s).", e)
