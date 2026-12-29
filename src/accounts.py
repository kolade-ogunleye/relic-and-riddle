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
from .token_mask import bearer, refusal

log = logging.getLogger(__name__)

CHECK_HOURS = 12
NEEDED = ("instagram", "facebook")
SETTING = "publishing_check"
SCHEMA_VERSION = 3
ATTEMPT_SETTING = "publishing_check_attempt"   # when the last automatic re-check started (epoch seconds), any process
RECHECK_MINUTES = 15       # an automatic re-check starts at most this often; a temporary error is checked again then
RECHECK_POLL_MINUTES = 3   # how often the daemon and the bot-only process ask whether one is due
REPEATS = 2                # a temporary error is a problem from the second check in a row that hits it
RETRY_AFTER_MAX = 10       # a 429's Retry-After this long or shorter is waited before the one retry; longer: no retry
SHAPE_ERRORS = (AttributeError, TypeError, KeyError)   # an answer of another shape: a real check error, said at once
_sleep = time.sleep
EVENT_KEY = "accounts"     # the nightly check's own item, until rc103: its condition (cond:accounts) says it alone
_in_flight = threading.Lock()
FORCED_WAIT_SECONDS = 300  # R2-N4: a forced check waits this long at most for an automatic one, then checks anyway


def _transient(exc: BaseException) -> bool:
    """A failure that may pass by itself: no answer, a lost connection, or the service's own 429 or 5xx."""
    if isinstance(exc, (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError)):
        return True
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return isinstance(exc, requests.HTTPError) and isinstance(status, int) and (status == 429 or status >= 500)


def _retry_after(response) -> dict[str, Any]:
    """A 429's Retry-After (seconds), for _ask: {"retry_after": seconds}, or {} when the answer is not a 429."""
    if getattr(response, "status_code", None) != 429:
        return {}
    try:
        value = float((getattr(response, "headers", None) or {}).get("Retry-After"))
    except (TypeError, ValueError):
        value = float(RETRY_AFTER_MAX + 1)   # a 429 without a usable wait: no immediate retry
    return {"retry_after": max(0.0, value)}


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
            out.update(transient=True, **_retry_after(getattr(e, "response", None)))
    except SHAPE_ERRORS as e:   # S1: a changed answer shape is a check that cannot complete: said at once
        out["error"] = f"unexpected answer: {type(e).__name__}"
    return out


def _meta() -> Dict[str, Any]:
    if not (is_configured(config.META_ACCESS_TOKEN) and is_configured(config.META_IG_ACCOUNT_ID)):
        return {"configured": False}
    try:
        r = requests.get(f"https://graph.facebook.com/{config.META_GRAPH_VERSION}/{config.META_IG_ACCOUNT_ID}",
                         params={"fields": "username"}, headers=bearer(config.META_ACCESS_TOKEN), timeout=30)
        status = getattr(r, "status_code", None)
        if isinstance(status, int) and (status == 429 or status >= 500):   # Meta's outage, no verdict on the token
            return {"configured": True, "valid": None, "error": f"HTTP {status}", "transient": True,
                    **_retry_after(r)}
        body = r.json()
        if r.ok and body.get("username"):
            return {"configured": True, "valid": True}
        return {"configured": True, "valid": False, "error": refusal(status, body.get("error"))}
    except (requests.RequestException, ValueError) as e:
        return {"configured": True, "valid": None, "error": type(e).__name__,
                **({"transient": True} if _transient(e) else {})}
    except SHAPE_ERRORS as e:   # S1: a changed answer shape is a check that cannot complete: said at once
        return {"configured": True, "valid": None, "error": f"unexpected answer: {type(e).__name__}"}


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
        if up.get("error") and not _waiting(result, "upload_post"):
            out.append(f"Upload-Post could not be checked ({up['error']}).")
        if "connected" in up and (not up.get("error") or up.get("transient")):   # read now, or carried (D2)
            missing = [p for p in NEEDED if p not in up.get("connected", [])]
            if missing:
                out.append(f"Upload-Post profile has no {' or '.join(missing)} account connected: connect it in the Upload-Post dashboard.")
            if up.get("reauth"):
                out.append(f"Upload-Post needs you to re-authenticate: {', '.join(up['reauth'])}.")
            if "facebook" in up.get("connected", []) and not up.get("facebook_page_configured"):
                out.append("UPLOAD_POST_FACEBOOK_PAGE_ID is not set (Facebook posts and analytics need the Page ID).")
    if meta.get("configured") and (meta.get("valid") is None or meta.get("transient")) and not _waiting(result, "meta"):
        out.append("Meta account verification is unknown; retry Check accounts before publishing.")
    if meta.get("configured") and meta.get("valid") is False:
        out.append("META_ACCESS_TOKEN is rejected by Meta: generate a new one (with instagram_manage_insights for audience data).")
    if not up.get("configured") and not (meta.get("configured") and config.META_DIRECT_FALLBACK):
        out.append("No publisher is configured; only dry runs are possible.")
    return out


