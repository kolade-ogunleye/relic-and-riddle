"""
src/accounts.py
===============
Are the publishing accounts actually usable? A key being present is not enough: the Upload-Post
profile can have no Instagram connected, and a Meta token can be expired or malformed.

check() asks the services themselves (read-only), at most every CHECK_HOURS unless forced:
- Upload-Post: GET /uploadposts/users/{user} -> which social accounts the profile has connected
  (and whether one needs re-authentication); GET /uploadposts/facebook/pages -> Facebook Pages.
- Meta Graph: GET /{ig-user-id}?fields=username with META_ACCESS_TOKEN -> is the token valid.
The result is cached in the settings table; status, the dashboard and the nightly job read it.

P-04 (2026-12-07): an old or out-of-date result is never a problem by itself. It is checked again instead, in the
background (refresh_if_due: at most one check in flight, at most one every RECHECK_MINUTES across processes), from the
daemon's scheduler and the bot-only process alike. A temporary error (a timeout, a lost connection, a 429 or 5xx) is
retried once at once, and is a problem only when the next check hits it again; a real finding (an account missing or
needing re-authentication, a token Meta rejects) is a problem at once.
"""

import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta, timezone
from collections.abc import Callable
from typing import Any, Dict, List

import requests
from urllib.parse import quote

from . import config
from .config import is_configured

log = logging.getLogger(__name__)

CHECK_HOURS = 12
NEEDED = ("instagram", "facebook")
SETTING = "publishing_check"
SCHEMA_VERSION = 3
ATTEMPT_SETTING = "publishing_check_attempt"   # when the last automatic re-check started (epoch seconds), any process
RECHECK_MINUTES = 15       # an automatic re-check starts at most this often; a temporary error is checked again then
RECHECK_POLL_MINUTES = 3   # how often the daemon and the bot-only process ask whether one is due
REPEATS = 2                # a temporary error is a problem from the second check in a row that hits it
EVENT_KEY = "accounts"     # the nightly check's own Needs-you item (main._improvement_cycle): closed by a clean check
_in_flight = threading.Lock()


def _transient(exc: BaseException) -> bool:
    """A failure that may pass by itself: no answer, a lost connection, or the service's own 429 or 5xx."""
    if isinstance(exc, (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError)):
        return True
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return isinstance(exc, requests.HTTPError) and isinstance(status, int) and (status == 429 or status >= 500)


def _upload_post() -> Dict[str, Any]:
    if not (is_configured(config.UPLOAD_POST_API_KEY) and is_configured(config.UPLOAD_POST_USER)):
        return {"configured": False}
    base = config.UPLOAD_POST_BASE_URL.rstrip("/")
    headers = {"Authorization": f"Apikey {config.UPLOAD_POST_API_KEY}"}
    out: Dict[str, Any] = {"configured": True}
    try:
        response = requests.get(f"{base}/uploadposts/users/{quote(config.UPLOAD_POST_USER, safe='')}", headers=headers, timeout=30)
        response.raise_for_status()
        body = response.json()
        profile = body.get("profile")
        if body.get("success") is False or not isinstance(profile, dict) or not isinstance(profile.get("social_accounts"), dict):
            raise ValueError("Unexpected profile response")
        accounts = profile["social_accounts"]
        out["connected"] = sorted(k for k, v in accounts.items() if isinstance(v, dict) and v)
        out["reauth"] = sorted(k for k, v in accounts.items() if isinstance(v, dict) and v.get("reauth_required"))
        page_response = requests.get(f"{base}/uploadposts/facebook/pages", params={"profile": config.UPLOAD_POST_USER},
                                    headers=headers, timeout=30)
        page_response.raise_for_status()
        pages = page_response.json()
        out["facebook_pages"] = len(pages.get("pages") or [])
        out["facebook_page_configured"] = bool(profile.get("facebook_page_id")) or is_configured(config.UPLOAD_POST_FACEBOOK_PAGE_ID)
    except (requests.RequestException, ValueError) as e:
        out["error"] = type(e).__name__
        if _transient(e):
            out["transient"] = True
    return out


def _meta() -> Dict[str, Any]:
    if not (is_configured(config.META_ACCESS_TOKEN) and is_configured(config.META_IG_ACCOUNT_ID)):
        return {"configured": False}
    try:
        r = requests.get(f"https://graph.facebook.com/{config.META_GRAPH_VERSION}/{config.META_IG_ACCOUNT_ID}",
                         params={"fields": "username", "access_token": config.META_ACCESS_TOKEN}, timeout=30)
        status = getattr(r, "status_code", None)
        if isinstance(status, int) and (status == 429 or status >= 500):   # Meta's outage, no verdict on the token
            return {"configured": True, "valid": None, "error": f"HTTP {status}", "transient": True}
        body = r.json()
        if r.ok and body.get("username"):
            return {"configured": True, "valid": True}
        return {"configured": True, "valid": False, "error": ((body.get("error") or {}).get("message") or "")[:120]}
    except (requests.RequestException, ValueError) as e:
        return {"configured": True, "valid": None, "error": type(e).__name__,
                **({"transient": True} if _transient(e) else {})}


def _waiting(result: dict[str, Any], name: str) -> bool:
    """The service's temporary error has been met by fewer than REPEATS checks in a row: not a problem yet."""
    try:
        return 0 < int((result.get("transient") or {}).get(name) or 0) < REPEATS
    except (TypeError, ValueError, AttributeError):
        return False


