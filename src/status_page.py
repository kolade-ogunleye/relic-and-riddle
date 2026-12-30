"""📊 Status (rc93): what is wrong first, then one line for each part of the bot, and the doors to its records. The long
page of before (runs, bookings, budgets) is 📄 All figures (control.status_text).

"All in order" is said only when nothing below is wrong: never while everything is paused or today has no video."""

from __future__ import annotations

import html
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config, source_warn, today

log = logging.getLogger(__name__)
NOT_ASKED: Any = object()
SHOWN = 5  # wrong things named; the pinned card has every one


def _button(text: str, callback: str) -> dict[str, str]:
    return {"text": text, "callback_data": callback}


def _accounts(db) -> str:
    from . import accounts

    res = accounts.cached(db)
    if not res:
        return "▫️ Accounts: not checked yet"
    if res.get("problems"):
        return ""  # said above
    if res.get("stale") or res.get("transient"):
        return "⏳ Accounts: being checked again"
    names = {"facebook": "Facebook", "instagram": "Instagram", "youtube": "YouTube"}
    on = [names.get(n, str(n)) for n in (res.get("upload_post") or {}).get("connected", [])]
    return "✅ " + html.escape(", ".join(on) or "Instagram and Facebook")


VOICE_FRESH = 600.0  # the voice services are asked again after this; Status shows what they last said until then
VOICE_PATIENCE = 2.5  # ... and waits this long for a first answer (one took up to 20 seconds, on every tap)
_said: dict[Any, tuple[float, list[str]]] = {}  # the reader of the quota -> (when, the voice's faults)
_asking: dict[Any, threading.Thread] = {}
_voice_lock = threading.Lock()


def voice(fetch: Callable[[], Any]) -> list[str] | None:
    """The voice's faults as they were last heard, at most VOICE_FRESH old (twice that while it asks again); None while
    the first answer is still awaited."""

    def ask() -> None:
        try:
            quota = fetch()
        except Exception as e:  # noqa: BLE001 - as no answer: the other service says what it can
            log.debug("The voice quota was not read: %s", e)
            quota = None
        _said[fetch] = (time.monotonic(), _voice(quota))

    at, lines = _said.get(fetch, (float("-inf"), None))
    age = time.monotonic() - at
    if age < VOICE_FRESH:
        return lines
    with _voice_lock:
        asking = _asking.get(fetch)
        if asking is None or not asking.is_alive():
            asking = _asking[fetch] = threading.Thread(target=ask, name="voice-asked", daemon=True)
            asking.start()
    if age >= 2 * VOICE_FRESH:
        asking.join(VOICE_PATIENCE)
        return _said[fetch][1] if fetch in _said and time.monotonic() - _said[fetch][0] < VOICE_FRESH else None
    return lines


def _voice(quota) -> list[str]:
    """The voice's faults, as All figures words them ([]: none known)."""
    from .control import quota_lines

    try:
        return [x for x in quota_lines(quota) if x.startswith("🚨")]
    except Exception as e:  # noqa: BLE001 - the page is drawn; All figures has the budget lines
        log.debug("The voice was not looked up: %s", e)
        return []


VOICE_AND_WRITING = ("voice-gate-off", "narrator-identity", "gemini-models")  # the messages about them


def _writing_fault(db) -> bool:
    """Whether a line above already tells a fault of the voice or of a service that writes."""
    from . import notifications, provider_status
    from .control import voice_gate_lines

    if provider_status.dashboard_lines() or voice_gate_lines(db):
        return True
    return any(notifications.has_open(db, key) for key in VOICE_AND_WRITING)


def _disk(db) -> str:
    from . import storage

    r = storage.room(db)
    if r is None:
        return "⚠️ Disk: its free space could not be read"
    return "" if storage.is_low(db, r) else f"✅ Disk: {storage.gb(r.free)} free"


def _week(db) -> str:
    from .control import REACHED_REVIEW, WAITED

    since = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    runs = [r for r in db.list_recent_runs(limit=80) if (r.get("created_at") or "") >= since]
    ended = [r for r in runs if r.get("status") not in ("producing", "pending", "started", "queued", WAITED)]
    reached = sum(r.get("status") in REACHED_REVIEW for r in ended)
    return f"Last 7 days: {reached} of {len(ended)} runs reached your review" if ended else ""


def _by_itself(db) -> str:
    from . import autopilot

    try:
        return autopilot.line(db)
    except Exception as e:  # noqa: BLE001 - the page is drawn without it
        log.debug("Work by itself could not be read: %s", e)
        return ""


