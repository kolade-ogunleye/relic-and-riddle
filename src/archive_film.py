"""
src/archive_film.py
===================
Real archive film for a topic, found where its rights are stated, held for the operator's approval
(operator, 2026-10-28: Archive.org and Europeana as footage sources; real film over AI motion).

  - Internet Archive: films whose own record carries an explicit open licence (public domain mark, CC0, CC BY;
    never CC BY-SA: footage.clip_licence_problem). A collection is never enough: Prelinger's rights
    page says "While some Prelinger films are in the public domain, many are not". Broadcast captures
    (tvarchive, tvnews) are never taken.
  - Europeana: video whose holder's rights statement is open and whose record links to a file, not a viewing
    page (most Europeana video is in copyright or educational-only: ERT's Antikythera films are InC-EDU).

Found films are downloaded (HTTPS from the archive's own hosts, size-capped) into assets/<topic>/footage/pending/
with a still and their rights record. Nothing is used until the operator sends a choice from its film sheet. Approved
clips join assets/<topic>/footage/, the curated footage every run already uses within FOOTAGE_MAX_SHARE, muted,
one segment per source, credited. Relevant films without an open licence are listed to ask their holder.
"""

import hashlib
import json
import logging
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

import requests

from . import config
from .atomic_files import write_json
from .commons import hold_seconds
from .credits import KEPT_UNDO_HOURS, license_allowed, normalize, sha256_file
from .museum_sources import europeana_search, open_licence
from .publication_lock import publication_lock

log = logging.getLogger(__name__)

SEARCH = "https://archive.org/advancedsearch.php"
METADATA = "https://archive.org/metadata/"


# archive.org's User-Agent: the brand and what it is for. No contact: archive.org does not ask for one, and a contact
# goes only to a service whose policy asks for it (operator, 2026-12-04; commons.headers_for).
UA = {"User-Agent": "RelicAndRiddle/1.0 (archive film for history videos)"}
PAUSE = 1.0                     # archive.org asks automated clients to space their requests
BROADCAST = {"tvarchive", "tvnews"}
COMMUNITY = {"opensource_movies", "opensource", "community_video", "communityvideos", "folksoundomy"}
OPEN_URLS = ["http://creativecommons.org/publicdomain/mark/1.0/", "https://creativecommons.org/publicdomain/mark/1.0/",
             "http://creativecommons.org/publicdomain/zero/1.0/", "https://creativecommons.org/publicdomain/zero/1.0/",
             "http://creativecommons.org/licenses/by/4.0/", "https://creativecommons.org/licenses/by/4.0/",
             "http://creativecommons.org/licenses/by/3.0/", "http://creativecommons.org/licenses/by-sa/4.0/",
             "http://creativecommons.org/licenses/by-sa/3.0/"]
ASK = {"prelinger": "Prelinger Archives: prelingerclips@gmail.com"}
PENDING, DECISIONS = "pending", "decisions.json"
REVERSALS = "reversals.jsonl"   # every undone Use, for the audit: what was approved, when it was reversed
FILMS_PER_PAGE = 2
DROPPED = ".dropped"            # a decided film's receipt (and a dropped one's files), kept for its Undo
DROP_UNDO_MINUTES = 10
# Names an approved film may never take: the folder's own records and the operator's uploaded clip (a film named
# "01_decisions.mp4" was given decisions.mp4, whose rights record is the journal: TG-G3 review).
RESERVED_STEMS = {"decisions", "reversals", "pending", "curated_footage", DROPPED}


# rc88: after archive.org answers 429, this process asks it nothing more for a while (commons.hold_seconds: at least
# RATE_LIMIT_HOLD, or its Retry-After, capped): the search stops there, and the next query, film or nightly topic does
# not go round it.
_held_until = 0.0   # time.monotonic() the hold ends


def rate_limited() -> bool:
    """archive.org answered 429 within its hold: no request goes to it from this process now."""
    return time.monotonic() < _held_until


def _get(url: str, params: Optional[dict] = None) -> Optional[dict]:
    global _held_until
    if rate_limited():
        return None
    time.sleep(PAUSE)
    try:
        r = requests.get(url, params=params, headers=UA, timeout=40)
        if r.status_code == 429:
            _held_until = time.monotonic() + hold_seconds(r.headers.get("Retry-After", ""), "archive.org")
            log.info("archive.org asked us to slow down; stopping this search.")
            return None
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError) as e:
        log.info("archive.org unavailable (%s).", e)
        return None


def _relevant(text: str, keywords: List[str]) -> bool:
    t = normalize(text)
    return any(normalize(k) in t for k in keywords if k)