def problems(result: Dict[str, Any]) -> List[str]:
    """Plain-language problems that would stop or degrade real publishing."""
    out = []
    up, meta = result.get("upload_post") or {}, result.get("meta") or {}
    if up.get("configured"):
        if up.get("error"):
            if not _waiting(result, "upload_post"):
                out.append(f"Upload-Post could not be checked ({up['error']}).")
        else:
            missing = [p for p in NEEDED if p not in up.get("connected", [])]
            if missing:
                out.append(f"Upload-Post profile has no {' or '.join(missing)} account connected: connect it in the Upload-Post dashboard.")
            if up.get("reauth"):
                out.append(f"Upload-Post needs you to re-authenticate: {', '.join(up['reauth'])}.")
            if "facebook" in up.get("connected", []) and not up.get("facebook_page_configured"):
                out.append("UPLOAD_POST_FACEBOOK_PAGE_ID is not set (Facebook posts and analytics need the Page ID).")
    if meta.get("configured") and meta.get("valid") is None and not _waiting(result, "meta"):
        out.append("Meta account verification is unknown; retry Check accounts before publishing.")
    if meta.get("configured") and meta.get("valid") is False:
        out.append("META_ACCESS_TOKEN is rejected by Meta: generate a new one (with instagram_manage_insights for audience data).")
    if not up.get("configured") and not meta.get("configured"):
        out.append("No publisher is configured; only dry runs are possible.")
    return out


def _ask(probe: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """One service's answer; a temporary error is asked again once, at once."""
    answer = probe()
    return probe() if answer.get("transient") else answer


def check(db, force: bool = False) -> Dict[str, Any]:
    prior = cached(db)
    if prior and not prior.get("stale") and not force:
        return prior
    result = {"configuration": configuration_fingerprint(), "schema_version": SCHEMA_VERSION,
              "checked_at": datetime.now(timezone.utc).isoformat(),
              "upload_post": _ask(_upload_post), "meta": _ask(_meta)}
    # a temporary error counts the checks in a row that met it (the same configuration's): the second is a problem
    before = (prior.get("transient") or {}) if prior and prior.get("configuration") == result["configuration"] else {}
    result["transient"] = {name: int(before.get(name) or 0) + 1 for name in ("upload_post", "meta")
                           if result[name].get("transient")}
    result["problems"] = problems(result)
    db.set_setting(SETTING, json.dumps(result))
    if not result["problems"]:   # P-03: a clean check answers the nightly check's own "Publishing accounts" item
        from . import notifications
        notifications.resolve(db, EVENT_KEY)
    return result


def _claim(db, now: float) -> bool:
    """Takes the turn for an automatic re-check: none started in the last RECHECK_MINUTES, in any process."""
    with db._conn() as conn:
        cur = conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
            "value = excluded.value, updated_at = excluded.updated_at WHERE CAST(settings.value AS REAL) <= ?",
            (ATTEMPT_SETTING, repr(now), datetime.now(UTC).isoformat(), now - RECHECK_MINUTES * 60))
        return cur.rowcount > 0


def _background(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="account-recheck", daemon=True).start()


def refresh_if_due(db, now: float | None = None, spawn: Callable[[Callable[[], None]], None] | None = None) -> bool:
    """P-04: checks the accounts again, in the background, when the cached result is due (never checked, older than
    CHECK_HOURS, of another configuration, or a temporary error waiting for its next check): at most one check in
    flight in this process, and at most one started every RECHECK_MINUTES in any. Returns whether one started."""
    res = cached(db)
    if res and not res.get("due"):
        return False
    if not _in_flight.acquire(blocking=False):
        return False
    try:
        claimed = _claim(db, time.time() if now is None else now)
    except BaseException:
        _in_flight.release()
        raise
    if not claimed:
        _in_flight.release()
        return False

    def work() -> None:
        try:
            check(db, force=True)
        except Exception as e:  # noqa: BLE001 - the next turn tries again
            log.warning("Automatic account check failed: %s", e)
        finally:
            _in_flight.release()
    try:
        (spawn or _background)(work)
    except BaseException:
        _in_flight.release()
        raise
    return True


def configuration_fingerprint():
    import hashlib
    values = [config.UPLOAD_POST_BASE_URL, config.UPLOAD_POST_USER, config.UPLOAD_POST_API_KEY,
              config.UPLOAD_POST_FACEBOOK_PAGE_ID, config.META_IG_ACCOUNT_ID, config.META_ACCESS_TOKEN]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def cached(db) -> Dict[str, Any]:
    try:
        result = json.loads(db.get_setting(SETTING) or "{}")
        if not isinstance(result, dict) or not result:
            return {}
        age = datetime.now(timezone.utc) - datetime.fromisoformat(result["checked_at"])
        result["stale"] = (result.get("configuration") != configuration_fingerprint()
                           or result.get("schema_version") != SCHEMA_VERSION or age > timedelta(hours=CHECK_HOURS))
        # P-04: an old result is checked again (refresh_if_due), never said as a problem; its findings stand meanwhile
        result["due"] = result["stale"] or bool(result.get("transient") and age >= timedelta(minutes=RECHECK_MINUTES))
        result["problems"] = problems(result)
        return result
    except (ValueError, TypeError, KeyError, AttributeError):
        return {}


def status_line(db) -> str:
    import html
    res = cached(db)
    if not res:
        return "Publishing accounts: not checked yet"
    up = res.get("upload_post") or {}
    from .local_time import show
    when = show(res["checked_at"], "%d %b %H:%M %Z")
    names = {"facebook": "Facebook", "instagram": "Instagram", "youtube": "YouTube"}
    if not res.get("problems") and (res.get("stale") or res.get("transient")):
        return f"Publishing accounts: ⏳ being checked again automatically (last checked {when})"
    if not res.get("problems"):
        return f"Publishing accounts: ✅ {', '.join(names.get(n, n) for n in up.get('connected', [])) or 'Meta direct'} ready (checked {when})"
    return "Publishing accounts: ⚠️ " + " ".join(html.escape(p) for p in res["problems"]) + f" (checked {when})"
