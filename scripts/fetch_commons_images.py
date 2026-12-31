"""
Fetch licensed scene images for topics from Wikimedia Commons.

For each topic short of images, lists its own Commons categories, then, while it is still short, runs
the curated searches in data/topics/image_queries.json,
keeps only files whose title contains a topic keyword, whose licence is acceptable and whose
resolution is sufficient, decodes them to lossless PNG in assets/<topic_id>/, records
author/licence/source in credits.json, and writes contact_sheet.jpg for review.

Fetched sets are UNREVIEWED: the pipeline will not use them until you look at the contact
sheet, delete any wrong images, and run `python main.py assets approve <topic_id>`.
Re-running this script refills gaps left by deleted images.

Usage:
  python scripts/fetch_commons_images.py                 # every topic short of images
  python scripts/fetch_commons_images.py --topic-id kailasa_temple_monolith
"""

import argparse
from typing import Optional
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import ASSETS_DIR, MIN_SCENE_IMAGES, TOPICS_DIR  # noqa: E402
from src.commons import (  # noqa: E402
    MIN_HEIGHT,
    MIN_PIXELS,
    MIN_VERTICAL_CROP,
    NATIVE_VERTICAL_CROP,
    vertical_crop_width,
    best_first,
    candidates,
    search_graded,
    download_jpeg,
    stored,
    find_categories,
    search,
    varied as commons_varied,
)
from src.credits import (  # noqa: E402
    PHOTO_RECORD_ERRORS, POOL_BUSY_EXIT, PoolBusy, load_credits, normalize, pool_lock, retired_licence, save_credits,
    write_contact_sheet,
)
from src.db import PipelineDatabase  # noqa: E402

# A ranked pool, not a fixed handful: the scene planner picks per beat from all of them, using
# each image's caption (title, description, date) and the picture itself.
TARGET_IMAGES = 20
# No fetch downloads more than this (or twice its target, when that is more), nor with less free disk than a run needs:
# a normal set takes 20 to 40. It stops what no other rule foresaw.
MOST_DOWNLOADS = 80
LEAST_FREE_GB = 5


def interleave(ranked_lists: list) -> list:
    """Round-robin: the best of each list, then the second best of each, and so on."""
    out = []
    for i in range(max((len(r) for r in ranked_lists), default=0)):
        out += [r[i] for r in ranked_lists if i < len(r)]
    return out


HELD_LICENCES_LINE = "Held photo licences for "   # src/asset_pipeline._fetch relays this line to the pipeline log


def reconfirm_held(topic: dict, assets_dir: Path | None = None) -> dict | None:
    """First step of a topic's fetch job (the bot's Fetch: src/telegram_images.fetch_images; the automatic fetch:
    main(), below), before the search and whatever the set's size (rc87): the set's Openverse photos held back
    because their licence was never confirmed at their own source page are asked there again
    (museum_sources.reconfirm_openverse), as one writer of the pool's record (pool_lock), and saved to this host's
    record (save_credits). A set with a photo confirmed is a set that gained a photo (_fetch_pass_locked: "new images
    always need a fresh look"), whatever the source's wording of the author: it is not approved, and it is no longer
    the set its last automatic review judged (its review_fingerprint goes), so image_review.review_pool decides on it
    again where it decides after a fetch (asset_pipeline._ensure_pool, right after this fetch): from each photo's
    stored verdict, asking a model only about a photo that has none. An operator's set waits for the operator
    (review_pool leaves it). Nothing here approves a set.

    Returns reconfirm_openverse's outcome; None when the set holds no such photo, or its record cannot be read
    (the fetch says so): then nothing is asked, locked or written."""
    from src.museum_sources import reconfirm_openverse, unconfirmed
    topic_dir = (assets_dir or ASSETS_DIR) / topic["id"]
    try:
        if not any(unconfirmed(row) for row in load_credits(topic_dir)["images"]):
            return None
    except PHOTO_RECORD_ERRORS:
        return None
    from src.operator_jobs import checkpoint
    checkpoint()
    with pool_lock(topic_dir, wait=120):
        credits = load_credits(topic_dir)   # read again as the one writer: an edit made meanwhile stands
        outcome = reconfirm_openverse(credits["images"])
        if outcome["confirmed"]:   # only a photo that ends with no rights gap changes the set's approval
            credits["reviewed"] = False
            credits.pop("review_fingerprint", None)
        if outcome["confirmed"] or outcome["other_hold"]:
            save_credits(topic_dir, credits)
    if not outcome["confirmed"] and not outcome["held"]:
        return None
    print(f"  {HELD_LICENCES_LINE}{topic['id']}: {outcome['confirmed']} confirmed at their source, "
          f"{outcome['held']} still held"
          + (f" ({outcome['unchecked']} could not be checked at a source)" if outcome["unchecked"] else "")
          + (" (the source could not be asked; not asked again in this fetch)" if outcome["stopped"] else ""))
    return outcome


