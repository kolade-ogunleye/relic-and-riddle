"""Photos stored turned over are put upright before a run uses them.

Before 2026-10-25 the fetcher re-encoded a photo without applying its EXIF orientation, so a portrait photo
stored sideways with a rotate flag was kept sideways (production's Antikythera 07_commons.jpg: 4000x3000 for
a 3000x4000 original, 2026-10-27). Commons records each original's width and height in credits.json; a file
whose orientation disagrees is fetched again upright (commons.download_jpeg applies the orientation), the old
file kept in .orientation_backup/. One that cannot be fetched again is left out of the run, never used sideways.
"""

import json
import logging
import shutil
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from PIL import Image

from . import host_state

log = logging.getLogger(__name__)
BACKUP_DIR = ".orientation_backup"


def _items(topic_dir: Path) -> List[Dict[str, Any]]:
    try:
        credits = host_state.read_json(topic_dir / "credits.json")
    except (OSError, ValueError):
        return []
    items = credits if isinstance(credits, list) else (credits.get("images") or credits.get("items") or [])
    return [i for i in items if isinstance(i, dict) and i.get("file")]


def turned(path: Path, width: Any, height: Any) -> bool:
    """Whether the file's orientation disagrees with the original's recorded size (a square never does)."""
    try:
        recorded_w, recorded_h = int(width), int(height)
        with Image.open(path) as im:
            w, h = im.size
    except (OSError, ValueError, TypeError):
        return False
    return recorded_w != recorded_h and w != h and (w > h) != (recorded_w > recorded_h)


def sideways(topic_dir: Path) -> List[Dict[str, Any]]:
    """The topic's photos stored turned over against Commons' record."""
    return [i for i in _items(topic_dir)
            if (topic_dir / i["file"]).is_file() and turned(topic_dir / i["file"], i.get("width"), i.get("height"))]


def sheet_name(topic_dir: Path, item: Dict[str, Any]) -> str:
    """How the operator knows the photo: its number on the /photos sheet and its title ("photo 3, The
    Antikythera Mechanism (3471976134)"), never the file name: 07_commons.jpg is photo 3 on the sheet, and
    naming the file sent the operator to photo 7 (2026-10-27)."""
    title = str(item.get("title") or "").removeprefix("File:").rsplit(".", 1)[0]
    try:
        from .credits import load_credits, set_rows
        shown = [i.get("file") for i in set_rows(topic_dir, load_credits(topic_dir))]
        number = f"photo {shown.index(item['file']) + 1}"
    except Exception:
        number = "a photo"
    return f"{number}, {title}" if title else number


def _record_rows(data: Any) -> list[dict[str, Any]]:
    rows = data if isinstance(data, list) else (data.get("images") or data.get("items") or [])
    return [r for r in rows if isinstance(r, dict)]


