"""Topic-specific image ingestion; rights and human review remain mandatory."""
import functools
import hashlib
import io
import json
import logging
import re
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4
from urllib.parse import urlparse

from PIL import Image, ImageOps

from .credits import (PHOTO_SIDECARS, SHARE_ALIKE_REFUSED, PoolBusy, license_allowed, load_credits, names_share_alike,
                      pool_lock, retired_licence, save_credits, set_rows, write_contact_sheet)
from .publication_lock import exclusive
from .telegram_commands import PHOTO_VERBS

log = logging.getLogger(__name__)
MAX_BYTES = 20 * 1024 * 1024


def topic_ref(topic_id):
    """A stable topic ID with room for the sheet digest in a 64-byte Telegram callback."""
    if (re.fullmatch(r"[a-zA-Z0-9_-]{1,21}", topic_id)
            and not topic_id.isdecimal() and topic_id.lower() not in PHOTO_VERBS):
        return topic_id
    return "~" + hashlib.sha256(topic_id.encode()).hexdigest()[:20]


def topic_callback(action, topic_id, tail=""):
    """A button's callback_data about one topic: the action, the topic's compact token and a tail (a sheet digest or
    an Undo token). With topic_ref at most 21 characters, every such button fits Telegram's 64 bytes for any topic ID
    (TG-G4 integration N1; tests/test_tg_g4_integ.py enumerates them over the shipped bank)."""
    return f"{action}:{topic_ref(topic_id)}{tail}"


class UnknownReference(ValueError):
    """rc86 A9: a topic or photo set reference that names nothing here (a mistyped number, a button of a topic or
    set that has gone). Its sentence is for the operator. Nothing can be done for it, so it is answered at once and
    never as a failed job with a Try again."""


def numbered_topic(topics, ref):
    """Resolve the database insertion serial or a stable ID, returning the displayed serial and row. A typed number
    is a row; "t:<bank ID>" names a bank ID explicitly, even a numeric one (TG-G4 review S1-1)."""
    if ref.startswith("t:"):
        return next(((n, t) for n, t in enumerate(topics, 1) if t["id"] == ref[2:]), (None, None))
    if ref.isdecimal():
        n = int(ref)
        if not 1 <= n <= len(topics):
            raise UnknownReference("Unknown topic number")
        return n, topics[n - 1]
    matches = [(n, t) for n, t in enumerate(topics, 1)
               if ref == (topic_ref(t["id"]) if ref.startswith("~") else t["id"])]
    if len(matches) > 1:
        raise ValueError("Ambiguous topic ID")
    return matches[0] if matches else (None, None)


def topic_id_of(db, ref):
    """The bank ID a button's topic token names (topic_ref, "t:<ID>" or the ID itself), so every callback that
    carries a topic stays within Telegram's 64 bytes (TG-G4 integration N1). A token that names no topic is returned
    unchanged, for the handler to refuse; one naming two topics raises ValueError."""
    ref = ref.strip()
    if ref.startswith(("~", "t:")):
        _, topic = numbered_topic(db.list_all_topics(), ref)
        return topic["id"] if topic else ref
    return ref


def topic_for(db, ref, check_producing=True):
    serial, topic = numbered_topic(db.list_all_topics(), ref)
    if not topic or Path(topic["id"]).name != topic["id"] or topic["id"] in (".", ".."):
        raise UnknownReference("Unknown topic; use its number or ID from /queue")
    if not check_producing:
        return {**topic, "serial": serial}
    with db._conn() as conn:
        if conn.execute("SELECT 1 FROM runs WHERE topic_id=? AND status='producing'", (topic["id"],)).fetchone():
            raise ValueError("This topic has a producing run; inspect/finish it before changing images")
    return {**topic, "serial": serial}


def parse_caption(args):
    parts = [p.strip() for p in args.split("|")]
    rights = {}
    for part in parts[1:]:
        key, _, value = part.partition(":")
        rights[key.strip().lower().replace("license", "licence")] = value.strip()
    if not parts[0] or not all(rights.get(k) for k in ("source", "licence", "licence_url", "author")):
        raise ValueError("Include topic | source: URL | licence: CC BY 4.0 | licence_url: URL | author: Name")
    if names_share_alike(rights["licence"]):
        raise ValueError(SHARE_ALIKE_REFUSED)
    if not license_allowed(rights["licence"]):
        raise ValueError("Use an eligible PD, CC0 or CC BY licence; the image still needs human review")
    if any(urlparse(rights[k]).scheme not in ("http", "https") or not urlparse(rights[k]).netloc
           for k in ("source", "licence_url")):
        raise ValueError("Source and licence evidence must be HTTP(S) URLs")
    return parts[0], rights