def _ask(probe: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """One service's answer; a temporary error is asked again once, at once (a 429 after its Retry-After when that
    is at most RETRY_AFTER_MAX seconds, else not again now: the next check asks)."""
    answer = probe()
    if not answer.get("transient"):
        return answer
    wait = answer.get("retry_after")
    if wait is not None:
        if wait > RETRY_AFTER_MAX:
            return answer
        _sleep(wait)
    return probe()


FINDINGS = {"upload_post": ("connected", "reauth", "facebook_pages", "facebook_page_configured"), "meta": ("valid",)}


def _carried(name: str, answer: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    """D2: a service's temporary error keeps what its last reading found (an open re-auth, a rejected token): a
    timeout is not the event that answers a finding. Only a reading of the service itself replaces it: a partial
    read (the profile read, its Pages request timed out) keeps only the findings it lacks (R2-N1)."""
    if not answer.get("transient"):
        return answer
    before = prior.get(name) or {}
    kept = {k: before[k] for k in FINDINGS[name] if k in before and answer.get(k) is None}
    if name == "meta" and kept.get("valid") is not False:
        kept.pop("valid", None)   # only a rejected token is a finding to keep; "valid" stays unknown otherwise
    return {**answer, **kept}


def check(db, force: bool = False) -> Dict[str, Any]:
    prior = cached(db)
    if prior and not prior.get("stale") and not force:
        return prior
    now = datetime.now(timezone.utc).isoformat()
    result = {"configuration": configuration_fingerprint(), "schema_version": SCHEMA_VERSION, "checked_at": now,
              "upload_post": _ask(_upload_post), "meta": _ask(_meta)}
    same = bool(prior) and prior.get("configuration") == result["configuration"]
    if same:   # D2: a temporary error keeps the service's last findings
        result.update({name: _carried(name, result[name], prior) for name in FINDINGS})
    # a temporary error counts the checks in a row that met it (the same configuration's): the second is a problem
    before = (prior.get("transient") or {}) if same else {}
    result["transient"] = {name: int(before.get(name) or 0) + 1 for name in ("upload_post", "meta")
                           if result[name].get("transient")}
    # S1: when a check last reached every configured service; a result older than STALLED_HOURS from it is a problem
    result["reached_at"] = now if not result["transient"] else (
        (prior.get("reached_at") or prior.get("checked_at")) if same else now)
    result["problems"] = problems(result)
    db.set_setting(SETTING, json.dumps(result))
    if not result["problems"] and not result["transient"]:
        # P-03, D2: only a check that reached every service and found nothing answers the nightly check's own item
        from . import notifications
        notifications.resolve(db, EVENT_KEY)
    return result


def forced_check(db) -> dict[str, Any]:
    """A forced check (the start's, the 04:00 one), one at a time with the automatic re-check (N3): the two never
    read the same prior result at once, so a temporary error's count is never lost. It waits FORCED_WAIT_SECONDS at
    most (R2-N4: a server trickling bytes stretches a check past its 30 s read timeouts), then checks anyway. The
    operator's "Check again" tap calls check() directly: a tap never waits for the guard."""
    held = _in_flight.acquire(timeout=FORCED_WAIT_SECONDS)
    if not held:
        log.warning("The account check waited %d s for the automatic one; checking anyway.", FORCED_WAIT_SECONDS)
    try:
        return check(db, force=True)
    finally:
        if held:
            _in_flight.release()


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
        stalled = _stalled(result)
        if stalled:
            result["problems"].insert(0, stalled)
        return result
    except (ValueError, TypeError, KeyError, AttributeError):
        return {}


STALLED_HOURS = 2 * CHECK_HOURS   # S1: no check has reached the services this long: the automatic check is failing


def _stalled(result: dict[str, Any]) -> str:
    """S1: the problem when no check has reached every service for STALLED_HOURS (a check that raises every time
    writes nothing, and a temporary error keeps the last findings): "" while one has."""
    reached = result.get("reached_at") or result.get("checked_at")
    try:
        when = datetime.fromisoformat(str(reached))
    except (TypeError, ValueError):
        return ""
    if datetime.now(UTC) - when <= timedelta(hours=STALLED_HOURS):
        return ""
    try:
        from .local_time import show
        said = show(reached, "%d %b %H:%M %Z")
    except Exception:  # noqa: BLE001 - the time as stored still says when
        said = str(reached)
    return f"The account check has not completed since {said}: the automatic check is failing."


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
