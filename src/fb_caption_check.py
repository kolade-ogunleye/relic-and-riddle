"""
src/fb_caption_check.py
=======================
Whether a Reel's credit line still stands on Facebook as it was sent (rc103). Meta may shorten or change what a post
says (a press-reported test makes links plain text), and the credit line is what the photos' licences ask for.

After each Reel its text is read back from Facebook until it was read once: the Video's field `description`, "The
description of the video" (developers.facebook.com/docs/graph-api/reference/video, read 28 December 2026), with the
Page's token. It is compared with the text the upload sent, kept in the publication's own receipt (`facebook_text`,
publisher.publish_reel); a Reel that went out before that was kept is not judged. Only letters and digits count, so
another spelling of spaces, emoji or marks is no finding.

An answer without a text is no finding either: Meta leaves out what it does not give. It is asked again, TRIES times
in all, and then stands in the log alone. Nothing is changed on Facebook, and no caption is written here.
"""
from __future__ import annotations

import html
import json
import logging
import re
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import requests

from . import config

log = logging.getLogger(__name__)

STATE = "fb_caption_read:"      # setting per run: {"n": tries, "at", "found": "ok", "cut", "missing" or ""}
KEY = "caption-credit:"         # the notice's (src/message_table.py)
FROM, UNTIL = timedelta(minutes=30), timedelta(days=7)      # how long after the post it is read
AGAIN = timedelta(hours=6)
TRIES = 3
PASS = 5                        # posts asked in one pass (it runs hourly)
SHOWN = 12                      # letters of a line that must stand there before it counts as cut, not missing


def _letters(text: str) -> str:
    """The text's letters and digits, an address without its https:// and www.: Facebook may write it either way."""
    plain = re.sub(r"https?://(?:www\.)?|\bwww\.", "", unicodedata.normalize("NFKC", text or "").casefold())
    return "".join(c for c in plain if c.isalnum())


def judge(sent: str, shown: str) -> str:
    """"ok", "cut" or "missing": the credit lines of `sent` in the text Facebook shows."""
    from .credits import is_credit_line
    there, found = _letters(shown), "ok"
    for line in (sent or "").splitlines():
        wanted = _letters(line) if is_credit_line(line) else ""
        if not wanted or wanted in there:
            continue
        if wanted[:SHOWN] not in there:
            return "missing"
        found = "cut"
    return found


def _state(db: Any, run_id: str) -> dict[str, Any]:
    try:
        kept = json.loads(db.get_setting(STATE + run_id) or "{}")
    except ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


def _due(db: Any, now: datetime) -> list[tuple[dict[str, Any], str, dict[str, Any]]]:
    """(the publication as audience reads one, the text sent, its state) of every Reel to read now, newest first."""
    from .audience import _posted_at
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, response_payload_json, created_at FROM publications WHERE status = "
                            "'published' AND channel IN ('upload-post', 'facebook-page') AND created_at >= ? "
                            "ORDER BY created_at DESC, id DESC", ((now - UNTIL).isoformat(),)).fetchall()
    out, seen = [], set()
    for r in rows:
        try:
            res = json.loads(r["response_payload_json"] or "{}")
        except ValueError:
            continue
        sent = str(res.get("facebook_text") or "") if isinstance(res, dict) else ""
        if not sent or r["run_id"] in seen or now - _posted_at(r["created_at"]) < FROM:
            continue
        seen.add(r["run_id"])
        state = _state(db, r["run_id"])
        last = state.get("at")
        if state.get("found") or int(state.get("n") or 0) >= TRIES or (
                last and now - datetime.fromisoformat(last) < AGAIN):
            continue
        out.append(({"run_id": r["run_id"], "response": res, "posted_at": r["created_at"]}, sent, state))
    return out[:PASS]


def _read(video: str) -> str:
    """The text Facebook shows on this video, "" when its answer has none."""
    from .audience import GRAPH, _get
    from .meta_token import with_page_token
    from .token_mask import bearer
    body = with_page_token(lambda token: _get(f"{GRAPH}/{config.META_GRAPH_VERSION}/{video}",
                                              {"fields": "description"}, bearer(token)), "text")
    return str(body.get("description") or "")


def _tell(db: Any, say: Callable[..., Any], run_id: str, found: str) -> bool:
    from . import notifications
    what = "is cut off" if found == "cut" else "is missing"
    text = (f"📷 <b>A credit line {what} on Facebook</b>\n\n{html.escape(db.run_label(run_id))}: the Reel is out, but "
            f"its photo credit {what} in the text Facebook shows. Look at the Reel on the Page; if it is so there too, "
            "edit the post and put the line back.")
    return notifications.say(say, text, section="info", group="info", key=KEY + run_id, run=run_id,
                             replace=True) is not False


def check(db: Any, say: Callable[..., Any], now: datetime | None = None) -> int:
    """Reads what is due; returns how many texts were read. Never raises: what stands behind it still runs."""
    try:
        return _check(db, say, now or datetime.now(UTC))
    except Exception as e:  # noqa: BLE001 - a look at a post never stops the pass it runs in
        from .audience import _redact
        log.warning("Facebook's captions could not be read back: %s", _redact(f"{type(e).__name__}: {e}"))
        return 0


def _check(db: Any, say: Callable[..., Any], now: datetime) -> int:
    from . import audience, meta_token
    if not meta_token.available():
        return 0
    audience.ensure_schema(db)
    read = 0
    for item, sent, state in _due(db, now):
        run_id, shown = item["run_id"], ""
        try:
            video, _how = audience._graph_id(db, "facebook", item, item["response"].get("request_id") or run_id)
            shown = _read(video) if video else ""
        except (RuntimeError, requests.RequestException) as e:
            if audience.meets_every_post(e):
                log.info("Reading Facebook's captions back: this pass ends (%s).", audience._redact(e))
                break
            log.info("Facebook's caption of %s could not be read: %s", run_id, audience._redact(e))
        found = judge(sent, shown) if shown.strip() else ""
        if found in ("cut", "missing"):
            log.warning("The credit line of %s is %s in the text Facebook shows.", run_id, found)
            if not _tell(db, say, run_id, found):
                continue                                 # not said: read again at the next pass
        tries = int(state.get("n") or 0) + 1
        if not found and tries >= TRIES:
            log.warning("Facebook gave no text for %s in %d tries; its credit line was not checked.", run_id, tries)
        db.set_setting(STATE + run_id, json.dumps({"n": tries, "at": now.isoformat(), "found": found}))
        read += bool(found)
    return read
