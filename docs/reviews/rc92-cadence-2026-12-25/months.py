"""Months of episodes against the money rule (cadence._too_dear), with the spread of real costs: how often a first episode
is left short, under the rule and under one that keeps only the average for each day left and one more.

    python docs/reviews/rc92-cadence-2026-12-25/months.py
"""
from __future__ import annotations

import random
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from src import cadence, config   # noqa: E402

RUNS = [.11, .13, .13, .14, .16, .16, .18, .18, .2, .22, .23, .26, .3, .3, .3, .31, .32, .33, .33, .41]   # December, USD
AROUND = .07                       # a day's nightly work
MONTHS = 300


def month(seed, cap, voice):
    """January 2027: (days whose first episode was left short, second episodes)."""
    rng, db = random.Random(seed), sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE llm_usage (cost_usd REAL, created_at TEXT, task TEXT);"
                     "CREATE TABLE media_usage (provider TEXT, cost_usd REAL, stage TEXT, units INT, created_at TEXT);"
                     "CREATE TABLE approvals (topic_id TEXT, created_at TEXT)")
    config.PAID_FALLBACK_HEAVY_MONTHLY_USD = 0 if voice else cap
    reset = datetime(2027, 2, 1, tzinfo=UTC)

    def cost():   # an episode, one in four made again after your review
        again = 1 + (rng.random() < .25)
        return sum(rng.uniform(2035, 2420) if voice else rng.choice(RUNS) for _ in range(again))

    def book(at, amount):
        if voice:
            db.execute("INSERT INTO media_usage VALUES ('elevenlabs', 0, 'voice', ?, ?)", (amount, at.isoformat()))
        else:
            db.execute("INSERT INTO llm_usage VALUES (?, ?, 'paid-fallback:heavy')", (amount, at.isoformat()))
        if rng.random() > .15:   # the others failed before a review
            db.execute("INSERT INTO approvals VALUES (?, ?)", (at.isoformat(), at.isoformat()))
    day = datetime(2026, 12, 2, 13, tzinfo=UTC)
    while day < datetime(2027, 1, 1, tzinfo=UTC):
        book(day, cost() + (0 if voice else AROUND))
        day += timedelta(days=1)
    spent, short, seconds = 0.0, 0, 0
    while day < reset:
        for first in (True, False):
            at = day + timedelta(hours=0 if first else 1)
            if not first and cadence._too_dear(db, lambda at=at: {"used": spent, "limit": cap, "resets": reset.timestamp()}
                                               if voice else False, at):
                continue
            amount = cost() if voice else 2 * (cost() + AROUND * first)   # Gemini's price has doubled
            short += first and spent + amount > cap
            seconds += not first
            amount = min(amount, cap - spent)
            spent += amount
            book(at, amount)
        day += timedelta(days=1)
    return short, seconds


def main():
    print("| | Limit | Rule | Months with a first episode short | Second episodes a month |\n|---|---|---|---|---|")
    for voice, caps in ((False, (22, 25, 30, 40)), (True, (80_000, 100_000, 121_000, 180_000))):
        for cap in caps:
            for words, a_day, more in (("average + 1", 1.0, 1), ("1.2 x + 2", 1.2, 2), ("no second at all", 0, 1e9)):
                cadence.A_DAY, cadence.MORE = a_day, more
                got = [month(seed, cap, voice) for seed in range(MONTHS)]
                print(f"| {'Voice plan' if voice else 'Billed AI'} | {f'{cap:,}' if voice else f'${cap}'} | {words} | "
                      f"{sum(s > 0 for s, _ in got) / MONTHS:.0%} | {sum(n for _, n in got) / MONTHS:.0f} |")


if __name__ == "__main__":
    main()
