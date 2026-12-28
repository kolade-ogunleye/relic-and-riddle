"""The Graph token's expiry and the Graph API version's sunset, watched (QF-34; project review 2026-11-05).

Two dates can stop the direct Meta publishers without warning:
- a Graph access token's expiry (META_ACCESS_TOKEN, META_PAGE_ACCESS_TOKEN): `expires_at` and `data_access_expires_at`
  from the documented debug_token endpoint (graph-api/reference/debug_token), 0 meaning the token sets no such date;
- the configured version's expiration date (config.META_GRAPH_VERSION) on Meta's published version table
  (graph-api/changelog/versions, read 2026-11-30; GRAPH_VERSION_EXPIRES below). "TBD" there is no date yet.

Each date is warned through the existing notices (notifications.say into Needs you) once when it is 14 days away
or less and once more at 3 days or less (a date already passed counts as 3). A date Meta will not give (the token
refused or invalid, a version not on the table) is said once as unknown: silence must not look like health. A check
that got no answer at all (network, timeout, a server error) is no information: nothing is said, and what was said
about that token is kept, so the next answer does not repeat it. This module only notifies: no publisher reads it,
and nothing here can hold or block a post.
"""
from __future__ import annotations

import html
import json
import logging
from datetime import UTC, date, datetime
from typing import Any

import requests

from . import config

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com"
TIMEOUT = 20
WARN_DAYS = (14, 3)            # the two notices: two weeks out, and three days out
NOTICE_KEY = "graph_watch_notices"
TOKENS = (("META_ACCESS_TOKEN", "Graph token"), ("META_PAGE_ACCESS_TOKEN", "Facebook Page token"))
CHANGELOG = "https://developers.facebook.com/docs/graph-api/changelog/versions"
# Meta's version table (CHANGELOG, "Expiration Date", read 2026-11-30). None: "TBD", no date published yet. A version
# this table does not hold is unknown, and said so once: add its date from the changelog when Meta publishes it.
GRAPH_VERSION_EXPIRES: dict[str, date | None] = {
    "v26.0": None,
    "v25.0": date(2028, 7, 29),
    "v24.0": date(2028, 2, 18),
    "v23.0": date(2027, 10, 8),
    "v22.0": date(2027, 5, 20),
    "v21.0": date(2027, 1, 21),
    "v20.0": date(2026, 9, 24),
    "v19.0": date(2026, 5, 21),
    "v18.0": date(2026, 1, 26),
    "v17.0": date(2025, 9, 12),
    "v16.0": date(2025, 5, 14),
}


def stage(days: int | None) -> int | None:
    """The warning a date `days` away is due: 3, 14, or None (further away, or no date)."""
    if days is None:
        return None
    for limit in sorted(WARN_DAYS):
        if days <= limit:
            return limit
    return None


class NoAnswer(Exception):
    """The check reached no answer from Meta (network, timeout, an unreadable body): no information, not unknown."""