def _note_complete(topic: dict, assets_dir: Path | None) -> None:
    """rc92: the search ran to its end, kept in the set's record (topic_intake.last_complete_search), so a topic still
    short of pictures is not looked for again for a month. fetch_topic calls it only for a search nothing cut short."""
    from src.asked_pictures import LOOKED
    from src.topic_intake import OPEN_ONLY, SEARCH_COMPLETE
    folder = (assets_dir or ASSETS_DIR) / topic["id"]
    try:
        with pool_lock(folder, wait=30):
            credits = load_credits(folder, include_missing=True)
            credits[SEARCH_COMPLETE] = datetime.now(UTC).isoformat()
            credits[OPEN_ONLY] = True
            credits[LOOKED] = True
            save_credits(folder, credits)
    except PoolBusy:
        print(f"  {topic['id']}: the photo set was busy; its search is not marked complete")


def no_answer(error: Exception, url: str) -> bool:
    """Whether a Wikimedia picture was not had because no answer came for it (no network, a timeout, a 429 or 5xx), so a
    later search may have it. A file that is missing, too small or unreadable was answered; a museum's never counts (one
    can be down for months)."""
    from src import commons
    if not isinstance(error, requests.RequestException) or not commons.is_wikimedia(urlparse(url).hostname or ""):
        return False
    code = getattr(error.response, "status_code", None)
    return code is None or code == 429 or code >= 500


def fetch_topic(topic: dict, spec: dict, target_images: int = TARGET_IMAGES,
                assets_dir: Optional[Path] = None, max_downloads: int | None = None,
                keep_approval: bool = False) -> int:
    """Openly licensed images (public domain, CC0, CC BY; no CC BY-SA: credits.retired_licence). Returns how many the
    topic has.

    The order: the topic's own Commons categories by listing (rc94: no search engine is asked), Commons' search for
    what they leave short of `target_images`, then The Met (CC0) for what that leaves short. A Commons request that
    fails does not cost the set The Met's pictures either: they are asked for and saved, and then the error is raised.

    Whether the search was whole: `cuts` (below) says in words how it was cut short: a picture no answer came
    for, or the
    download cap reached, or the search left out because the categories filled the set. Empty, and no error raised:
    every search was made, The Met's
    included when Commons left the set short. A cut search is said in the output.

    One fetch: a Wikimedia refusal is told again (commons.begin_run; the daemon's Telegram "Fetch photos" runs this
    in its own process), and a museum that fails rests for this fetch only (museum_sources.fetch_session), whose
    per-source summary is printed at the end (src/asset_pipeline._fetch relays that line to the pipeline log).
    `max_downloads` (--max-downloads; rc88, the documentary's nightly intake): at most that many pictures downloaded in
    all, said on commons.DOWNLOADS_LINE. `keep_approval` (--keep-approval; the nightly search for a set you approved):
    found pictures are only added, not looked at yet; the approval and every picture the set has stay as they are."""
    from src import commons, commons_pause
    from src.museum_sources import fetch_session
    commons.begin_run()
    cuts: list[str] = []
    mode: dict = {"cuts": cuts}
    if max_downloads is not None:
        mode["downloads"] = {"left": max_downloads, "made": 0}
    if keep_approval:
        mode["keep_approval"] = True
    museums = None
    # The CLI or Telegram may already be tracking the entire request, including licence checks.
    token = commons_pause.SKIPPED.set(False) if commons_pause.SKIPPED.get() is None else None
    reported = commons_pause.REPORTED.set(False)
    try:
        with fetch_session(topic["id"]) as museums:
            count = _fetch_pass(topic, spec, target_images, assets_dir, **mode)
        # A missing category must not stop a healthy alternative. Only after all fallbacks have
        # run do we tell Telegram and the worker that an empty result is inconclusive.
        if commons_pause.REPORTED.get():
            commons_pause.interrupted()
        if commons.search_rest_seconds():
            cuts.append("Commons' search was too busy")
        elif commons_pause.SKIPPED.get() and not cuts:
            cuts.append("Commons' picture search was interrupted")
        if "downloads" in mode and mode["downloads"]["made"] >= mode["downloads"]["left"]:
            cuts.append("the download cap was reached")
        if cuts:
            print(f"  {topic['id']}: the search was cut short ({'; '.join(dict.fromkeys(cuts))})")
        else:
            _note_complete(topic, assets_dir)
    except requests.RequestException:
        commons_pause.interrupted()
        raise
    finally:
        commons_pause.REPORTED.reset(reported)
        if token is not None:
            commons_pause.SKIPPED.reset(token)
        if museums and museums.counts:
            print(f"  {museums.summary()}")
        if "downloads" in mode:
            print(f"{commons.DOWNLOADS_LINE}{mode['downloads']['made']}")
    return count


def _fetch_pass(topic: dict, spec: dict, target_images: int = TARGET_IMAGES,
                assets_dir: Optional[Path] = None, downloads: dict | None = None, cuts: list | None = None,
                keep_approval: bool = False) -> int:
    from src.operator_jobs import checkpoint
    checkpoint()
    topic_dir = (assets_dir or ASSETS_DIR) / topic["id"]  # resolved per call, never frozen at import
    topic_dir.mkdir(parents=True, exist_ok=True)
    # The whole pass is one writer of the pool's record (src/credits.py pool_lock): it reads the record once and
    # saves it as it goes, so a Drop, Undo, Keep or Approve made meanwhile was saved over (TG-G3 review). An edit
    # tapped during a fetch is refused with what is happening; the fetch waits for an edit in progress.
    with pool_lock(topic_dir, wait=120):
        return _fetch_pass_locked(topic, spec, target_images, topic_dir, checkpoint, downloads,
                                  [] if cuts is None else cuts, keep_approval)


