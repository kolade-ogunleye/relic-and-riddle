"""
src/media_budget.py
===================
Spend guard for pay-per-use media APIs (AI motion clips, AI illustrations; anything billed per
second or per item). Every paid call asks `allow(cost)` first and `record(...)` after, so a bug or
a retry loop can never run up an unbounded bill. MEDIA_MONTHLY_BUDGET_USD = 0 disables
paid media APIs entirely (the free fallbacks still run).
"""

import logging
from datetime import datetime, timezone

from . import config
from .db import PipelineDatabase

log = logging.getLogger(__name__)

# The media_usage provider for AI illustrations (src/image_gen.py), shown as its own "AI images" spend line.
AI_IMAGES = "ai-images"


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def spent(db: PipelineDatabase, provider: str | None = None) -> float:
    """This month's capped media spend (AI motion and AI illustrations), excluding voice and generated music."""
    if provider:
        return db.media_spend(_month(), provider)
    from .run_cost import MEDIA_CAP_EXCLUDED_PROVIDERS, MEDIA_CAP_EXCLUDED_STAGES

    month = _month()
    try:
        return db.media_spend(
            month,
            exclude_providers=MEDIA_CAP_EXCLUDED_PROVIDERS,
            exclude_stages=MEDIA_CAP_EXCLUDED_STAGES,
        )
    except TypeError:
        return db.media_spend(month)


def allow(db: PipelineDatabase, estimated_cost: float) -> bool:
    budget = config.MEDIA_MONTHLY_BUDGET_USD
    if budget <= 0:
        return False
    total = spent(db)
    if total + estimated_cost > budget:
        log.warning("Media budget: $%.2f spent of $%.2f; a $%.2f call would exceed it.", total, budget, estimated_cost)
        return False
    return True


def record(
    db: PipelineDatabase,
    provider: str,
    item: str,
    cost: float,
    *,
    stage: str | None = None,
    units: int | None = None,
) -> None:
    try:
        kwargs = {}
        if stage is not None:
            kwargs["stage"] = stage
        if units is not None:
            kwargs["units"] = units
        db.record_media_usage(provider, item, cost, **kwargs)
    except Exception as e:  # accounting must never break a run
        log.warning("Could not record media usage: %s", e)
