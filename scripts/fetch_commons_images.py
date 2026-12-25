"""
Fetch licensed scene images for topics from Wikimedia Commons.

For each topic short of images, runs the curated searches in data/topics/image_queries.json,
keeps only files whose title contains a topic keyword, whose licence is acceptable and whose
resolution is sufficient, decodes them to lossless PNG in assets/<topic_id>/, records
author/licence/source in credits.json, and writes contact_sheet.jpg for review.

Fetched sets are UNREVIEWED: the pipeline will not use them until you look at the contact
sheet, delete any wrong images, and run `python main.py assets approve <topic_id>`.
Re-running this script refills gaps left by deleted images.

Usage:
  python scripts/fetch_commons_images.py                 # every topic short of images
  python scripts/fetch_commons_images.py --topic-id kailasa_temple_monolith
  python scripts/fetch_commons_images.py --allow-share-alike
"""

import argparse
from typing import Optional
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
)
from src.credits import (  # noqa: E402
    PHOTO_RECORD_ERRORS, POOL_BUSY_EXIT, PoolBusy, license_allowed, load_credits, normalize, pool_lock, save_credits,
    write_contact_sheet,
)
from src.db import PipelineDatabase  # noqa: E402
from src.museum_sources import openverse_search as search_openverse  # noqa: E402

# A ranked pool, not a fixed handful: the scene planner picks per beat from all of them, using
# each image's caption (title, description, date) and the picture itself.
TARGET_IMAGES = 20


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


_cut_downloads: list[str] = []   # pictures of this fetch the network, not the picture, kept from being downloaded


def _note_cut(error: Exception, cand: dict) -> None:
    """A Wikimedia picture no answer came for (no network, a timeout, a 429 or 5xx) leaves the search incomplete; a file
    that is missing, too small or unreadable does not, nor does a museum that is down (it may stay so for months)."""
    from src import commons
    if isinstance(error, requests.RequestException) and commons.is_wikimedia(
            urlparse(str(cand.get("download_url") or "")).hostname or ""):
        code = getattr(getattr(error, "response", None), "status_code", None)
        if code is None or code == 429 or code >= 500:
            _cut_downloads.append(type(error).__name__)


def _note_complete(topic: dict, assets_dir: Path | None, downloads: dict | None) -> None:
    """rc92: the search ran to its end, kept in the set's record (topic_intake.last_complete_search), so a topic still
    short of pictures is not looked for again for a month. A search that raised never gets here; one a pause, the
    network or the night's download cap cut short is left unmarked."""
    from src import commons
    from src.topic_intake import SEARCH_COMPLETE
    if _cut_downloads or commons.wikimedia_held() or (downloads and downloads["made"] >= downloads["left"]):
        return
    folder = (assets_dir or ASSETS_DIR) / topic["id"]
    try:
        with pool_lock(folder, wait=30):
            credits = load_credits(folder, include_missing=True)
            credits[SEARCH_COMPLETE] = datetime.now(UTC).isoformat()
            save_credits(folder, credits)
    except PoolBusy:
        print(f"  {topic['id']}: the photo set was busy; its search is not marked complete")


