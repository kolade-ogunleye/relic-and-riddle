"""
src/asset_pipeline.py
=====================
Gets a topic's photo pool ready without waiting for a person: fill it from the licensed sources if
it is short, then have the vision review approve it on merit (src/image_review.py). The operator's
own approval or rejection always stands. Used before each run and nightly for the next topics.
"""

import contextlib
import contextvars
import logging
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import fitting, photo_views
from .asked_pictures import holding, missed
from .config import ASSETS_DIR, BASE_DIR, TOPICS_DIR
from .credits import (PHOTO_RECORD_ERRORS, POOL_BUSY_EXIT, PoolBusy, load_credits, pool_lock, save_credits)

log = logging.getLogger(__name__)

FETCH_TIMEOUT = 1800
TARGET_POOL = 20  # the fetcher's pool size  # Commons pacing makes a full pool take minutes


def _load_pool(folder: Path) -> dict:
    from .photo_pool import refresh
    credits = load_credits(folder)
    refresh(folder, credits.get("images", []))
    return credits


def pool_readiness(topic_id: str, assets_dir: Path | None = None, beats=None) -> dict[str, Any]:
    """image_review.readiness of the topic's set as it is now: "ready" is pool_ready's answer, and "pending" an
    approved set whose unchecked photos, screened when a run starts (ensure_pool), could make it ready."""
    credits = _load_pool((assets_dir or ASSETS_DIR) / topic_id)
    return _readiness(credits, beats)


def _readiness(credits: dict[str, Any], beats=None) -> dict[str, Any]:
    """Check readiness against the same picture records used for the other selection rules."""
    from .image_review import readiness, required_photos
    return readiness(credits.get("images", []), bool(credits.get("reviewed")), need=required_photos(beats))


def pool_ready(topic_id: str, assets_dir: Optional[Path] = None, beats=None) -> bool:
    """Approved, and the video could use enough of its photos now (src/image_review.py readiness: Topic +
    Kept + at most CONTEXT_SHOTS_MAX Context, distinct by the files' current hashes, >= required_photos(beats)).
    Counting every photo showed pools as ready that then failed at run start (production 2026-10-28,
    run_greek_fire_siphon_1793038718)."""
    return pool_readiness(topic_id, assets_dir, beats)["ready"]


def not_ready_reason(topic_id: str, assets_dir: Optional[Path] = None) -> str:
    """One line for the operator: why the pool cannot make a video yet, in the video's own counting."""
    from .image_review import readiness, readiness_text
    folder = (assets_dir or ASSETS_DIR) / topic_id
    if folder.is_dir() and pool_busy(folder):
        return "its photos are being fetched or checked right now; it is tried again at the next run"
    try:
        credits = _load_pool(folder)
    except PHOTO_RECORD_ERRORS as exc:   # one line for a damaged set, never a crash of the list it is in (N3b)
        return f"its photo credits are unreadable ({exc})"
    images = credits.get("images", [])
    if not images and credits.get("fetch_held"):
        return "no photos: the photo search is held. " + credits["fetch_held"]
    if not images:
        rejected = len(credits.get("rejected_by_review", []))
        return ("no photos: the fetch found nothing new" + (f" ({rejected} earlier ones were rejected)" if rejected else "")
                + "; upload photos or widen its image queries")
    r = readiness(images, bool(credits.get("reviewed")))
    text = readiness_text(images)
    if r["ready"]:
        return "ready: " + text
    if r["pending"]:
        return f"approved, {text}; its unchecked photos are looked at before a run"
    if credits.get("reviewed"):
        return f"approved, but short for a video: {text}"
    if credits.get("reviewed_by") == "operator":
        return f"held by you: {text}"
    if unseen := holding(credits):
        return f"not approved: {unseen}; {text}"
    return f"not approved: {text}"


FETCH_SHORT_EXIT = 2      # scripts/fetch_commons_images.py: a topic ended short of images (not a crash)
FETCH_TAIL_LINES = 15     # its last lines (per-candidate skips, the summary) are logged when it exits non-zero
# rc88: a search a host stopped with HTTP 429 (commons.RATE_LIMITED_EXIT) holds every photo search until the hold the
# fetch script applied ends (its Retry-After included, commons.HOLD_UNTIL_LINE; RATE_LIMIT_HOLD when it did not say):
# the Wikimedia rule is to stop on a 429, never to go round it with the next pass or topic. One hold for the process
# tree (lander ruling R3): kept as a database setting, so the daemon, a run it starts and a restarted daemon all hold
# it, and taken with this process's own commons hold (a Telegram Fetch is made in the daemon's process).
RATE_LIMIT_SETTING = "wikimedia-rate-limit-until"   # UTC ISO time
OPENALEX_HOLD_SETTING = "openalex-rate-limit-until"   # the same for OpenAlex (free_evidence)
_held_until: datetime | None = None   # the same hold in this process, should the database refuse it


_hold_db: dict = {}   # the database the hold is written to, opened once per path


def _hold_database():
    from . import db
    path = db.DB_PATH
    if path not in _hold_db:
        _hold_db.clear()
        _hold_db[path] = db.PipelineDatabase(path)
    return _hold_db[path]


HOLD_READ_TIMEOUT = 1.0   # s: a locked database never stalls a Wikimedia request for the 30 s busy timeout
_hold_read_warned = False


def _capped_hold(value: object, written: object, now: datetime) -> datetime | None:
    """A stored hold's end, at most commons.RATE_LIMIT_HOLD_MAX after it was written (rc89: rc88 stored whatever a
    Retry-After said); counted from its writing, so reading it never moves it. None for no hold: an unreadable value,
    or one too long whose writing time cannot be read or is still to come (the next 429 holds again)."""
    from .commons import RATE_LIMIT_HOLD_MAX
    cap = timedelta(seconds=RATE_LIMIT_HOLD_MAX)
    try:
        at = datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None:
        return None
    try:
        since = datetime.fromisoformat(str(written or ""))
        since = since if since.tzinfo else since.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        since = None
    if since is None or since > now:
        return at if at <= now + cap else None
    return min(at, since + cap)


