"""
src/commons.py
==============
Wikimedia Commons search and download with licence, relevance and resolution filters.
Shared by scripts/fetch_commons_images.py (topic image sets) and src/beat_images.py
(per-beat images during a run).
"""

import html
import io
import logging
import math
import re
import threading
import time
from pathlib import Path
from typing import Iterator, List, Optional
from urllib.parse import quote, unquote, urlparse

import requests
from PIL import Image, ImageOps

from . import sentence_ends
from . import config  # every setting is read once, in config (COMMONS_CONTACT came out empty when read here first)
from .credits import license_allowed, names_any, normalize, sanitise_credit_text

log = logging.getLogger(__name__)

API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia's User-Agent policy: name the bot (with "bot" in it), give contact details and the
# library, or requests may be blocked without notice. Set COMMONS_CONTACT (a URL or email).
_CONTACT = config.COMMONS_CONTACT
HEADERS = {"User-Agent": "RelicAndRiddleBot/1.0 (" + (f"{_CONTACT}; " if _CONTACT else "")
           + f"licensed image sourcing for history documentaries) python-requests/{requests.__version__}"}
# Every other service gets the client's name and purpose only: the contact goes only where a policy asks for it
# (Wikimedia's), never to a service that does not need it (operator, 2026-12-04).
PLAIN_HEADERS = {"User-Agent": "RelicAndRiddleBot/1.0 (licensed image sourcing for history documentaries) "
                 f"python-requests/{requests.__version__}"}
WIKIMEDIA_HOSTS = ("wikimedia.org", "wikipedia.org", "wikidata.org", "wikisource.org", "wikivoyage.org")


def headers_for(url: str) -> dict:
    """The User-Agent for a request to `url`: HEADERS (with the contact) for a Wikimedia host, else PLAIN_HEADERS."""
    host = (urlparse(str(url or "")).hostname or "").lower()
    return dict(HEADERS if is_wikimedia(host) else PLAIN_HEADERS)
# API etiquette for non-interactive tasks: pause while the database servers lag (seconds).
MAXLAG = 5
MIN_PIXELS = 1_500_000
MIN_HEIGHT = 1000
MIN_VERTICAL_CROP = 1080
NATIVE_VERTICAL_CROP = 1350


def vertical_crop_width(width: int, height: int) -> int:
    """Usable source pixels across a 9:16 crop, before any upscaling."""
    return max(0, int(min(width, height * 9 / 16)))


def crop_rank(cand: dict) -> float:
    w, h = cand.get("width", 0), cand.get("height", 0)
    aspect = w / h if h else 0
    bonus = 1.10 if any(abs(aspect - ratio) <= 0.03 for ratio in (3 / 4, 4 / 5, 1)) else 1.0
    return vertical_crop_width(w, h) * bonus


WIKIDATA_API = "https://www.wikidata.org/w/api.php"
# A maxlag refusal of this type measures only the Wikidata Query Service updater (Wikidata adds it to maxlag), which
# does not protect the database a read uses: on 2026-12-07 it stood at ~1250 s and refused every read (source health
# audit). Such a read is asked once more without maxlag; any other lag is waited out as before.
QUERYSERVICE_LAG = "wikibase-queryservice"
_refusals_logged: set = set()   # (host, lag type) told in this run; begin_run() starts a new run


def begin_run() -> None:
    """A new run (a pool fetch, which the daemon's Telegram "Fetch photos" makes in its own process): its first
    refusal of each kind is logged again, so a long-lived process never goes silent after its first one."""
    _refusals_logged.clear()


def wikimedia_api(url: str) -> bool:
    """A MediaWiki action API on a Wikimedia host (Commons, Wikidata, Wikipedia...): maxlag goes on every call."""
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower()
    return parsed.path == "/w/api.php" and any(host == h or host.endswith("." + h) for h in WIKIMEDIA_HOSTS)


def maxlag_error(resp: requests.Response) -> dict | None:
    """The error object of a 'maxlag' refusal (HTTP 200 with an error body asking the client to wait), else None."""
    if "json" not in resp.headers.get("Content-Type", ""):
        return None
    try:
        error = resp.json().get("error")
    except (ValueError, AttributeError):
        return None
    return error if isinstance(error, dict) and error.get("code") == "maxlag" else None


SEARCH_BUSY_REST = 600   # a search that stayed too busy is left alone this long: a run has some forty searches to make
_search_rests_until: dict[str, float] = {}   # per-host local fallback, in addition to the shared pause


SEARCH_RESTS_LINE = "Commons search too busy, seconds to rest: "   # the fetch script's word to the process it serves


def search_rest_seconds(host: str = "commons.wikimedia.org") -> int:
    """How much longer this host rests, including a pause reported by another worker."""
    from . import commons_pause
    shared = commons_pause.remaining() if host == commons_pause.HOST else 0
    return max(shared, math.ceil(_search_rests_until.get(host, 0) - time.monotonic()))


def rest_search(seconds: float, host: str = "commons.wikimedia.org") -> None:
    """Leave the search of `host` alone for `seconds` (another process of this host met it too busy)."""
    _search_rests_until[host] = max(_search_rests_until.get(host, 0), time.monotonic() + seconds)


def _searches(params: dict | None) -> bool:
    return bool(params) and (params.get("generator") == "search" or params.get("list") == "search")


def busy_error(resp: requests.Response) -> dict | None:
    """The error object of an answer "too busy, try again later" (HTTP 200: Commons' search on 25 December 2026,
    'cirrussearch-too-busy-error'), else None. Read as an answer, it said that no picture exists."""
    if "json" not in resp.headers.get("Content-Type", ""):
        return None
    try:
        data = resp.json()
        errors = data.get("errors")
        candidates = [data.get("error"), *(errors if isinstance(errors, list) else [])]
    except (ValueError, AttributeError):
        return None
    return next((e for e in candidates if isinstance(e, dict) and "too-busy" in str(e.get("code"))), None)


def _log_refusal(url: str, error: dict) -> None:
    """One INFO line per host and lag type per run: a refusal is never silent, and never floods the log."""
    key = (urlparse(url).hostname or "", str(error.get("type") or ""))
    if key in _refusals_logged:
        return
    _refusals_logged.add(key)
    log.info("%s refused a read for server lag (maxlag type %s, lag %s s)%s", key[0], key[1] or "unknown",
             error.get("lag", "?"), "; asking once without maxlag" if key[1] == QUERYSERVICE_LAG else "")


class ServerLag(requests.RequestException):
    """A Wikimedia server asked automated clients to wait (maxlag) for longer than the caller could."""


class RateLimited(requests.HTTPError):
    """A host answered 429 and its Retry-After was not waited out: nothing more is asked of it until its hold ends."""


# rc88: after a 429 that was not waited out, a host is asked nothing more for at least this long (or its Retry-After):
# the Wikimedia rule is to stop on a 429, never to go round it with the next file of the same search.
RATE_LIMIT_HOLD = 600
# rc89: and for at most this long. Wikimedia asks clients to honour Retry-After and names no maximum, so any wait it can
# mean is kept whole; only a faulty header is cut, which would otherwise stop photo searches for days, across restarts.
RATE_LIMIT_HOLD_MAX = 86400   # 24 h


def hold_seconds(retry_after, host: str) -> int:
    """How long a host that answered 429 is asked nothing: its Retry-After (a number of seconds; anything else is no
    wait it named), never under RATE_LIMIT_HOLD nor over RATE_LIMIT_HOLD_MAX. A longer one is logged."""
    text = str(retry_after or "").strip()
    asked = int(text[:12]) if text.isascii() and text.isdigit() else 0   # 12 digits: past any real wait
    if asked > RATE_LIMIT_HOLD_MAX:
        log.warning("%s asked for a wait of %s s (Retry-After); it is held for %d s, the longest hold kept.", host,
                    text[:20], RATE_LIMIT_HOLD_MAX)
    return max(RATE_LIMIT_HOLD, min(asked, RATE_LIMIT_HOLD_MAX))
RATE_LIMITED_EXIT = 76   # scripts/fetch_commons_images.py: a host asked it to stop (asset_pipeline holds its fetches)
HOLD_UNTIL_LINE = "Rate limit hold until "   # + the UTC ISO time the fetch script's hold ends (asset_pipeline reads it)
DOWNLOADS_LINE = "Pictures downloaded: "   # + how many the fetch script downloaded (the documentary's nightly cap)
_held_until: dict[str, float] = {}   # host -> time.monotonic() its hold ends, for this process


# rc88 fix round 2 (ruling 1): one hold for every process of the host. asset_pipeline registers a store and a reader
# (share_holds): a Wikimedia host's hold set here is written where every process reads it (the later end wins), and a
# Wikimedia host is asked nothing while that shared hold lasts. A museum host's 429 holds only that host, here.
_hold_store = None    # callable(datetime): keep a Wikimedia hold's end for every process
_hold_reader = None   # callable() -> datetime | None: the shared Wikimedia hold's end


