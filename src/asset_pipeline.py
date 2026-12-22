"""
src/asset_pipeline.py
=====================
Gets a topic's photo pool ready without waiting for a person: fill it from the licensed sources if
it is short, then have the vision review approve it on merit (src/image_review.py). The operator's
own approval or rejection always stands. Used before each run and nightly for the next topics.
"""

import logging
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .config import ASSETS_DIR, BASE_DIR
from .credits import PHOTO_RECORD_ERRORS, POOL_BUSY_EXIT, PoolBusy, load_credits, pool_lock, save_credits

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
    from .image_review import readiness, required_photos
    credits = _load_pool((assets_dir or ASSETS_DIR) / topic_id)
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
    return f"not approved: {text}"


FETCH_SHORT_EXIT = 2      # scripts/fetch_commons_images.py: a topic ended short of images (not a crash)
FETCH_TAIL_LINES = 15     # its last lines (per-candidate skips, the summary) are logged when it exits non-zero
# rc88: a search a host stopped with HTTP 429 (commons.RATE_LIMITED_EXIT) holds every photo search this process would
# start for this long: the Wikimedia rule is to stop on a 429, never to go round it with the next pass or topic.
_held_until: datetime | None = None


def rate_limit_hold(now=None) -> datetime | None:
    """When the photo searches this process holds after a 429 may start again, or None when none is held."""
    return _held_until if _held_until is not None and (now or datetime.now(UTC)) < _held_until else None