def clean_stored_hold() -> None:
    """At a start (main.main): a stored hold over the cap is rewritten to its capped end, and said once. The readers
    cap it anyway; this leaves no such value behind. Only the value read is replaced, never a newer hold."""
    from . import db
    if not Path(db.DB_PATH).is_file():
        return
    try:
        with _hold_database()._conn() as conn:
            row = conn.execute("SELECT value, updated_at FROM settings WHERE key = ?", (RATE_LIMIT_SETTING,)).fetchone()
            ends = _capped_hold(row[0], row[1], datetime.now(UTC)) if row and row[0] else None
            kept = ends.isoformat() if ends else ""
            if row and row[0] and kept != row[0]:
                conn.execute("UPDATE settings SET value = ? WHERE key = ? AND value = ?",
                             (kept, RATE_LIMIT_SETTING, row[0]))
                log.warning("The stored Wikimedia hold (until %s) was longer than any kept: it ends %s.", row[0],
                            kept or "now")
    except Exception as e:  # noqa: BLE001 - the readers cap it
        log.warning("The stored rate limit hold could not be checked: %s", e)


def _stored_hold(setting: str = RATE_LIMIT_SETTING) -> datetime | None:
    """A shared hold's end (Wikimedia's, or `setting`'s; capped: _capped_hold): read-only, with a short timeout (commons
    asks at each Wikimedia request). A database that cannot be read holds nothing more than this process's own hold;
    that is said once per process."""
    global _hold_read_warned
    import sqlite3

    from . import db
    path = Path(db.DB_PATH)
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=HOLD_READ_TIMEOUT)
        try:
            row = conn.execute("SELECT value, updated_at FROM settings WHERE key = ?", (setting,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as e:
        if not _hold_read_warned:
            _hold_read_warned = True
            log.warning("The shared rate limit hold could not be read (%s); only this process's own holds apply.", e)
        return None
    return _capped_hold(row[0], row[1], datetime.now(UTC)) if row else None


LONG_HOLD_SECONDS = 3600


def long_hold(db) -> datetime | None:
    """The end of a shared Wikimedia hold that runs, and was longer than an hour when it was set, else None
    (notice_conditions: a day without photo searches is never silent)."""
    with db._conn() as conn:
        row = conn.execute("SELECT value, updated_at FROM settings WHERE key = ?", (RATE_LIMIT_SETTING,)).fetchone()
    now = datetime.now(UTC)
    ends = _capped_hold(row[0], row[1], now) if row else None
    if ends is None or ends <= now:
        return None
    try:
        since = datetime.fromisoformat(str(row[1]))
        since = min(since if since.tzinfo else since.replace(tzinfo=UTC), now)
    except (TypeError, ValueError):
        since = now
    return ends if (ends - since).total_seconds() > LONG_HOLD_SECONDS else None


def _store_hold(until: datetime, *, received: bool = True) -> None:
    """Keeps a Wikimedia hold's end for every process (RATE_LIMIT_SETTING; the later end wins) and in this one, at
    most commons.RATE_LIMIT_HOLD_MAX from now (a fetch script's line is read as it stands)."""
    global _held_until
    from .commons import RATE_LIMIT_HOLD_MAX
    from . import commons_pause
    now = datetime.now(UTC)
    until = min(until, now + timedelta(seconds=RATE_LIMIT_HOLD_MAX))
    _held_until = max(until, _held_until or until)
    try:
        with _hold_database()._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value, updated_at FROM settings WHERE key=?", (RATE_LIMIT_SETTING,)).fetchone()
            prior = _capped_hold(row[0], row[1], now) if row and row[0] else None
            if received:
                commons_pause.attribute(conn, rate_limited=True)
            if prior and prior >= _held_until:
                _held_until = prior
            else:
                conn.execute("INSERT OR REPLACE INTO settings (key,value,updated_at) VALUES (?,?,?)",
                             (RATE_LIMIT_SETTING, _held_until.isoformat(), now.isoformat()))
    except Exception as e:  # noqa: BLE001 - this process still holds it (_held_until)
        log.warning("The rate limit hold could not be kept: %s", e)


def _store_openalex_hold(until: datetime) -> None:
    """Keeps an OpenAlex hold's end for every process; the later end wins (free_evidence keeps its own on an error)."""
    _hold_database().set_setting(OPENALEX_HOLD_SETTING, max(
        t for t in (until, _stored_hold(OPENALEX_HOLD_SETTING)) if t is not None).isoformat())


def register_holds() -> None:
    """rc88 fix round 2 (ruling 1): a Wikimedia 429 met anywhere in a process that imports this module (the daemon's
    Telegram Fetch, a run's beat images, Wikipedia and Wikidata reads, the fetch script) is kept for every process,
    and each of them asks Wikimedia nothing while it lasts (commons.share_holds). OpenAlex's refusals are kept the same
    way, apart from Wikimedia's (free_evidence.share_openalex_hold)."""
    from . import commons, free_evidence
    commons.share_holds(_store_hold, _stored_hold)
    free_evidence.share_openalex_hold(_store_openalex_hold, lambda: _stored_hold(OPENALEX_HOLD_SETTING))


def rate_limit_hold(now=None) -> datetime | None:
    """When the photo searches held after a 429 may start again, or None when none is held: the later of the hold a
    fetch subprocess reported or any process met (RATE_LIMIT_SETTING) and this process's own Wikimedia hold
    (commons.hold_ends). A museum host's 429 holds only that host, in its process."""
    from .commons import hold_ends
    now = now or datetime.now(UTC)
    ends = [t for t in (_stored_hold(), _held_until, hold_ends()) if t is not None and now < t]
    return max(ends) if ends else None


def _reported_hold(out: str) -> datetime | None:
    """The hold end the fetch script printed (commons.HOLD_UNTIL_LINE), or None."""
    from .commons import HOLD_UNTIL_LINE
    for line in reversed(out.splitlines()):
        if line.strip().startswith(HOLD_UNTIL_LINE):
            try:
                at = datetime.fromisoformat(line.strip()[len(HOLD_UNTIL_LINE):].strip())
            except ValueError:
                return None
            return at if at.tzinfo is not None else None
    return None


# A different thread may fetch a different topic while this caller looks at its results.
_downloads_made = contextvars.ContextVar("downloads_made", default=0)
_fetch_rate_limited = contextvars.ContextVar("photo_fetch_interrupted", default=False)
_search_rests_until: datetime | None = None   # rc92: Commons' search told a fetch it was too busy (commons.busy_error)


def search_rests() -> datetime | None:
    """When Commons' search, too busy at its last question, may be asked again, or None: what a fetch subprocess
    reported and the shared pause. Categories and downloads wait as well."""
    from .commons import search_rest_seconds
    now = datetime.now(UTC)
    own = now + timedelta(seconds=search_rest_seconds())
    ends = [t for t in (_search_rests_until, own) if t is not None and t > now]
    return max(ends) if ends else None


LISTED_AT = "pool_listed_at"   # in a set's credits.json: when its categories were read and still left it short
LIST_AGAIN_DAYS = 7
TRIED_AT = "pool_tried_at"   # when a fetch last ended cut short and added nothing: only the night's order reads it
# While a run chooses its topic, a day with none ready lists categories for this long in all: the run then starts within
# main.SEARCH_WAIT_LIMIT and keeps its slot. A listing is not begun with less than LISTING_LEAST left.
LISTING_LIMIT, LISTING_LEAST = timedelta(minutes=15), timedelta(minutes=2)


def _listing_left() -> timedelta | None:
    """How long the run that is choosing its topic may still list categories, or None when no run is choosing."""
    until = _choosing.get()
    return until - datetime.now(UTC) if until else None


def listing_due(topic: dict[str, Any], credits: dict, now=None) -> bool:
    """Whether the topic has categories to list when Commons is available
    (photo_queries.can_list) and they were not read to too little within LIST_AGAIN_DAYS. Never past a choosing run's
    LISTING_LIMIT."""
    from .photo_queries import can_list
    from .topic_store import read_queries
    from . import commons_pause
    if search_rests() or commons_pause.paused() or rate_limit_hold():
        return False
    if (left := _listing_left()) is not None and left < LISTING_LEAST:
        return False
    listed = _fetched_at(credits, LISTED_AT)
    return (listed is None or (now or datetime.now(UTC)) - listed >= timedelta(days=LIST_AGAIN_DAYS)) \
        and can_list(topic, read_queries(TOPICS_DIR / "image_queries.json").get(topic["id"]))


class SearchStopped(Exception):
    """A picture search was ended before its end because something else goes first (stop_when)."""


STOP_POLL_SECONDS = 5
_stop: contextvars.ContextVar[Callable[[], object] | None] = contextvars.ContextVar("stop_the_picture_search",
                                                                                  default=None)


@contextlib.contextmanager
def stop_when(asked: Callable[[], object]):
    """Inside, a picture search ends within seconds once `asked()` is true (SearchStopped): it took up to half an hour
    a pass, three passes, and a release waited for it (rc93). The fetch's process is ended as at its time limit: what
    it had saved stays, and the search counts as not made."""
    token = _stop.set(asked)
    try:
        yield
    finally:
        _stop.reset(token)


def search_interrupted() -> bool:
    """An interruption in this caller's most recent search, even if its hold has since expired."""
    return _fetch_rate_limited.get()


def _run_fetch(cmd: list[str], limit: float) -> subprocess.CompletedProcess:
    """The fetch script, to its end, its time limit (TimeoutExpired) or stop_when's (SearchStopped)."""
    asked = _stop.get()
    if asked is None:
        return subprocess.run(cmd, cwd=str(BASE_DIR), timeout=limit, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    if asked():
        raise SearchStopped
    ends = time.monotonic() + limit
    proc = subprocess.Popen(cmd, cwd=str(BASE_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace")
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=max(0.1, min(STOP_POLL_SECONDS, ends - time.monotonic())))
                return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
            except subprocess.TimeoutExpired as exc:
                if asked():
                    raise SearchStopped from None
                if time.monotonic() >= ends:
                    # On Windows the readers hand back stdout only once the child has exited.
                    if proc.poll() is None:
                        proc.kill()
                    exc.output, _ = proc.communicate()
                    raise
    finally:
        if proc.poll() is None:   # stopped, out of time, or a fault: it never runs on alone
            proc.kill()
            proc.communicate()


def _fetch(tid: str, assets_dir: Path, target: Optional[int] = None, documentary: bool = False,
           max_downloads: int | None = None, keep_approval: bool = False, listing: bool = False) -> bool:
    """Run the photo search. False only when it was not made: another writer held the pool (POOL_BUSY_EXIT), or a
    host stopped an earlier search with HTTP 429 (rate_limit_hold); a completed short search, a held topic, a failed
    request and a timeout count as made. `documentary`: the documentary's nightly intake (said in the log);
    `max_downloads` caps the pictures it downloads. `keep_approval`: fetch_topic's.
    `listing` is kept for callers with a shorter listing deadline. No mode skips a Commons pause."""
    global _search_rests_until
    from .commons import DOWNLOADS_LINE, LISTED_LINE, RATE_LIMIT_HOLD, RATE_LIMITED_EXIT, SEARCH_RESTS_LINE
    _downloads_made.set(0)
    _fetch_rate_limited.set(False)
    if held := rate_limit_hold():
        _fetch_rate_limited.set(True)
        log.info("Photo search for %s not made: a host asked us to slow down (HTTP 429); held until %s UTC.", tid,
                 held.strftime("%d %b %H:%M"))
        return False
    from . import commons_pause
    if commons_pause.paused():
        _fetch_rate_limited.set(True)
        log.info("Photo search for %s not made. %s", tid, commons_pause.PAUSED)
        return False
    if rests := search_rests():
        _fetch_rate_limited.set(True)
        log.info("Photo search for %s not made: Commons' search is too busy; left alone until %s UTC.", tid,
                 rests.strftime("%H:%M"))
        return False
    cmd = [sys.executable, str(BASE_DIR / "scripts" / "fetch_commons_images.py"), "--topic-id", tid,
           "--out-dir", str(assets_dir)]
    if target:
        cmd += ["--target-images", str(target)]
    if max_downloads is not None:
        cmd += ["--max-downloads", str(max(0, max_downloads))]
    if keep_approval:
        cmd += ["--keep-approval"]
    if attempt := commons_pause.WORKER.get():
        cmd += ["--worker-attempt", attempt]
    log.info("Fetching photos for %s%s%s.", tid, f" (up to {target})" if target else "",
             " for its documentary" if documentary else "")
    limit, left = FETCH_TIMEOUT, _listing_left()
    if listing and left is not None:
        limit = min(limit, max(1, left.total_seconds()))
    try:
        done = _run_fetch(cmd, limit)
    except SearchStopped:
        log.info("Fetching photos for %s was ended: something else goes first.", tid)
        raise
    except subprocess.TimeoutExpired as exc:
        log.warning("Fetching photos for %s timed out.", tid)
        _downloads_made.set(max_downloads or 0)   # not known: counted as all it was allowed
        out = exc.output.decode(errors="replace") if isinstance(exc.output, bytes) else exc.output or ""
        _fetch_rate_limited.set(bool(listing or commons_pause.PAUSE_LINE in out.splitlines()
                                     or search_rests() or rate_limit_hold() or commons_pause.paused()))
        return True
    out = str(getattr(done, "stdout", "") or "")
    # the pool fetch's museum summary (src/museum_sources.FetchSession.summary) and what became of the photos held
    # for a licence never confirmed at its source (scripts/fetch_commons_images.reconfirm_held)
    for line in out.splitlines():
        if line.strip().startswith(("Museum sources for ", "Held photo licences for ", LISTED_LINE)):
            log.info("%s", line.strip())
        elif line.strip().startswith(DOWNLOADS_LINE) and line.strip()[len(DOWNLOADS_LINE):].isdigit():
            _downloads_made.set(int(line.strip()[len(DOWNLOADS_LINE):]))
        elif line.strip() == commons_pause.PAUSE_LINE:
            _fetch_rate_limited.set(True)
        elif line.strip().startswith(SEARCH_RESTS_LINE) and line.strip()[len(SEARCH_RESTS_LINE):].isdigit():
            _search_rests_until = datetime.now(UTC) + timedelta(seconds=int(line.strip()[len(SEARCH_RESTS_LINE):]))
            _fetch_rate_limited.set(True)   # cut short: a search that added nothing is not an empty one
    if done.returncode:
        meaning = {FETCH_SHORT_EXIT: " (short of images)", POOL_BUSY_EXIT: " (the photo set was busy)",
                   RATE_LIMITED_EXIT: " (rate limited: no photo search is made until the hold ends)"}
        meaning = meaning.get(done.returncode, "")
        tail = "\n".join(out.strip().splitlines()[-FETCH_TAIL_LINES:])
        err = (done.stderr or "").strip()
        log.warning("Fetching photos for %s ended with exit %s%s. Its last output:\n%s%s", tid, done.returncode,
                    meaning, tail or "(none)", f"\nstderr: {err[-300:]}" if err else "")
    if done.returncode == RATE_LIMITED_EXIT:
        _fetch_rate_limited.set(True)   # cut by a hold: a search that added nothing is not an empty search
        _store_hold(_reported_hold(out) or datetime.now(UTC) + timedelta(seconds=RATE_LIMIT_HOLD), received=False)
    return done.returncode != POOL_BUSY_EXIT


def _fetched_at(credits: dict, key: str = "pool_fetched_at") -> datetime | None:
    try:
        fetched = datetime.fromisoformat(str(credits.get(key) or ""))
    except (TypeError, ValueError):
        return None
    return fetched if fetched.tzinfo is not None else None


WANTED_AT = "pool_more_wanted_at"   # rc98: a video of the topic had a line no picture could show; a search since ends it


def want_more(topic_id: str, assets_dir: Path | None = None) -> bool:
    """Notes in an automatic set that a video needed more than it has (refresh_due); False where that changes nothing:
    you decided on the set, or it is full."""
    from .image_review import MAX_PHOTOS, taking_place
    folder = (assets_dir or ASSETS_DIR) / topic_id
    with pool_lock(folder):
        record = _load_pool(folder)
        if record.get("reviewed_by") == "operator" or len(taking_place(record.get("images", []))) >= MAX_PHOTOS:
            return False
        record[WANTED_AT] = datetime.now(UTC).isoformat()
        save_credits(folder, record)
    return True


def _more_wanted(credits: dict) -> bool:
    fetched, wanted = _fetched_at(credits), _fetched_at(credits, WANTED_AT)
    return wanted is not None and (fetched is None or fetched < wanted)


def refresh_due(credits: dict, now=None) -> bool:
    """An automatic pool with fewer than PHOTO_POOL_REFRESH_BELOW usable photos gets a new search once its last
    recorded fetch is PHOTO_POOL_REFRESH_DAYS old, or when no fetch was ever recorded, and any since a video needed
    more (want_more); a human decision stands."""
    from . import config
    from .image_review import usable_photos
    if credits.get("reviewed_by") == "operator":
        return False
    if _more_wanted(credits):
        return True
    fetched = _fetched_at(credits)
    if len(usable_photos(credits.get("images", []))) >= config.PHOTO_POOL_REFRESH_BELOW:
        return False
    return fetched is None or (now or datetime.now(UTC)) - fetched >= timedelta(days=config.PHOTO_POOL_REFRESH_DAYS)


def fetched_recently(credits: dict, now=None) -> bool:
    """A fetch is recorded within PHOTO_POOL_REFRESH_DAYS: a search again now would find what that one found."""
    from . import config
    fetched = _fetched_at(credits)
    return fetched is not None and (now or datetime.now(UTC)) - fetched < timedelta(days=config.PHOTO_POOL_REFRESH_DAYS)


# None, or while a run chooses its topic the time its category listings end (LISTING_LIMIT)
_choosing: contextvars.ContextVar = contextvars.ContextVar("choosing_the_next_topic", default=None)


@contextlib.contextmanager
def choosing():
    """While production chooses its next topic: a set the month's search left empty-handed is not searched again
    (searched_empty_recently). A topic asked for by name is, as before."""
    token = _choosing.set(datetime.now(UTC) + LISTING_LIMIT)
    try:
        yield
    finally:
        _choosing.reset(token)


def searched_empty_recently(credits: dict, now=None) -> bool:
    """The last recorded search added no photo and is younger than PHOTO_POOL_RETRY_HOURS: it is not made again before
    then (production 2026-12-18: each run start and the daily run searched every thin topic again). A stamp in the
    future (a clock that moved) holds nothing. The bot's Fetch is not held by this."""
    from . import config
    fetched, added = _fetched_at(credits), credits.get("pool_fetch_added")
    if type(added) is not int or added != 0 or fetched is None:
        return False
    if _choosing.get() and (ended := _fetched_at(credits, "pool_search_complete_at")) is not None:
        from .topic_intake import SEARCH_AGAIN_DAYS, rule_search_due
        rested = (now or datetime.now(UTC)) - ended
        if timedelta(0) <= rested < timedelta(days=SEARCH_AGAIN_DAYS) and not rule_search_due(credits):
            return True   # rc92: this month's search ran to its end, and the last one added nothing
    return timedelta(0) <= (now or datetime.now(UTC)) - fetched < timedelta(hours=config.PHOTO_POOL_RETRY_HOURS)


def documentary_refresh_due(credits: dict, photos: int | None, now=None) -> bool:
    """doc-adaptive: a documentary candidate's automatic pool (documentary_length.photo_target `photos`) with fewer
    usable photos than its documentary needs gets a search for them once per PHOTO_POOL_REFRESH_DAYS (recorded as
    pool_doc_fetched_at, apart from the Reel's pool_fetched_at). A search for a Reel-size pool did not ask for them,
    so it does not count. A human decision stands; a topic that is not a candidate (None) is never due."""
    from . import config
    from .image_review import usable_photos
    if photos is None or credits.get("reviewed_by") == "operator" \
            or len(usable_photos(credits.get("images", []))) >= photos:
        return False
    fetched = _fetched_at(credits, "pool_doc_fetched_at")
    return fetched is None or (now or datetime.now(UTC)) - fetched >= timedelta(days=config.PHOTO_POOL_REFRESH_DAYS)


# rc88 (lander ruling D): the documentary's nightly work (its photo refresh) starts in the night pass
# that main's prebuild_fact_sheets begins at NIGHTLY_HOUR, never later than DOC_LAST_START before the daily run
# (SCHEDULE_DAILY_RUN_TIME, the daemon's run time: 05:00 for 07:00), and a step of it starts only if its time budget
# ends before the run. A nightly pass the scheduler's misfire grace starts late does the Reel's refresh only.
NIGHTLY_HOUR = 3
DOC_LAST_START = timedelta(hours=2)
# rc88 fix round 2 (ruling 5): the documentary's photo search downloads originals (as every fetch does), at most this
# many a night; renditions are the fetcher row's decision (a listed Wikimedia thumbnail step), for every fetch.
DOC_DOWNLOADS_PER_NIGHT = 40
# A documentary pass's time: its fetch (FETCH_TIMEOUT) and the vision review of what it downloaded (ruling 3). Not
# measured apart: the logs record a fetch and its review together (5-7 min for a 16-20 photo pool, 2026-12-07..19),
# so a conservative 10 s a photo (a 12-photo call taking 2 min on the free tier) is budgeted.
REVIEW_SECONDS_PER_PHOTO = 10
# rc88 (lander ruling R2): the night's documentary intake keeps the pre-flight minimum free (ops.PreFlightHealthChecker,
# what a run needs) after its own worst case: DOC_DOWNLOADS_PER_NIGHT originals at about 20 MB (production's largest
# photo measured 16.9 MB).


def documentary_space_headroom_gb() -> float:
    """One night's documentary intake at most (GiB), from its caps (fix round 3): DOC_DOWNLOADS_PER_NIGHT downloads at
    COMMONS_DOWNLOAD_MAX_MB."""
    from . import config
    return DOC_DOWNLOADS_PER_NIGHT * config.COMMONS_DOWNLOAD_MAX_MB / 1024


def _now() -> datetime:
    return datetime.now(UTC)


def _night(now: datetime) -> tuple[datetime, datetime]:
    """(now, the daily run that ends this night's pass), both in the daemon's time zone."""
    from . import config
    from .local_time import zone
    local = now.astimezone(zone())
    start = local.replace(hour=NIGHTLY_HOUR, minute=0, second=0, microsecond=0)
    if local < start:
        start -= timedelta(days=1)
    hour, minute = (int(x) for x in config.DAILY_RUN_TIME.split(":"))
    run = start.replace(hour=hour, minute=minute)
    return local, run if run > start else run + timedelta(days=1)


def documentary_window(now: datetime | None = None) -> datetime | None:
    """The daily run's start while tonight's documentary work may still start (NIGHTLY_HOUR to DOC_LAST_START before
    the run), else None."""
    local, run = _night(now or _now())
    return run if local <= run - DOC_LAST_START else None


def documentary_step_fits(seconds: float, now: datetime | None = None) -> bool:
    """Whether a documentary step of `seconds` started now ends before the daily run that ends this night's pass."""
    local, run = _night(now or _now())
    return local + timedelta(seconds=seconds) <= run


def documentary_pass_seconds(downloads: int) -> float:
    """One documentary pass's budget: its fetch and the review of the at most `downloads` photos it brings."""
    return FETCH_TIMEOUT + max(0, downloads) * REVIEW_SECONDS_PER_PHOTO


def documentary_space_short(path: Path | None = None) -> str | None:
    """Why the night's documentary intake is skipped for disk space (one line), or None when it has room: the
    pre-flight minimum plus documentary_space_headroom_gb free where the topics' assets are kept."""
    from .ops import PreFlightHealthChecker
    minimum = PreFlightHealthChecker().min_disk_gb
    where = Path(path or ASSETS_DIR)
    while not where.exists() and where.parent != where:
        where = where.parent
    try:
        free = shutil.disk_usage(str(where)).free / 1024 ** 3
    except OSError as e:
        return f"its free disk space could not be read ({e})"
    headroom = documentary_space_headroom_gb()
    if free >= minimum + headroom:
        return None
    return (f"{free:.1f} GB free, under the {minimum + headroom:.1f} GB it keeps (the {minimum:g} GB a run needs and "
            f"{headroom:.1f} GB for one night's documentary photos)")


DOC_SPACE_NOTICE = "documentary-space-short"   # when the disk-full notice was sent ("" once there is room again)


def documentary_space_notice(db, notify, path: Path | None = None) -> str | None:
    """The nightly pass's word on disk room (rc88 ruling R2): with documentaries on and the disk too full for their
    intake (documentary_space_short), one log line a night and one notice until it has room again, when the notice is
    closed. Returns the reason, None when there is room. The intake itself skips (documentary_refresh_pick checks
    the same room)."""
    import html

    from . import config, notifications
    if not config.documentary_enabled():
        return None
    short = documentary_space_short(path)
    if short is None:
        if db.get_setting(DOC_SPACE_NOTICE):
            db.set_setting(DOC_SPACE_NOTICE, "")
            notifications.resolve(db, DOC_SPACE_NOTICE)
        return None
    log.warning("No documentary photo search tonight: %s.", short)
    if not db.get_setting(DOC_SPACE_NOTICE):
        db.set_setting(DOC_SPACE_NOTICE, _now().isoformat())
        notify("💽 <b>The disk is nearly full</b>\n\n"
               f"{html.escape(short)}. Make room. Until then no pictures are looked for at night for long videos; "
               "Reels go on.",
               group="needs", key=DOC_SPACE_NOTICE)
    return short


def documentary_refresh_pick(topics: Iterable[dict[str, Any]], assets_dir: Path | None = None,
                             now: datetime | None = None) -> str | None:
    """rc88 (lander ruling Q3, 2026-12-20): the one topic among the nightly pass's `topics` whose refresh aims at its
    documentary tonight, the first documentary candidate (documentary_length.photo_target) whose documentary search is
    due (documentary_refresh_due); None when there is none. Only the daemon's nightly pass searches for a documentary,
    and only with COMMONS_CONTACT set (Wikimedia's User-Agent policy), no host's 429 held (rate_limit_hold), inside
    the night's window (documentary_window) and with the disk room it keeps (documentary_space_short: the nightly
    pass says why, once)."""
    from . import config
    from .documentary_length import photo_target
    if rate_limit_hold() or documentary_window(now) is None or documentary_space_short(assets_dir):
        return None
    for topic in topics:
        target = photo_target(topic["id"])
        if target is None:
            continue
        try:
            credits = load_credits((assets_dir or ASSETS_DIR) / topic["id"])
        except PHOTO_RECORD_ERRORS:
            continue
        if documentary_refresh_due(credits, target):
            if not config.COMMONS_CONTACT:
                log.info("No documentary photo search tonight for %s: COMMONS_CONTACT is not set.", topic["id"])
                return None
            return topic["id"]
    return None


def shot_quotas_met(images: list[dict]) -> bool:
    """The fetch target for shot variety: at least three verified shot classes among the usable photos and none
    over half of them. "unknown" is not a class. A target only: a pool that misses it stays ready."""
    from collections import Counter

    from .image_review import usable_photos
    from .photo_pool import SHOT_CLASSES, shot_class

    usable = usable_photos(images)
    known = Counter(c for c in (shot_class(image) for image in usable) if c in SHOT_CLASSES)
    if len(known) < 3:
        return False
    return max(known.values()) <= (len(usable) + 1) // 2


def ensure_pool(topic: dict[str, Any], assets_dir: Path | None = None, beats=None, refresh: bool = False,
                documentary: bool = False) -> bool:
    """See _ensure_pool. A pool another writer holds (a fetch, a screening) is not ready now: the topic is passed
    over, never the run failed (TG-G3 review R3: PoolBusy failed the scheduled run's topic selection)."""
    _fetch_rate_limited.set(False)
    try:
        return _ensure_pool(topic, assets_dir, beats, refresh, documentary)
    except PoolBusy:
        log.info("Photo pool for %s: its photos are being fetched or checked right now; passed over.", topic["id"])
        return False


def pool_busy(folder: Path) -> bool:
    """Whether another writer holds the pool right now."""
    try:
        with pool_lock(folder, wait=0):
            return False
    except PoolBusy:
        return True


def _ensure_pool(topic: Dict[str, Any], assets_dir: Optional[Path] = None, beats=None, refresh: bool = False,
                 documentary: bool = False) -> bool:
    """True when the topic has a pool the video can use, screening, fetching and reviewing it first if needed.
    A pool short of usable photos is topped up, not only an empty or thinned one: an approved pool of 2 Topic
    + 4 Context counted as ready and was never refilled (production 2026-10-28).

    QF-58: the floor is required_photos(beats), at least MIN_SCENE_IMAGES distinct usable photos (one per photo
    beat when the narration's beats are given). A ready pool is used as it is; with `refresh` (the nightly pass) a
    small automatic one is searched again when refresh_due. Up to PHOTO_POOL_FETCH_PASSES fetch/review passes run
    while the pool is short or its shot classes miss shot_quotas_met, stopping at the first pass whose fetch adds no
    photo. Shot quotas are a fetch target only
    (decisions/QF-58-gate.md): a pool at the floor stays ready without them. A pool at the floor that was fetched
    within the refresh period is not searched again for more beats or for quotas (that search found what there is),
    so the run-start cost is at most one bounded refill per refresh period. A pool still short after a search within
    the period gets one search per call, not PHOTO_POOL_FETCH_PASSES, and none within PHOTO_POOL_RETRY_HOURS of a
    search that added nothing (searched_empty_recently). A human decision is never refetched, except by the nightly
    pass where only the share-alike rule left the set you approved short (`yours` below). A short set an older rule of
    the review judged is first judged once more (rc95, image_review.rating_due).

    doc-adaptive: the nightly refresh of the night's documentary candidate (`documentary`, documentary_refresh_pick:
    one a night) also aims at the usable photos its documentary needs at DOC_TARGET_MINUTES
    (documentary_length.photo_target), once per refresh period (documentary_refresh_due), through the same fetch, review
    and rights gates. Readiness, and so the Reel, still counts MIN_SCENE_IMAGES; a run start (refresh False) never
    searches for the documentary, and every other topic is refreshed exactly as before. A search a host stopped with
    HTTP 429 ends the passes (rate_limit_hold). rc88 review fixes: the documentary's searches download
    at most DOC_DOWNLOADS_PER_NIGHT originals (_fetch `max_downloads`); the first starts inside the night's window and
    each only if its fetch and review end before the daily run (documentary_pass_seconds); its search
    is recorded for the period only when its passes end on their own."""
    from . import config
    from .image_review import (
        MAX_PHOTOS,
        rating_due,
        readiness,
        required_photos,
        review_pool,
        screen_unchecked,
        short_by_rule,
        taking_place,
        usable_photos,
    )
    from .topic_intake import SEARCH_COMPLETE, last_complete_search, missed_search_from
    assets_dir = assets_dir or ASSETS_DIR
    tid = topic["id"]
    folder = assets_dir / tid
    credits = _load_pool(folder)
    need = required_photos(beats)
    doc_photos = None
    if refresh and documentary:
        from .documentary_length import photo_target
        doc_photos = photo_target(tid)
    doc_due = documentary_refresh_due(credits, doc_photos)
    doc_left = DOC_DOWNLOADS_PER_NIGHT   # rc88 fix round 2 (ruling 5): originals a night, at most
    # rc88 ruling D, fix round 2 (ruling 3): the first documentary pass starts inside the night's window, and each one
    # only if its fetch and its review end before the daily run
    if doc_due and (documentary_window() is None or not documentary_step_fits(documentary_pass_seconds(doc_left))):
        log.info("No documentary photo search for %s: past the night's window.", tid)
        doc_due = False
    doc_cut = False   # cut by the window, the nightly download cap or a 429: its period is not recorded as searched
    doc_made = False  # a documentary search was made in this call (fix round 3: a busy pool or no search is none)

    def doc_done() -> None:
        """The documentary's passes ended on their own: its search is recorded for the refresh period (ruling 4)."""
        with pool_lock(folder):
            record = _load_pool(folder)
            record["pool_doc_fetched_at"] = datetime.now(UTC).isoformat()
            save_credits(folder, record)

    def seeking() -> bool:
        """rc97: a topic that is not made without the picture it asks for gets one search for it each rest period."""
        start = missed_search_from(credits) if refresh else None
        return start is not None and start <= datetime.now(UTC)

    def settled() -> bool:
        # A run start never searches or re-reviews a ready set (production 2026-12-17: a vision-approved set of 9-11
        # photos was searched and re-judged at each run start and lost the approval of the topic it was to make).
        if doc_due or seeking() or (refresh and fitting.unopened(credits.get("images", []))):
            return False
        if pool_ready(tid, assets_dir, beats) and (not refresh or credits.get("reviewed_by") == "operator"
                                                   or not refresh_due(credits)):
            return True
        return pool_ready(tid, assets_dir) and not refresh_due(credits) and fetched_recently(credits)

    # rc95: a short set judged by an older rule, or a ready one whose look was not whole, is judged once more before it
    # is used or anything is downloaded, whenever it was last searched; a run that is choosing its topic does so only
    # within its listing time.
    if fitting.look(topic, folder):   # rc104: whether they count, asked once of those judged before that question
        credits = _load_pool(folder)
    if rating_due(credits, folder, topic) and ((left := _listing_left()) is None or left >= LISTING_LEAST):
        log.info("Photo pool for %s, rated again: %s.", tid, review_pool(topic, folder, again=True)["status"])
        credits = _load_pool(folder)
    if settled():
        return True
    if readiness(credits.get("images", []), bool(credits.get("reviewed")), need=need)["pending"]:
        # Approved, with photos never looked at (added later, or approved by you before screening): the run
        # would screen them first, so they are screened here and the pool judged on the result.
        screen_unchecked(topic, folder)
        credits = _load_pool(folder)
        if settled():
            return True
    # rc92: a set you approved that only the share-alike rule left short is searched by the nightly pass. Your approval
    # and your photos stay as they are; a found photo is added and looked at, and used only when that look accepts it.
    yours = refresh and credits.get("reviewed") is True and credits.get("reviewed_by") == "operator" \
        and (short_by_rule(credits.get("images", [])) or fitting.search_due(credits))
    if credits.get("reviewed_by") == "operator" and not yours:
        log.info("Photo pool for %s: %s.", tid, not_ready_reason(tid, assets_dir))
        return pool_ready(tid, assets_dir)  # the operator held, rejected or approved it; that decision stands
    # Extra passes only when no search is recorded within the refresh period; a pool searched in the period gets
    # one search per call, as before QF-58 (a not-ready pool is called at each run start it ranks ahead and nightly).
    reel_passes = 1 if fetched_recently(credits) else config.PHOTO_POOL_FETCH_PASSES
    passes = config.PHOTO_POOL_FETCH_PASSES if doc_due else reel_passes
    for attempt in range(passes):
        if attempt and doc_due and (doc_left <= 0 or not documentary_step_fits(documentary_pass_seconds(doc_left))):
            log.info("Documentary photo search for %s stopped: %s.", tid,
                     "tonight's downloads are used" if doc_left <= 0 else "the daily run is near")
            doc_due, doc_cut = False, True
            if attempt >= reel_passes:
                break
        images = credits.get("images", [])
        r = readiness(images, bool(credits.get("reviewed")), need=need)
        gap = max(0, r["need"] - r["usable"] - r["unchecked_usable"])  # missing even if every unchecked photo passes
        before = {image.get("source_sha256") or image.get("file") for image in images}
        added: set = set()
        held = len(taking_place(images))   # as the fetcher counts them: a share-alike photo takes no place
        more = 4 if _more_wanted(credits) else 0
        target = min(MAX_PHOTOS, max(TARGET_POOL, need, held + 2 * gap + 2 * attempt + more))
        doc_gap = max(0, doc_photos - r["usable"] - r["unchecked_usable"]) if doc_due else 0
        if doc_gap:   # two candidates per photo the documentary lacks, at most twice what it needs in all
            target = max(target, min(2 * doc_photos, held + 2 * doc_gap + 2 * attempt))
        # rc97: looked for first, while the set waits for it; rc104: so is a picture that can open the video
        unseen = holding(credits) or seeking() or fitting.unopened(images)
        if (held < target or refresh_due(credits) or gap or doc_gap or unseen or not shot_quotas_met(images)) \
                and not searched_empty_recently(credits):
            # Two candidates per missing photo, as about half of the fetched ones show the topic itself, within
            # what one review looks at; an empty or thinned pool is refilled to the fetcher's pool size. The
            # search is recorded whatever its result, so a failing or timed-out search is not repeated at every
            # run start for a pool that is ready; with it, how many photos it added.
            # the documentary's mode: at most the night's remaining downloads
            mode = {"documentary": True, "max_downloads": doc_left} if doc_gap else {}
            if yours:
                mode["keep_approval"] = True
            searched = last_complete_search(credits)
            fetched = _fetch(tid, assets_dir, target if held >= TARGET_POOL or doc_gap else None, **mode)
            if doc_gap:
                doc_left -= _downloads_made.get()
            recorded = False
            if fetched:   # a search not made (the pool was busy) is left unrecorded
                with pool_lock(folder):
                    credits = _load_pool(folder)
                    added = {image.get("source_sha256") or image.get("file") for image in credits.get("images", [])} - before
                    # cut by a Wikimedia hold with nothing added: not an empty search (searched_empty_recently would
                    # hold the pool for PHOTO_POOL_RETRY_HOURS after a 10-minute hold); the last record stands
                    if added or not search_interrupted():
                        # rc92: whether a search ran to its end is the fetch script's to say (topic_intake); one that
                        # was cut short, failed or timed out leaves the last complete one standing, or none
                        credits.setdefault(SEARCH_COMPLETE, searched.isoformat() if searched else "")
                        credits["pool_fetched_at"] = datetime.now(UTC).isoformat()
                        credits["pool_fetch_added"] = len(added)
                        recorded = True
                    else:
                        credits[TRIED_AT] = datetime.now(UTC).isoformat()   # others go first the next night
                    save_credits(folder, credits)
            else:
                credits = _load_pool(folder)
            if doc_gap:
                doc_made = doc_made or recorded
        # Only photos without a verdict are sent (image_review.review_pool): a pass that added none asks no model.
        if yours:
            log.info("Photo pool for %s, approved by you: %d new photo(s) looked at; %s.", tid,
                     screen_unchecked(topic, folder), not_ready_reason(tid, assets_dir))
        else:
            summary = review_pool(topic, folder)
            log.info("Photo pool for %s: %s (%s kept; %s).", tid, summary["status"], summary["kept"],
                     not_ready_reason(tid, assets_dir))
        credits = _load_pool(folder)
        images = credits.get("images", [])
        if search_interrupted():
            # A museum may have added photos after a refusal, even after the hold expired. Keep the pictures
            # and finish this attempt. The next pass needs a fresh budget and its own request identity.
            doc_cut = doc_cut or doc_due
            break
        if doc_due:   # the documentary's extra passes look for its photos only, never for the Reel's shot quotas
            if pool_ready(tid, assets_dir, beats) and len(usable_photos(images)) >= doc_photos \
                    and (shot_quotas_met(images) or attempt + 1 >= reel_passes):
                if doc_made:
                    doc_done()
                return True
        elif pool_ready(tid, assets_dir, beats) and shot_quotas_met(images):
            return True
        if rate_limit_hold():
            log.info("Wikimedia asked us to slow down (HTTP 429); stopping the refill of %s.", tid)
            doc_cut = doc_cut or doc_due
            break
        if search_rests():
            doc_cut = doc_cut or doc_due
            log.info("Commons is too busy. Stopping the refill of %s.", tid)
            break
        if not added:
            log.info("No fetch added photos for %s; stopping the refill.", tid)
            break
    if doc_made and doc_due and not doc_cut and doc_left > 0:   # a search made, ended on its own: done for the period
        doc_done()
    if not pool_ready(tid, assets_dir, beats):
        return False
    if not shot_quotas_met(credits.get("images", [])):
        log.info("Photo pool for %s is ready; its shot classes miss the variety target (a fetch target only).", tid)
    return True


def first_ready(topics: Iterable[Dict[str, Any]], assets_dir: Optional[Path] = None,
                skipped: Optional[List[Tuple[Dict[str, Any], str]]] = None) -> Optional[Dict[str, Any]]:
    """The first topic (in production order) whose pool is, or can now be made, ready for the video. Each
    topic passed over is logged with its reason and, given a `skipped` list, added to it as (topic, reason)
    so the caller can say so: a run is never started on a pool the video would refuse."""
    for topic in topics:
        try:
            if ensure_pool(topic, assets_dir):
                unseen = ""
                if _choosing.get():
                    folder = (assets_dir or ASSETS_DIR) / topic["id"]
                    credits = _load_pool(folder)
                    unseen = missed(credits) or fitting.holds(credits)
                    if not unseen:
                        photo_views.look(topic, folder)
                        if few := photo_views.short(topic, folder):
                            log.info("%s: %s.", topic["id"], few)
                        # The operator can change the set during either view check.
                        current = _load_pool(folder)
                        unseen = missed(current) or fitting.holds(current)
                        if not unseen and not _readiness(current)["ready"]:
                            unseen = not_ready_reason(topic["id"], assets_dir)
                if not unseen:
                    return topic
                reason = unseen   # rc97: approved just now without what its question asks to see: never by itself
            else:
                reason = not_ready_reason(topic["id"], assets_dir)
        except PHOTO_RECORD_ERRORS as e:   # a damaged set is passed over; a healthy one after it is still chosen (S1-2)
            reason = f"its photo credits are unreadable ({e})"
        log.info("Skipping %s: %s.", topic["id"], reason)
        if skipped is not None:
            skipped.append((topic, reason))
    return None


register_holds()