def share_holds(store, reader) -> None:
    global _hold_store, _hold_reader
    _hold_store, _hold_reader = store, reader


def is_wikimedia(host: str) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in WIKIMEDIA_HOSTS)


def held_hosts(wikimedia: bool = False) -> list[str]:
    """The hosts this process asks nothing of now: each answered a 429 that was not waited out (`wikimedia`: only
    Wikimedia's)."""
    now = time.monotonic()
    return sorted(h for h, until in _held_until.items() if until > now and (not wikimedia or is_wikimedia(h)))


def hold_ends():
    """When the last of this process's Wikimedia host holds ends, as a UTC datetime (Retry-After included), or None."""
    from datetime import UTC, datetime, timedelta
    now = time.monotonic()
    left = max((until - now for h, until in _held_until.items() if until > now and is_wikimedia(h)), default=0.0)
    return datetime.now(UTC) + timedelta(seconds=left) if left > 0 else None


def wikimedia_held() -> list[str]:
    """What holds Wikimedia for this process: its own held Wikimedia hosts, and the shared hold another process met."""
    return held_hosts(wikimedia=True) + (["Wikimedia (a hold another process met)"] if _shared_hold_ends() else [])


def wikimedia_hold_ends():
    """The later end of this process's Wikimedia holds and the shared one, or None."""
    ends = [t for t in (hold_ends(), _shared_hold_ends()) if t is not None]
    return max(ends) if ends else None


def _shared_hold_ends():
    """The shared Wikimedia hold's end (share_holds), or None; a reader that fails holds nothing more."""
    from datetime import UTC, datetime
    reader = _hold_reader
    if reader is None:
        from .asset_pipeline import _stored_hold
        reader = _stored_hold
    try:
        ends = reader()
    except Exception as e:  # noqa: BLE001 - this process's own holds still apply
        log.warning("The shared rate limit hold could not be read: %s", e)
        return None
    return ends if ends is not None and ends > datetime.now(UTC) else None


def _answered(resp: requests.Response, url: str, stream: bool) -> bool:
    """A successful search can be empty. HTTP 200 with an API error is still a refusal."""
    if not wikimedia_api(url):
        return True
    if stream:
        return False
    try:
        data = resp.json()
    except (ValueError, AttributeError):
        return False
    return isinstance(data, dict) and "error" not in data and "errors" not in data and bool(data)