def put_upright(topic_dir: Path) -> Tuple[List[str], Set[str]]:
    """Fetches each turned-over photo again, upright. Returns (what was done, in words; the files still turned
    over, which the run must not use).
    The download runs outside the photo pool's writer lock; the swap runs under it (credits.pool_lock) and changes
    only that photo's row, after checking the row and its bytes are as they were when the download started. The
    whole record was read before the download and written back after it, so a Drop made meanwhile was undone and
    its Undo lost (TG-G3 review R1). A failure restores only that row and its files."""
    from . import commons
    from .credits import pool_lock, sha256_file
    done: List[str] = []
    still: Set[str] = set()
    credit_path = topic_dir / "credits.json"
    for item in sideways(topic_dir):
        name, path = item["file"], topic_dir / item["file"]
        shown = sheet_name(topic_dir, item)
        url = item.get("download_url")
        requested = path.with_name(path.stem + ".upright.png")
        fresh = requested
        target = path.with_suffix(".png")
        before = sha256_file(path)
        backup = topic_dir / BACKUP_DIR / name
        try:
            if not url:
                raise ValueError("no download link recorded")
            commons.download_jpeg(url, requested, provider=item.get("provider") or None)  # its provider's hosts (QF-44)
            fresh = commons.stored(requested)   # the kept source JPEG, or the decoded PNG (QF-13)
            target = path.with_suffix(fresh.suffix)
            if turned(fresh, item.get("width"), item.get("height")):
                raise ValueError("Commons gave it turned over again")
            with pool_lock(topic_dir, wait=30):
                backup = _install(topic_dir, credit_path, name, path, target, fresh, before, backup)
            done.append(f"{shown}: was stored turned over; fetched again upright "
                        f"(the old file is kept as {BACKUP_DIR}/{backup.name})")
            log.info("Photo %s/%s was stored turned over; fetched again upright.", topic_dir.name, name)
        except Exception as e:   # PoolBusy included: the set is being changed, so this run leaves it out
            for left in {fresh, requested, requested.with_suffix(".jpg")}:
                left.unlink(missing_ok=True)
            still.add(name)
            done.append(f"{shown}: is stored turned over and could not be fetched again ({str(e)[:120]}); "
                        "this run leaves it out")
            log.warning("Photo %s/%s is turned over and was not fixed: %s", topic_dir.name, name, e)
    return done, still


def _install(topic_dir: Path, credit_path: Path, name: str, path: Path, target: Path, fresh: Path, before: str,
             backup: Path) -> Path:
    """Under the pool lock: swap one photo for its upright copy and update only its row. Returns the backup path."""
    from . import image_presentation
    from .credits import sha256_file
    from .photo_pool import signature
    data = host_state.read_json(credit_path)   # this host's copy of the pool's record as it is now (QF-111)
    entry = next((r for r in _record_rows(data) if r.get("file") == name), None)
    if entry is None or not path.is_file() or sha256_file(path) != before:
        raise ValueError("the photo was dropped or changed while it was fetched")
    if target != path and target.exists():
        raise ValueError(f"A separate {target.suffix} already exists; preserve both for review")
    old_entry, old_reviewed = dict(entry), data.get("reviewed") if isinstance(data, dict) else None
    saved_sidecars = {Path(str(target) + suffix): (Path(str(target) + suffix).read_bytes()
                      if Path(str(target) + suffix).exists() else None)
                      for suffix in (".quality.json", ".presentation.json")}
    essential = image_presentation._record(path)
    entry.update(file=target.name, **signature(fresh))
    if "sha256" in entry:
        entry["sha256"] = sha256_file(fresh)
    entry.pop("vision_review", None)  # old review bytes cannot approve a refreshed original
    if isinstance(data, dict):
        data["reviewed"] = False
    (topic_dir / BACKUP_DIR).mkdir(exist_ok=True)
    if backup.exists() and sha256_file(backup) != before:
        backup = backup.with_name(f"{backup.stem}-{before[:12]}{backup.suffix}")
    shutil.copy2(path, backup)
    installed = written = False
    try:
        fresh.replace(target)
        installed = True
        if essential:
            image_presentation.designate(target, essential["reason"])
        quality = Path(str(fresh) + ".quality.json")
        if quality.exists():
            quality.replace(Path(str(target) + ".quality.json"))
        host_state.write_bytes(credit_path, json.dumps(data, indent=2).encode("utf-8"))
        written = True
        if target != path:
            path.unlink()  # the original remains byte-for-byte in its backup, not twice in the active pool
    except Exception:
        if installed:
            if target != path:
                target.unlink(missing_ok=True)
            shutil.copy2(backup, path)
            for marker, previous in saved_sidecars.items():
                if previous is None:
                    marker.unlink(missing_ok=True)
                else:
                    marker.write_bytes(previous)
        if written:   # only this photo's row goes back, with the set's approval as it was
            entry.clear()
            entry.update(old_entry)
            if isinstance(data, dict):
                data["reviewed"] = old_reviewed
            host_state.write_bytes(credit_path, json.dumps(data, indent=2).encode("utf-8"))
        raise
    return backup
