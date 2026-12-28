"""
src/meta_token.py
=================
One Meta token for everything: META_ACCESS_TOKEN, the system user's. A Page's own calls need that Page's token, and it
is derived from the one token (`_derive`), so nothing else has to be made, kept or renewed.

What needs which token (developers.facebook.com, read 27 and 28 December 2026):
- a video's insights: "A Page access token requested by a person who is able to perform ANALYZE Tasks on a Page", with
  read_insights (graph-api/reference/video/video_insights);
- a video's cover: a Page (or app) access token, with pages_manage_engagement and pages_read_user_content
  (video/thumbnails);
- a video's captions: "User has manage access on page that owns the video"; no token type is named (video/captions), and
  the Page's own token is that Page;
- Instagram's own calls (graph.facebook.com/{ig-user-id}): the one token as it is;
- the Page's token itself: the Page's field access_token, "Only returned if the User making the request has a role
  (other than Live Contributor) on the Page" (graph-api/reference/page). Those pages say nothing of system users.

So what the one token can do is not believed but shown, and META_PAGE_ACCESS_TOKEN, the old app's, stays until then:
- each kind of Page call (KINDS) is made with the derived token; refused for want of a permission, it is made once more
  with the old one, and which of the two worked is kept for that kind (`with_page_token`, PROOF);
- `check` asks at every start, once a day and when the token or an id changed what the token may do: its scopes, the
  Pages and Instagram accounts it reaches, and the three tasks on them;
- Status says that META_PAGE_ACCESS_TOKEN can be emptied (`line`) only when nothing is missing and all three kinds have
  worked on the derived token. What becomes of the old app is in the owner's steps alone.

The derived token is kept in this process's memory alone: never written, logged or shown (`secrets` tells the maskers),
and of a refusal only the numbers are kept (src/token_mask.py). Whether the token is still the same one is told by a
keyed fingerprint. With a Page set, the one token itself never goes into a Page's call. The Page and the Instagram
account are settings (META_PAGE_ID, META_IG_ACCOUNT_ID): another channel is another id.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import secrets as random_bytes
import sqlite3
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
WITHIN = 20.0            # seconds one read may take in all, its tries and pauses included: a tap waits for it
TIMEOUT = (3.0, 6.0)     # to connect and to answer, for each try
PAUSES = (1.0, 3.0)      # before the second and the third try of a read that got no answer
ASK_AGAIN = 600.0        # a Page token that was refused is asked for again after this many seconds
SOON_AGAIN = 60.0        # ... and one that got no answer
INVALID = 190            # Graph's code for a token that is not valid (any more)
NOT_NOW = frozenset({1, 2, 4, 17, 32, 341, 613})     # Meta's fault or a limit: no answer about the token
PAGES = 5                # pages of a hundred Pages the check reads at most
SETTING = "meta_reach"   # what the last check found: never a token
PROOF = "meta_token_use"      # {"print", kind: {"source", "at", "asked"}, "revoked"}: what worked with which token
SALT = "installation_salt"    # random, made once: the fingerprint's key where no FACT_RECORD_KEY is set
DAILY = timedelta(hours=20)
KEY = "meta-token"       # the notice's
ONE, OLD, NONE = "one", "old", "none"
COVER, CAPTIONS, INSIGHTS = KINDS = ("cover", "captions", "insights")
KIND_WORDS = {COVER: "set a cover", CAPTIONS: "added captions", INSIGHTS: "read a Reel's figures"}
# What this pipeline does on a Page, by the Page tasks that allow it (their names under the new Pages experience too)
TASKS = {"content": ("CREATE_CONTENT", "PROFILE_PLUS_CREATE_CONTENT"),
         "community": ("MODERATE", "PROFILE_PLUS_MODERATE"),
         "insights": ("ANALYZE", "PROFILE_PLUS_ANALYZE")}
ALL = ("MANAGE", "PROFILE_PLUS_FULL_CONTROL", "PROFILE_PLUS_MANAGE")
PAGE_SCOPES = ("pages_show_list", "pages_read_engagement", "pages_read_user_content", "pages_manage_engagement",
               "read_insights")
IG_SCOPES = ("instagram_basic", "instagram_manage_insights")
# ... and only while META_DIRECT_FALLBACK is on. The token is made without Instagram's two: an older release then cannot
# post there a second time.
FALLBACK_SCOPES = ("pages_manage_posts", "instagram_content_publish", "instagram_manage_comments")

_lock = threading.RLock()
_db: Any = None                              # where what worked is kept (keep_in); None: in memory alone
_memory: dict[str, Any] = {}
_derived: dict[tuple[str, str], str] = {}    # {(the one token, Page id): the Page's token}
_retired: list[str] = []     # derived before and replaced: still masked, for a late answer may name one
_failed: dict[tuple[str, str], tuple[float, Exception]] = {}   # {the same: (until when, why)}
_used: dict[str, str] = {}                   # {kind: whose token its last call worked with}
_sleep, _clock = time.sleep, time.monotonic


class Refused(RuntimeError):
    """A refusal of Meta's, by its numbers (src/token_mask.py)."""

    def __init__(self, status: int, error: Any) -> None:
        super().__init__(refusal(status, error))
        found = error if isinstance(error, dict) else {}
        self.status, self.code, self.subcode = status, number(found.get("code")), number(found.get("error_subcode"))