def fetch_topic(topic: dict, spec: dict, allow_sa: bool, target_images: int = TARGET_IMAGES,
                assets_dir: Optional[Path] = None, documentary: bool = False,
                max_downloads: int | None = None) -> int:
    """Openly licensed images first (public domain, CC0, CC BY). CC BY-SA, when allowed, only fills what is
    still missing afterwards: a video that uses one must itself be released under CC BY-SA, so most
    videos should not need one. Returns the topic's image count.

    One fetch: a Wikimedia refusal is told again (commons.begin_run; the daemon's Telegram "Fetch photos" runs this
    in its own process), and a museum that fails rests for this fetch only (museum_sources.fetch_session), whose
    per-source summary is printed at the end (src/asset_pipeline._fetch relays that line to the pipeline log).
    `documentary` (rc88: the documentary's nightly intake, --documentary): the museum sources
    museum_sources.pool_sources allows it (no Europeana without EUROPEANA_KEY_KIND=project); `max_downloads`
    (--max-downloads): at most that many pictures downloaded in all, said on commons.DOWNLOADS_LINE."""
    from src import commons
    from src.museum_sources import fetch_session
    commons.begin_run()
    mode = {"documentary": True} if documentary else {}
    if max_downloads is not None:
        mode["downloads"] = {"left": max_downloads, "made": 0}
    _cut_downloads.clear()
    try:
        with fetch_session(topic["id"]) as museums:
            count = _fetch_pass(topic, spec, False, target_images, assets_dir, **mode)
            if allow_sa and count < target_images:
                try:
                    count = _fetch_pass(topic, spec, True, target_images, assets_dir, **mode)
                except PoolBusy:   # the first pass searched: a made search, never one the busy pool stopped
                    print(f"  {topic['id']}: the CC BY-SA pass was skipped, the photo set was busy")
        if museums.counts:
            print(f"  {museums.summary()}")
        _note_complete(topic, assets_dir, mode.get("downloads"))
    finally:
        if "downloads" in mode:
            print(f"{commons.DOWNLOADS_LINE}{mode['downloads']['made']}")
    return count


def _fetch_pass(topic: dict, spec: dict, allow_sa: bool, target_images: int = TARGET_IMAGES,
                assets_dir: Optional[Path] = None, documentary: bool = False, downloads: dict | None = None) -> int:
    from src.operator_jobs import checkpoint
    checkpoint()
    topic_dir = (assets_dir or ASSETS_DIR) / topic["id"]  # resolved per call, never frozen at import
    topic_dir.mkdir(parents=True, exist_ok=True)
    # The whole pass is one writer of the pool's record (src/credits.py pool_lock): it reads the record once and
    # saves it as it goes, so a Drop, Undo, Keep or Approve made meanwhile was saved over (TG-G3 review). An edit
    # tapped during a fetch is refused with what is happening; the fetch waits for an edit in progress.
    with pool_lock(topic_dir, wait=120):
        return _fetch_pass_locked(topic, spec, allow_sa, target_images, topic_dir, checkpoint, documentary, downloads)