def _best_file(files: List[dict]) -> Optional[dict]:
    """The h.264 MP4 under the size cap, largest first (the best quality we may take)."""
    cap = config.ARCHIVE_FILM_MAX_MB * 1_000_000
    mp4 = [f for f in files if str(f.get("name", "")).lower().endswith(".mp4") and 0 < int(f.get("size") or 0) <= cap]
    return max(mp4, key=lambda f: int(f.get("size") or 0)) if mp4 else None


def archive_candidates(query: str, keywords: List[str], limit: int = 6) -> Tuple[List[dict], List[dict]]:
    """(films we may use, relevant films to ask about) for one search."""
    licences = " OR ".join(f'"{u}"' for u in OPEN_URLS)
    base = f"({query}) AND mediatype:movies AND NOT collection:({' OR '.join(sorted(BROADCAST))})"  # one query text every time
    usable, ask = [], []
    found = _get(SEARCH, {"q": f"{base} AND licenseurl:({licences})", "fl[]": ["identifier", "title"], "rows": limit,
                          "output": "json"}) or {}
    for doc in (found.get("response") or {}).get("docs", []):
        record = _get(METADATA + doc["identifier"]) or {}
        meta = record.get("metadata") or {}
        collections = set(meta.get("collection") if isinstance(meta.get("collection"), list) else [meta.get("collection")])
        rights = open_licence(str(meta.get("licenseurl") or ""))
        # Named in its title or subject tags: a description mentioning the topic in passing is not footage of it
        # ("First Spaceship On Venus", 1960, matched Tunguska on its description: 2026-10-28)
        subjects = meta.get("subject") if isinstance(meta.get("subject"), list) else [meta.get("subject") or ""]
        text = " ".join([str(meta.get("title", ""))] + [str(s) for s in subjects])
        if (collections & BROADCAST or not rights or not license_allowed(rights[0], False)
                or not _relevant(text, keywords)):
            continue  # confirmed from the item's own record, not the search index
        from .source_policy import blocked_source
        if blocked_source({"license": rights[0], "source_url": f"https://archive.org/details/{doc['identifier']}",
                           "creator": str(meta.get("creator") or ""), "credit": str(meta.get("source") or ""),
                           "collections": sorted(str(c) for c in collections if c)}):
            continue  # an excluded source (QF-126)
        best = _best_file(record.get("files") or [])
        if not best:
            continue
        usable.append({"provider": "archive.org", "id": doc["identifier"], "title": str(meta.get("title") or doc["identifier"]),
                       "year": str(meta.get("year") or meta.get("date") or "")[:4], "artist": str(meta.get("creator") or "Internet Archive"),
                       "license": rights[0], "license_url": rights[1], "attribution_required": not rights[0].startswith(("Public", "CC0")),
                       "source_url": f"https://archive.org/details/{doc['identifier']}",
                       "download_url": f"https://archive.org/download/{doc['identifier']}/{best['name']}",
                       "description": re.sub("<[^>]+>", " ", str(meta.get("description") or ""))[:300],
                       "collections": sorted(c for c in collections if c),
                       # A community upload's licence is its uploader's say-so; an institution's is the holder's
                       "community_upload": bool(collections & COMMUNITY) or not (collections - COMMUNITY)})
    for collection, contact in ASK.items():
        found = _get(SEARCH, {"q": f"{base} AND collection:{collection} AND NOT licenseurl:[* TO *]",
                              "fl[]": ["identifier", "title", "year"], "rows": 3, "output": "json"}) or {}
        for doc in (found.get("response") or {}).get("docs", []):
            if _relevant(str(doc.get("title", "")), keywords):
                ask.append({"title": doc.get("title", ""), "year": str(doc.get("year") or ""), "contact": contact,
                            "source_url": f"https://archive.org/details/{doc['identifier']}"})
    return usable, ask


def europeana_candidates(query: str, keywords: List[str]) -> List[dict]:
    out = []
    for c in europeana_search(query, limit=6, media_type="VIDEO"):
        if license_allowed(c.get("license", ""), False) and _relevant(f"{c['title']} {c['description']}", keywords):
            out.append({**c, "provider": "europeana", "id": "eu-" + re.sub(r"\W+", "-", c["source_url"])[-60:]})
    return out