class NoAnswer(RuntimeError):
    """No answer from Meta (the network, a timeout, a limit, its own fault): nothing is known."""


def _once(path: str, token: str, params: dict[str, Any], left: float) -> dict[str, Any]:
    wait = (min(TIMEOUT[0], left / 3), min(TIMEOUT[1], left * 2 / 3))
    try:
        r = requests.get(f"{GRAPH}/{config.META_GRAPH_VERSION}/{path}", params=params,
                         headers={"Authorization": f"Bearer {token}"}, timeout=wait)
        body = r.json()
    except (requests.RequestException, ValueError) as e:
        raise NoAnswer(type(e).__name__) from None
    error = body.get("error") if isinstance(body, dict) else None
    code = number(error.get("code")) if isinstance(error, dict) else None
    if r.status_code == 429 or r.status_code >= 500 or not isinstance(body, dict) or code in NOT_NOW:
        raise NoAnswer(refusal(r.status_code, error))
    if r.status_code >= 400 or error:
        raise Refused(r.status_code, error)
    return body


def _ask(path: str, token: str, params: dict[str, Any]) -> dict[str, Any]:
    """One read, tried again shortly when no answer came, within WITHIN seconds in all. The token goes in a header, so
    it stands in no address a library may log."""
    end = _clock() + WITHIN
    for pause in (*PAUSES, None):
        try:
            return _once(path, token, params, end - _clock())
        except NoAnswer:
            if pause is None or end - _clock() < pause + 3:      # too little is left for another try
                raise
            _sleep(pause)
    raise NoAnswer("no try was made")


def _one() -> str:
    token = str(config.META_ACCESS_TOKEN or "").strip()
    return token if is_configured(token) else ""


def _old() -> str:
    old = str(config.META_PAGE_ACCESS_TOKEN or "").strip()
    return old if is_configured(old) else ""


def _page() -> str:
    page = str(config.META_PAGE_ID or "").strip()
    return page if is_configured(page) else ""


def _derive(renew: str = "") -> str:
    """The Page's token from the one token, "" when none can be had (`_failed` keeps why). `renew`: the one Meta
    refused; asked for anew unless another caller renewed it meanwhile."""
    pair = _one(), _page()
    if not all(pair):
        return ""
    with _lock:
        held = _derived.get(pair, "")
        if held and held != renew:
            return held
        failed = _failed.get(pair)
        if failed and time.monotonic() < failed[0] and not (renew and held):
            return ""
        if gone := _derived.pop(pair, None):
            _retired.append(gone)
        why: Exception
        try:
            token = str(_ask(pair[1], pair[0], {"fields": "access_token"}).get("access_token") or "")
            why = Refused(200, {"code": 10})      # an answer without the field: no role on that Page
        except (Refused, NoAnswer) as e:
            token, why = "", e
        if token:
            _derived[pair] = token
            _failed.pop(pair, None)
            log.info("The Page's token comes from the one Meta token.")
        else:
            _failed[pair] = (time.monotonic() + (SOON_AGAIN if isinstance(why, NoAnswer) else ASK_AGAIN), why)
            log.warning("No Page token could be had from the one Meta token (%s).", why)
            if getattr(why, "code", None) == INVALID:
                _revoked()
        return token


def page_token() -> str:
    """The token for a Page's own calls: derived from the one token, else the old app's, else "". Without a Page id the
    one token itself (it may be a Page's own, as a hand-made one can be)."""
    return _derive() or _old() or ("" if _page() else _one())


def available() -> bool:
    """Whether a Page call can be tried at all; nothing is asked."""
    return bool(_one() or _old())


# ------------------------------------------------------------------ what worked with which token
def keep_in(db: Any) -> None:
    """Where what worked is kept from now on (the coordinator's database)."""
    global _db
    _db = db