def _fetch(tid: str, assets_dir: Path, target: Optional[int] = None) -> bool:
    """Run the photo search. False only when it was not made: another writer held the pool (POOL_BUSY_EXIT), or a
    host stopped an earlier search with HTTP 429 (rate_limit_hold); a completed short search, a held topic, a failed
    request and a timeout count as made."""
    global _held_until
    from .commons import RATE_LIMIT_HOLD, RATE_LIMITED_EXIT
    if held := rate_limit_hold():
        log.info("Photo search for %s not made: a host asked us to slow down (HTTP 429); held until %s UTC.", tid,
                 held.strftime("%H:%M"))
        return False
    cmd = [sys.executable, str(BASE_DIR / "scripts" / "fetch_commons_images.py"), "--topic-id", tid,
           "--out-dir", str(assets_dir)]
    if target:
        cmd += ["--target-images", str(target)]
    log.info("Fetching photos for %s%s.", tid, f" (up to {target})" if target else "")
    try:
        done = subprocess.run(cmd, cwd=str(BASE_DIR), timeout=FETCH_TIMEOUT, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        log.warning("Fetching photos for %s timed out.", tid)
        return True
    out = str(getattr(done, "stdout", "") or "")
    # the pool fetch's museum summary (src/museum_sources.FetchSession.summary) and what became of the photos held
    # for a licence never confirmed at its source (scripts/fetch_commons_images.reconfirm_held)
    for line in out.splitlines():
        if line.strip().startswith(("Museum sources for ", "Held photo licences for ")):
            log.info("%s", line.strip())
    if done.returncode:
        meaning = {FETCH_SHORT_EXIT: " (short of images)", POOL_BUSY_EXIT: " (the photo set was busy)",
                   RATE_LIMITED_EXIT: " (rate limited: no photo search is made until the hold ends)"}
        meaning = meaning.get(done.returncode, "")
        tail = "\n".join(out.strip().splitlines()[-FETCH_TAIL_LINES:])
        err = (done.stderr or "").strip()
        log.warning("Fetching photos for %s ended with exit %s%s. Its last output:\n%s%s", tid, done.returncode,
                    meaning, tail or "(none)", f"\nstderr: {err[-300:]}" if err else "")
    if done.returncode == RATE_LIMITED_EXIT:
        _held_until = datetime.now(UTC) + timedelta(seconds=RATE_LIMIT_HOLD)
    return done.returncode != POOL_BUSY_EXIT


def _fetched_at(credits: dict, key: str = "pool_fetched_at") -> datetime | None:
    try:
        fetched = datetime.fromisoformat(str(credits.get(key) or ""))
    except (TypeError, ValueError):
        return None
    return fetched if fetched.tzinfo is not None else None


def refresh_due(credits: dict, now=None) -> bool:
    """An automatic pool with fewer than PHOTO_POOL_REFRESH_BELOW usable photos gets a new search once its last
    recorded fetch is PHOTO_POOL_REFRESH_DAYS old, or when no fetch was ever recorded; a human decision stands."""
    from . import config
    from .image_review import usable_photos
    if credits.get("reviewed_by") == "operator" or len(usable_photos(credits.get("images", []))) >= config.PHOTO_POOL_REFRESH_BELOW:
        return False
    fetched = _fetched_at(credits)
    return fetched is None or (now or datetime.now(UTC)) - fetched >= timedelta(days=config.PHOTO_POOL_REFRESH_DAYS)


def fetched_recently(credits: dict, now=None) -> bool:
    """A fetch is recorded within PHOTO_POOL_REFRESH_DAYS: a search again now would find what that one found."""
    from . import config
    fetched = _fetched_at(credits)
    return fetched is not None and (now or datetime.now(UTC)) - fetched < timedelta(days=config.PHOTO_POOL_REFRESH_DAYS)


def searched_empty_recently(credits: dict, now=None) -> bool:
    """The last recorded search added no photo and is younger than PHOTO_POOL_RETRY_HOURS: it is not made again before
    then (production 2026-12-18: each run start and the daily run searched every thin topic again). A stamp in the
    future (a clock that moved) holds nothing. The bot's Fetch is not held by this."""
    from . import config
    fetched, added = _fetched_at(credits), credits.get("pool_fetch_added")
    if type(added) is not int or added != 0 or fetched is None:
        return False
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


def documentary_refresh_pick(topics: Iterable[dict[str, Any]], assets_dir: Path | None = None) -> str | None:
    """rc88 (lander ruling Q3, 2026-12-20): the one topic among the nightly pass's `topics` whose refresh aims at its
    documentary tonight, the first documentary candidate (documentary_length.photo_target) whose documentary search is
    due (documentary_refresh_due); None when there is none. Only the daemon's nightly pass searches for a documentary,
    and only with COMMONS_CONTACT set (Wikimedia's User-Agent policy) and no host's 429 held (rate_limit_hold)."""
    from . import config
    from .documentary_length import photo_target
    if rate_limit_hold():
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
    search that added nothing (searched_empty_recently). A human decision is never refetched.

    doc-adaptive: the nightly refresh of the night's documentary candidate (`documentary`, documentary_refresh_pick:
    one a night) also aims at the usable photos its documentary needs at DOC_TARGET_MINUTES
    (documentary_length.photo_target), once per refresh period (documentary_refresh_due), through the same fetch, review
    and rights gates. Readiness, and so the Reel, still counts MIN_SCENE_IMAGES; a run start (refresh False) never
    searches for the documentary, and every other topic is refreshed exactly as before. A search a host stopped with
    HTTP 429 ends the passes (rate_limit_hold)."""
    from . import config
    from .image_review import (
        MAX_PHOTOS,
        readiness,
        required_photos,
        review_pool,
        screen_unchecked,
        usable_photos,
    )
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

    def settled() -> bool:
        # A run start never searches or re-reviews a ready set (production 2026-12-17: a vision-approved set of 9-11
        # photos was searched and re-judged at each run start and lost the approval of the topic it was to make).
        if doc_due:
            return False
        if pool_ready(tid, assets_dir, beats) and (not refresh or credits.get("reviewed_by") == "operator"
                                                   or not refresh_due(credits)):
            return True
        return pool_ready(tid, assets_dir) and not refresh_due(credits) and fetched_recently(credits)

    if settled():
        return True
    if readiness(credits.get("images", []), bool(credits.get("reviewed")), need=need)["pending"]:
        # Approved, with photos never looked at (added later, or approved by you before screening): the run
        # would screen them first, so they are screened here and the pool judged on the result.
        screen_unchecked(topic, folder)
        credits = _load_pool(folder)
        if settled():
            return True
    if credits.get("reviewed_by") == "operator":
        log.info("Photo pool for %s: %s.", tid, not_ready_reason(tid, assets_dir))
        return pool_ready(tid, assets_dir)  # the operator held, rejected or approved it; that decision stands
    # Extra passes only when no search is recorded within the refresh period; a pool searched in the period gets
    # one search per call, as before QF-58 (a not-ready pool is called at each run start it ranks ahead and nightly).
    reel_passes = 1 if fetched_recently(credits) else config.PHOTO_POOL_FETCH_PASSES
    passes = config.PHOTO_POOL_FETCH_PASSES if doc_due else reel_passes
    for attempt in range(passes):
        images = credits.get("images", [])
        r = readiness(images, bool(credits.get("reviewed")), need=need)
        gap = max(0, r["need"] - r["usable"] - r["unchecked_usable"])  # missing even if every unchecked photo passes
        before = {image.get("source_sha256") or image.get("file") for image in images}
        added: set = set()
        target = min(MAX_PHOTOS, max(TARGET_POOL, need, len(images) + 2 * gap + 2 * attempt))
        doc_gap = max(0, doc_photos - r["usable"] - r["unchecked_usable"]) if doc_due else 0
        if doc_gap:   # two candidates per photo the documentary lacks, at most twice what it needs in all
            target = max(target, min(2 * doc_photos, len(images) + 2 * doc_gap + 2 * attempt))
        if (len(images) < target or refresh_due(credits) or gap or doc_gap or not shot_quotas_met(images)) \
                and not searched_empty_recently(credits):
            # Two candidates per missing photo, as about half of the fetched ones show the topic itself, within
            # what one review looks at; an empty or thinned pool is refilled to the fetcher's pool size. The
            # search is recorded whatever its result, so a failing or timed-out search is not repeated at every
            # run start for a pool that is ready; with it, how many photos it added.
            fetched = _fetch(tid, assets_dir, target if len(images) >= TARGET_POOL or doc_gap else None)
            if fetched:   # only a search that was not made (the pool was busy) is left unrecorded
                with pool_lock(folder):
                    credits = _load_pool(folder)
                    added = {image.get("source_sha256") or image.get("file") for image in credits.get("images", [])} - before
                    credits["pool_fetched_at"] = datetime.now(UTC).isoformat()
                    credits["pool_fetch_added"] = len(added)
                    if doc_gap and not rate_limit_hold():   # a search stopped by a 429 is made again another night
                        credits["pool_doc_fetched_at"] = credits["pool_fetched_at"]
                    save_credits(folder, credits)
            else:
                credits = _load_pool(folder)
        # Only photos without a verdict are sent (image_review.review_pool): a pass that added none asks no model.
        summary = review_pool(topic, folder)
        log.info("Photo pool for %s: %s (%s kept; %s).", tid, summary["status"], summary["kept"],
                 not_ready_reason(tid, assets_dir))
        credits = _load_pool(folder)
        images = credits.get("images", [])
        if doc_due:   # the documentary's extra passes look for its photos only, never for the Reel's shot quotas
            if pool_ready(tid, assets_dir, beats) and len(usable_photos(images)) >= doc_photos \
                    and (shot_quotas_met(images) or attempt + 1 >= reel_passes):
                return True
        elif pool_ready(tid, assets_dir, beats) and shot_quotas_met(images):
            return True
        if rate_limit_hold():
            log.info("A host asked us to slow down (HTTP 429); stopping the refill of %s.", tid)
            break
        if not added:
            log.info("No fetch added photos for %s; stopping the refill.", tid)
            break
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
                return topic
            reason = not_ready_reason(topic["id"], assets_dir)
        except PHOTO_RECORD_ERRORS as e:   # a damaged set is passed over; a healthy one after it is still chosen (S1-2)
            reason = f"its photo credits are unreadable ({e})"
        log.info("Skipping %s: %s.", topic["id"], reason)
        if skipped is not None:
            skipped.append((topic, reason))
    return None


FILM_SEARCH_SETTING = "documentary-film-search:"   # + topic id: when its archive film was last searched (UTC ISO)


def documentary_film_intake(topics: Iterable[dict[str, Any]], db, assets_dir: Path | None = None,
                            now=None, limit: int = 1) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """doc-adaptive: archive film for the documentary candidates (documentary_length.photo_target) among `topics`, the
    nightly pass's next topics: at most `limit` searches a night (rc88: one, as the photo refresh). Each candidate is
    searched once per PHOTO_POOL_REFRESH_DAYS with its photo queries, as the film sheet's Find film searches
    (archive_film.find); what is found waits in footage/pending/ for the operator's choice, and nothing is used before
    it. The search is recorded whatever its result, so an archive that fails is not asked again each night; one an
    archive stopped with HTTP 429 (archive_film.rate_limited) is not recorded, and no other search is made that night.
    Returns (topic, archive_film.find's result) for each search made."""
    from . import archive_film, config
    from .documentary_length import photo_target
    from .topic_store import read_queries
    now = now or datetime.now(UTC)
    made: list[tuple[dict[str, Any], dict[str, Any]]] = []
    specs = None
    for topic in topics:
        tid = topic["id"]
        if len(made) >= limit or archive_film.rate_limited():
            break
        if photo_target(tid) is None:
            continue
        key = FILM_SEARCH_SETTING + tid
        last = _fetched_at({"at": db.get_setting(key)}, "at")
        if last is not None and timedelta(0) <= now - last < timedelta(days=config.PHOTO_POOL_REFRESH_DAYS):
            continue
        if specs is None:
            specs = read_queries(config.TOPICS_DIR / "image_queries.json")   # with this host's own (QF-111)
        spec = specs.get(tid) or {"queries": [topic.get("title", "")], "keywords": [topic.get("title", "")]}
        try:
            result = archive_film.find(topic, spec, assets_dir or ASSETS_DIR)
        except Exception as e:  # noqa: BLE001 - a nightly search never stops the pass; recorded and tried next period
            log.warning("Archive film search for %s failed: %s", tid, e)
            result = {"saved": [], "ask": [], "error": str(e)}
        if not archive_film.rate_limited():
            db.set_setting(key, now.isoformat())
        made.append((topic, result))
    return made
