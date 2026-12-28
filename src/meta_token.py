"""
src/meta_token.py
=================
One Meta token for everything: META_ACCESS_TOKEN, the system user's. A Page's own calls need that Page's token, and it
is derived from the one token (`page_token`), so nothing else has to be made, kept or renewed.

What needs which token (developers.facebook.com, read 27 December 2026):
- a video's insights: "A Page access token requested by a person who is able to perform ANALYZE Tasks on a Page", with
  read_insights (graph-api/reference/video/video_insights);
- a video's cover: a Page (or app) access token, with pages_manage_engagement (video/thumbnails);
- a video's captions: "User has manage access on page that owns the video"; no token type is named (video/captions), and
  the Page's own token is that Page;
- Instagram's own calls (graph.facebook.com/{ig-user-id}): the one token as it is;
- the Page's token itself: the Page's field access_token, "Only returned if the User making the request has a role
  (other than Live Contributor) on the Page" (graph-api/reference/page).

The derived token is kept in this process's memory alone: never written, logged or shown (`secrets` tells the maskers).
Refused as invalid (code 190), it is derived once more. META_PAGE_ACCESS_TOKEN, the old app's, is used only while no
Page token can be derived. `check` asks once a day what the one token reaches; `line` says on Status which token is in
use. The Page and the Instagram account are settings (META_PAGE_ID, META_IG_ACCOUNT_ID): another channel is another id.
"""
from __future__ import annotations

import html
import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

import requests

from . import config
from .config import is_configured
from .token_mask import number, refusal

log = logging.getLogger(__name__)

T = TypeVar("T")
GRAPH = "https://graph.facebook.com"
TIMEOUT = 30
ASK_AGAIN = 600.0        # a Page token that could not be derived is asked for again after this many seconds
INVALID = "190"          # Graph's code for a token that is not valid (any more)
PAGES = 5                # pages of a hundred Pages the daily check reads at most
SETTING = "meta_reach"   # {"at", "pages": [{"id", "name", "tasks", "instagram"}], "source", "missing"}: never a token
DAILY = timedelta(hours=20)
KEY = "meta-token"       # the notice's
ONE, OLD, NONE = "one", "old", "none"
# What this pipeline does on a Page, by the Page tasks that allow it (their names under the new Pages experience too)
TASKS = {"content": ("CREATE_CONTENT", "PROFILE_PLUS_CREATE_CONTENT"),
         "community": ("MODERATE", "PROFILE_PLUS_MODERATE"),
         "insights": ("ANALYZE", "PROFILE_PLUS_ANALYZE")}
ALL = ("MANAGE", "PROFILE_PLUS_FULL_CONTROL", "PROFILE_PLUS_MANAGE")

_lock = threading.RLock()
_derived: dict[tuple[str, str], str] = {}    # {(the one token, Page id): the Page's token}
_retired: list[str] = []     # derived before and replaced: still masked, for a late answer may name one
_failed: dict[tuple[str, str], tuple[float, str]] = {}   # {the same: (when, why)}


class Refused(RuntimeError):
    """A refusal of Meta's, by its numbers (src/token_mask.py)."""

    def __init__(self, status: int, error: Any) -> None:
        super().__init__(refusal(status, error))
        found = error if isinstance(error, dict) else {}
        self.status, self.code, self.subcode = status, number(found.get("code")), number(found.get("error_subcode"))


class NoAnswer(RuntimeError):
    """No answer from Meta (the network, a timeout, its own fault): nothing is known."""