def fingerprint(db: Any = None) -> str:
    """Whether the token and the ids are still the same ones, in a form that tells nothing of them: an HMAC under
    FACT_RECORD_KEY, else under this installation's own random salt."""
    from .record_signing import _key
    key, db = _key(), db or _db
    if not key and db is not None:
        salt = db.get_setting(SALT)
        if not salt:
            salt = random_bytes.token_hex(32)
            db.set_setting(SALT, salt)
        key = salt.encode()
    said = json.dumps([_one(), _page(), str(config.META_IG_ACCOUNT_ID or ""),
                       bool(config.META_DIRECT_FALLBACK)]).encode()
    return hmac.new(key or b"this process alone", said, hashlib.sha256).hexdigest()[:32]


def _proof() -> dict[str, Any]:
    """What worked, of this token and these ids; {} when they changed since. A database that cannot be read now never
    costs a call: what this process knows itself then counts."""
    try:
        kept = _memory if _db is None else json.loads(_db.get_setting(PROOF) or "{}")
        return kept if isinstance(kept, dict) and kept.get("print") == fingerprint() else {}
    except (sqlite3.Error, ValueError):
        return _memory


def _keep(change: dict[str, Any]) -> None:
    global _memory
    with _lock:
        try:
            _memory = {**_proof(), "print": fingerprint(), **change}
            if _db is not None:
                _db.set_setting(PROOF, json.dumps(_memory))
        except sqlite3.Error as e:      # the call it is about was made: the next one writes it down
            log.warning("Which Meta token was used could not be kept: %s", e)


def _worked(kind: str, source: str, asked: bool) -> None:
    """`asked`: whether the derived token was asked too: it is again a day after it was refused, for a permission can
    be given without a new token."""
    _used[kind] = source
    before, now = _proof().get(kind) or {}, datetime.now(UTC).isoformat()
    if before.get("source") == source and not asked:
        return
    _keep({kind: {"source": source, "at": now, "asked": now if asked else before.get("asked")},
           **({"revoked": ""} if source == ONE else {})})


def _revoked() -> None:
    """Meta takes the one token no more: nothing of it is shown as working until it does again."""
    _keep({"revoked": datetime.now(UTC).isoformat()})


def used(kind: str) -> str:
    """Whose token the last call of this kind worked with, for its receipt."""
    return _used.get(kind, NONE)


def _order(kind: str) -> tuple[str, ...]:
    known = _proof().get(kind) or {}
    try:
        lately = datetime.now(UTC) - datetime.fromisoformat(known["asked"]) < DAILY
    except (KeyError, TypeError, ValueError):
        lately = False
    return (OLD, ONE) if known.get("source") == OLD and lately and _old() else (ONE, OLD)


def _permission(e: Exception) -> bool:
    """A refusal of this token, not of the call: it has no permission, or does not see the video (100, subcode 33)."""
    code, sub = number(getattr(e, "code", None)), number(getattr(e, "subcode", None))
    return code in (10, 283, INVALID) or (code is not None and 200 <= code < 300) or (code == 100 and sub == 33)


def with_page_token(call: Callable[[str], T], kind: str = INSIGHTS) -> T:
    """`call` with the Page's token: the derived one, once more with a new one when Meta says that it is not valid, and
    once with the old app's when it is refused for want of a permission (nothing was done then)."""
    first: Exception | None = None
    for source in _order(kind):
        token = (_derive() or ("" if _page() else _one())) if source == ONE else _old()
        if not token:
            continue
        try:
            try:
                result = call(token)
            except Exception as e:
                again = _derive(token) if source == ONE and number(getattr(e, "code", None)) == INVALID else ""
                if not again or again == token:
                    raise
                result = call(again)
        except Exception as e:
            if not _permission(e):
                raise
            first = first or e
            continue
        _worked(kind, source, asked=source == ONE or first is not None)
        return result
    if first:
        raise first
    raise _failed.get((_one(), _page()), (0.0, NoAnswer("no Meta token is set for this Page")))[1]


def secrets() -> list[str]:
    """The derived tokens, for whatever keeps secrets out of logs, messages and the database."""
    return [t for t in (*list(_derived.values()), *_retired) if t]   # no lock: a log line never waits for Meta


def forget() -> None:
    """Everything held in memory goes (tests)."""
    global _db, _memory
    with _lock:
        _derived.clear()
        _retired.clear()
        _failed.clear()
        _used.clear()
        _db, _memory = None, {}