def _fetch_pass_locked(topic: dict, spec: dict, allow_sa: bool, target_images: int, topic_dir: Path,
                       checkpoint, documentary: bool = False, downloads: dict | None = None) -> int:
    credits = load_credits(topic_dir)
    images = credits["images"]
    essential_titles = spec.get("essential_images") or {}
    if not isinstance(essential_titles, dict):
        raise TypeError("essential_images must map exact source titles to reasons")
    if any(not isinstance(reason, str) or not reason.strip() for reason in essential_titles.values()):
        raise ValueError("Every essential image needs an explicit reason")
    for record in images:
        if record.get("title") in essential_titles:
            from src.image_presentation import designate, full_image
            path = topic_dir / record["file"]
            if not full_image(path):
                designate(path, essential_titles[record["title"]])
                record.update(presentation="full_image", essential_reason=essential_titles[record["title"]])
                credits["reviewed"] = False
                save_credits(topic_dir, credits)
    from src import photo_pool
    photo_pool.refresh(topic_dir, images)
    if credits.get("reviewed_by") != "operator":
        old_reserve = credits.get("diversity_reserve", [])
        rejected_titles = {c.get("title") for c in credits.get("rejected_by_review", [])}
        known_files = {c["file"] for c in images}
        # A reserve the review set aside for a hold (image_review.HELD_ASIDE) would bring that hold back.
        reusable = [c for c in old_reserve if c.get("reserve_reason") != "near duplicate"
                    and not str(c.get("reserve_reason") or "").startswith("approval hold")
                    and c.get("title") not in rejected_titles and c.get("file") not in known_files
                    and (topic_dir / c.get("file", "")).is_file()]
        photo_pool.refresh(topic_dir, reusable)
        selected, reserve = photo_pool.fetch_subset(images + reusable, target_images, retained=len(images))
        images[:] = selected
        credits["diversity_reserve"] = [c for c in old_reserve if c not in reusable] + reserve
    missing_essential = set(essential_titles) - {record.get("title") for record in images}
    if len(images) >= target_images and not missing_essential:
        credits["pool_diversity"] = photo_pool.assess(images)
        save_credits(topic_dir, credits)
        print(f"  {topic['id']}: already has {len(images)} images")
        return len(images)

    from src.photo_queries import curated_queries, naming_keywords, query_plan, require_identity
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

    def namesake(cand: dict) -> bool:
        """A file about something else that shares the name (curated per topic)."""
        text = normalize(" ".join([cand.get("title", ""), cand.get("description", "")] + cand.get("categories", [])))
        return any(x in text for x in exclude)
    loc = topic.get("location") or {}
    place = ({"lat": loc["latitude"], "lon": loc["longitude"]}
             if loc.get("latitude") and loc.get("longitude") else None)  # 0,0 means unknown
    # Photos a review already rejected are never fetched again.
    have = {c["title"] for c in images} | {c.get("title") for c in credits.get("rejected_by_review", [])}
    have |= {c.get("title") for c in credits.get("diversity_reserve", [])}
    added = 0
    candidate_options = {"essential_titles": essential_titles} if essential_titles else {}

    def capped() -> bool:   # rc88: the documentary's nightly download cap is used
        return downloads is not None and downloads["made"] >= downloads["left"]

    def fetch_picture(cand, dest):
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

    def diverse_candidate(cand, dest):
        try:
            cand.update(photo_pool.signature(dest))
        except (OSError, ValueError) as exc:
            # As refresh() does: no hashes, recorded, so assess() reports "lack verified perceptual hashes".
            cand["hash_error"] = type(exc).__name__
        cand["shot_class"] = photo_pool.provisional_shot_class(cand)
        duplicate = photo_pool.duplicate_of(cand, images)
        cand_author = photo_pool.known_author(cand)
        author_count = sum(photo_pool.known_author(c) == cand_author for c in images) if cand_author else 0
        class_count = sum(photo_pool.shot_class(c) == cand["shot_class"] for c in images)
        reason = ("near duplicate" if duplicate else
                  "author quota" if photo_pool.author_quota_applies(target_images) and cand_author
                  and author_count >= max(1, int(target_images * 0.35)) else
                  "shot class quota" if cand["shot_class"] != "unknown" and class_count >= max(1, (target_images + 1) // 2)
                  else "")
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

    # Museum and agency archives (The Met, NASA, Smithsonian) alongside Commons for each search, inside the topic's
    # fetch session (fetch_topic): a museum that fails is not asked again in this fetch.
    from src.museum_sources import fetch_session, pool_sources, search_all
    sources = pool_sources(documentary)   # None (every source) for the Reel's and the operator's fetches
    ranked_lists = []
    with fetch_session(topic["id"]):
        for q in [*sorted(missing_essential), *queries]:
            checkpoint()
            ranked_lists.append(best_first(list(candidates(query_pages(q), keywords, allow_sa, **candidate_options)), keywords, place))
            # Museums get the hand-written searches, not the Wikidata identity searches.
            if spec.get("museums", True) and museum_keywords and (q in missing_essential or q in curated):
                found = (search_all(q, museum_keywords) if sources is None   # the Reel's call as before
                         else search_all(q, museum_keywords, sources))
                ranked_lists.append(best_first(found, keywords, place))
    ordered = interleave(ranked_lists)
    ordered.sort(key=lambda cand: cand["title"] not in essential_titles)
    for cand in ordered:
        checkpoint()
        if capped():
            break
        if cand["relevance"] <= 0 or namesake(cand):
            continue  # metadata says off-subject, nowhere near the site, or a namesake
        if len(images) >= target_images and cand["title"] not in missing_essential:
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
            _note_cut(e, cand)
            print(f"    skip {cand['title']}: {e}")
            continue
        cand["file"] = dest.name
        images.append(cand)
        credits["reviewed"] = False
        save_credits(topic_dir, credits)
        have.add(cand["title"])
        added += 1

    # 2. Category fallback shares the beat search's namesake and place guards.
    if len(images) < target_images and not capped():
        from src.commons import topic_anchor
        anchor = topic_anchor(topic, photos=images, aliases=spec["queries"], subject_anchor=subject_anchor,
                              category_search=find_categories)
        cats = [anchor["name"]] if anchor and anchor.get("kind") == "category" else []
        for cat in cats:
            from src.photo_queries import quoted
            cat_clean = cat.removeprefix("Category:").strip()
            cat_q = f"incategory:{quoted(cat_clean)}"
            for cand in best_first(list(candidates(search(cat_q), keywords, allow_sa, **candidate_options)), keywords, place):
                checkpoint()
                if len(images) >= target_images or capped():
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
                    _note_cut(e, cand)
                    continue
                cand["file"] = dest.name
                images.append(cand)
                credits["reviewed"] = False
                save_credits(topic_dir, credits)
                have.add(cand["title"])
                added += 1
            if len(images) >= target_images:
                break

    # 3. Museum Fallback: Openverse (Commercial CC Only, with Strict Dimension Gating)
    if len(images) < target_images and not capped():
        for query in spec["queries"]:
            checkpoint()
            for cand in search_openverse(query, limit=15):
                checkpoint()
                if len(images) >= target_images or capped():
                    break
                # Same subject rules as Commons: a topic word in the title, and no namesake.
                if cand["title"] in have or not any(k in normalize(cand["title"]) for k in keywords) or namesake(cand):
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
                    # Skips low-res museum thumbnails or unreachable endpoints
                    _note_cut(e, cand)
                    continue
                cand["file"] = dest.name
                images.append(cand)
                credits["reviewed"] = False
                save_credits(topic_dir, credits)
                have.add(cand["title"])
                added += 1
            if len(images) >= target_images:
                break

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
        from src.storyboard import generate_storyboard
        generate_storyboard(topic["id"], topic_dir)
    except Exception:
        if images:
            write_contact_sheet(topic_dir, images)

    status = "ok, needs review" if len(images) >= MIN_SCENE_IMAGES else f"SHORT (need {MIN_SCENE_IMAGES})"
    print(f"  {topic['id']}: {len(images)} images, +{added} new [{status}]")
    return len(images)


def main() -> int:
    from src.asset_pipeline import register_holds
    register_holds()   # rc88: a Wikimedia 429 met here is kept for every process (commons.share_holds)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--topic-id")
    parser.add_argument("--target-images", type=int, default=TARGET_IMAGES, help="Target image count (default: 8)")
    parser.add_argument("--allow-share-alike", action="store_true", help="Also accept CC BY-SA images")
    parser.add_argument("--documentary", action="store_true",
                        help="The documentary's nightly intake: no Europeana without a project key")
    parser.add_argument("--max-downloads", type=int, default=None,
                        help="At most this many pictures downloaded (the documentary's nightly cap)")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="Write here instead of assets/ (e.g. a fresh set to compare before swapping in)")
    args = parser.parse_args()

    from src.topic_store import read_queries
    specs = read_queries(TOPICS_DIR / "image_queries.json")   # with this host's own topics' searches (QF-111)
    db = PipelineDatabase()
    topics = [db.get_topic_by_id(args.topic_id)] if args.topic_id else db.list_all_topics()
    if not topics or topics[0] is None:
        print("Unknown topic")
        return 1

    from src import commons
    short, busy = [], []
    for t in topics:
        if commons.wikimedia_held():   # rc88: after Wikimedia's 429 (here or shared) no further topic is searched
            break
        spec = specs.get(t["id"])
        if not spec:
            print(f"  {t['id']}: no entry in image_queries.json, skipping")
            continue
        try:
            reconfirm_held(t, args.out_dir)
            mode = {"documentary": True} if args.documentary else {}   # the Reel's call exactly as before
            if args.max_downloads is not None:
                mode["max_downloads"] = args.max_downloads
            if fetch_topic(t, spec, args.allow_share_alike, target_images=args.target_images,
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