def _version() -> str:
    from .bot_identity import tag
    from .release_info import release_label

    try:
        release = release_label()
    except Exception as e:  # noqa: BLE001 - the page never fails over a version label
        log.debug("The version is not known: %s", e)
        release = None
    # which bot this is stands in every page's first line; one that is neither says so here
    known = bool(tag(config.TELEGRAM_BOT_TOKEN))
    said = " · ".join(x for x in ("" if known else "identity unverified", f"version {release}" if release else "") if x)
    return said[:1].upper() + said[1:]


def text(db, quota=None, voice: list[str] | None = NOT_ASKED) -> str:
    """`voice`: its faults as voice() knows them (None: still being asked); without it they are looked up now."""
    from . import backup_health, env_sync, meta_token, provider_status, storage
    from .control import agent_line, wrong_lines
    from .home_page import making

    if voice is NOT_ASKED:
        voice = _voice(quota)
    wrong = wrong_lines(db)
    # rc103: after "paused" or "no video today": the pinned card has no line of it, so it is never among those cut off
    first = 1 if today.not_in_order(db) else 0
    wrong[first:first] = voice or []
    if low := storage.warning(db):
        wrong.append(low)
    meta = meta_token.line(db)
    if meta.startswith("⚠️"):      # a fault never stands under "All in order"; among the ones that are shown (steps)
        wrong.insert(min(len(wrong), SHOWN - 1), meta)
        meta = ""
    settings, attention = env_sync.names_status(db)
    lines = ["📊 <b>Status</b>"]
    if wrong:
        more = len(wrong) - SHOWN
        lines += ["", "<b>Needs a look</b>", "<blockquote>" + "\n".join(wrong[:SHOWN]) + "</blockquote>"] + (
            [f"<i>and {more} more on the pinned card</i>"] if more > 0 else []
        )
    elif attention:
        lines += ["", "<b>Needs a look</b>"]
    else:
        lines += ["▫️ No fault known so far" if voice is None else "✅ All in order"]
    fine = [
        today.line(db) if not today.not_in_order(db) else "",
        _accounts(db),
        meta,
        ""
        if voice or _writing_fault(db)
        else "⏳ Voice: being asked"
        if voice is None
        else "✅ Voice and writing: no fault known",
        _disk(db),
    ]
    # rc104: how many template names .env lacks and how many it has that the template does not (counts; no value)
    quiet = [*provider_status.quiet_lines(), backup_health.quiet_line(), settings]
    lines += ([] if wrong else [""]) + [x for x in fine + quiet if x]  # a quote stands apart by itself
    try:
        active = db.get_active_progress()
    except (sqlite3.Error, AttributeError):
        active = None
    lines += ["", making(db, active)]
    lines += [x for x in (_week(db), _by_itself(db), source_warn.line(db), agent_line(db)) if x]
    lines += ["", f"<i>{html.escape(version)}</i>"] if (version := _version()) else []
    return "\n".join(lines)


def buttons(db, way_out: dict[str, str] | None) -> list[list[dict[str, str]]]:
    """`way_out`: the button that mends what is wrong (Resume, or a video for today)."""
    clean = config.TELEGRAM_CLEAN_CHAT
    return ([[{**way_out, "style": "primary"}]] if way_out else []) + [
        [_button("💽 Storage", "v2.storage:"), _button("🔗 Accounts", "caccounts:")],
        [_button("📰 Digest", "cdigest:"), _button("📈 Audience", "canalytics:")],
        [_button("🎬 Reviews", "creviews:"), _button("📚 History", "chistory:")],
        [
            _button("🗒️ What happened", "cnotices:") if clean else _button("🔔 Alerts", "calerts:"),
            _button("🧰 Jobs", "jobs:"),
        ],
        [_button("🎵 Music", "cmusic:"), _button("📄 All figures", "v2.figures:")],
        [_button("🤖 Work by itself", "v2.self:"), _button("🧠 Claude first", "v2.claude:")],
        [_button("🔎 Sources", "v2.sources:")],
    ]


def figures_buttons(db) -> list[list[dict[str, str]]]:
    """All figures' own: the record of taps, and the card check the week's count is about (QF-215)."""
    from . import improve

    row = [_button("🛡 Activity", "caudit:")]
    try:
        focus = improve.card_check_focus(db, datetime.fromtimestamp(time.time() - 7 * 86400, UTC).isoformat())
    except Exception as e:  # noqa: BLE001 - the page is drawn without it
        log.info("Card-check focus unavailable: %s", e)
        focus = None
    return [row] + ([[_button(f"🔎 Card checks #{db.run_key(focus)}", f"chist:{db.run_key(focus)}")]] if focus else [])