def _get(url: str, params: Optional[dict] = None, timeout: float = 60, max_wait: int = 60,
         allow_redirects: bool = True, stream: bool = False) -> requests.Response:
    """GET following Wikimedia's API etiquette: one request at a time with a pause between,
    maxlag on every Wikimedia action API (wikimedia_api), and backoff that honours Retry-After on 429/503,
    maxlag refusals and a search that is too busy (busy_error).
    A maxlag refusal for query-service lag alone (QUERYSERVICE_LAG) is asked once more without maxlag: every call
    here is a read. Each refusal is logged once per run (_log_refusal).
    A Wikimedia 429 immediately holds its host (RateLimited). This process asks it
    nothing more for RATE_LIMIT_HOLD seconds or its Retry-After, whichever is longer (rc88), at most
    RATE_LIMIT_HOLD_MAX (rc89: hold_seconds).
    `allow_redirects=False` hands a redirect back unfollowed (download_jpeg checks each hop itself).
    Streamed download bodies are left unread for _capped_body, including JSON responses."""
    host = (urlparse(str(url or "")).hostname or "").lower()
    from . import commons_pause
    if host in held_hosts() or (is_wikimedia(host) and _shared_hold_ends() is not None):
        if is_wikimedia(host):
            commons_pause.interrupted()
        raise RateLimited(f"{host} asked us to slow down (HTTP 429); nothing more is asked of it for now")
    if commons_pause.SKIPPED.get() and is_wikimedia(host):
        if search_rest_seconds():
            raise requests.RequestException("Commons is too busy. Wait for the next picture search.")
        raise requests.RequestException("This picture search was interrupted. Wait for the next pass.")
    pictures = commons_pause.picture_request(host, urlparse(str(url or "")).path)
    if not pictures and _searches(params) and search_rest_seconds(host):
        raise requests.RequestException(f"{host}'s search was too busy a moment ago. Try again later.")
    hops = {} if allow_redirects else {"allow_redirects": False}
    resp = None
    prior = ""
    started = time.monotonic()
    if wikimedia_api(url):
        params = {"maxlag": MAXLAG, **(params or {})}   # a caller's own maxlag (a longer one for a batch) stands
    for attempt in range(5):
        time.sleep(1.0)
        # Recheck even on a retry. The operator or another process may have paused while this request waited.
        if pictures:
            manual, shared, prior = commons_pause._shared()
            if manual:
                commons_pause.interrupted()
                raise requests.RequestException(commons_pause.PAUSED)
            if shared or time.monotonic() < _search_rests_until.get(commons_pause.HOST, 0):
                commons_pause.interrupted()
                raise requests.RequestException("Commons is too busy. No more picture requests during this pause.")
        if is_wikimedia(host) and (host in held_hosts() or _shared_hold_ends() is not None):
            commons_pause.interrupted()
            raise RateLimited("Wikimedia asked for a pause (HTTP 429).")
        # the contact only for a Wikimedia host, decided per request (and so per redirect hop through url_guard)
        resp = requests.get(url, params=params, headers=headers_for(url), timeout=timeout, **hops,
                            **({"stream": True} if stream else {}))
        refusal = None if stream else maxlag_error(resp)
        busy = None if stream or refusal is not None or not wikimedia_api(url) else busy_error(resp)
        if resp.status_code == 429 and is_wikimedia(host):
            if stream:
                resp.close()
            break
        if pictures and busy is not None:
            delay = commons_pause.refused()
            commons_pause.interrupted()
            rest_search(delay)
            log.warning("%s: Commons is too busy. Pausing picture requests for %d s.", host, delay)
            raise requests.RequestException("Wikimedia's search is too busy. Try again later.")
        if refusal is not None:
            _log_refusal(url, refusal)
            if refusal.get("type") == QUERYSERVICE_LAG and params and "maxlag" in params:
                params = {k: v for k, v in params.items() if k != "maxlag"}
                continue
        if resp.status_code not in (429, 503) and refusal is None and busy is None:
            try:
                resp.raise_for_status()
            except requests.RequestException:
                if stream:
                    resp.close()
                raise
            if prior and 200 <= resp.status_code < 300 and _answered(resp, url, stream):
                commons_pause.answered(prior)
            return resp
        retry_after = resp.headers.get("Retry-After", "")
        if stream:
            resp.close()
        wait = int(retry_after) if retry_after.isdigit() else 15 * 2 ** attempt
        if wait + (time.monotonic() - started) > max_wait:
            break  # don't hang for hours; re-run later (or set COMMONS_CONTACT)
        log.info("%s rate limited; waiting %ss as requested", urlparse(url).hostname or "Commons", wait)
        time.sleep(wait + 1)  # retrying before Retry-After expires only extends the block
    if resp.status_code != 429 and not stream and maxlag_error(resp) is not None:
        raise ServerLag("Wikimedia asked automated clients to wait (maxlag); try again later.")
    if resp.status_code != 429 and not stream and wikimedia_api(url) and busy_error(resp) is not None:
        _search_rests_until[host] = time.monotonic() + SEARCH_BUSY_REST
        log.warning("%s: the search is too busy; asked again in %d min at the earliest", host, SEARCH_BUSY_REST // 60)
        raise requests.RequestException("Wikimedia's search is too busy; try again later.")
    if resp.status_code == 429:
        hold = hold_seconds(resp.headers.get("Retry-After", ""), host or "Commons")
        _held_until[host] = time.monotonic() + hold
        log.warning("%s rate limited (HTTP 429): nothing more is asked of it for %d s", host or "Commons", hold)
        if is_wikimedia(host):
            from datetime import UTC, datetime, timedelta
            store = _hold_store
            if store is None:
                from .asset_pipeline import _store_hold
                store = _store_hold
            try:
                store(datetime.now(UTC) + timedelta(seconds=hold))
            except Exception as e:  # noqa: BLE001 - this process still holds it
                log.warning("The rate limit hold could not be shared: %s", e)
            commons_pause.interrupted()
        raise RateLimited(f"{host} asked us to slow down (HTTP 429)", response=resp)
    resp.raise_for_status()
    return resp


def get(url: str, headers: dict | None = None, max_wait: int = 30, **kwargs) -> requests.Response:
    """requests.get for a caller that may reach any host (rc89): a Wikimedia host only through _get, so it is asked
    nothing while a hold lasts and a 429 it answers is held by every process; any other host as requests.get, with
    `headers` (default: headers_for), its 429 left to the caller and never a hold on Wikimedia. The host is read per
    call, so per redirect hop through url_guard.follow."""
    if is_wikimedia(urlparse(str(url or "")).hostname or ""):
        return _get(url, max_wait=max_wait, **kwargs)   # its own headers: the contact, no caller's credentials
    return requests.get(url, headers=headers_for(url) if headers is None else headers, **kwargs)


def without_query(url) -> str:
    """A file's address without its query: its scheme, host and path. The API's imageinfo `url` ends with one
    ("?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=original"); the address of the same file
    from another source (Openverse) has none."""
    return str(url or "").split("?")[0]


def file_page_ids(source_urls, max_wait: int = 20) -> dict[str, int]:
    """{source link: page id} for the Commons file pages among `source_urls` (QF-126b: a credit may name a file's
    page by its id, https://commons.wikimedia.org/?curid=<id>, MediaWiki's own address for a page). One API query
    for every 50 titles. A link is given an id only when the API returns a page in the File namespace for the title
    the link names, following a rename's redirect to the page itself; a missing page, or any other answer, gets none."""
    from .credits import commons_file_title
    titles = {url: commons_file_title(url) for url in dict.fromkeys(str(u) for u in source_urls or [])}
    wanted = sorted({t for t in titles.values() if t})
    found: dict[str, int] = {}
    for start in range(0, len(wanted), 50):
        batch = wanted[start:start + 50]
        query = _get(API, {"action": "query", "format": "json", "formatversion": 2, "redirects": 1,
                           "titles": "|".join(batch)}, timeout=30, max_wait=max_wait).json().get("query") or {}
        moved = {str(r.get("from")): str(r.get("to")) for key in ("normalized", "redirects")
                 for r in query.get(key) or [] if isinstance(r, dict)}
        pages = {str(p.get("title")): p.get("pageid") for p in query.get("pages") or []
                 if isinstance(p, dict) and p.get("ns") == 6 and not p.get("missing") and not p.get("invalid")}
        for title in batch:
            target, hops = title, 0
            while target in moved and hops < 4:   # normalised, then a rename's redirect
                target, hops = moved[target], hops + 1
            page = pages.get(target)
            if isinstance(page, int) and not isinstance(page, bool) and page > 0:
                found[title] = page
    return {url: found[title] for url, title in titles.items() if title in found}


# Block-level tags end a phrase: they become a space, so "<li>Gallery</li><li>Wellcome" stays two words.
_BLOCK_TAG = re.compile(r"<\s*/?\s*(?:br|p|div|li|ul|ol|dl|dd|dt|tr|td|th|table|h\d)\b[^>]*>", re.I)


def _plain(value: str) -> str:
    """Text of a Commons metadata value on one line. Newlines are collapsed: an Artist value of two lines
    put the credit's second line in the caption without the 📷 prefix, where it counted as public prose,
    changed the fact review's fingerprint and failed the release gate's facts check (development,
    Wieliczka run_wieliczka_salt_mine_1792974672, 2026-10-26; audit 2026-10-28)."""
    # Every tag a space: two spans side by side ran together ("Unknown authorUnknown author"), which passed as
    # a named author; a value repeated whole is said once (replay of dev Wieliczka photos 06, 08, 12; 2026-10-28)
    text = html.unescape(re.sub(r"<[^>]+>", " ", _BLOCK_TAG.sub(" ", value or "")))
    text = re.sub(r" ([,.;:!?)])", r"\1", re.sub(r"\s+", " ", text)).strip()  # "<b>Smith</b>, 1950": no space before the comma
    return re.sub(r"^(.+?)(?: \1)+$", r"\1", text)


# A sentence that is a notice to re-users, not a name: Commons' Artist field holds whatever the uploader
# wrote, and a Wieliczka photo's was only "I would appreciate being notified if you use my work outside
# Wikimedia. More of my work can be found in my personal gallery." which the caption printed as the author
# (development, 2026-10-26; audit 2026-10-28).
_NOTICE = re.compile(
    r"^(?:please\b|kindly\b|i would\b|i'd\b|if you\b|more of my\b|you (?:can|may|are)\b|feel free\b|"
    r"contact me\b|e-?mail me\b|notify me\b|thanks?\b|thank you\b|see (?:also|my)\b|"
    r"this (?:file|image|photo\w*|picture|work|media)\b.*\b(?:was|is|has been|were)\b|"
    r"(?:all rights|attribution) (?:reserved|required)\b|"
    r"(?:licensed|released|published) under\b)", re.I)
# Values that are a placeholder or a note on where the file came from, never who made it.
_NOT_AUTHOR = re.compile(
    r"^(?:unknown(?: author| photographer| artist)?|n/?a|none|-+|\?+|own work|self[- ]?(?:photographed|made|"
    r"published|scanned)|gallery|source|link|original|website|"
    r"(?:transferred|imported|uploaded|moved|copied|taken|scanned|extracted|derived|cropped|retrieved|"
    r"downloaded|originally|from|via|see)\b.*)$", re.I)
_URL = re.compile(r"(?:https?:)?//\S+|\bwww\.\S+", re.I)
_LICENCE_TOKEN = re.compile(r"\b(?:CC[- ]?(?:BY|0|ZERO)(?:[- ](?:SA|ND|NC))*(?:[- ]\d(?:\.\d)?)?|"
                            r"public domain|PD-\S+)\b", re.I)
# A Commons user link in the Artist HTML: the uploader's account names the author when the text does not.
_USER_LINK = re.compile(r'href="[^"]*?(?:\bUser:|Special:EmailUser/)([^"/#?&]+)"', re.I)
MAX_AUTHOR = 150  # longer than any name: an uploader's paragraph, not an author


def _without_notices(text: str) -> str:
    sentences = sentence_ends.split(text)
    return " ".join(s for s in sentences if s.strip() and not _NOTICE.match(s.strip())).strip()


def _name(text: str) -> str:
    """`text` as an author's name, or "" when it is a placeholder, a provenance note or too long."""
    text = re.sub(r"^[\s:;,.\-–—|]+|[\s:;,\-–—|]+$", "", text)
    text = re.sub(r"(?<=\w{4})\.$", "", text)  # a sentence's full stop, not an initial's ("Jr.")
    if not text or len(text) > MAX_AUTHOR or _NOT_AUTHOR.match(text):
        return ""
    return text


def _credit_author(credit_html: str) -> str:
    """The institution or person a Commons Credit value names. Wellcome Collection files carry no Artist,
    only a Credit of links: "<li>Gallery: https://...</li><li>Wellcome Collection gallery (2018-03-22):
    https://wellcomecollection.org/works/... CC-BY-4.0</li>" (Commons API, 2026-10-28). URLs, licence
    tokens and dates are dropped; the first phrase left that is a name is the author."""
    for block in _BLOCK_TAG.split(credit_html or ""):
        text = _LICENCE_TOKEN.sub(" ", _URL.sub(" ", _plain(block)))
        text = re.sub(r"\([^)]*\d[^)]*\)", " ", text)  # "(2018-03-22)"
        text = re.sub(r"\s+gallery\s*[:.]?\s*$", "", re.sub(r"\s+", " ", text).strip())  # the site's label for its own page
        name = _name(_without_notices(text))
        if name:
            return name
    return ""


def _author(meta: dict) -> str:
    """Who the photo is credited to: the structured Attribution line when the file has one, then the Artist
    text without re-user notices, then the Commons account the Artist links to, then the Credit's named
    institution; "Unknown" when none of them names anyone. 11 of 11 Wellcome scenes in the Trepanation run
    (run_trepanation_miracle_1792995462) and 1 of 10 for the singing colossi were recorded "Unknown" from the
    Artist field alone, so the release marked those CC BY photos unverified (development, 2026-10-26;
    audit 2026-10-28)."""
    def value(key: str) -> str:
        return str((meta.get(key) or {}).get("value") or "")

    attribution = _name(_without_notices(_plain(value("Attribution"))))
    if attribution:
        return attribution
    raw_artist = value("Artist")
    artist_text = _without_notices(_plain(raw_artist))
    artist = _name(artist_text)
    if artist:
        return artist
    for user in _USER_LINK.findall(raw_artist):
        name = _name(unquote(user).replace("_", " "))
        if name:
            return name
    credited = _credit_author(value("Credit"))
    if credited:
        return credited
    # An uploader's paragraph (on one line) is kept for files that need no credit; candidates() refuses it
    # as the author of a CC BY file.
    if artist_text and not _NOT_AUTHOR.match(artist_text):
        return artist_text
    return "Unknown"


def _needs_named_author(licence: str) -> bool:
    """The licences the release gate requires a named author for (credits.generate_provenance_ledger: CC BY
    with an "unknown" artist is unverified)."""
    return licence.strip().lower().startswith("cc by")


# Commons' own human-reviewed grades (best first): Featured pictures are judged the finest on the
# site; Quality images pass technical review (sharp, well exposed, at least 2 MP); Valued images are
# the most useful image of their subject.
GRADE_CATEGORIES = ("Category:Featured pictures on Wikimedia Commons", "Category:Quality images",
                    "Category:Valued images")


def grade(page: dict) -> int:
    """3 Featured, 2 Quality, 1 Valued, 0 ungraded."""
    titles = {c.get("title") for c in page.get("categories") or []}
    return max((3 - i for i, cat in enumerate(GRADE_CATEGORIES) if cat in titles), default=0)


def search_graded(query: str, limit: int = 50, max_wait: int = 60) -> list:
    """The query restricted to graded files, so they are considered even when they don't rank in the
    plain search's top results. (Most graded photos are CC BY-SA, which is excluded by default.)"""
    cats = "|".join(c.split(":", 1)[1].replace(" ", "_") for c in GRADE_CATEGORIES)
    return search(f"{query} incategory:{cats}", limit=limit, max_wait=max_wait)


# What is asked of each file, by a search and by a category's listing: candidates() judges both alike.
FILE_PROPS = {
    "prop": "imageinfo|categories|templates", "iiprop": "url|size|mime|extmetadata", "iiurlheight": 2880,
    "tllimit": "max", "tltemplates": "Template:PD-old-70|Template:PD-old-80|Template:PD-old-90|Template:PD-old-100|"
        "Template:PD-old-70-expired|Template:PD-old-100-expired|Template:PD-US-expired|Template:PD-Art|Template:PD-old-auto-expired",
    "clcategories": "|".join(GRADE_CATEGORIES), "cllimit": "max",
    # Credit and Attribution name the author when Artist does not (Wellcome Collection files, see _author).
    "iiextmetadatafilter": "LicenseShortName|Artist|Credit|Attribution|LicenseUrl|AttributionRequired|DateTimeOriginal|"
                           "ImageDescription|Categories|ObjectName|GPSLatitude|GPSLongitude",
}


# A topic's own categories read by listing, which does not use the search engine (rc94: the search was too busy for
# hours, 25 December 2026). Every request goes through _get: one at a time, a pause before each, maxlag, the holds.
LIST_BATCH = 50      # files a request, as a search asks for
LIST_PAGES = 3       # requests a category before its subcategories are read
LIST_SUBCATS = 5     # subcategories read, one level down, the fullest first
LIST_REQUESTS = 12   # requests a topic, all its categories together
LISTED_LINE = "Category listing for "   # asset_pipeline._fetch relays the fetch script's line to the pipeline log


def _listed(category: str, kind: str, **params) -> dict:
    data = _get(API, params={"action": "query", "format": "json", "generator": "categorymembers", "gcmtype": kind,
                             "gcmtitle": "Category:" + category.removeprefix("Category:").strip(),
                             "gcmlimit": LIST_BATCH, **params}, timeout=30).json()
    if error := data.get("error") or data.get("errors"):   # never read as an empty category
        raise requests.RequestException(f"Commons did not list {category}: {str(error)[:200]}")
    return data


def category_files(category: str) -> Iterator[tuple[list, bool]]:
    """The files of a category as search() gives them: after each request, all those read so far and whether there are
    more. An answer that continues with more about the same files is merged into them."""
    pages, more = {}, {}
    while more is not None:
        data = _listed(category, "file", **FILE_PROPS, **more)
        for key, page in (data.get("query") or {}).get("pages", {}).items():
            known = pages.setdefault(key, {})
            for field, value in page.items():
                known[field] = known[field] + value if isinstance(value, list) and field in known else value
        more = data.get("continue")
        yield list(pages.values()), more is not None


NAMES_BATCH = 500   # names a request, without their metadata: the API's most for a client without an account


def category_names(category: str) -> tuple[list[str], list[str]]:
    """(the file names, the subcategories' names) of a category's first NAMES_BATCH members, by one request that asks
    for nothing else: what a category holds is known before any metadata is asked for."""
    data = _get(API, params={"action": "query", "format": "json", "list": "categorymembers", "cmprop": "title|type",
                             "cmtype": "file|subcat", "cmlimit": NAMES_BATCH,
                             "cmtitle": "Category:" + category.removeprefix("Category:").strip()}, timeout=30).json()
    if error := data.get("error") or data.get("errors"):   # never read as an empty category
        raise requests.RequestException(f"Commons did not name what {category} holds: {str(error)[:200]}")
    members = (data.get("query") or {}).get("categorymembers") or []
    return ([m["title"] for m in members if m.get("type") == "file"],
            [m["title"].removeprefix("Category:") for m in members if m.get("type") == "subcat"])


TITLES_LENGTH = 6000   # encoded characters of titles in one address: servers refuse one past about 8,000


def described(titles: list[str]) -> list:
    """The files named by `titles` as search() gives them, in that order, by one request, so only the first LIST_BATCH
    and no more than TITLES_LENGTH allows; with their structured captions ("caption")."""
    length, fit = 0, []
    for title in titles[:LIST_BATCH]:
        length += len(quote(title, safe="")) + 3   # and its "|"
        if length > TITLES_LENGTH:
            break
        fit.append(title)
    titles = fit
    data = _get(API, params={"action": "query", "format": "json", "titles": "|".join(titles),
                             **FILE_PROPS, "prop": FILE_PROPS["prop"] + "|entityterms", "wbetterms": "label"},
                timeout=30).json()
    if error := data.get("error") or data.get("errors"):
        raise requests.RequestException(f"Commons did not describe {len(titles)} files: {str(error)[:200]}")
    place = {title: n for n, title in enumerate(titles)}
    pages = [page | {"caption": " ".join((page.get("entityterms") or {}).get("label") or [])}
             for page in (data.get("query") or {}).get("pages", {}).values()]
    return sorted(pages, key=lambda page: place.get(page.get("title"), len(place)))


def subcategories(category: str) -> list[str]:
    """The names of a category's subcategories that hold files, the fullest first (one request)."""
    pages = (_listed(category, "subcat", prop="categoryinfo").get("query") or {}).get("pages", {}).values()
    files = {p["title"].removeprefix("Category:"): (p.get("categoryinfo") or {}).get("files") or 0 for p in pages}
    return sorted((name for name, n in files.items() if n), key=lambda name: -files[name])


# Words in a listed file's title or categories that say it is no picture of a place or a thing. A search asks for its
# subject's words; a category also holds its plans, papers and visitors. A word the topic itself names is no such mark.
LISTING_JUNK = ("logo", "plan", "blueprint", "diagram", "schematic", "chart", "locator map", "location map",
                "map", "document", "certificate", "brochure", "leaflet", "poster", "ticket", "stamp", "signpost", "qr code",
                "screenshot", "selfie", "group photo", "group portrait", "posing", "conference", "press release")


# A topic about a written or printed thing: papers are its pictures, not junk.
PAPER_SUBJECTS = ("document", "declaration", "letter", "manuscript", "codex", "scroll", "papyri", "map", "charter",
                  "banknote", "cipher")
PAPERS = ("chart", "map", "document", "certificate")


def listing_junk(cand: dict, topic_text: str, told: str = "") -> bool:
    """Whether the metadata of a listed file says it is a logo, a plan, a paper or people posing (LISTING_JUNK, whole
    words, a plural too), and neither `topic_text` (the topic's title and its photo searches) nor `told` (its
    facts) names such a thing; a paper is none for a topic about one (PAPER_SUBJECTS in `topic_text`). A category
    says so only as its first or second word ("Floor plans of X"): Commons files every located photo under "Pages with
    maps"."""
    title, own = normalize(cand.get("title", "")), normalize(f"{topic_text} | {told}")
    papers = any(re.search(rf"\b{word}s?\b", normalize(topic_text)) for word in PAPER_SUBJECTS)
    filed = [normalize(name) for name in cand.get("categories") or []]
    return any((re.search(rf"\b{word}s?\b", title) or any(re.match(rf"(?:\w+ )?{word}s?\b", name) for name in filed))
               and not re.search(rf"\b{word}s?\b", own)
               for word in LISTING_JUNK if not (papers and word in PAPERS))


def varied(cands: list[dict]) -> list[dict]:
    """`cands` (best first) with the like ones apart: the second file of one series (its title without the numbers), or
    the third by one author, comes after the first of every other. Nothing is left out."""
    seen: dict = {}
    turns = []
    for cand in cands:
        series = re.sub(r"[\W\d_]+", " ", re.sub(r"\.\w+$", "", normalize(cand.get("title", "")))).strip()
        author = cand.get("artist", "")
        keys = [("series", series), *([("author", author)] if author not in ("", "Unknown") else [])]
        counts = [seen.get(key, 0) for key in keys]
        turns.append(max(counts[0], counts[1] // 2 if len(counts) > 1 else 0))
        for key in keys:
            seen[key] = seen.get(key, 0) + 1
    return [cand for _, cand in sorted(zip(turns, cands, strict=True), key=lambda row: row[0])]


def _picture_data(response: requests.Response) -> dict:
    """A successful HTTP exchange can still contain a failed MediaWiki query."""
    from . import commons_pause

    try:
        data = response.json()
        if not isinstance(data, dict) or "error" in data or "errors" in data:
            raise ValueError("no usable search result")
        return data
    except (TypeError, ValueError) as exc:
        commons_pause.interrupted()
        raise requests.RequestException("Commons did not return a complete picture search.") from exc


def search(query: str, limit: int = 50, max_wait: int = 60) -> list:
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": limit, **FILE_PROPS,
    }
    resp = _get(API, params=params, timeout=30, max_wait=max_wait)
    data = _picture_data(resp)
    # A deepcategory: over a large tree is applied to only some of it ("Deep category query returned too many
    # categories. Only a subset of categories has been applied."): said, so a widened search is not taken as whole.
    warning = str((data.get("warnings") or {}).get("search") or "")
    _last_search.partial = "subset" in warning.lower() or "too many categories" in warning.lower()
    pages = data.get("query", {}).get("pages", {})
    return sorted(pages.values(), key=lambda p: p.get("index", 0))


_last_search = threading.local()   # .partial: the last search() on this thread applied only part of a category


# Commons search matches every word, so a precise per-beat query often finds nothing (dev Nazca, 2026-10-28:
# "Nazca lines ground level trench" 0 results, "ground" in the Nazca lines category 23). A query with fewer than
# WIDEN_BELOW results is tried again shorter, at most WIDEN_MAX_EXTRA more searches, stopping at the first that
# fails, each restricted to something the topic structurally is: its own Commons category (deepcategory:), else
# its place's category (incategory:), else its coordinates (nearcoord:). A word from the title is never the anchor:
# "Under", "Salt" or "Roman" found railway tunnels, Salt Lake City and other Roman kilns (review, 2026-10-29).
# Nothing to anchor on: no widening. The precise query, and every filter after the search (licence, keywords,
# resolution, author, the look, the line check), are as before.
WIDEN_BELOW = 8
WIDEN_MAX_EXTRA = 3
NEAR_KM = 10            # a coordinate anchor's radius (a city's 20 km held its scooters and bridges)
_FILLER = {"the", "a", "an", "of", "in", "on", "at", "and", "or", "to", "for", "with", "from", "by", "near", "not"}
_OPERATORS = {"AND", "OR", "NOT"}
_ANCHORS: dict = {}     # topic key -> (when, its anchor): looked up once, again after ANCHOR_TTL (None: sooner)
ANCHOR_TTL, NO_ANCHOR_TTL = 24 * 3600, 3600


def _words(text: str) -> List[str]:
    """Search words: hyphens split, quotes, brackets and the search operators (AND, OR, NOT, a leading -) dropped."""
    text = re.sub(r"['’]s\b", "", (text or "").replace("-", " "))   # "Heng's" is Heng
    return [w for w in re.findall(r"[^\W_][\w'’]*", text) if w not in _OPERATORS]


def _similar(a: str, b: str) -> bool:
    """One word for another: equal, a plural, or one letter apart in a long word (Odessa / Odesa)."""
    a, b = normalize(a), normalize(b)
    if a == b or a.rstrip("s") == b.rstrip("s"):
        return True
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _category_words(name: str) -> List[str]:
    """A category's own words: no "Category:", no disambiguation in brackets, no filler."""
    name = re.sub(r"\([^)]*\)", " ", name.split(":", 1)[-1])
    return [w for w in _words(name) if w.lower() not in _FILLER]


def _matches(category: str, words: List[str]) -> int:
    """How many of the category's words the topic's words name (0 unless all of them do)."""
    own = _category_words(category)
    return len(own) if own and all(any(_similar(c, w) for w in words) for c in own) else 0


def _files(categories: List[str], max_wait: int) -> dict:
    """{category: (files, subcategories)} from Commons' category counts."""
    if not categories:
        return {}
    resp = _get(API, params={"action": "query", "format": "json", "prop": "categoryinfo",
                             "titles": "|".join(categories)}, timeout=20, max_wait=max_wait)
    out = {}
    for page in (_picture_data(resp).get("query") or {}).get("pages", {}).values():
        info = page.get("categoryinfo") or {}
        out[page.get("title")] = (int(info.get("files") or 0), int(info.get("subcats") or 0))
    return out


def _in_order(words: List[str], sequences: List[List[str]]) -> bool:
    """`words` appear in this order in one of `sequences` ("Roman concrete" is not the typeface "Concrete Roman")."""
    for seq in sequences:
        i = 0
        for w in seq:
            if i < len(words) and _similar(words[i], w):
                i += 1
        if i == len(words):
            return True
    return False


def _qualified_elsewhere(category: str, words: List[str]) -> bool:
    """A bracketed qualifier the topic does not name: a namesake ("Zhang Heng (actress)", "Archimedes (genus)")."""
    brackets = " ".join(re.findall(r"\(([^)]*)\)", category.split(":", 1)[-1]))
    return any(not any(_similar(q, w) for w in words) for q in _words(brackets) if q.lower() not in _FILLER)


PLACE_SUBCATS_MAX = 10   # a place's category with more subcategories is a city, region or sea, not a site


def _fullness(category: str, words: List[str]) -> int:
    """How fully a category is the topic's name: its words `words` name (a bracketed one too, "Heracleion
    (Thonis)"), less the bracketed qualifiers they do not name ("Archimedes (genus)", a fossil, against "Claw of
    Archimedes"; "Zhang Heng (actress)")."""
    name = category.split(":", 1)[-1]
    brackets = " ".join(re.findall(r"\(([^)]*)\)", name))
    main = [w for w in _words(re.sub(r"\([^)]*\)", " ", name)) if w.lower() not in _FILLER]
    qualifiers = [w for w in _words(brackets) if w.lower() not in _FILLER]
    named = lambda w: any(_similar(w, x) for x in words)  # noqa: E731
    return sum(1 for w in main if named(w)) + sum(1 if named(w) else -1 for w in qualifiers)


def topic_anchor(topic: dict, place: str = "", photos: Optional[List[dict]] = None,
                 aliases: Optional[List[str]] = None, max_wait: int = 30,
                 subject_anchor: dict | None = None, category_search=None) -> Optional[dict]:
    """What widened searches are restricted to, for `topic` (or a beat about `place`, another site): {"kind":
    "category", "name", "deep"}, a Commons category with files whose words the topic's title, id, other names
    (`aliases`, e.g. its image queries) and place name together; else {"kind": "near", "lat", "lon"} from the
    topic's coordinates; else None.
      - The topic's own (a name word in it) goes before its place's, and is searched deep (deepcategory:); a place's,
        or one known only from the photos filed in it, is searched flat (incategory:), a place's only when it is a
        site: one with more than PLACE_SUBCATS_MAX subcategories is a city, region or sea, and the coordinates are
        used instead, or nothing.
      - Its words must keep the name's order ("Concrete Roman" is a typeface), and a bracketed qualifier the topic
        does not name makes it a namesake ("Zhang Heng (actress)"). A category the topic's approved `photos` (credit
        records) are filed in also counts as its own (two photos, or one when a name search found it).
      - Then one the photos are filed in (an opus caementicium over a TV series called "Mystery!"), then the fuller
        name ("Claw of Archimedes" over "Archimedes (genus)", "Colossi of Memnon" over "Memnon"; words that are not
        the name's count against it), then the one the photos are filed in most, then the one their text names
        most, then the one found from the most specific search (the title's part after its last "of", its first
        other name), then the order found.
    Kept in this process's memory for up to a day (lost on a restart; an empty answer is asked again within the
    hour, it may have been a failed search)."""
    if subject_anchor and not place:
        qid, category = subject_anchor.get("qid", ""), subject_anchor.get("category", "")
        if re.fullmatch(r"Q[1-9][0-9]*", str(qid)) and isinstance(category, str) and category.strip():
            return {"kind": "category", "name": category.removeprefix("Category:").strip(),
                    "deep": False, "qid": qid}
    category_search = category_search or find_categories
    loc = topic.get("location") or {}
    place = (place or "").strip()
    key = (topic.get("id"), place)
    if key in _ANCHORS:
        when, cached = _ANCHORS[key]
        if time.monotonic() - when < (ANCHOR_TTL if cached else NO_ANCHOR_TTL):
            return cached
    title = re.sub(r"\S*\d\S*", " ", topic.get("title") or "")   # "1,500-Mile" says nothing of the topic
    ident = str(topic.get("id") or "").replace("_", " ")
    names = [] if place else [" ".join(str(a).split()) for a in aliases or [] if str(a).strip()]
    # The name words: the title's, the id's and the first other name's (the pool's main search: "Houfeng Didong
    # Yi" for a title naming its inventor). Later other names are context searches ("Abu Qir Bay"), never names.
    name_words = [] if place else _words(title) + _words(ident) + (_words(names[0]) if names else [])
    place_words = _words(place or loc.get("name") or "")
    queries: List[str] = []
    if not place:
        parts = [" ".join(x.split()) for x in re.split(r":|&|\bof\b", title, flags=re.I)]
        parts = [re.sub(r"^(?:the|a|an)\s+", "", x, flags=re.I) for x in parts if x]
        queries += parts[::-1] + names + [" ".join(_words(title)), ident]   # the most specific first
    queries += [" ".join(place_words)] if place_words else []
    naming = {q for q in parts[::-1] + names[:1]} if not place else set()
    sequences = [_words(title) + place_words, _words(ident) + place_words] + ([_words(names[0]) + place_words] if names else [])
    texts = [_words(" ".join([str(im.get("title") or ""), str(im.get("description") or "")]
                             + [str(c) for c in im.get("categories") or []])) for im in photos or []]
    filed = [{normalize(str(c)) for c in im.get("categories") or []} for im in photos or []]
    from . import commons_pause
    # Beat lookups also need to distinguish a failed request from a confirmed empty category.
    token = commons_pause.SKIPPED.set(False) if commons_pause.SKIPPED.get() is None else None
    scored = {}
    try:
        order = 0
        for rank, q in enumerate(dict.fromkeys(q.strip() for q in queries if q.strip())):
            for cat in category_search(q, limit=5, max_wait=max_wait):
                order += 1
                if cat in scored:
                    continue
                # The topic's photos filed in it: two of them, or one when a name search found it.
                in_pool = sum(normalize(cat.split(":", 1)[-1]) in f for f in filed)
                main = _category_words(cat)
                named = (bool(name_words) and bool(_matches(cat, name_words + place_words))
                         and _fullness(cat, name_words) > 0 and not _qualified_elsewhere(cat, name_words + place_words)
                         and _in_order(main, sequences)
                         # all of it the place's words: the place ("Bothnian Sea" for a sea's anomaly), not the topic
                         and not all(any(_similar(c, w) for w in place_words) for c in main))
                own = named or (not place and (in_pool >= 2 or (in_pool and q in naming)))
                if not (own or _matches(cat, place_words)):
                    continue
                mentions = sum(all(any(_similar(c, w) for w in text) for c in main) for text in texts)
                # The name's words it names, less unnamed qualifiers and less words that are not the name's
                # ("Damascus steel" over "Ancient City of Damascus", "Gol Gumbaz" over "Interior of Gol Gumbaz").
                if own:
                    full = _fullness(cat, name_words) - sum(1 for w in main if not any(_similar(w, x) for x in name_words))
                else:
                    full = _fullness(cat, place_words)
                scored[cat] = (own, in_pool > 0, full, in_pool, mentions, -rank, -order, named, cat)
        best = sorted(scored.values(), reverse=True)[:5]
        counts = _files([c[-1] for c in best], max_wait) if best else {}
        found = None
        for own, *_, named, cat in best:
            files, subcats = counts.get(cat, (0, 0))
            if not files and not (own and subcats):
                continue
            if not own and subcats > PLACE_SUBCATS_MAX:
                log.info("Commons category %s is a whole city or region (%d subcategories): not an anchor.", cat, subcats)
                continue
            # Deep only for a category named for the topic; one known only by where its photos are filed (a
            # building's, "the CIA headquarters" for an operation run there) is searched flat, as a place is.
            found = {"kind": "category", "name": cat.split(":", 1)[-1], "deep": named}
            break
    except Exception as e:  # the anchor only widens a search: never a reason for the beat's search to fail
        commons_pause.interrupted()
        log.info("Commons category of %s not looked up (%s).", topic.get("id"), e)
        return None   # not cached: asked again next time
    finally:
        skipped = commons_pause.SKIPPED.get()
        if token is not None:
            commons_pause.SKIPPED.reset(token)
    if found is None and not place:
        lat, lon = _float(loc.get("latitude")), _float(loc.get("longitude"))
        if lat is not None and lon is not None and (lat, lon) != (0.0, 0.0):
            found = {"kind": "near", "lat": lat, "lon": lon}
    if skipped or (found is None and search_rest_seconds()):
        return None   # an interrupted search says nothing about the topic's categories
    _ANCHORS[key] = (time.monotonic(), found)
    return found


def anchor_filter(anchor: Optional[dict]) -> str:
    """The search keyword an anchor adds ("" for none)."""
    if not anchor:
        return ""
    if anchor["kind"] == "category":
        return f'{"deepcategory" if anchor.get("deep") else "incategory"}:"{anchor["name"]}"'
    return f"nearcoord:{NEAR_KM}km,{anchor['lat']:.4f},{anchor['lon']:.4f}"


def widen_queries(query: str, anchor: Optional[dict], keywords: Optional[List[str]] = None,
                  max_extra: int = WIDEN_MAX_EXTRA) -> List[str]:
    """Shorter forms of `query`, most specific first, each restricted to `anchor` (anchor_filter): its proper
    nouns, each title keyword, its first word; the last is the anchor alone (what the category or place has).
    [] without an anchor. A form that is the query again (filler aside) is left out."""
    restrict = anchor_filter(anchor)
    if not restrict or max_extra <= 0:
        return []
    words = [w for w in _words(query) if w.lower() not in _FILLER]
    same = {" ".join(sorted(normalize(w) for w in words))}
    forms: List[str] = []

    def add(extra: List[str]) -> None:
        key = " ".join(sorted({normalize(w) for w in extra}))
        if extra and key not in same:
            same.add(key)
            forms.append(" ".join(extra + [restrict]))
    add([w for w in words if w[:1].isupper()])
    for kw in keywords or []:
        add([w for w in _words(kw) if w.lower() not in _FILLER])
    add(words[:1])
    return forms[:max_extra - 1] + [restrict]


def _page_key(page) -> str:
    if isinstance(page, dict):
        return str(page.get("pageid") or page.get("title") or id(page))
    return repr(page)


def search_widened(query: str, anchor, keywords: Optional[List[str]] = None, limit: int = 50,
                   max_wait: int = 60, below: int = WIDEN_BELOW, max_extra: int = WIDEN_MAX_EXTRA):
    """(results, [(query, results), ...]): search(query), and when it finds fewer than `below` results, the
    widen_queries forms in order, at most `max_extra` more searches and none after one fails, until `below` are
    found; merged in order, each file once. `anchor` may be a function giving it, asked only when widening."""
    pages = list(search(query, limit=limit, max_wait=max_wait))
    tried = [(query, len(pages))]
    seen = {_page_key(p) for p in pages}
    if len(pages) >= below:
        return pages, tried
    anchor = anchor() if callable(anchor) else anchor
    for wider in widen_queries(query, anchor, keywords, max_extra):
        if len(pages) >= below:
            break
        try:
            _last_search.partial = False
            found = list(search(wider, limit=limit, max_wait=max_wait))
        except (requests.RequestException, ValueError) as e:
            log.info("Commons search %r failed (%s); no wider search after it, the results so far stand.", wider, e)
            tried.append((wider, -1))
            break
        if getattr(_last_search, "partial", False):
            # Only part of the category tree was searched: its results are not the category's, and the next form
            # would be cut the same way. Not used; no wider search with this anchor.
            log.info("Commons search %r covered only part of its category; not used, no wider search after it.", wider)
            tried.append((wider, -2))
            break
        tried.append((wider, len(found)))
        for p in found:
            if _page_key(p) not in seen:
                seen.add(_page_key(p))
                # Which wider form found it (candidates() passes it on): a form that names only the topic is the
                # whole category, whose files must name the beat's own subject to be looked at (anchor_only).
                pages.append({**p, "widened": wider} if isinstance(p, dict) else p)
    return pages, tried


_RESTRICT = re.compile(r'(?:deep|in)category:"[^"]*"|nearcoord:\S+')


def _name_words(names: List[str]) -> List[str]:
    """The words of names, a restrict's category name included ('incategory:"X"' gives X's words)."""
    out: List[str] = []
    for name in names:
        named = re.search(r'category:"([^"]*)"', name or "")
        text = named.group(1) if named else _RESTRICT.sub(" ", name or "")
        out += [normalize(w) for w in _words(text) if w.lower() not in _FILLER]
    return out


def anchor_only(form: str, topic_names: List[str]) -> bool:
    """Whether a widened search `form` names nothing but its anchor and the topic (`topic_names`: its title, place,
    other names): 'Derinkuyu incategory:"Underground City of Derinkuyu"' or the anchor alone, which return the whole
    category (run audit 2026-10-29: a beat about a church set aside 20 underground photos in a row)."""
    names = _name_words(list(topic_names) + _RESTRICT.findall(form))
    own = [w for w in _words(_RESTRICT.sub(" ", form)) if w.lower() not in _FILLER]
    return not [w for w in own if not any(_similar(w, n) for n in names)]


def beat_words(query: str, keywords: List[str], topic_names: List[str]) -> List[str]:
    """The beat's own words: those of its search and title keywords that are not the topic's names (nor filler, nor
    shorter than four letters). "church exterior Derinkuyu" for Derinkuyu: ["church", "exterior"]."""
    names = _name_words(list(topic_names))
    out: List[str] = []
    for w in _words(" ".join([query or ""] + list(keywords or []))):
        n = normalize(w)
        if len(n) >= 4 and n not in _FILLER and not any(_similar(n, m) for m in names) and n not in out:
            out.append(n)
    return out


def mentions(cand: dict, words: List[str]) -> bool:
    """Whether a candidate's title, description or categories name one of `words` (a plural, a stem or a one-letter
    spelling difference counts: commons._similar)."""
    text = normalize(" ".join([cand.get("title", ""), cand.get("description", "")] + list(cand.get("categories") or [])))
    tokens = set(re.findall(r"[^\W_]+", text))

    def same(w: str, t: str) -> bool:
        return _similar(w, t) or (min(len(w), len(t)) >= 5 and (t.startswith(w) or w.startswith(t)))
    return any(same(w, t) for w in words for t in tokens)


def find_categories(topic_text: str, limit: int = 5, max_wait: int = 30) -> List[str]:
    """Finds relevant Wikimedia Commons Category names for a topic."""
    params = {
        "action": "query", "format": "json", "list": "search",
        "srsearch": topic_text, "srnamespace": 14, "srlimit": limit,
    }
    try:
        resp = _get(API, params=params, timeout=20, max_wait=max_wait)
        results = _picture_data(resp).get("query", {}).get("search", [])
        return [r["title"] for r in results if r.get("title")]
    except Exception:
        from . import commons_pause
        commons_pause.interrupted()
        return []


def photo_year(raw: str) -> Optional[int]:
    """The year a photo was taken, only when the record states exactly one plausible year
    ("1902", "1902-05-17 10:00"); ranges, "circa" and empty values give None."""
    text = _plain(raw).lower()
    if not text or any(w in text for w in ("circa", "c.", "ca.", "before", "after", "between", "or ")):
        return None
    years = set(re.findall(r"\b(1[89]\d\d|20\d\d)\b", text))
    return int(years.pop()) if len(years) == 1 else None


def candidates(pages: list, keywords: List[str], allow_sa: bool = False, min_pixels: int = MIN_PIXELS,
               min_height: int = MIN_HEIGHT, essential_titles: dict | None = None,
               min_crop_width: int = MIN_VERTICAL_CROP) -> Iterator[dict]:
    """Relevant (title contains a keyword), openly licensed, high-enough-resolution images.
    Prioritizes the original full-resolution master file up to 35MB, falling back to 4K preview.
    `min_crop_width` is the 9:16 crop floor of a search; a caller reading the rights of a photo a set already holds
    (museum_sources.reconfirm_openverse) passes 0 for the three size floors: its size was judged when it was fetched."""
    keywords = [normalize(k) for k in keywords]
    for page in pages:
        if keywords and not names_any(normalize(page["title"]), keywords):
            continue
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        licence = meta.get("LicenseShortName", {}).get("value", "")
        if info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        if not license_allowed(licence, allow_sa):
            continue
        from .source_policy import blocked_source
        if blocked_source({"license": licence, "source_url": info.get("descriptionurl", ""),
                           "license_url": meta.get("LicenseUrl", {}).get("value", ""),
                           "credit": meta.get("Credit", {}).get("value", ""),
                           "artist": meta.get("Artist", {}).get("value", ""),
                           "categories": meta.get("Categories", {}).get("value", "")}):
            continue   # an excluded source (QF-126), whatever licence its file page states
        from .image_rights import commons_basis, public_domain
        rights_basis = commons_basis(page, meta, info.get("descriptionurl", ""))
        if public_domain(licence) and not rights_basis:
            continue
        w, h = info.get("width", 0), info.get("height", 0)
        essential = (essential_titles or {}).get(page["title"], "")
        if not isinstance(essential, str):
            essential = ""
        essential = essential.strip()
        if w <= 0 or h <= 0:
            continue
        if not essential and (w * h < min_pixels or (h < min_height and w < min_height)
                              or vertical_crop_width(w, h) < min_crop_width):
            continue

        # The original file: Wikimedia's cached 2880-px rendition measured 32-37 dB PSNR against it at
        # final frame size (its re-compression and sharpening change fine texture). Downloads stay one
        # at a time with a pause between; only files over 35 MB use the rendition.
        orig_url = info.get("url")
        target_url = orig_url if orig_url and 0 < info.get("size", 0) <= 35_000_000 else (info.get("thumburl") or orig_url)
        # A width-limited rendition can discard the height a portrait crop needs.
        # Prefer the original when it improves crop headroom and fits the byte cap.
        if target_url != orig_url:
            th = info.get("thumbheight") or min(h, 2880)  # search requests iiurlheight=2880
            tw = info.get("thumbwidth") or int(w * th / h)
            if (vertical_crop_width(tw, th) < NATIVE_VERTICAL_CROP
                    and orig_url and 0 < info.get("size", 0) <= config.COMMONS_DOWNLOAD_MAX_MB * 1024 * 1024):
                target_url = orig_url
            else:
                w, h = tw, th
        if not essential and vertical_crop_width(w, h) < min_crop_width:
            continue

        # A CC BY file nobody can be credited for is refused here, with the reason, rather than fetched,
        # shown on the review card and then failing the release's rights check (development, 2026-10-26;
        # audit 2026-10-28).
        artist = sanitise_credit_text(_author(meta)) or "Unknown"  # no e-mail, link, handle or hashtag kept (QF-42)
        if _needs_named_author(licence) and (artist == "Unknown" or len(artist) > MAX_AUTHOR):
            log.info("Commons: skipped %s: %s needs a named author and its Artist, Attribution and Credit "
                     "name nobody", page["title"], licence)
            continue

        yield {
            "title": page["title"],
            "download_url": target_url,
            "source_url": info.get("descriptionurl", ""),
            # the file page's id (QF-126b): a credit may name the page by it (credits.short_source_url)
            **({"pageid": page["pageid"]} if isinstance(page.get("pageid"), int) and page["pageid"] > 0 else {}),
            "artist": artist,
            "license": licence,
            "license_url": meta.get("LicenseUrl", {}).get("value", ""),
            **({"worldwide_basis": rights_basis} if rights_basis else {}),
            "attribution_required": meta.get("AttributionRequired", {}).get("value", "true") != "false",
            "year": photo_year(meta.get("DateTimeOriginal", {}).get("value", "")),
            "width": w,
            "height": h,
            "grade": grade(page),
            **({"essential_reason": essential, "presentation": "full_image"} if essential else {}),
            # What the file says it shows: used to rank relevance and to caption it for the planner.
            "description": " ".join(filter(None, [
                page.get("caption", ""), _plain(meta.get("ImageDescription", {}).get("value", ""))]))[:400],
            "categories": [c for c in _plain(meta.get("Categories", {}).get("value", "")).split("|") if c][:15],
            "lat": _float(meta.get("GPSLatitude", {}).get("value")),
            "lon": _float(meta.get("GPSLongitude", {}).get("value")),
            **({"widened": page["widened"]} if page.get("widened") else {}),   # search_widened's form
        }


def _float(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


# Words in a title, description or category that mark a picture as off-subject.
OFF_SUBJECT = ("tourist", "souvenir", "ticket", "restaurant", "hotel", "cafe", "bus stop", "parking", "gift shop",
               "selfie", "signpost", "logo", "map of", "stamp", "postage", "coin", "banknote", "poster")


def relevance(cand: dict, keywords: List[str], place: Optional[dict] = None) -> float:
    """How surely the file shows the topic, from its public metadata: keywords in the title, the
    description and the categories (a curator's classification), camera position near the site,
    and Commons' quality grade; off-subject words count against it."""
    kws = [normalize(k) for k in keywords if k]
    title, desc = normalize(cand.get("title", "")), normalize(cand.get("description", ""))
    cats = normalize(" | ".join(cand.get("categories", [])))
    score = 3.0 * any(k in title for k in kws) + 2.0 * any(k in desc for k in kws) + 2.0 * any(k in cats for k in kws)
    if place and place.get("lat") is not None and cand.get("lat") is not None and cand.get("lon") is not None:
        d = _km(place["lat"], place["lon"], cand["lat"], cand["lon"])
        score += 3.0 if d <= 2 else 1.5 if d <= 15 else -2.0 if d > 200 else 0.0
    score += cand.get("grade", 0)
    # Sharp enough for a 1080-wide frame without upscaling counts for a little: 8 of 16 pool images had
    # to be AI-upscaled on every Kailasa run (2026-10-24). A small file is never excluded by this alone.
    width = cand.get("width") or 0
    if width:
        score += 1.0 if width >= 1080 else -1.0
    if any(w in f"{title} {desc} {cats}" for w in OFF_SUBJECT):
        score -= 4.0
    return score


def caption(cand: dict, max_len: int = 160) -> str:
    """One line saying what a picture shows, for the scene planner."""
    parts = [re.sub(r"^File:|\.(jpe?g|png|tiff?)$", "", cand.get("title", ""), flags=re.I).strip()]
    if cand.get("description"):
        parts.append(cand["description"])
    if cand.get("year"):
        parts.append(f"photographed {cand['year']}")
    return " - ".join(p for p in parts if p)[:max_len]


def best_first(cands: List[dict], keywords: Optional[List[str]] = None, place: Optional[dict] = None) -> List[dict]:
    """Openly licensed before CC BY-SA (our edit of the pictures must then be offered as BY-SA), then most relevant
    (metadata, see relevance()), then usable 9:16 crop with a portrait/square bonus; ties keep search order."""
    from .credits import is_share_alike
    for c in cands:
        c["relevance"] = round(relevance(c, keywords or [], place), 2)
    return sorted(cands, key=lambda c: (is_share_alike(c.get("license", "")), -c["relevance"],
                                        -crop_rank(c)))


def _capped_body(resp, cap: int) -> bytes:
    """A downloaded body of at most cap bytes, read no further than cap + one 64 KiB chunk: ValueError past it (or when the
    server declares more). A response already read (no iter_content) is measured as it is."""
    declared = str((getattr(resp, "headers", None) or {}).get("Content-Length", "")).strip()
    if declared.isdigit() and int(declared) > cap:
        close = getattr(resp, "close", None)
        if callable(close):
            close()
        raise ValueError(f"Download too large: {int(declared):,} bytes declared (cap {cap:,})")
    if not hasattr(resp, "iter_content"):
        body = resp.content
    else:
        parts, size = [], 0
        try:
            for chunk in resp.iter_content(1 << 16):
                parts.append(chunk)
                size += len(chunk)
                if size > cap:
                    break
        finally:
            resp.close()
        body = b"".join(parts)
    if len(body) > cap:
        raise ValueError(f"Download too large: over {cap:,} bytes (cap)")
    return body


# A kept JPEG source (QF-13) keeps only the segments that decode it: JFIF (APP0), the ICC profile (APP2) and Adobe's
# colour transform (APP14). EXIF, XMP, IPTC, comments and every other APPn are dropped, as the re-encode dropped them.
JPEG_KEPT_SEGMENTS = {0xE0, 0xE2, 0xEE}


def strip_jpeg_metadata(data: bytes) -> bytes:
    """`data` (a JPEG) without its metadata segments and without anything after its end-of-image marker (a
    motion-photo video, a vendor trailer): the coded image (tables, frame, every scan of a progressive file) byte
    for byte, ending at EOI. ValueError when the marker structure cannot be read."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    out, i, n, scanned = bytearray(data[:2]), 2, len(data), False
    while i + 1 < n:
        if data[i] != 0xFF:
            raise ValueError("bad JPEG marker")
        marker = data[i + 1]
        if marker == 0xFF:      # fill byte
            i += 1
            continue
        if marker == 0xD9:      # end of image: whatever follows is not the picture
            if not scanned:
                raise ValueError("no scan in JPEG")
            out += data[i:i + 2]
            return bytes(out)
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if length < 2 or i + 2 + length > n:
            raise ValueError("truncated JPEG segment")
        if not (0xE0 <= marker <= 0xEF or marker == 0xFE) or marker in JPEG_KEPT_SEGMENTS:
            out += data[i:i + 2 + length]
        i += 2 + length
        if marker == 0xDA:      # start of scan: its entropy-coded data runs to the next real marker
            scanned, j = True, i
            while True:
                j = data.find(b"\xff", j)
                if j < 0 or j + 1 >= n:
                    raise ValueError("unterminated JPEG scan")
                following = data[j + 1]
                if following == 0x00 or 0xD0 <= following <= 0xD7:   # a stuffed byte or a restart marker
                    j += 2
                elif following == 0xFF:                               # fill before a marker
                    j += 1
                else:
                    break
            out += data[i:j]
            i = j
    raise ValueError("no end of image in JPEG")


def kept_jpeg(data: bytes, raw: Image.Image) -> bytes | None:
    """The stripped source bytes when the download can be kept as it was served (an RGB or greyscale JPEG that
    needs no rotation and decodes to exactly the same pixels once stripped), else None (it is decoded to PNG)."""
    if raw.format != "JPEG" or raw.mode not in ("RGB", "L") or raw.getexif().get(0x0112, 1) != 1:
        return None
    try:
        stripped = strip_jpeg_metadata(data)
        with Image.open(io.BytesIO(data)) as a, Image.open(io.BytesIO(stripped)) as b:
            if a.mode != b.mode or a.size != b.size or a.tobytes() != b.tobytes():
                return None
    except (ValueError, OSError):
        return None
    return stripped


def stored(dest: Path) -> Path:
    """The file download_jpeg wrote for `dest`: for a lossless (.png) destination, the kept JPEG beside it when the
    source was kept, else `dest` itself."""
    dest = Path(dest)
    if dest.suffix.lower() != ".png" or dest.is_file():
        return dest
    kept = dest.with_suffix(".jpg")
    return kept if kept.is_file() else dest


def download_jpeg(
    url: str,
    dest: Path,
    max_wait: int = 30,
    min_pixels: Optional[int] = None,
    min_height: Optional[int] = None,
    provider: str | None = None,
    min_crop_width: int | None = None,
    preserve_source: bool = False,
) -> tuple[int, int]:
    """The picture at `url` saved at `dest`. A `.png` destination is lossless (QF-13): an upright baseline or
    progressive RGB/greyscale JPEG keeps its own bytes, metadata stripped (JPEG_KEPT_SEGMENTS), at
    dest.with_suffix(".jpg"); anything that must be decoded (an EXIF rotation, CMYK, a palette, a TIFF/PNG/WebP
    source) is written as PNG at `dest`. stored(dest) is the file written. A `.jpg` destination (a legacy caller)
    is re-encoded as before. The URL comes from a search answer (QF-44): it and every
    redirect hop must be HTTPS on `provider`'s hosts (footage.ALLOWED_HOSTS; any still-image provider's fixed hosts
    when None) and public (src/url_guard). Raises ValueError (url_guard.RefusedURL) for any other URL."""
    from . import url_guard
    from .footage import url_allowed
    resp = url_guard.follow(url, lambda u, **kw: _get(u, timeout=30, max_wait=max_wait, stream=True, **kw),
                            allowed=lambda u: url_allowed(u, provider))
    # Untrusted bodies above the cap are refused; accepted bytes keep Pillow's own pixel limit.
    data = _capped_body(resp, config.COMMONS_DOWNLOAD_MAX_MB * 1024 * 1024)
    with Image.open(io.BytesIO(data)) as im:
        im.verify()  # reject corrupt / non-image payloads
    with Image.open(io.BytesIO(data)) as raw:
        # Upright first: re-encoding drops the EXIF orientation, and a portrait photo stored sideways with a
        # rotate flag reached a video turned over (Unfinished Obelisk, beat 10, 2026-10-25).
        im = ImageOps.exif_transpose(raw)
        w, h = im.size
        if min_pixels and (w * h < min_pixels):
            raise ValueError(f"Resolution too low: {w}x{h} ({w*h:,} px < {min_pixels:,})")
        if min_height and (h < min_height and w < min_height):
            raise ValueError(f"Dimensions too small: {w}x{h} (both edges < {min_height})")
        if min_crop_width and vertical_crop_width(w, h) < min_crop_width:
            raise ValueError(f"9:16 crop too small: {vertical_crop_width(w, h)} px < {min_crop_width}")
        if Path(dest).suffix.lower() == ".png":
            kept = Path(dest).with_suffix(".jpg")
            stripped = kept_jpeg(data, raw)
            for stale in (Path(dest), kept):
                stale.unlink(missing_ok=True)   # exactly one of the two names is the download
            if stripped is not None:
                kept.write_bytes(stripped)      # the source's own coded pixels: no decode, no new generation
                dest = kept
            else:
                im.convert("RGB").save(dest, "PNG")  # decoded once, stored without quantization or subsampling
        else:
            im.convert("RGB").save(dest, "JPEG", quality=92)  # re-encode: strips metadata and odd formats
        from .photo_quality import record_source
        record_source(dest, data)
        if preserve_source:
            # Archive accepted original bytes separately; the upright derivative enters the pool.
            Path(str(dest) + ".source").write_bytes(data)
        return w, h
