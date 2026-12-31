"""Reopen the pictures a Reel can actually use before a new voice request."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import image_review, lineage, photo_directions, photo_pool, picture_set, prevoice_lines
from .credits import load_credits, rights_gap

Row = dict[str, Any]
ERRORS = (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError, RecursionError)


def _measured(folder: Path, path: Path, row: Row) -> Row | None:
    """Check the current file even if its saved digest agrees. A renamed or recompressed copy counts once."""
    if not path.name or path.name != Path(str(row["file"])).name or row.get("hash_error") or rights_gap(row):
        return None
    try:
        digest = photo_directions._digest(folder, path)
        signature = photo_pool.signature(path)
    except ERRORS:
        return None
    vision = row.get("vision_review") or {}
    stamps = (row.get("source_sha256"), row.get("sha256"), vision.get("sha256"), signature["source_sha256"])
    if any(stamp is not None and stamp != digest for stamp in stamps):
        return None
    return {**row, "file": path.name, "hash_flat": False, **signature}


def own(folder: Path, files: set[str], reserve: set[str] | None = None) -> dict[str, Row]:
    data = load_credits(folder)
    if not picture_set.approved(data):
        return {}
    candidates = {p.name for p, _ in photo_directions._usable(folder, data).values()}
    if reserve:
        candidates.update(row["file"] for row in image_review.reserve_photos(data["images"])
                          if row["file"] in reserve and not picture_set._people(row, data))
    ready = {}
    for row in data["images"]:
        name = row.get("file")
        if name in files and name in candidates and (current := _measured(folder, folder / name, row)):
            ready[name] = current
    return ready


def _available_in_cut(folder: Path, media: list[Path], turned: set[str]) -> set[str]:
    """A file with the right name elsewhere does not prove that the approved photo can be placed."""
    seen = set()
    root = folder.resolve()
    for item in media:
        path = Path(item)
        if path.name in turned or not path.is_file() or path.is_symlink():
            continue
        if path.resolve().parent == root:
            seen.add(path.name)
            continue
        try:
            sources = [Path(r["path"]).resolve() for r in lineage.source_chain(path)
                       if r.get("kind") != "lineage"]
        except ERRORS:
            continue
        found = {s.name for s in sources if s.parent == root and s.name not in turned}
        if len(found) == 1:
            seen.update(found)
    return seen


def for_take(folder: Path, run_dir: Path, media: list[Path], photos: list[Row],
             side: Row, turned: set[str]) -> dict[str, Row]:
    """Only a saved reserve entry or a current search result can supply a picture outside the active pool."""
    base = _available_in_cut(folder, media, turned)
    reserve = {name for name in side.get("reserve") or [] if isinstance(name, str) and name not in turned}
    requested = {p["file"]: p["text"] for p in photos}
    ready = own(folder, (base | reserve).intersection(requested), reserve)
    description = {}
    for name in reserve & ready.keys():
        row = prevoice_lines.pool_descriptions(folder, [folder / name])
        if row:
            description[name] = row[0]["text"]
    description.update((name, requested[name]) for name in ready if name in base)
    available = {name: row for name, row in ready.items() if requested[name] == description.get(name)}
    for hit in side.get("found") or []:
        path = Path(hit["file"])
        if (path.name not in requested or path.name in base | reserve | turned
                or not hit.get("looked") or not hit.get("title")
                or prevoice_lines.found_description(hit)["text"] != requested[path.name]):
            continue
        if current := _measured(run_dir / "beat_images", path, hit):
            available[path.name] = current
    return available


def snapshot(folder: Path, run_dir: Path, photos: list[Row]) -> dict[str, str]:
    """Record the source bytes for the descriptions which went to the checker."""
    side = prevoice_lines.load_side(run_dir)
    found = {Path(r["file"]).name: Path(r["file"]) for r in side.get("found") or []
             if isinstance(r, dict) and isinstance(r.get("file"), str)}
    result = {}
    for photo in photos:
        name = photo["file"]
        if name != Path(name).name:
            continue
        try:
            source = found[name] if name in found else folder / name
            root = (run_dir / "beat_images") if name in found else folder
            result[name] = photo_directions._digest(root, source)
        except ERRORS:
            continue
    return result
