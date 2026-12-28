"""
src/feed_faults.py
==================
What the daily Facebook posts could not read (review of rc100): a fact sheet, an episode's record, an earlier post's
row, a date of the calendar, the list of facts held back. Such a source is left out of the pass, the others go on, and
it is said once: again only when its reason changes or after AGAIN days.
"""
from __future__ import annotations

import html
import json
import logging
from datetime import datetime, timedelta
from typing import Any

log = logging.getLogger(__name__)

SAID = "facebook_feed:faults"      # {source: {"why", "at"}}
AGAIN = timedelta(days=30)
_found: dict[str, str] = {}        # of the pass that runs now (one at a time: fb_text_post._planning)


def note(source: str, error: Exception) -> None:
    """Leaves `source` out for this pass. Called where its error was caught."""
    source = str(getattr(error, "source", "") or source)
    if source not in _found:
        log.warning("Facebook posts: %s could not be used, so it is left out.", source, exc_info=error)
        _found[source] = f"{type(error).__name__}: {error}"[:200]


def _said(db: Any) -> dict[str, Any]:
    try:
        value = json.loads(db.get_setting(SAID) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def tell(db: Any, say: Any, now: datetime) -> None:
    """Says what this pass found for the first time."""
    from . import notifications
    found = dict(_found)
    _found.clear()
    held = {s: v for s, v in _said(db).items() if v.get("at", "") >= (now - AGAIN).isoformat()}
    new = {s: why for s, why in found.items() if (held.get(s) or {}).get("why") != why}
    if not new or not say:
        return
    lines = [f"• {html.escape(source)}: {html.escape(why)}" for source, why in new.items()]
    text = ("⚠️ <b>Facebook posts: a source could not be read</b>\n\n" + "\n".join(lines)
            + "\n\nIt is left out; the posts are written from the others.")
    notifications.say(say, text, section="info", key="fbweek-fault", replace=True)
    db.set_setting(SAID, json.dumps({**held, **{s: {"why": why, "at": now.isoformat()} for s, why in new.items()}}))