# ------------------------------------------------------------------ the check
def reach() -> list[dict[str, Any]]:
    """Every Page the one token reaches: {"id", "name", "tasks": the three of TASKS it may do, "instagram": {"id",
    "name"} or None}. No token is asked for or kept."""
    out, after = [], ""
    for _ in range(PAGES):
        body = _ask("me/accounts", _one(), {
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


def granted() -> dict[str, list[str]] | None:
    """{scope: the ids it is given for ([]: all)} of the one token (debug_token: scopes, granular_scopes), else from
    me/permissions; None when Meta will not say. Raises Refused for a token that is not valid."""
    try:
        data = _ask("debug_token", _one(), {"input_token": _one()}).get("data")
        if isinstance(data, dict) and data.get("is_valid") is False:
            raise Refused(400, {"code": INVALID})
        if isinstance(data, dict) and isinstance(data.get("scopes"), list):
            only = {str(g.get("scope")): [str(i) for i in g.get("target_ids") or []]
                    for g in data.get("granular_scopes") or [] if isinstance(g, dict)}
            return {str(s): only.get(str(s), []) for s in [*data["scopes"], *only]}
    except Refused as e:
        if e.code == INVALID:
            raise
    try:
        rows = _ask("me/permissions", _one(), {}).get("data")
    except Refused as e:
        if e.code == INVALID:
            raise
        return None
    if not isinstance(rows, list):
        return None
    return {str(r.get("permission")): [] for r in rows if isinstance(r, dict) and r.get("status") == "granted"}


def _instagram_answers(ig: str) -> bool:
    """Whether the one token reads that account itself, where no Page it reaches names it."""
    try:
        return bool(_ask(ig, _one(), {"fields": "id"}).get("id"))
    except Refused:
        return False


def missing(pages: list[dict[str, Any]], scopes: dict[str, list[str]] | None) -> list[str]:
    """What the configured channel lacks, in fixed codes (WORDS says them); [] when nothing does."""
    wanted, ig = _page(), str(config.META_IG_ACCOUNT_ID or "").strip()
    ig = ig if is_configured(ig) else ""
    other = str(config.UPLOAD_POST_FACEBOOK_PAGE_ID or "").strip()
    out = ["page-ids"] if wanted and is_configured(other) and other != wanted else []
    page = next((p for p in pages if p["id"] == wanted), None)
    if wanted and page is None:
        out.append("page")
    elif page and (lacks := [name for name in TASKS if name not in page["tasks"]]):
        out.append("tasks:" + ",".join(lacks))
    if ig and page and page["instagram"] and page["instagram"]["id"] != ig:
        out.append("ig-link")
    elif ig and not (page and page["instagram"]) and not _instagram_answers(ig):
        out.append("ig")
    if scopes is not None:
        needed = [*(PAGE_SCOPES if wanted else ()), *(IG_SCOPES if ig else ()),
                  *(s for s in (FALLBACK_SCOPES if config.META_DIRECT_FALLBACK else ())
                    if (wanted if s.startswith("pages_") else ig))]
        out += [f"scope:{s}" for s in needed if s not in scopes or scopes[s] and not {wanted, ig} & set(scopes[s])]
    return out


WORDS = {"page-ids": "META_PAGE_ID and UPLOAD_POST_FACEBOOK_PAGE_ID name two different Pages",
         "page": "it does not reach the channel's Facebook Page",
         "ig": "it does not reach the channel's Instagram account",
         "ig-link": "META_IG_ACCOUNT_ID is not the Instagram account that is linked to the channel's Page",
         "refused": "Meta does not accept it (any more)"}


def words(codes: list[str]) -> list[str]:
    """Those codes in plain words, the scopes in one."""
    out = [WORDS[c] for c in codes if c in WORDS]
    out += [f"it may not do this on the channel's Facebook Page: {c[6:].replace(',', ', ')}" for c in codes
            if c.startswith("tasks:")]
    if scopes := [c[6:] for c in codes if c.startswith("scope:")]:
        out.append(f"it was made without {', '.join(scopes)}")
    return out


def _covered(code: str) -> bool:
    """What the old app's token does meanwhile: a Page's calls. That is work ahead, no fault (Status says it)."""
    return bool(_old()) and (code == "page" or code.startswith("tasks:") or code.removeprefix("scope:") in PAGE_SCOPES)


def _stored(db: Any) -> dict[str, Any]:
    try:
        got = json.loads(db.get_setting(SETTING) or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def check(db: Any, tell: Callable[..., Any], now: datetime | None = None, start: bool = False) -> dict[str, Any] | None:
    """What the one token may do and reaches, kept for Status, and one notice while the configured channel lacks
    something nothing else makes up for. At every start of the bot (`start`), at once when the token or an id changed,
    else once a day. None when nothing was asked, or when Meta gave no answer (nothing is said then, and what was known
    stays). It changes no posting. Never raises."""
    now = now or datetime.now(UTC)
    if not _one():
        return None
    try:
        keep_in(db)
        before, of = _stored(db), fingerprint(db)
        same = before.get("print") == of
        if not start and same and before.get("at") and now - datetime.fromisoformat(before["at"]) < DAILY:
            return None
        pages, scopes = [], None
        try:
            scopes, pages = granted(), reach()
            lacks = missing(pages, scopes)
        except Refused as e:
            if e.code != INVALID:
                raise NoAnswer(str(e)) from None      # it will not say: that is no finding
            lacks = ["refused"]
            _revoked()
        else:
            if _proof().get("revoked"):
                _keep({"revoked": ""})
        found = {"at": now.isoformat(), "print": of, "pages": pages, "missing": lacks,
                 "scopes": None if scopes is None else sorted(scopes), "said": before.get("said") if same else None}
        from . import notifications
        alarm = sorted(c for c in lacks if not _covered(c))
        if not alarm:
            notifications.resolve(db, KEY)
            found["said"] = None
        elif alarm != found["said"]:      # else said before, and you may have put it aside
            sent = notifications.say(tell, "🔴 <b>The Meta token lacks something</b>\n\n" + "\n".join(
                f"• {html.escape(x[:1].upper() + x[1:])}" for x in words(alarm))
                + "\n\ndocs/deployment.md, “One Meta token”, has the steps. Posting goes on through Upload-Post.",
                group="needs", section="needs", key=KEY, replace=True, matter="\n".join(alarm))
            if sent is not False:
                found["said"] = alarm
        db.set_setting(SETTING, json.dumps(found))
        return found
    except NoAnswer as e:
        log.info("The check of the Meta token got no answer (%s); it is asked again later.", e)
    except Exception:  # noqa: BLE001 - a check never stops the scheduler it runs in
        log.exception("The check of the Meta token failed.")
    return None


KEEP = " Leave META_PAGE_ACCESS_TOKEN as it is for now."


def _state(db: Any) -> tuple[str, str]:
    """(⚠️, ⏳, ▫️ or ✅; what it says) of the token as it stands."""
    found, old = _stored(db), bool(_old())
    if not found or found.get("print") != fingerprint(db):
        return "⏳", "Meta token: not checked yet"
    try:
        use = json.loads(db.get_setting(PROOF) or "{}")
    except ValueError:
        use = {}
    use = use if use.get("print") == found["print"] else {}
    lacks, keep = found.get("missing") or [], KEEP if old else ""
    if "refused" in lacks or use.get("revoked"):
        return "⚠️", f"Meta token: Meta does not accept it any more.{keep}"
    if lacks:
        return "⚠️", f"Meta token: {'; '.join(words(lacks))}.{keep}"
    if theirs := [KIND_WORDS[k] for k in KINDS if (use.get(k) or {}).get("source") == OLD]:
        return "⚠️", f"Meta token: only META_PAGE_ACCESS_TOKEN {', '.join(theirs)}.{KEEP}"
    if found.get("scopes") is None:
        return "▫️", f"Meta token: in use; Meta does not say what it may do.{keep}"
    if waits := [KIND_WORDS[k] for k in KINDS if (use.get(k) or {}).get("source") != ONE]:
        return "▫️", f"Meta token: in use. It has not {', '.join(waits)} yet.{keep}"
    spare = " META_PAGE_ACCESS_TOKEN can be emptied." if old else ""      # what follows is the owner's: the steps
    return "✅", f"Meta: one token for everything.{spare}"


def line(db: Any) -> str:
    """Status's line (HTML): what the one token does, and whether the old one is still needed. It always stands there,
    and always says "Meta token:" or "Meta: one token": by it the owner knows that this release may be given the token
    (docs/deployment.md, "One Meta token")."""
    if not _one():
        return "▫️ Meta token: none set yet" + (
            "; META_PAGE_ACCESS_TOKEN does Facebook's covers, captions and figures" if _old() else "")
    icon, said = _state(db)
    return f"{icon} {html.escape(said, quote=False)}"


def old_idle(db: Any = None) -> bool:
    """Whether nothing needs the old app's token any more: `line` says then that its setting can be emptied."""
    db = db or _db
    return bool(db is not None and _one() and _old() and _state(db)[0] == "✅")