HEIC = ("This is a HEIC file, which cannot be read here. Send the same picture as a photo, not as a file.")


def opened_image(content: bytes):
    """The sent picture, opened, or a ValueError in words (rc102: an iPhone's own file was "UnidentifiedImageError")."""
    try:
        return Image.open(io.BytesIO(content))
    except OSError as e:   # UnidentifiedImageError is one
        head = content[4:32]
        if head[:4] == b"ftyp" and b"avif" not in head and any(b in head for b in (
                b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")):
            raise ValueError(HEIC) from e
        raise ValueError("The image could not be read; try another image.") from e


def _already_added(folder, upload_id, receipt, for_line, rights, uploaded_by):
    """A restart after saving credits must finish the original wizard exactly once."""
    from . import photo_directions

    credits = load_credits(folder, include_missing=True)
    def same(row):
        return row.get("wizard_id") == upload_id or row.get("upload_receipt") == receipt

    if any(same(row) for key in ("rejected_by_review", "diversity_reserve") for row in credits.get(key, [])):
        raise ValueError("This upload has since been set aside. Check Pictures before trying again.")
    found = [r for r in credits["images"] if same(r)]
    if not found:
        return False
    expected = {"artist": rights["author"], "license": rights["licence"], "license_url": rights["licence_url"],
                "source_url": rights["source"], "upload_receipt": receipt, "wizard_id": upload_id,
                "uploaded_by": str(uploaded_by)}
    if (len(found) == 1 and not found[0].get("operator_off")
            and found[0].get("own_work", False) is bool(rights.get("own_work"))
            and all(found[0].get(k) == v for k, v in expected.items())):
        path = folder / found[0]["file"]
        direction = photo_directions.request(folder, path, for_line)
        if direction in credits.get(photo_directions.SENT, []):
            write_contact_sheet(folder, load_credits(folder)["images"])
            return True
    raise ValueError("That upload was already saved with other details. Check Pictures before trying again.")


def add_image(db, assets_dir, ref, rights, content, uploaded_by, *, for_line="", upload_id=""):
    if len(content) > MAX_BYTES:
        raise ValueError("Image exceeds the 20 MiB upload limit")
    from .source_policy import refuse_blocked
    refuse_blocked({"source_url": rights.get("source", ""), "license": rights.get("licence", ""),
                    "license_url": rights.get("licence_url", ""),
                    "author": rights.get("author", "")})   # an excluded source, whatever licence was typed (QF-126)
    topic = topic_for(db, ref)
    with exclusive(db.db_path, "topic-images:" + topic["id"]) as acquired:
        if not acquired:
            raise ValueError("An image job is already running for this topic")
        topic_for(db, topic_ref(topic["id"]))
        from .commons import kept_jpeg
        with opened_image(content) as original:
            original.load()
            kept = kept_jpeg(content, original)   # an upright JPEG keeps its own bytes, metadata (GPS) stripped
            image = ImageOps.exif_transpose(original).convert("RGB")  # upright: a phone photo sent as a file
        directory = Path(assets_dir) / topic["id"]
        directory.mkdir(parents=True, exist_ok=True)
        name = "telegram_" + uuid4().hex + (".jpg" if kept is not None else ".png")
        lock = pool_lock(directory)   # the same writer lock as Drop, Undo, Keep and the background screening
        try:
            lock.__enter__()
        except PoolBusy:   # nothing is written: no file is left without its record (TG-G3 review R6)
            raise PoolBusy("A photo fetch or check for this topic is running (it can take a few minutes). "
                           "Nothing was saved. Send the image again when it finishes.") from None
        try:
            submitted = {}
            if for_line and upload_id:
                from .checkpoints import fingerprint
                receipt = fingerprint([topic["id"], for_line, str(uploaded_by), rights,
                                       hashlib.sha256(content).hexdigest()])
                if _already_added(directory, upload_id, receipt, for_line, rights, uploaded_by):
                    return topic["id"]
                submitted = {"wizard_id": upload_id, "upload_receipt": receipt}
            if kept is not None:
                (directory / name).write_bytes(kept)
            else:
                image.save(directory / name, "PNG")   # decoded once (rotated, CMYK, not a JPEG): lossless (QF-13)
            credits = load_credits(directory)
            credits["reviewed"] = False
            credits["images"].append({"file": name, "title": "Operator-supplied image", "artist": rights["author"],
                "license": rights["licence"], "license_url": rights["licence_url"], "source_url": rights["source"],
                "attribution_required": rights["licence"].upper().startswith("CC BY"), "uploaded_by": str(uploaded_by),
                **submitted, **({"own_work": True} if rights.get("own_work") else {})})
            if for_line:
                from .photo_directions import attach
                attach(credits, directory, directory / name, for_line)
            save_credits(directory, credits)
            write_contact_sheet(directory, credits["images"])
        except BaseException:
            if not any(r.get("file") == name for r in load_credits(directory, include_missing=True)["images"]):
                (directory / name).unlink(missing_ok=True)
            raise
        finally:
            lock.__exit__(None, None, None)
        return topic["id"]


def canonical_ref(db, ref):
    """The stable topic_ref for whatever a typed or tapped reference names, so one topic is one job however it was
    asked for (TG-G4 review S2-2); the reference unchanged when it names no topic (the handler then says why)."""
    try:
        return topic_ref(topic_for(db, ref, check_producing=False)["id"])
    except ValueError:
        return ref


def _image_queries():
    from . import config
    from .topic_store import read_queries
    return read_queries(config.TOPICS_DIR / "image_queries.json")   # with this host's own (QF-111)


FETCH_HOLD = "No curated photo search for this topic yet: upload your own photos."


def subject_line(topic_id, serial):
    """(the topic photo card's line on the page its photos are checked against, whether this host may set it) (rc87):
    a page the operator can see is wrong (a display title taken for one) or missing, and change with /photos N
    subject. A topic whose searches ship with the release has its page set there. ("", False) without searches."""
    from . import config
    from .topic_store import shipped_ids
    try:
        spec = _image_queries().get(topic_id)
        settable = topic_id not in shipped_ids(config.TOPICS_DIR / "image_queries.json")
    except (OSError, ValueError):
        return "", False
    if not isinstance(spec, dict):
        return "", False
    if spec.get("wikidata_title"):
        return f"📖 Subject page: {spec['wikidata_title']}", settable
    if spec.get("qid"):
        return f"📖 Subject: Wikidata item {spec['qid']}", settable
    return (f"📖 Subject page: none found. Set it with /photos {serial} subject and the page title"
            if settable else "📖 Subject page: none"), settable


def last_picture_shortage(db, topic_id: str) -> str:
    """Show the last Reel's actual count, never use it as a requirement for a new cut.

    Read only the newest Reel for this topic. A later attempt supersedes an older
    failure even when both started in the same second. rc103 recorded the numbers
    in scene_planner.coverage_refusal, before any retry could replace the plan.
    """
    with db._conn() as conn:
        row = conn.execute(
            "SELECT status, error FROM runs WHERE topic_id=? AND content_format='reel' "
            "ORDER BY rowid DESC LIMIT 1", (topic_id,)
        ).fetchone()
    if not row or row[0] != "failed":
        return ""
    error = str(row[1] or "")
    if not error.startswith("MissingAssetsError: Reel photo coverage: "):
        return ""
    detail = error.partition(" What to do:")[0]
    report, unused, _ = detail.partition(". Unused photos of the topic are left, but none may stand in for ")
    if ". The photo set is too thin: no unused photo of the topic was left for " in report:
        return ("The last Reel stopped because a line had no unused matching photo. "
                "Check the pictures for that line before retrying.")
    counts = re.search(r"\. The photo set is too thin \(([0-9]{1,4}) distinct photos for "
                       r"([0-9]{1,4}) photo beats\)", report)
    if not counts:
        # Report only the first explicit pair. Later problems can refer to a
        # different shot. Quoted narration is not evidence of a pool count.
        pair = re.match(r"MissingAssetsError: Reel photo coverage: a photo shown again: "
                        r"beat ([1-9][0-9]{0,3}) repeats beat ([1-9][0-9]{0,3})(?=[,;.] |\.?$)", detail)
        if not pair or int(pair[1]) <= int(pair[2]):
            return ""
        reason = "The unused pictures did not fit. " if unused else ""
        return (f"In the last failed Reel, shot {pair[1]} repeated shot {pair[2]}. "
                f"{reason}Check for a matching picture before retrying.")
    have, shots = map(int, counts.groups())
    if have >= shots:
        return ""
    return (f"The last Reel stopped with {have} distinct photos available for {shots} photo shots. "
            "Check for more matching pictures before retrying.")


def fetch_hold(topic_id):
    """Why Fetch cannot run for this topic ("" when it can): the screens and the fetch read the same searches."""
    try:
        return "" if _image_queries().get(topic_id) else FETCH_HOLD
    except (OSError, ValueError) as exc:
        return f"Photo searches unreadable ({exc}): upload your own photos."


class PartialFetch(NamedTuple):
    """Saved photos from an incomplete search, in the same order as a complete Fetch."""
    topic_id: str
    count: int
    licences: dict | None


def fetch_images(db, assets_dir, ref):
    """(topic id, the set's photo count, what became of its photos held for a licence never confirmed at its source:
    fetch_commons_images.reconfirm_held's outcome, None when the set held none)."""
    from . import commons_pause
    if commons_pause.paused(db):
        raise ValueError(commons_pause.PAUSED)
    topic = topic_for(db, ref)
    with exclusive(db.db_path, "topic-images:" + topic["id"]) as acquired:
        if not acquired:
            raise ValueError("An image job is already running for this topic")
        topic_for(db, topic_ref(topic["id"]))
        from scripts.fetch_commons_images import fetch_topic, reconfirm_held
        spec = _image_queries().get(topic["id"])
        if not spec:
            raise ValueError(FETCH_HOLD)
        from . import commons
        from .asset_pipeline import rate_limit_hold
        from .local_time import until_words
        from .operator_jobs import NotNow

        def held_words() -> str:   # with its day when it ends on another one (rc89: a hold may last 24 h)
            held = rate_limit_hold()
            return (f"Wikimedia asked us to slow down (HTTP 429). Fetch again after {until_words(held)}."
                    if held else "")
        def busy_words(seconds: int) -> str:
            minutes = max(1, (seconds + 59) // 60)
            unit = "minute" if minutes == 1 else "minutes"
            return (f"Commons' picture search is too busy just now. What was found is kept. "
                    f"Fetch again in about {minutes} {unit}.")

        if held := held_words():   # rc88 R3: a 429 another process met holds this Fetch too
            raise NotNow(held)

        def standing() -> str:
            """What the set has now, and who goes on (rc97: "What was found is kept" said neither how much nor whether
            anything is left to do)."""
            import time
            from datetime import UTC, datetime, timedelta

            from . import today, topic_intake
            seen = topic_intake.pictures(topic["id"], Path(assets_dir))
            said = f" It has {seen.have} usable picture{'s' * (seen.have != 1)}, {seen.need} are needed."
            due = topic_intake.search_from(seen, load_credits(Path(assets_dir) / topic["id"]))
            if (topic.get("status") == "queued" and today.due_time(db, time.time()) is not None
                    and due is not None and due <= datetime.now(UTC) + timedelta(days=1)):
                said += " The nights look for more by themselves."
            return said

        if seconds := commons.search_rest_seconds():
            raise NotNow(busy_words(seconds) + standing())

        def look() -> None:   # the new photos get their verdicts now, so the sheet you review shows them (2026-10-25)
            try:
                from .image_review import screen_unchecked
                screen_unchecked(topic, Path(assets_dir) / topic["id"])
            except Exception as e:
                log.warning("New photos of %s not screened: %s", topic["id"], e)
        count = 0
        licences = None
        token = commons_pause.SKIPPED.set(False)
        try:
            licences = reconfirm_held(topic, Path(assets_dir))   # before the search, and whatever the set's size (rc87)
            count = fetch_topic(topic, spec, assets_dir=Path(assets_dir))
            if commons_pause.SKIPPED.get():
                raise commons.requests.RequestException("Commons interrupted the picture search.")
        except commons.requests.RequestException as e:   # including a 429 that expired during the museum fallback
            if held := held_words():
                raise NotNow(held + standing()) from e
            if commons_pause.paused(db):
                raise NotNow(commons_pause.PAUSED + standing()) from e
            if seconds := commons.search_rest_seconds():
                look()   # rc96: and looked at: twelve maps the topic's category gave stood unrated, so it never counted
                raise NotNow(busy_words(seconds) + standing()) from e
            if commons_pause.SKIPPED.get():
                paused = commons_pause.paused(db)
                if not count and not paused:
                    # A short set or a missing essential re-raises the original error after
                    # saving museum results. No return value reached the assignment above.
                    saved = load_credits(Path(assets_dir) / topic["id"])
                    count = sum(not retired_licence(row) for row in saved.get("images", []))
                    if held := held_words():
                        raise NotNow(held + standing()) from e
                    paused = commons_pause.paused(db)
                if count and not paused:
                    # A fallback can fill even a whole set. The interruption still prevents
                    # treating it as an exhaustive search, but the saved photos need verdicts.
                    look()
                    return PartialFetch(topic["id"], count, licences)
                why = (commons_pause.PAUSED if paused
                       else "The Commons search was interrupted. Saved photos are kept. Please fetch again.")
                raise NotNow(why + standing()) from e
            raise
        finally:
            commons_pause.SKIPPED.reset(token)
        look()
        return topic["id"], count, licences


def held_licences_text(outcome) -> str:
    """One plain line for the Fetch result about the photos that were held back because their licence had never been
    confirmed at its source (fetch_images' third value), in the photo sheet's words ("held back for rights"); ""
    when the set held none. Counts only: no file, no id. Confirmed: only photos that ended with no rights gap. A
    photo nothing could be asked about is said as not checked, never as one the source did not confirm."""
    if not outcome or not (outcome["confirmed"] or outcome["held"]):
        return ""
    confirmed, held = outcome["confirmed"], outcome["held"]
    unchecked, other = outcome.get("unchecked", 0), outcome.get("other_hold", 0)
    refused = held - unchecked - other   # asked about that very file, and not confirmed
    its, it, them = ("its", "it", "it") if held == 1 else ("their", "they", "them")
    if outcome.get("stopped"):
        why = "the source could not be asked just now. Fetch again later."
    elif refused == held:
        why = f"the source did not confirm {its} licence."
    elif unchecked == held:   # no key for the source, another aggregator, a file at another address
        why = f"{it} could not be checked at {its} source."
    elif other == held:
        why = f"the source confirmed {its} licence, and another rights check still holds {them}."
    else:
        why = ", ".join(
            ([f"{unchecked} could not be checked at {'its' if unchecked == 1 else 'their'} source"]
             if unchecked else [])
            + ([f"the source did not confirm the licence of {refused}"] if refused else [])
            + ([f"another rights check still holds {other}"] if other else [])) + "."
    if not confirmed:
        return f"{held} photo{'s' if held != 1 else ''} stay{'s' if held == 1 else ''} held back for rights: {why}"
    text = (f"Licence confirmed at the source for {confirmed} photo{'s' if confirmed != 1 else ''} that "
            f"{'was' if confirmed == 1 else 'were'} held back for rights")
    return f"{text}; {held} more stay{'s' if held == 1 else ''} held back: {why}" if held else text + "."


@functools.lru_cache(maxsize=4096)
def file_digest(path: str, size: int, changed: int) -> str:
    """A picture's SHA-256, read once while its size and time stay: for drawing a page, never for a decision."""
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _without_views(record: Path) -> str | None:
    """The digest of what a set's record says but for the views on it, however it is written; None for one that cannot
    be read (its bytes are taken then)."""
    from .photo_views import KEY
    try:
        data = json.loads(record.read_bytes())
        if isinstance(data, list):
            data = {"images": data}
        data.setdefault("reviewed", False)
        for key in ("images", "rejected_by_review", "diversity_reserve"):
            for row in data.get(key) or []:
                row.pop(KEY, None)
    except (ValueError, AttributeError, TypeError):
        return None
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def review_digest(directory, shown=None, drawing=False):
    """Bind the topic and ordered tile identities to the file bytes, effective rights and storyboard. `drawing`: the
    pictures' digests may be the ones of an earlier drawing (a decision reads every byte). What view a picture shows
    (photo_views) is no part of the set: a look at it, or your word on it, changes nothing you decided on."""
    directory = Path(directory).resolve()
    if shown is None:
        shown = set_rows(directory, load_credits(directory))
    from .photo_views import KEY
    manifest = [directory.name, [{k: v for k, v in r.items() if k != KEY} if isinstance(r, dict) else r for r in shown]]
    from . import host_state
    records = {"credits.json", "storyboard.json"}
    names = sorted({p.name for p in directory.iterdir()} | {n for n in records if host_state.exists(directory / n)})
    for name in names:
        path = directory / name
        if (name in records or name.endswith(PHOTO_SIDECARS)
                or path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}):
            if path.name in {"contact_sheet.jpg", "contact_sheet.png"}:
                continue
            if path.resolve().parent != directory:
                raise ValueError("Image set contains a path outside its topic folder")
            # the rights and storyboard records as this host has them (QF-111: data/host/'s copy when it has one)
            source = host_state.current(path) if name in records else path
            if drawing and name not in records:
                stat = source.stat()
                manifest.append((name, file_digest(str(source), stat.st_size, stat.st_mtime_ns)))
                continue
            if name == "credits.json" and (bare := _without_views(source)) is not None:
                manifest.append((name, bare))
                continue
            with source.open("rb") as stream:
                manifest.append((name, hashlib.file_digest(stream, "sha256").hexdigest()))
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:32]