def _fetch_pass_locked(topic: dict, spec: dict, target_images: int, topic_dir: Path,
                       checkpoint, downloads: dict | None, cuts: list, keep_approval: bool = False) -> int:
    from src import commons_pause
    from src.image_review import HELD_MAX, full, not_again, portraits_full, says_portrait, taking_place
    credits = load_credits(topic_dir)
    images = credits["images"]

    def counted() -> int:
        """The set's pictures that take a place (image_review.taking_place): never one whose licence we no longer use,
        and in a short set only those a video can count or nobody looked at yet, so the fetch reads on past a person's
        further portraits until enough pictures pass."""
        return len(taking_place(images))
    essential_titles = spec.get("essential_images") or {}
    if not isinstance(essential_titles, dict):
        raise TypeError("essential_images must map exact source titles to reasons")
    if any(not isinstance(reason, str) or not reason.strip() for reason in essential_titles.values()):
        raise ValueError("Every essential image needs an explicit reason")
    for record in images if not keep_approval else []:
        if record.get("title") in essential_titles:
            from src.image_presentation import designate, full_image
            path = topic_dir / record["file"]
            if not full_image(path):
                designate(path, essential_titles[record["title"]])
                record.update(presentation="full_image", essential_reason=essential_titles[record["title"]])
                credits["reviewed"] = False
                save_credits(topic_dir, credits)
    from src import photo_pool
    from src.asked_pictures import NOTE as ASKED_NOTE, Asked, missed, poor, prints
    from src.photo_queries import with_categories
    asked = Asked(topic, with_categories(spec, topic))

    def asked_short(share: int = 0) -> int:
        """How many pictures of what the topic asks to see the set still lacks: a third of its target. A set that
        waits for them or was let go without them, and only such a one, takes them although its places are full."""
        return max(0, (share or -(-target_images // 3)) - sum(asked.shows(im) for im in taking_place(images))) \
            if asked else 0
    # it goes on although its places are full: no two of its pictures show it (by the review, or by every look), and it
    # is not approved, or approved without them
    held_for_asked = bool(
        images and len(images) < HELD_MAX and asked and asked.holds and asked_short()
        and (credits.get("reviewed") is not True or missed(credits))
        and asked.record(images)[ASKED_NOTE] and (credits.get(ASKED_NOTE) or all(
            isinstance((im.get("vision_review") or {}).get("shows_asked"), bool) for im in images)))
    photo_pool.refresh(topic_dir, images)
    if credits.get("reviewed_by") != "operator":
        old_reserve = credits.get("diversity_reserve", [])
        rejected_titles = {c.get("title") for c in credits.get("rejected_by_review", [])}
        known_files = {c["file"] for c in images}
        # A reserve the review set aside for a hold (image_review.HELD_ASIDE) would bring that hold back.
        reusable = [c for c in old_reserve if c.get("reserve_reason") != "near duplicate"
                    and not str(c.get("reserve_reason") or "").startswith("approval hold")
                    and not retired_licence(c)
                    and c.get("title") not in rejected_titles and c.get("file") not in known_files
                    and (topic_dir / c.get("file", "")).is_file()]
        photo_pool.refresh(topic_dir, reusable)
        selected, reserve = photo_pool.fetch_subset(images + reusable, target_images + len(images) - counted(),
                                                    retained=len(images))
        images[:] = selected
        credits["diversity_reserve"] = [c for c in old_reserve if c not in reusable] + reserve
    missing_essential = set(essential_titles) - {record.get("title") for record in images}
    if counted() >= target_images and not missing_essential and not held_for_asked:
        credits["pool_diversity"] = photo_pool.assess(images)
        save_credits(topic_dir, credits)
        print(f"  {topic['id']}: already has {counted()} images")
        return counted()

    from src.photo_queries import curated_queries, naming_keywords, query_plan, require_identity
    spec = with_categories(spec, topic)
    queries, keyword_names, subject_anchor = query_plan(spec)
    try:
        require_identity(spec, subject_anchor)
    except ValueError as held:
        credits["fetch_held"] = str(held)  # shown by asset_pipeline.not_ready_reason on the automatic path
        save_credits(topic_dir, credits)
        raise
    if credits.pop("fetch_held", None):
        save_credits(topic_dir, credits)
    curated = set(curated_queries(spec))
    keywords = [normalize(k) for k in keyword_names]
    # A museum answers any object whose text has a word of the search: only the keywords that name the subject admit
    # one (rc87: "tunnel" admitted Met photos of other tunnels for the Tunnel of Eupalinos). None: no museum is asked.
    museum_keywords = [normalize(k) for k in naming_keywords(spec)]
    exclude = [normalize(x) for x in spec.get("exclude", [])]

    no_portraits = portraits_full(images)

    def namesake(cand: dict) -> bool:
        """A file about something else that shares the name (curated per topic); or one more portrait where the set
        already has as many as count."""
        if no_portraits and cand.get("title") not in essential_titles and says_portrait(cand, credits):
            return True
        text = normalize(" ".join([cand.get("title", ""), cand.get("description", "")] + cand.get("categories", [])))
        return any(x in text for x in exclude)
    loc = topic.get("location") or {}
    place = ({"lat": loc["latitude"], "lon": loc["longitude"]}
             if loc.get("latitude") and loc.get("longitude") else None)  # 0,0 means unknown
    # Photos a review already rejected are never fetched again.
    have = {c["title"] for c in images} | not_again(credits, topic)
    have |= {c.get("title") for c in credits.get("diversity_reserve", [])}
    # Nor is one you dropped, under another title either (rc92): its file is gone, so its stored hashes are compared.
    dropped = [c for c in credits.get("rejected_by_review", []) if c.get("operator_drop")]
    if unhashed := sum(1 for c in dropped if not (c.get("phash") and c.get("dhash"))):
        print(f"  {topic['id']}: {unhashed} picture(s) you dropped have no stored hash: only their titles are compared")
    added = 0
    candidate_options = {"essential_titles": essential_titles} if essential_titles else {}

    made = 0

    def ceiling() -> str:
        """Why this fetch downloads nothing more, whatever is missing, or ""."""
        if made >= max(MOST_DOWNLOADS, 2 * target_images):
            return f"{made} pictures were downloaded, the most a fetch takes"
        if shutil.disk_usage(topic_dir).free < LEAST_FREE_GB * 1024 ** 3:
            return f"less than {LEAST_FREE_GB} GB of disk is free"
        return ""

    def capped() -> bool:   # rc88: the documentary's nightly download cap is used; or the ceiling of any fetch; or the
        # short set holds all it may (no cut: until a review takes its surplus out, no search can add to it)
        return full(images) or (downloads is not None and downloads["made"] >= downloads["left"]) or bool(ceiling())

    def fetch_picture(cand, dest):
        nonlocal made
        made += 1
        if downloads is not None:
            downloads["made"] += 1
        # An undersized legacy/unknown record consumes the quota until refreshed.
        # Admit one sub-1350 crop only after nine native crops; every prefix of a
        # new pool therefore stays at <=10%, even if a later query fails.
        reason = essential_titles.get(cand["title"], "")
        if isinstance(reason, str) and reason.strip():
            from src.image_presentation import designate
            w, h = download_jpeg(cand["download_url"], dest, preserve_source=True)
            dest = stored(dest)   # the kept source JPEG, or the decoded PNG (QF-13)
            designate(dest, reason)
            cand.update(width=w, height=h, vertical_crop_width=vertical_crop_width(w, h),
                        essential_reason=reason.strip(), presentation="full_image",
                        preserved_source=dest.name + ".source")
            return dest
        automatic = [c for c in images if c.get("presentation") != "full_image"]
        low = sum(vertical_crop_width(c.get("width", 0), c.get("height", 0)) < NATIVE_VERTICAL_CROP
                  for c in automatic)
        floor = MIN_VERTICAL_CROP if (low + 1) * 10 <= len(automatic) + 1 else NATIVE_VERTICAL_CROP
        w, h = download_jpeg(cand["download_url"], dest, min_pixels=MIN_PIXELS,
                             min_height=MIN_HEIGHT, min_crop_width=floor)
        cand.update(width=w, height=h, vertical_crop_width=vertical_crop_width(w, h))
        return stored(dest)   # the kept source JPEG, or the decoded PNG (QF-13)

    def quota_full(cand: dict, kind: str) -> str:
        """Which quota of the set a picture by this author, of this shot class, would exceed, or ""."""
        placed = taking_place(images)   # as counted(): the others take no place in a quota either
        author = photo_pool.known_author(cand)
        if photo_pool.author_quota_applies(target_images) and author and sum(
                photo_pool.known_author(c) == author for c in placed) >= max(1, int(target_images * 0.35)):
            return "author quota"
        if kind != "unknown" and sum(photo_pool.shot_class(c) == kind for c in placed) >= max(
                1, (target_images + 1) // 2):
            return "shot class quota"
        return ""

    def diverse_candidate(cand, dest):
        try:
            cand.update(photo_pool.signature(dest))
        except (OSError, ValueError) as exc:
            # As refresh() does: no hashes, recorded, so assess() reports "lack verified perceptual hashes".
            cand["hash_error"] = type(exc).__name__
        cand["shot_class"] = photo_pool.provisional_shot_class(cand)
        if photo_pool.duplicate_of(cand, dropped):   # your drop stands, whatever the picture is called there
            credits.setdefault("diversity_reserve", []).append(
                {**cand, "file": dest.name, "reserve_reason": "near duplicate"})   # a reason never offered back
            have.add(cand["title"])
            return False
        duplicate = photo_pool.duplicate_of(cand, [c for c in images if not retired_licence(c)])
        reason = "near duplicate" if duplicate else quota_full(cand, cand["shot_class"])
        if reason and not photo_pool.protected(cand):
            credits.setdefault("diversity_reserve", []).append({**cand, "file": dest.name, "reserve_reason": reason})
            have.add(cand["title"])
            return False
        return True

    # 1. Primary: the curated shot searches (wide, detail, interior...). Each query's results are
    # ranked best first (Commons grade, then resolution) and the queries take turns, so the set
    # gets the finest photo of each kind of shot rather than the first few of one.
    def query_pages(q: str) -> list:
        seen_titles, pages = set(), []
        for p in search_graded(q) + search(q):
            if p["title"] not in seen_titles:
                seen_titles.add(p["title"])
                pages.append(p)
        return pages

    attempted: set[str] = set()   # the files this fetch tried to download

    def admit(ranked_lists: list, goal: int = target_images, listed: bool = False) -> None:
        """Downloads the candidates, best of each search first, until the set has its target (or `goal`). `listed`: a
        category's, hundreds of files: one that a full quota would set aside anyway is not downloaded."""
        nonlocal added
        ordered = interleave(ranked_lists)
        printed = prints([*images, *ordered]) if asked.photographs else set()

        def last(cand: dict) -> tuple:   # what only a photograph can show: of the whole thing and its details first
            return (cand["title"] not in essential_titles, listed and poor(cand, own_text), cand["title"] in printed,
                    asked.photographs and photo_pool.provisional_shot_class(cand) in ("interior", "people-scale"))
        ordered.sort(key=last)
        for cand in ordered:
            checkpoint()
            if capped():
                break
            if cand["relevance"] <= 0 or namesake(cand):
                continue  # metadata says off-subject, nowhere near the site, or a namesake
            if counted() >= goal and cand["title"] not in missing_essential:
                continue
            if cand["title"] in have:
                continue
            if cand["title"] in printed and cand["title"] not in essential_titles and sum(
                    im.get("title") in printed for im in images) >= target_images // 3:
                continue   # prints, drawings and pages take a third of such a set at most
            if listed and not photo_pool.protected(cand) and quota_full(cand, photo_pool.provisional_shot_class(cand)):
                continue
            n = 1
            while any((topic_dir / f"{n:02d}_commons{suffix}").exists() for suffix in (".jpg", ".png")):
                n += 1
            dest = topic_dir / f"{n:02d}_commons.png"
            attempted.add(cand["title"])
            try:
                dest = fetch_picture(cand, dest)
                if not diverse_candidate(cand, dest):
                    continue
            except Exception as e:
                if no_answer(e, cand["download_url"]):
                    commons_pause.incomplete()
                    cuts.append("a picture was not answered for")
                print(f"    skip {cand['title']}: {e}")
                continue
            cand["file"] = dest.name
            images.append(cand)
            credits["reviewed"] = keep_approval and credits.get("reviewed") is True
            save_credits(topic_dir, credits)
            have.add(cand["title"])
            added += 1

    own_text = " | ".join([topic.get("title") or "", *spec["keywords"], *curated_queries(spec)])

    def admit_asked(ranked: list, listed: bool = False) -> None:
        """Of the ranked candidates, first those that show what the topic asks to see, until a third of the set does."""
        if short := asked_short():
            first = asked.first([cand for cand in ranked if cand["title"] not in have and not poor(cand, own_text)])
            admit([commons_varied(first)], counted() + short, listed=listed)

    def list_categories(names: list, subject: str) -> bool:
        """The topic's own Commons categories, read by listing, at most LIST_REQUESTS requests. Those of its subject
        (the first, its Wikidata item's, one that names it whole) may fill the set: their files, then those of their
        subcategories one level down, read on while pictures are missing. A context category (its museum, its library)
        adds only what is then still missing, at most a quarter of the set. True when nothing was left unread, or what
        is unread would be left unread again: this fetch added nothing."""
        from src import commons
        text = " | ".join([topic.get("title") or "", *spec["keywords"], *curated_queries(spec), *names])
        told = " | ".join([text, topic.get("hook") or "", *(topic.get("key_facts") or [])])
        whole = [normalize(name) for name in dict.fromkeys([names[0], subject]) if name]
        own = [name for name in names if any(w in normalize(name) for w in whole)]
        context = [name for name in names if name not in own]
        readers = {name: commons.category_files(name) for name in names}   # those with files not read yet
        found: dict[str, list] = {}
        tried: set[str] = set()
        left, unread = commons.LIST_REQUESTS, False

        def ask(call):
            """call(), one request; None when it failed: the others are asked all the same. Asked to wait: raised."""
            nonlocal left
            left -= 1
            try:
                return call()
            except (commons.RateLimited, commons.ServerLag):
                raise
            except requests.RequestException as e:
                print(f"    a category was not listed: {e}")
                commons_pause.incomplete()
                cuts.append("a category was not listed")
                return None

        def read(name: str) -> None:
            checkpoint()
            answer = ask(lambda: next(readers[name]))
            if answer is None or not answer[1]:
                del readers[name]
            if answer is not None:
                found[name] = commons.varied([
                    cand for cand in best_first(list(candidates(answer[0], keywords, **candidate_options)), keywords,
                                                place)
                    if cand["relevance"] > 0 and cand["title"] not in have | tried and not namesake(cand)
                    and not commons.listing_junk(cand, text, told)])

        def ranked(pages: list, words: list) -> list:
            return [cand for cand in best_first(list(candidates(pages, words, **candidate_options)), keywords, place)
                    if cand["relevance"] > 0 and cand["title"] not in have | tried and not namesake(cand)
                    and not commons.listing_junk(cand, text, told)]

        leftover: list = []

        def search_asked() -> None:
            """Its categories name too few pictures of what is asked: Commons' search is asked once, for that, and
            what it finds comes before the categories fill the set. One that rests or is too busy changes nothing."""
            if commons.search_rest_seconds() or not (short := asked_short()):
                return
            query = next((q for q in curated_queries(spec) if asked.named(q)), f"{names[0]} {asked.words_asked()}")
            try:
                hits = ranked(search(query), keywords)
            except (commons.RateLimited, commons.ServerLag):
                raise
            except requests.RequestException as e:
                commons_pause.incomplete()
                cuts.append("the subject search was not answered")
                print(f"    the search for what the topic asks to see was not answered: {e}")
                return
            print(f"    searched for what the topic asks to see: {query}: {len(hits)} candidates")
            admit([commons_varied(hits)], counted() + short, listed=True)
            leftover.extend(hits)

        def look_for_asked() -> None:
            """What the topic asks to see, before anything else and by at most half of the requests: the categories
            that name it ("Weapons of X") are read, then the files that name it among all the names of the others. A
            category that names the subject says whose picture a file is, so a file in one that shows what is asked
            needs no keyword in its own title. What else the last request describes is kept for the other places."""
            spare: list = []
            cands: list = []
            floor = commons.LIST_REQUESTS // 2

            def enough() -> bool:
                return len({c["title"] for c in asked.first(cands)}) >= 2 * asked_short()

            def of(name: str) -> list:   # the keywords a file of this category needs
                return [] if any(k in normalize(name) for k in keywords) or name in own else keywords

            def read_asked(name: str) -> None:
                answer = ask(lambda: next(readers[name] if name in readers else commons.category_files(name)))
                if answer is not None:
                    cands.extend(cand | {"listed_in": name} for cand in ranked(answer[0], of(name)))
                if name in readers and (answer is None or not answer[1]):
                    del readers[name]
            for name in [name for name in names if asked.named(name)]:
                read_asked(name)
            for name in [*own, *context]:
                if left <= floor or enough() or asked.named(name):
                    continue
                files, inner = ask(lambda name=name: commons.category_names(name)) or ([], [])
                for sub in [s for s in inner if asked.named(s) and not commons.listing_junk({"categories": [s]}, text,
                                                                                           told)][:2]:
                    if left > floor and not enough():
                        read_asked(sub)
                usual = [title for title in files if title.lower().endswith((".jpg", ".jpeg", ".png"))
                         and title not in have and not commons.listing_junk({"title": title}, text, told)]
                telling = commons.varied([{"title": title} for title in usual if asked.named(title)
                                          and not poor({"title": title}, own_text)])
                rest = commons.varied([{"title": title} for title in usual if not asked.named(title)
                                       and any(k in normalize(title) for k in keywords)])
                batch = [row["title"] for row in [*telling, *rest]][:commons.LIST_BATCH]
                if telling and left > floor and not enough():
                    pages = ask(lambda batch=batch: commons.described(batch)) or []
                    cands.extend(ranked([p for p in pages if asked.named(p.get("title") or "")], of(name)))
                    if name in own:
                        spare.extend(ranked([p for p in pages if not asked.named(p.get("title") or "")], keywords))
            admit_asked(cands + spare, listed=True)
            search_asked()
            tried.update(attempted)
            if rest := [c for c in {c["title"]: c for c in [*cands, *leftover, *spare]}.values()
                        if c["title"] not in have | tried]:   # they may take the other places
                found[""] = commons.varied(rest)

        def steps(group: list, floor: int):
            """The group's requests, a yield after each round: a first page of every category, more of them, their
            subcategories, then whatever is left."""
            for name in group:
                if left > floor and name in readers:   # look_for_asked may have read it whole
                    read(name)
            yield
            for name in group:
                for _ in range(commons.LIST_PAGES - 1):
                    if name in readers:
                        read(name)
                        yield
            for name in list(group) if group is own else []:
                inner = [sub for sub in ask(lambda name=name: commons.subcategories(name)) or []
                         if sub not in names and not commons.listing_junk({"categories": [sub]}, text, told)]
                yield
                for sub in inner[:commons.LIST_SUBCATS]:
                    if sub not in group:
                        group.append(sub)
                        readers[sub] = commons.category_files(sub)
                        read(sub)
                        yield
            while rest := [name for name in group if name in readers]:
                for name in rest:
                    read(name)
                    yield

        def fill(group: list, goal: int, floor: int = 0) -> None:
            """Reads until there are two candidates a missing picture, downloads, and reads on while short of `goal`."""
            nonlocal unread
            todo, more = steps(group, floor), True
            while more and counted() < goal and not capped() and not commons.wikimedia_held():
                while len({c["title"] for cands in found.values() for c in cands}) < 2 * (goal - counted()):
                    if left <= floor:
                        more, unread = False, True
                        break
                    if next(todo, todo) is todo:
                        more = False
                        break
                tried.update(c["title"] for cands in found.values() for c in cands)
                admit_asked([c for cands in found.values() for c in cands], listed=True)
                admit(list(found.values()), goal, listed=True)
                found.clear()

        before = added
        if asked_short():
            from src.operator_jobs import JobCancelled
            try:
                look_for_asked()
            except (commons.RateLimited, commons.ServerLag, JobCancelled):
                raise
            except Exception as e:  # noqa: BLE001 - this step only chooses better: the categories are read as before it
                print(f"    what the topic asks to see was not looked for: {type(e).__name__}: {e}")
                commons_pause.incomplete()
                cuts.append("what the topic asks to see was not looked for")
                found.clear()
                readers.update({name: commons.category_files(name) for name in names})
        # a full set held for what only a photograph shows reads on for more of them: no record says which one does
        more = asked_short() if held_for_asked and asked.photographs else 0
        fill(own, max(target_images, counted() + more) if more else target_images, 2 if context else 0)
        if context and counted() < target_images:
            here = {normalize(name) for name in context}
            placed = sum(bool(here & {normalize(c) for c in image.get("categories") or []}) for image in images)
            fill(context, min(target_images, counted() + max(1, target_images // 4) - placed))
        print(f"  {commons.LISTED_LINE}{topic['id']}: {len(tried)} candidates by "
              f"{commons.LIST_REQUESTS - left} requests")
        return added == before or not unread

    searches = [*sorted(missing_essential), *queries]
    commons_error = None
    try:
        # 0. The topic's own categories, which need no search engine; the searches then look for what is missing.
        from src.asset_pipeline import LISTED_AT
        own = [c.removeprefix("Category:").strip() for c in [*(spec.get("commons_categories") or []),
                                                             subject_anchor.get("category") or ""]]
        names = [name for name in dict.fromkeys(own) if name]
        read_out = list_categories(names, own[-1]) if names else True
        silent = not subject_anchor and spec.get("shot_queries") and (spec.get("qid") or spec.get("wikidata_title"))
        if counted() < target_images or held_for_asked and asked_short():
            if read_out and not cuts and not capped() and not silent:   # all of it was read, and it is not enough:
                credits[LISTED_AT] = datetime.now(UTC).isoformat()   # not listed again soon while the search rests
        if counted() >= target_images and not missing_essential - {record.get("title") for record in images}:
            # a set held for what its topic asks to see goes on to the searches that name it, for that alone
            searches = [q for q in searches if asked.named(q)] if held_for_asked and asked_short() else []
            if not searches:
                cuts.append("its categories filled the set, so the search was not asked")
        ranked_lists = []
        for q in searches:
            checkpoint()
            found = list(candidates(query_pages(q), keywords, **candidate_options))
            ranked_lists.append(best_first(found, keywords, place))
        admit_asked(interleave(ranked_lists))
        admit(ranked_lists)

        # 2. Category fallback shares the beat search's namesake and place guards.
        if counted() < target_images and not capped():
            from src.commons import topic_anchor
            anchor = topic_anchor(topic, photos=images, aliases=spec["queries"], subject_anchor=subject_anchor,
                                  category_search=find_categories)
            cats = [anchor["name"]] if anchor and anchor.get("kind") == "category" else []
            for cat in cats:
                from src.photo_queries import quoted
                cat_clean = cat.removeprefix("Category:").strip()
                cat_q = f"incategory:{quoted(cat_clean)}"
                found = list(candidates(search(cat_q), keywords, **candidate_options))
                for cand in best_first(found, keywords, place):
                    checkpoint()
                    if counted() >= target_images or capped():
                        break
                    if cand["relevance"] <= 0 or namesake(cand):
                        continue
                    if cand["title"] in have:
                        continue
                    n = 1
                    while any((topic_dir / f"{n:02d}_commons{suffix}").exists() for suffix in (".jpg", ".png")):
                        n += 1
                    dest = topic_dir / f"{n:02d}_commons.png"
                    try:
                        dest = fetch_picture(cand, dest)
                        if not diverse_candidate(cand, dest):
                            continue
                    except Exception as e:
                        if no_answer(e, cand["download_url"]):
                            commons_pause.incomplete()
                            cuts.append("a picture was not answered for")
                        continue
                    cand["file"] = dest.name
                    images.append(cand)
                    credits["reviewed"] = keep_approval and credits.get("reviewed") is True
                    save_credits(topic_dir, credits)
                    have.add(cand["title"])
                    added += 1
                if counted() >= target_images:
                    break
    except requests.RequestException as e:   # a 429 or no answer: raised again below, once The Met was asked and the set
        commons_error = e                    # saved. Commons is asked nothing more here (commons._get keeps its hold)
        commons_pause.interrupted()

    # 3. The Met, for what Commons left short: the hand-written
    # searches, not the Wikidata identity ones, inside the topic's fetch session (once it fails it is not asked again).
    still_missing = missing_essential - {record.get("title") for record in images}
    short = counted() < target_images
    if spec.get("museums", True) and museum_keywords and (still_missing or short) and not capped():
        from src.museum_sources import fetch_session, search_all
        ranked_lists = []
        with fetch_session(topic["id"]):
            for q in searches:
                if q in still_missing or (short and q in curated):
                    checkpoint()
                    ranked_lists.append(best_first(search_all(q, museum_keywords), keywords, place))
        admit(ranked_lists)

    if full(images):
        print(f"  {topic['id']}: the set holds {len(images)} pictures and is still short: {HELD_MAX} is the most, "
              "those held back for rights aside")
    if stopped := ceiling():
        cuts.append(stopped)
    if not keep_approval:
        if added:
            credits["reviewed"] = False  # new images always need a fresh look
        selected, reserve = photo_pool.deduplicated(images)  # new photos met the quotas as they were fetched
        images[:] = selected
        credits.setdefault("diversity_reserve", []).extend(reserve)
    credits["pool_diversity"] = photo_pool.assess(images)
    images.sort(key=lambda c: c["file"])
    save_credits(topic_dir, credits)

    # Automatically generate storyboard and render storyboard contact sheet
    try:
        if keep_approval:   # the board of a set you approved stays as it is; the sheet shows the new pictures
            write_contact_sheet(topic_dir, images)
        else:
            from src.storyboard import generate_storyboard
            generate_storyboard(topic["id"], topic_dir)
    except Exception:
        if images:
            write_contact_sheet(topic_dir, images)

    kept = sum(1 for record in images if not retired_licence(record))
    status = "ok, needs review" if kept >= MIN_SCENE_IMAGES else f"SHORT (need {MIN_SCENE_IMAGES})"
    print(f"  {topic['id']}: {kept} images, +{added} new [{status}]")
    if commons_error is not None:   # short of its pictures, the exit code and the 429 hold are as if it had not been
        if counted() < target_images or missing_essential - {record.get("title") for record in images}:   # caught
            raise commons_error
        cuts.append("a Commons request failed")   # full all the same: no failure, only a search that was not whole
    return kept


def main() -> int:
    from src.asset_pipeline import register_holds
    register_holds()   # rc88: a Wikimedia 429 met here is kept for every process (commons.share_holds)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--topic-id")
    parser.add_argument("--target-images", type=int, default=TARGET_IMAGES, help="Target image count (default: 8)")
    parser.add_argument("--max-downloads", type=int, default=None,
                        help="At most this many pictures downloaded (the documentary's nightly cap)")
    parser.add_argument("--keep-approval", action="store_true",
                        help="Only add pictures: the set's approval and its pictures stay as they are")
    parser.add_argument("--search-rests", type=int, default=0,
                        help="Leave Commons picture requests alone for this many seconds")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="Write here instead of assets/ (e.g. a fresh set to compare before swapping in)")
    parser.add_argument("--worker-attempt", default="", help=argparse.SUPPRESS)
    args = parser.parse_args()
    from src import commons_pause

    token = commons_pause.WORKER.set(args.worker_attempt)
    skipped = commons_pause.SKIPPED.set(False)
    try:
        return _search_topics(args)
    finally:
        commons_pause.SKIPPED.reset(skipped)
        commons_pause.WORKER.reset(token)


def _search_topics(args: argparse.Namespace) -> int:
    from src.topic_store import read_queries
    specs = read_queries(TOPICS_DIR / "image_queries.json")   # with this host's own topics' searches (QF-111)
    db = PipelineDatabase()
    from src.idea_pool import topic_being_proven   # an idea's pictures are looked for before it is a topic (rc93)
    topics = ([db.get_topic_by_id(args.topic_id) or topic_being_proven(db, args.topic_id)] if args.topic_id else
              db.list_all_topics())
    if not topics or topics[0] is None:
        print("Unknown topic")
        return 1

    from src import commons, commons_pause
    if args.search_rests > 0:
        commons.rest_search(args.search_rests)
    short, busy = [], []
    for t in topics:
        if commons.wikimedia_held():   # rc88: after Wikimedia's 429 (here or shared) no further topic is looked for
            commons_pause.interrupted()
            break
        spec = specs.get(t["id"])
        if commons_pause.SKIPPED.get() or commons_pause.paused() or commons.search_rest_seconds():
            commons_pause.interrupted()
            short.append(t["id"])
            continue
        if not spec:
            print(f"  {t['id']}: no entry in image_queries.json, skipping")
            continue
        try:
            mode = {} if args.max_downloads is None else {"max_downloads": args.max_downloads}
            if args.keep_approval:
                mode["keep_approval"] = True
            else:
                reconfirm_held(t, args.out_dir)
            if fetch_topic(t, spec, target_images=args.target_images,
                           assets_dir=args.out_dir, **mode) < MIN_SCENE_IMAGES:
                short.append(t["id"])
        except requests.RequestException as e:
            if isinstance(e, commons.RateLimited) and commons.wikimedia_held():   # said below, exit RATE_LIMITED_EXIT
                print(f"  {t['id']}: stopped: {e}")
                continue
            print(f"  {t['id']}: Commons request failed: {e}")
            short.append(t["id"])
        except PoolBusy as e:   # another writer held the pool: no search was made (exit POOL_BUSY_EXIT)
            print(f"  {t['id']}: not searched: {e}")
            busy.append(t["id"])
        except ValueError as e:  # a held topic (no verified subject) must not stop the topics after it
            print(f"  {t['id']}: held: {e}")
            short.append(t["id"])
    print(f"Done. Short of images ({len(short)}): {', '.join(short) or 'none'}")
    print("Review each contact_sheet.jpg, delete wrong images, then: python main.py assets approve <topic_id>")
    if rest := commons.search_rest_seconds():   # rc92: the process that asked leaves the search alone as long
        print(f"{commons.SEARCH_RESTS_LINE}{rest}")
    if held := commons.wikimedia_held():   # rc88: Wikimedia's 429 stops the search; nothing more is asked
        print(f"Stopped: rate limited by {', '.join(held)} (HTTP 429); nothing more was asked of it.")
        ends = commons.wikimedia_hold_ends()
        if ends is not None:   # the hold this process applied, Retry-After included: the daemon keeps it (R3)
            print(f"{commons.HOLD_UNTIL_LINE}{ends.isoformat()}")
        return commons.RATE_LIMITED_EXIT
    if busy:
        print(f"Not searched, the photo set was busy ({len(busy)}): {', '.join(busy)}")
        return POOL_BUSY_EXIT
    return 0 if not short else 2


if __name__ == "__main__":
    sys.exit(main())