def _token_dates(token: str) -> tuple[dict[str, date | None], str]:
    """({"access": date|None, "data access": date|None}, "") from debug_token, or ({}, why Meta would not tell).
    Raises NoAnswer when no answer came. The token being read stays a parameter (input_token, as documented); the
    caller's token goes in the Authorization header, so neither sits in a URL a library might log as one string."""
    try:
        r = requests.get(f"{GRAPH}/{config.META_GRAPH_VERSION}/debug_token", params={"input_token": token},
                         headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        body = r.json() if r.content else {}
    except (requests.RequestException, ValueError) as e:
        raise NoAnswer(type(e).__name__) from None
    data = body.get("data") if isinstance(body, dict) else None
    if r.status_code >= 400 or not isinstance(data, dict):
        error = (body.get("error") or {}) if isinstance(body, dict) else {}
        code = error.get("code") if isinstance(error, dict) else None
        if r.status_code >= 500:
            raise NoAnswer(f"HTTP {r.status_code}")
        return {}, (f"Meta refused to inspect it (HTTP {r.status_code}{f', code {code}' if code else ''}): either it has "
                    "expired or been revoked, or Graph will not let this token inspect itself (debug_token needs an app "
                    "token or an app developer's user token). Check it in Meta's Access Token Debugger")
    if data.get("is_valid") is False:
        return {}, "Meta reports it is no longer valid"
    out: dict[str, date | None] = {}
    for field, name in (("expires_at", "access"), ("data_access_expires_at", "data access")):
        try:
            stamp = int(data.get(field) or 0)
        except (TypeError, ValueError):
            stamp = 0
        out[name] = datetime.fromtimestamp(stamp, UTC).date() if stamp > 0 else None
    return out, ""


def findings(today: date | None = None) -> list[dict[str, Any]]:
    """Each watched date: {"item", "when" (date|None), "days" (int|None), "stage" (3|14|None), "unknown" (str)}.
    A token that is not configured is not watched (nothing posts with it)."""
    today = today or datetime.now(UTC).date()
    out: list[dict[str, Any]] = []
    version = str(config.META_GRAPH_VERSION or "").strip()
    item = f"Graph API {version or '(no version set)'}"
    if version in GRAPH_VERSION_EXPIRES:
        when = GRAPH_VERSION_EXPIRES[version]
        days = (when - today).days if when else None
        out.append({"group": item, "item": item, "what": "expires", "when": when, "days": days, "stage": stage(days),
                    "unknown": ""})
    else:
        out.append({"group": item, "item": item, "what": "expires", "when": None, "days": None, "stage": None,
                    "unknown": f"its expiration date is not on record (see {CHANGELOG})"})
    seen: set[str] = set()
    from . import meta_token
    for name, label in TOKENS:
        if name == "META_PAGE_ACCESS_TOKEN" and meta_token.old_idle():
            continue   # nothing needs the old app's token any more: its end stops nothing (rc99)
        token = str(getattr(config, name, "") or "").strip()
        if not config.is_configured(token) or token in seen:
            continue
        seen.add(token)
        try:
            dates, why = _token_dates(token)
        except NoAnswer as e:
            # no information this round: nothing is said, and what was said about this token is kept (review F1)
            log.info("Graph date watch: no answer for the %s (%s); checked again next round.", label, e)
            out.append({"group": label, "item": label, "skipped": True})
            continue
        if why:
            out.append({"group": label, "item": label, "what": "expiry", "when": None, "days": None, "stage": None,
                        "unknown": why})
            continue
        for kind, when in dates.items():
            days = (when - today).days if when else None
            out.append({"group": label, "item": f"{label} ({kind})", "what": "expires", "when": when, "days": days,
                        "stage": stage(days), "unknown": ""})
    return out


def _signature(f: dict[str, Any]) -> str | None:
    """What one notice is about; the same signature is never said twice. None: nothing to say."""
    if f.get("skipped"):
        return None
    if f["unknown"]:
        return f"{f['item']}|unknown"    # one notice while it stays unknown, whatever the failure's wording
    if f["stage"] is None:
        return None
    return f"{f['item']}|{f['when'].isoformat()}|{f['stage']}"


def _line(f: dict[str, Any]) -> str:
    if f["unknown"]:
        return f"{f['item']}: {f['unknown']}"
    days = f["days"]
    left = "expired" if days < 0 else "expires today" if days == 0 else f"expires in {days} day(s)"
    return f"{f['item']} {left} ({f['when'].isoformat()})"


def _words(new: list[dict[str, Any]]) -> tuple[str, str]:
    """(the title, what to do) for what ends (rc103: "The Facebook sign-in ends soon" was said of Facebook's interface
    version, and of a date nobody knows)."""
    version = [f for f in new if f["group"].startswith("Graph API")]
    renew = "Ask for a new sign-in to be made." if len(version) < len(new) else ""
    move = f"Ask for the newer interface version to be set ({CHANGELOG})." if version else ""
    do = " ".join(x for x in (renew, move) if x)
    if all(f["unknown"] for f in new):
        return "A Facebook end date could not be read", do
    if len(version) == len(new):
        return "Facebook's interface version ends soon", do
    return ("Facebook dates to look at" if version or any(f["unknown"] for f in new)
            else "The Facebook sign-in ends soon"), do


def _stops() -> str:
    """What really stops then: with Upload-Post posting, only what the bot asks Facebook for itself."""
    if config.META_DIRECT_FALLBACK or not config.is_configured(config.UPLOAD_POST_API_KEY):
        return "Without it, what the bot posts there itself stops after that day."
    return ("Posts go on through Upload-Post. What stops is what the bot asks Facebook for itself: the figures, the "
            "captions and the cover.")


def notify_due(db, bot, *, today: date | None = None) -> list[str]:
    """Sends one Needs-you notice with every date newly due (14 days, then 3 days, or unknown) and returns the
    lines said. Never raises and never blocks anything: a failed delivery is retried at the next check."""
    try:
        from . import meta_token
        meta_token.keep_in(db)
        found = findings(today)
        due = [(sig, f) for f in found for sig in [_signature(f)] if sig]
        try:
            stored = json.loads(db.get_setting(NOTICE_KEY) or "{}")
        except ValueError:
            stored = {}
        # {signature: its item's group}; a list (the first form) is read with each signature's own item as its group
        said = (stored if isinstance(stored, dict)
                else {str(x): str(x).split("|")[0] for x in stored} if isinstance(stored, list) else {})
        # Kept: what is due now, and what was said about an item this round could not read (review F1: a dropped
        # signature was said again at the next successful read). An item read this round keeps only what is due.
        read = {f["group"] for f in found if not f.get("skipped")}
        keep = {sig: group for sig, group in said.items() if group not in read}
        keep.update({sig: f["group"] for sig, f in due})
        new = [(sig, f) for sig, f in due if sig not in said]
        if not due and not any(f.get("skipped") for f in found):
            # P-03: every date was read and none is due any more (renewed, or the version moved): its item is answered
            from . import notifications
            notifications.resolve(db, "graph-dates")
        if not new:
            if keep != said:
                db.set_setting(NOTICE_KEY, json.dumps(dict(sorted(keep.items()))))
            return []
        lines = [_line(f) for _, f in new]
        head, do = _words([f for _, f in new])
        text = "\n".join([f"⛔ <b>{head}</b>", *("• " + html.escape(x) for x in lines),
                          f"{_stops()} {html.escape(do)}"])
        from . import notifications
        if not notifications.say(bot.notify, text, group="needs", key="graph-dates",
                                 matter="\n".join(sorted(sig for sig, _ in due))):
            return []
        db.set_setting(NOTICE_KEY, json.dumps(dict(sorted(keep.items()))))
        return lines
    except Exception as exc:  # noqa: BLE001 - a watch must never break the scheduler it runs in, nor a post
        log.warning("Graph date watch failed: %s", type(exc).__name__)
        return []