def _decisions(folder: Path) -> dict:
    try:
        return json.loads((folder / DECISIONS).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


@contextmanager
def _film_lock(folder: Path):
    with publication_lock(folder / DECISIONS, "archive-film", wait=10):
        decided = _decisions(folder)
        _finish_decisions(folder, decided)
        yield decided


def _offer(folder: Path, cand: dict) -> dict | None:
    """Prepare a complete candidate away from readers. Publish its movie last, under the decision lock."""
    from .footage import download, probe
    pending = folder / PENDING
    with tempfile.TemporaryDirectory(dir=pending) as stage:
        clip = Path(stage) / "film.mp4"
        try:
            download(cand["download_url"], "archive" if cand["provider"] == "archive.org" else "europeana", clip,
                     max_bytes=config.ARCHIVE_FILM_MAX_MB * 1_000_000)
            info = probe(clip)
            at = max(1.0, info["duration"] * 0.35)
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file", "-ss", f"{at:.1f}", "-i", str(clip),
                            "-frames:v", "1", "-vf", "scale=720:-2", str(clip.with_suffix(".jpg"))], check=True, timeout=120,
                           capture_output=True)
        except Exception as e:
            log.info("Film %s not taken: %s", cand["id"], e)
            return None
        # what a found film shows is the operator's to say (decide), never the search's
        record = {k: v for k, v in cand.items() if k not in ("download_url", "shows")}
        record.update(duration=round(info["duration"], 1), width=info["width"], height=info["height"],
                      fetched_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        with _film_lock(folder) as decided:
            items = _pending(pending)
            if cand["id"] in decided or any(r["id"] == cand["id"] for _, r in items):
                return None
            n = 1 + max((int(p.stem.split("_")[0]) for p in pending.iterdir()
                         if p.stem.split("_")[0].isdigit()), default=0)
            dest = pending / f"{n:02d}_{re.sub(r'[^A-Za-z0-9-]+', '-', cand['id'])[:50]}.mp4"
            write_json(dest.with_suffix(".json"), record)
            # Short clips may produce no frame at the requested timestamp.
            if clip.with_suffix(".jpg").is_file():
                clip.with_suffix(".jpg").replace(dest.with_suffix(".jpg"))
            clip.replace(dest)
        return record


def pending_mb(assets_dir: Path, topic_id: str) -> float:
    """What the topic's films waiting for a choice take on disk (MB: each segment, its still and record)."""
    folder = Path(assets_dir) / topic_id / "footage" / PENDING
    return sum(p.stat().st_size for p in folder.iterdir() if p.is_file()) / 1e6 if folder.is_dir() else 0.0


def find(topic: Dict[str, Any], spec: Dict[str, Any], assets_dir: Path, max_clips: int = 4,
         europeana: bool = True, max_pending_mb: float | None = None) -> Dict[str, Any]:
    """Searches with the topic's curated queries and keywords, downloads up to max_clips new films into the pending
    folder (a still and a rights record beside each), and returns {"saved": [...], "ask": [...]}. The nightly intake
    (rc88) asks Europeana only with a project key (`europeana`) and stops once the pending films reach
    `max_pending_mb` (one segment may pass it); the operator's Find film asks as before."""
    folder = Path(assets_dir) / topic["id"] / "footage"
    pending = folder / PENDING
    pending.mkdir(parents=True, exist_ok=True)
    with _film_lock(folder) as decided:
        have = set(decided) | {r["id"] for _, r in _pending(pending)}
    keywords = spec.get("keywords") or [topic.get("title", "")]
    saved, ask, seen = [], [], set()
    for query in (spec.get("queries") or [topic.get("title", "")])[:4]:
        if rate_limited():   # rc88: a 429 stops the whole search, not only its query
            break
        if max_pending_mb is not None and (len(saved) >= max_clips
                                           or pending_mb(assets_dir, topic["id"]) >= max_pending_mb):
            break   # the nightly intake's cap is reached: no further query is asked
        usable, asks = archive_candidates(query, keywords)
        ask += [a for a in asks if a["source_url"] not in {x["source_url"] for x in ask}]
        for cand in usable + (europeana_candidates(query, keywords) if europeana else []):
            if len(saved) >= max_clips or rate_limited() or (
                    max_pending_mb is not None and pending_mb(assets_dir, topic["id"]) >= max_pending_mb):
                break
            if cand["id"] in seen or cand["id"] in have:
                continue  # already offered, used or rejected: never fetched twice
            seen.add(cand["id"])
            record = _offer(folder, cand)
            if record:
                saved.append(record)
    return {"saved": saved, "ask": ask[:6]}


def pending_list(assets_dir: Path, topic_id: str) -> List[Tuple[Path, dict]]:
    folder = Path(assets_dir) / topic_id / "footage"
    with _film_lock(folder):
        return _pending(folder / PENDING)


def _pending(folder: Path) -> list[tuple[Path, dict]]:
    out = []
    for p in sorted(folder.glob("*.mp4")) if folder.is_dir() else []:
        try:
            record = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and "clip_id" in record:   # a hand-cut clip (footage.GUARD says why)
            record = {"id": record["clip_id"], **{k: v for k, v in record.items() if k != "clip_id"}}
        out.append((p, record))
    return out


def revision(topic_id: str, items: list[tuple[Path, dict]]) -> str:
    """Bind each displayed number to its archive ID, exact film, pictured still and rights record."""
    data = [(p.name, record, sha256_file(p), sha256_file(p.with_suffix(".jpg"))) for p, record in items]
    return hashlib.sha256(json.dumps([topic_id, data], sort_keys=True).encode()).hexdigest()[:24]


def choice_tag(stamp: str, number: int, use: bool | str) -> str:
    """The revision binds each number to its file and rights, including when two records share an archive ID. `use`:
    True, False (drop) or "real" (use it as real film: decide)."""
    action = json.dumps([stamp, number, use]).encode()
    return f"@{stamp}.{hashlib.sha256(action).hexdigest()[:16]}"


def sheet(items: list[tuple[Path, dict]], out: Path, start: int = 1) -> Path | None:
    """The pending films' stills on one numbered image, as the /photos sheet is, for one look in the chat."""
    from PIL import Image, ImageDraw
    if not items:
        return None
    w, h, cols = 480, 360, 2
    rows = -(-len(items) // cols)
    canvas = Image.new("RGB", (cols * w, rows * h), (20, 20, 20))
    draw = ImageDraw.Draw(canvas)
    shown = False
    for i, (path, _) in enumerate(items):
        try:
            with Image.open(path.with_suffix(".jpg")) as im:
                im = im.convert("RGB")
                im.thumbnail((w - 8, h - 8))
                x, y = (i % cols) * w + (w - im.width) // 2, (i // cols) * h + (h - im.height) // 2
                canvas.paste(im, (x, y))
                shown = True
        except OSError:
            draw.text(((i % cols) * w + 90, (i // cols) * h + h // 2), "No still available", fill="white")
        draw.rectangle([(i % cols) * w + 8, (i // cols) * h + 8, (i % cols) * w + 64, (i // cols) * h + 64], fill=(0, 0, 0))
        draw.text(((i % cols) * w + 28, (i // cols) * h + 22), str(start + i), fill=(255, 215, 0))
    if not shown:
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, quality=88)
    return out


def card(assets_dir: Path, topic: dict, ask=None, key: str = "", *, items=None, start: int = 1, total=None) -> str:
    """What the topic has: films waiting for a decision (numbered as on the sheet), films in use, holders to ask."""
    import html
    from .telegram_bot import safe_html_truncate

    def field(value, limit):
        return safe_html_truncate(html.escape(" ".join(str(value).split()), quote=False), limit)

    if items is None:
        items = pending_list(assets_dir, topic["id"])
    folder = Path(assets_dir) / topic["id"] / "footage"
    in_use = [p for p in folder.glob("*.mp4")] if folder.is_dir() else []
    serial = str(topic.get("serial") or key)
    heading = (f"#{serial} · " if serial.isdecimal() else "") + field(topic.get("title") or topic["id"], 60)
    lines = [f"🎞 <b>Archive film</b> · {heading}"]
    if items:
        count = str(len(items)) if not total or total == len(items) else f"{start}–{start + len(items) - 1} of {total}"
        lines += ["", f"<b>Waiting for you</b> ({count})",
                  "Using a film records your approval as its worldwide rights basis. Check the licence, "
                  "then copy and send your choice. <b>Real film</b> only if it shows the real thing: any other is "
                  "shown with the word RECONSTRUCTION."]
        for n, (path, r) in enumerate(items, start):
            who = ("community upload · uploader's licence" if r.get("community_upload")
                   else "held by " + ", ".join(r.get("collections") or [r.get("provider", "")]))
            still = "" if path.with_suffix(".jpg").is_file() else " · no still"
            year = f" · {field(r['year'], 4)}" if r.get("year") else ""
            if not complete(r):   # shown and held: its neighbours stay actionable (TG-G3 review)
                lines.append(f"{n}. <b>{field(r.get('title') or path.stem, 55)}</b> · held: "
                             f"{field(held_because(r), 260)}; it can only be dropped")
                continue
            lines.append(f"{n}. <b>{field(r['title'], 55)}</b> · {field(r['license'], 30)}{still}\n"
                         f"Record {field(r['id'], 40)}{year} · {r.get('duration', 0):.0f} s · {field(who, 45)}\n"
                         f"{field(clip_words(r), 230)}")
    else:
        lines += ["", "No film is waiting."]
    lines += ["", f"<b>In use</b>: {len(in_use)} clip(s) (muted, at most {int(config.FOOTAGE_MAX_SHARE * 100)}% of a video, credited)"]
    if ask:
        lines += ["", "<b>Worth asking for</b> (no open licence; ask the holder before using):"]
        lines += [f"• <a href=\"{html.escape(a['source_url'])}\">{field(a['title'], 70)}</a> {field(a.get('year') or '', 4)} · "
                  f"{html.escape(a['contact'])}" for a in ask]
    return "\n".join(lines)


@contextmanager
def review(assets_dir: Path, topic: dict, ask, key: str, with_sheet: bool, page: int = 0):
    """Render the stills, rights and numbered choices from one snapshot. Each sender owns its image until delivery."""
    topic_id = topic["id"]
    folder = Path(assets_dir) / topic_id / "footage"
    with tempfile.TemporaryDirectory(prefix="film-sheet-") as temp:
        with _film_lock(folder):
            items = _pending(folder / PENDING)
            stamp = revision(topic_id, items)
            pages = max(1, -(-len(items) // FILMS_PER_PAGE))
            page = min(max(0, page), pages - 1)
            offset = page * FILMS_PER_PAGE
            visible = items[offset:offset + FILMS_PER_PAGE]
            text = card(assets_dir, topic, ask, items=visible, start=offset + 1, total=len(items))
            dropped = _drop_receipts(folder)[:2]
            still = sheet(visible, Path(temp) / "sheet.jpg", offset + 1) if with_sheet else None
        from .control import pager
        from .footage import REAL, shows
        from .telegram_images import topic_callback
        choices = []
        for n, (_, record) in enumerate(visible, offset + 1):
            links = [{"text": f"Film {n} source", "url": record["source_url"]}] if record.get("source_url") else []
            if record.get("license_url"):
                links.append({"text": f"Film {n} licence", "url": record["license_url"]})
            if links:
                choices.append(links)
            row = []
            real = shows(record) == REAL   # said so already: Use is enough
            verbs = ("drop",) if not complete(record) else ("use", "drop") if real else ("use", "real", "drop")
            for verb in verbs:
                tag = choice_tag(stamp, n, {"use": True, "drop": False}.get(verb, verb))
                word = "Real film" if verb == "real" else verb.title()
                row.append({"text": f"Copy {word} {n}", "copy_text": {"text": f"/footage {key} {verb} {n} {tag}"}})
            choices.append(row)
        choices += pager(f"filmlist:{key} ", page, pages)
        labels = undo_labels([receipt for _, receipt in dropped])
        for (token, receipt), label in zip(dropped, labels, strict=True):   # reversible from any reopened sheet
            verb = "use" if receipt.get("target") else "drop"
            undo = topic_callback("filmundo", topic["id"], " " + token)
            choices.append([{"text": f"↩️ Undo {verb}: {label}", "callback_data": undo}])
        yield text, choices, still, f"film:{stamp}:{page}:{sha256_file(still)}"


UNDO_LABEL = 13   # "↩️ Undo drop: " plus this many characters stays within the 28 a button shows whole


def undo_labels(receipts: list[dict]) -> list[str]:
    """Each Undo button's film, within UNDO_LABEL characters, told apart from the others shown with it (TG-G3 review
    R8: two "Panorama of…" drops showed the same button). A title too long is shortened at its start; when two would
    read the same, both show its start and end ("Panor…1935"), and failing that the archive record's end."""
    def fit(text: str) -> str:
        return text if len(text) <= UNDO_LABEL else text[:UNDO_LABEL - 1].rstrip() + "…"

    def ends(text: str) -> str:
        if len(text) <= UNDO_LABEL:
            return text
        head = (UNDO_LABEL - 1) // 2
        return text[:head].rstrip() + "…" + text[-(UNDO_LABEL - 1 - head):].lstrip()

    titles = [" ".join(str(r.get("title") or r.get("film") or "").split()) for r in receipts]
    labels = [fit(t) for t in titles]
    for shorten in (ends, None):
        clash = {x for x in labels if labels.count(x) > 1}
        if not clash:
            break
        for i, label in enumerate(labels):
            if label in clash:
                film = str(receipts[i].get("film") or "")
                labels[i] = shorten(titles[i]) if shorten else "…" + film[-(UNDO_LABEL - 1):]
    return labels


def decide(assets_dir: Path, topic_id: str, choices: list[tuple[int, str]], use: bool | str,
           by: str = "") -> list[str] | None:
    """Compare and apply a choice under the same lock. None means the displayed sheet is stale or unbound. `use` "real":
    used, and recorded as real film by the operator (`by`, now), the only way a found film becomes real (rc92 review
    M2); a plain use leaves what its record says, and one that says nothing is labelled RECONSTRUCTION."""
    folder = Path(assets_dir) / topic_id / "footage"
    with _film_lock(folder) as decided:
        items = _pending(folder / PENDING)
        if not choices:
            return None
        stamp = revision(topic_id, items)
        selected = {}
        for n, expected in choices:
            if not 1 <= n <= len(items):
                return None
            path, record = items[n - 1]
            if expected != choice_tag(stamp, n, use):
                return None
            selected[path] = record
        return _decide(folder, decided, selected.items(), use, stamp, by)


def _decide(folder: Path, decided: dict, items, use: bool | str, stamp: str, by: str = "") -> list[str]:
    """Persist the exact attestation and destination before moving any assets."""
    from .footage import guarded, shows
    occupied = {p.stem.casefold() for p in folder.iterdir()} | RESERVED_STEMS
    done = []
    for path, record in items:
        # The journal entry is the offer's own: a second offer of the same archive record (a legacy duplicate) is
        # decided by its own file, never skipped as already decided (TG-G3 review: it was stranded for good).
        key = record.get("id") or path.stem
        if key in decided:
            key = f"{key}@{path.name}"
            if key in decided:
                continue
        if use and not complete(record):
            continue   # an incomplete rights record is never attested (the sheet shows it held)
        target = ""
        if use:
            stem = Path(path.name.split("_", 1)[-1]).stem
            target = stem
            ordinal = 1
            while target.casefold() in occupied:
                ordinal += 1
                target = f"{stem}-{ordinal}"
            occupied.add(target.casefold())
            if use == "real":
                record["shows"] = "real"
            record["shows_decided"] = {"shows": shows(record), "by": by or "operator",
                                       "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            record["check_note"] = "Found in an open archive; its licence checked; approved by the operator"
            record["sha256"] = guarded(record, sha256_file(path))   # the approval vouches for these bytes only (footage ingest)
            from .image_rights import basis
            record["worldwide_basis"] = basis(
                "archive-film-operator-approved",
                record.get("source_url", ""),
                check_note=record["check_note"],
                sheet_revision=stamp,
            )
        decided[key] = {"pending": path.name, "target": target + ".mp4" if use else "", "record": record,
                        "undo": f"{round((time.time() + DROP_UNDO_MINUTES * 60) * 1000)}-{uuid4().hex[:12]}",
                                 "movie_sha": sha256_file(path), "rights_sha": sha256_file(path.with_suffix(".json")),
                                 "still_sha": sha256_file(path.with_suffix(".jpg"))}
        done.append(record.get("title", path.stem))
    write_json(folder / DECISIONS, decided)
    _finish_decisions(folder, decided)
    return done


REQUIRED = ("id", "title", "license", "source_url")


def held_because(record: dict) -> str:
    """Why a pending film cannot be approved, "" when it can: what its card and its attestation need is missing, or its
    rights do not let a clip be used (footage.clip_licence_problem)."""
    from .footage import clip_licence_problem
    missing = [k for k in REQUIRED if not str(record.get(k) or "").strip()]
    return f"its record has no {', '.join(missing)}" if missing else clip_licence_problem(record)


def complete(record: dict) -> bool:
    return isinstance(record, dict) and not held_because(record)


def clip_words(record: dict) -> str:
    """What the sheet says of a film beside its rights: real or a reconstruction, the part of the original,
    and the checks that could not run or have not (src/clips.py)."""
    from .footage import REAL, shows
    said = ["real film" if shows(record) == REAL else "not recorded as real: labelled RECONSTRUCTION"]
    part = record.get("segment")
    if isinstance(part, dict):
        at, seconds = part.get("start_s"), part.get("seconds")
        said.append(f"{at:g} to {at + seconds:g} s of the original" if all(
            isinstance(x, (int, float)) for x in (at, seconds)) else "which part of the original is not recorded")
        named = " or ".join(map(str, record.get("line_names") or [])) or "nothing yet"
        said.append("shows the subject" if record.get("match") == "strong" else f"context, under a line naming {named}")
    checks = record.get("checks")
    said += [f"not checked: {what}" for what, result in (checks.items() if isinstance(checks, dict) else ())
             if result != "passed"]
    return " · ".join(said)


def _keep_receipt(folder: Path, film_id: str, tx: dict, path: Path, rights: Path, still: Path) -> None:
    """A decision's Undo receipt (TG-G3 review: a Drop removed the film's files and a reopened sheet had no way back;
    a Use could not be reversed). A Drop's three files move aside with it; a Use keeps a copy of the pending rights
    record, its movie and still having moved to their approved place. Replays after an interruption."""
    token = tx["undo"]
    if not re.fullmatch(r"[0-9]{13}-[0-9a-f]{12}", token):
        raise ValueError("Invalid Undo receipt in the archive film decision.")
    kept = folder / PENDING / DROPPED
    kept.mkdir(parents=True, exist_ok=True)
    receipt = kept / f"{token}.receipt.json"
    if rights.exists() and not (kept / f"{token}.rights.json").exists():
        import shutil
        shutil.copyfile(rights, kept / f"{token}.rights.json")
    if not receipt.exists():
        write_json(receipt, {"film": film_id, "pending": tx["pending"], "target": tx["target"],
                             "title": tx["record"].get("title", film_id),
                             **{k: tx[k] for k in ("movie_sha", "rights_sha", "still_sha")}})
    if not tx["target"]:
        for source, suffix in ((path, ".mp4"), (still, ".jpg")):
            if source.exists():
                source.replace(kept / f"{token}{suffix}")


def _drop_receipts(folder: Path) -> list[tuple[str, dict]]:
    """Live drop receipts (token, receipt), newest first. Call under the film lock: expired ones are removed."""
    kept = folder / PENDING / DROPPED
    live = []
    for receipt in kept.glob("*.receipt.json") if kept.is_dir() else []:
        token = receipt.name.partition(".")[0]
        if not re.fullmatch(r"[0-9]{13}-[0-9a-f]{12}", token):
            continue
        if undo_lapsed(token, (kept / f"{token}.requested").is_file()):
            for path in kept.glob(token + ".*"):
                path.unlink(missing_ok=True)
            continue
        try:
            live.append((token, json.loads(receipt.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    return sorted(live, reverse=True)


def undo_deadline(token: str, kept: bool) -> float:
    """When an Undo receipt named `token` (its window's end in ms, then a nonce) lapses: its window, or for an Undo
    kept inside it, the window plus KEPT_UNDO_HOURS (TG-G3 review K1). Shared by film and clip receipts."""
    return int(token.partition("-")[0]) / 1000 + (KEPT_UNDO_HOURS * 3600 if kept else 0)


def undo_lapsed(token: str, kept: bool) -> bool:
    return undo_deadline(token, kept) <= time.time()


def kept_undos(assets_dir: Path, topic_id: str) -> list[str]:
    """The tokens of this topic's kept film Undos, still owed a run or an expiry message (bot start)."""
    kept = Path(assets_dir) / topic_id / "footage" / PENDING / DROPPED
    found = [m.name.partition(".")[0] for m in kept.glob("*.requested")] if kept.is_dir() else []
    return sorted(t for t in found if re.fullmatch(r"[0-9]{13}-[0-9a-f]{12}", t))


def settle_kept_undo(assets_dir: Path, topic_id: str, token: str) -> None:
    """A kept Undo that expired is no longer owed: its request goes, and a lapsed receipt with it."""
    folder = Path(assets_dir) / topic_id / "footage"
    with _film_lock(folder):
        _settle(folder / PENDING / DROPPED, token)


def _settle(kept: Path, token: str) -> None:
    """Call under the film lock. The request goes, so the receipt lapses with its normal window, and a receipt past
    that window goes at once (TG-G3 review K3: a refused kept Undo kept its button and an Undo slot for ever)."""
    (kept / f"{token}.requested").unlink(missing_ok=True)
    _drop_receipts(kept.parent.parent)


def decision_receipt(assets_dir: Path, topic_id: str, token: str) -> dict | None:
    """The live receipt of a decision's Undo, or None."""
    folder = Path(assets_dir) / topic_id / "footage"
    with _film_lock(folder):
        return dict(_drop_receipts(folder)).get(token)


def request_undo(assets_dir: Path, topic_id: str, token: str) -> bool:
    """Keep an Undo asked for inside its window that cannot run now (a video of the topic is being made): its
    receipt outlives the window until the Undo runs (TG-G3 review R4). False when the window had ended."""
    folder = Path(assets_dir) / topic_id / "footage"
    with _film_lock(folder):
        if token not in dict(_drop_receipts(folder)):
            return False
        (folder / PENDING / DROPPED / f"{token}.requested").write_text(str(time.time()), encoding="utf-8")
        return True


def undo_decision(assets_dir: Path, topic_id: str, token: str) -> tuple[bool, str]:
    """Reverse a Drop or a Use while its Undo lasts, under the decision lock: the film's own movie, still and rights
    record go back on the sheet (checked by their digests), and an undone Use is written to the reversal log.
    Returns (done, the film's title or why nothing changed)."""
    folder = Path(assets_dir) / topic_id / "footage"
    with _film_lock(folder) as decided:
        found = dict(_drop_receipts(folder)).get(token)
        use = bool(found and found.get("target"))
        if found is None or decided.get(found["film"]) != ("used" if use else "dropped"):
            return False, "This decision can no longer be undone."
        kept = folder / PENDING / DROPPED
        names = [found["pending"]] + ([found["target"]] if use else [])
        if any(n != Path(n).name or Path(n).suffix.lower() != ".mp4" for n in names):
            raise ValueError("Invalid filename in the decision receipt.")
        dest = folder / PENDING / found["pending"]
        source = folder / found["target"] if use else kept / f"{token}.mp4"
        still = source.with_suffix(".jpg") if use else kept / f"{token}.jpg"
        files = [(source, dest, "movie_sha"), (kept / f"{token}.rights.json", dest.with_suffix(".json"), "rights_sha"),
                 (still, dest.with_suffix(".jpg"), "still_sha")]
        refusal = ""
        if any(d.exists() for _, d, _ in files):
            refusal = "Another film now uses this film's place; nothing was changed."
        elif any(sha256_file(saved) != found[key] for saved, _, key in files if found[key] or saved.exists()):
            refusal = "The film's files changed since the decision; nothing was changed."
        if refusal:   # refused for good: a kept Undo is no longer owed (K3)
            _settle(kept, token)
            return False, refusal
        for saved, target, _ in files:
            if saved.exists():
                saved.replace(target)
        if use:
            (folder / found["target"]).with_suffix(".json").unlink(missing_ok=True)   # its attestation
            with (folder / REVERSALS).open("a", encoding="utf-8", newline="\n") as log_file:
                log_file.write(json.dumps({"film": found["film"], "reversed": "use", "file": found["target"],
                                           "title": found.get("title"), "movie_sha": found["movie_sha"],
                                           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
        del decided[found["film"]]
        write_json(folder / DECISIONS, decided)
        (kept / f"{token}.receipt.json").unlink(missing_ok=True)
        (kept / f"{token}.requested").unlink(missing_ok=True)
        return True, found.get("title") or found["film"]


def _finish_decisions(folder: Path, decided: dict) -> None:
    """Replay an interrupted move/delete, then compact the journal to its original used/dropped format."""
    unfinished = [(film_id, tx) for film_id, tx in decided.items() if isinstance(tx, dict)]
    for film_id, tx in unfinished:
        name, target_name = tx["pending"], tx["target"]
        if not name or any(v != Path(v).name or Path(v).suffix.lower() != ".mp4" for v in (name, target_name) if v):
            raise ValueError("Invalid filename in the archive film decision.")
        path = folder / PENDING / name
        rights = path.with_suffix(".json")
        still = path.with_suffix(".jpg")
        if any(p.exists() and sha256_file(p) != tx[k] for p, k in ((path, "movie_sha"), (rights, "rights_sha"), (still, "still_sha"))):
            raise ValueError("Pending film or rights changed during the decision.")
        if target_name:
            target = folder / target_name
            evidence = target.with_suffix(".json")
            if evidence.exists() and json.loads(evidence.read_text(encoding="utf-8")) != tx["record"]:
                raise ValueError("The approved film destination contains a different rights record.")
            target_still = target.with_suffix(".jpg")
            if target_still.exists() and sha256_file(target_still) != tx["still_sha"]:
                raise ValueError("The approved film destination contains a different still.")
            if target.exists():
                if path.exists() or not evidence.exists() or sha256_file(target) != tx["movie_sha"]:
                    raise ValueError("The approved film destination is occupied.")
            else:
                if not evidence.exists():
                    write_json(evidence, tx["record"])
                if still.exists():
                    still.replace(target_still)
                path.rename(target)
        if tx.get("undo"):
            _keep_receipt(folder, film_id, tx, path, rights, still)
        elif not target_name:   # a journal entry from before drops were kept
            path.unlink(missing_ok=True)
            still.unlink(missing_ok=True)
        rights.unlink(missing_ok=True)
        decided[film_id] = "used" if target_name else "dropped"
    if unfinished:
        write_json(folder / DECISIONS, decided)