def _ask(path: str, token: str, params: dict[str, Any]) -> dict[str, Any]:
    """One read. The token goes in a header, so it stands in no address a library may log."""
    try:
        r = requests.get(f"{GRAPH}/{config.META_GRAPH_VERSION}/{path}", params=params,
                         headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        body = r.json()
    except (requests.RequestException, ValueError) as e:
        raise NoAnswer(type(e).__name__) from None
    error = body.get("error") if isinstance(body, dict) else None
    if r.status_code == 429 or r.status_code >= 500 or not isinstance(body, dict):
        raise NoAnswer(f"HTTP {r.status_code}")
    if r.status_code >= 400 or error:
        raise Refused(r.status_code, error)
    return body


def _pair() -> tuple[str, str] | None:
    token, page = str(config.META_ACCESS_TOKEN or "").strip(), str(config.META_PAGE_ID or "").strip()
    return (token, page) if is_configured(token) and is_configured(page) else None


def _derive(renew: str = "") -> str:
    """The Page's token from the one token, "" when none can be had. `renew`: the one Meta refused; asked for anew
    unless another caller renewed it meanwhile."""
    pair = _pair()
    if pair is None:
        return ""
    with _lock:
        held = _derived.get(pair, "")
        if held and held != renew:
            return held
        failed = _failed.get(pair)
        if failed and time.monotonic() - failed[0] < ASK_AGAIN and not (renew and held):
            return ""
        if gone := _derived.pop(pair, None):
            _retired.append(gone)
        try:
            token = str(_ask(pair[1], pair[0], {"fields": "access_token"}).get("access_token") or "")
            why = "" if token else "Meta names no token for this Page: the system user has no role on it"
        except (Refused, NoAnswer) as e:
            token, why = "", str(e)
        if token:
            _derived[pair] = token
            _failed.pop(pair, None)
            log.info("The Page's token comes from the one Meta token.")
        else:
            _failed[pair] = (time.monotonic(), why)
            log.warning("No Page token could be had from the one Meta token (%s).", why)
        return token


def _old() -> str:
    old = str(config.META_PAGE_ACCESS_TOKEN or "").strip()
    return old if is_configured(old) else ""


def page_token(renew: str = "") -> str:
    """The token for the Page's own calls: derived from the one token, else the old app's, else the one token itself (it
    may be a Page's own, as a hand-made one can be), else ""."""
    return _derive(renew) or _old() or (str(config.META_ACCESS_TOKEN or "").strip()
                                        if is_configured(config.META_ACCESS_TOKEN) else "")


def available() -> bool:
    """Whether a Page call can be tried at all; nothing is asked."""
    return is_configured(config.META_ACCESS_TOKEN) or bool(_old())


def source() -> str:
    """Whose token the Page's calls use now: ONE, OLD (META_PAGE_ACCESS_TOKEN) or NONE."""
    return ONE if _derive() else OLD if _old() else NONE


def with_page_token(call: Callable[[str], T]) -> T:
    """`call` with the Page's token; once more with a new one when Meta says that it is not valid (an error whose `code`
    is 190)."""
    token = page_token()
    try:
        return call(token)
    except Exception as e:
        if str(getattr(e, "code", "")) != INVALID:
            raise
        again = page_token(renew=token)
        if not again or again == token:
            raise
        return call(again)


def secrets() -> list[str]:
    """The derived tokens, for whatever keeps secrets out of logs, messages and the database."""
    return [t for t in (*list(_derived.values()), *_retired) if t]   # no lock: a log line never waits for Meta's answer


def forget() -> None:
    """Everything held in memory goes (tests)."""
    with _lock:
        _derived.clear()
        _retired.clear()
        _failed.clear()


# ------------------------------------------------------------------ the daily check
def reach() -> list[dict[str, Any]]:
    """Every Page the one token reaches: {"id", "name", "tasks": the three of TASKS it may do, "instagram": {"id",
    "name"} or None}. No token is asked for or kept."""
    out, after = [], ""
    for _ in range(PAGES):
        body = _ask("me/accounts", str(config.META_ACCESS_TOKEN).strip(), {
            "fields": "id,name,tasks,instagram_business_account{id,username}", "limit": 100,
            **({"after": after} if after else {})})
        for page in body.get("data") or []:
            held = {str(t) for t in page.get("tasks") or []}
            ig = page.get("instagram_business_account") or {}
            out.append({"id": str(page.get("id") or ""), "name": str(page.get("name") or "")[:80],
                        "tasks": [name for name, tasks in TASKS.items() if held & {*tasks, *ALL}],
                        "instagram": {"id": str(ig["id"]), "name": str(ig.get("username") or "")[:60]}
                        if ig.get("id") else None})
        paging = body.get("paging") or {}
        after = str((paging.get("cursors") or {}).get("after") or "") if paging.get("next") else ""
        if not after:
            break
    return out


def missing(pages: list[dict[str, Any]]) -> list[str]:
    """What the configured channel lacks, in plain words; [] when nothing does."""
    wanted, ig = str(config.META_PAGE_ID or "").strip(), str(config.META_IG_ACCOUNT_ID or "").strip()
    out = []
    if is_configured(wanted):
        page = next((p for p in pages if p["id"] == wanted), None)
        if page is None:
            out.append("it does not reach the channel's Facebook Page")
        elif lacks := [name for name in TASKS if name not in page["tasks"]]:
            out.append(f"it may not do this on the channel's Facebook Page: {', '.join(lacks)}")
    if is_configured(ig) and ig not in [p["instagram"]["id"] for p in pages if p["instagram"]]:
        out.append("it does not reach the channel's Instagram account")
    return out


def _stored(db: Any) -> dict[str, Any]:
    try:
        got = json.loads(db.get_setting(SETTING) or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def check(db: Any, tell: Callable[..., Any], now: datetime | None = None) -> dict[str, Any] | None:
    """Once a day, also across restarts: what the one token reaches, kept for Status, and one notice while the
    configured channel lacks something. None when nothing was asked, or when Meta gave no answer (nothing is said then,
    and what was known stays). Never raises."""
    now = now or datetime.now(UTC)
    if not is_configured(config.META_ACCESS_TOKEN):
        return None
    try:
        before = _stored(db)
        at = before.get("at")
        same = before.get("page_id") == config.META_PAGE_ID and before.get("ig_id") == config.META_IG_ACCOUNT_ID
        if at and same and now - datetime.fromisoformat(at) < DAILY:
            return None
        try:
            pages, lacks = reach(), []
        except Refused as e:
            pages, lacks = [], [f"Meta refuses it ({e})"]
        found = {"at": now.isoformat(), "page_id": config.META_PAGE_ID, "ig_id": config.META_IG_ACCOUNT_ID,
                 "pages": pages, "missing": lacks or missing(pages), "source": source()}
        from . import notifications
        said = before.get("said") if same else None
        if not found["missing"]:
            notifications.resolve(db, KEY)
        elif found["missing"] == said:      # said before, and you may have put it aside
            found["said"] = said
        else:
            sent = notifications.say(tell, "🔴 <b>The Meta token lacks something</b>\n\n" + "\n".join(
                f"• {html.escape(x)}" for x in found["missing"])
                + "\n\nIn Meta Business settings, give the system user this Page and its Instagram account with "
                  "content, community and insights. Posting goes on through Upload-Post.",
                group="needs", section="needs", key=KEY, replace=True, matter="\n".join(found["missing"]))
            if sent is not False:
                found["said"] = found["missing"]
        db.set_setting(SETTING, json.dumps(found))
        return found
    except NoAnswer as e:
        log.info("The daily check of the Meta token got no answer (%s); it is asked again tomorrow.", e)
    except Exception:  # noqa: BLE001 - a check never stops the scheduler it runs in
        log.exception("The daily check of the Meta token failed.")
    return None


def line(db: Any) -> str:
    """Status's line: which token the Page's calls use, and so whether the old app can go. "" while no Meta token is
    set."""
    found = _stored(db)
    if not is_configured(config.META_ACCESS_TOKEN):
        return "• Facebook covers, captions and figures: the old app's token (META_PAGE_ACCESS_TOKEN)" if _old() else ""
    if not found:
        return "⏳ Meta token: not checked yet"
    if found.get("source") == ONE:
        spare = " The old app is not used any more and can be deleted." if _old() else ""
        return f"✅ Meta: one token for everything.{spare}"
    if found.get("source") == OLD:
        return ("⚠️ Meta: Facebook covers, captions and figures still use the old app's token: the new one gives none "
                "for this Page. Keep the old app for now.")
    return "⚠️ Meta: no token for the Facebook Page, so its covers, captions and figures wait"
