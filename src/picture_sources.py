"""Reopen the pictures a Reel can actually use before a new voice request."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import image_review, lineage, photo_directions, photo_pool, picture_set, prevoice_lines
from .credits import load_credits, selection_gap

Row = dict[str, Any]
ERRORS = (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError, RecursionError)


def _measured(folder: Path, path: Path, row: Row) -> Row | None:
    """Check the current file even if its saved digest agrees. A renamed or recompressed copy counts once."""
    if not path.name or path.name != Path(str(row["file"])).name or row.get("hash_error") or selection_gap(row):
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


def _search_root(run_dir: Path, hit: Row) -> Path:
    """A searched image comes from this run, or from its checked edge or plate crop in the renderer cache."""
    from . import beat_images

    root = run_dir / "beat_images"
    if not hit.get("cropped_from"):
        return root
    original, picture = Path(hit["cropped_from"]), Path(hit["file"])
    photo_directions._digest(root, original)
    cache = beat_images.TEXT_CROP_DIR.resolve()
    if (picture.is_symlink() or picture.parent.is_symlink() or picture.resolve().parent.parent != cache
            or original.stem != picture.stem or picture.suffix.lower() != ".png"):
        raise ValueError("Not a screened copy of the searched photo.")
    chain = lineage.source_chain(picture)
    allowed = {"text_crop", beat_images.CAPTION_STRIP_CROP, beat_images.PLATE_FRAME_CROP,
               beat_images.EDGE_OBJECT_CROP}
    files = [Path(item["path"]).resolve() for item in chain if item.get("kind") != "lineage"]
    if not files or files[-1] != original.resolve():
        raise ValueError("The screened crop has a different source.")
    for file, parent in zip([picture, *files[:-1]], files, strict=True):
        if file.resolve().parent.parent != cache:
            raise ValueError("The screened crop left its cache.")
        proof = json.loads(lineage.sidecar(file.resolve()).read_text(encoding="utf-8"))
        if proof.get("operation") not in allowed or len(proof["sources"]) != 1:
            raise ValueError("The screened crop is not a copy of one photo.")
        if (Path(proof["sources"][0]["path"]).resolve() != parent
                or not beat_images.exact_crop(parent, file, proof["settings"].get("pixels"))):
            raise ValueError("The screened picture differs from its source rectangle.")
    return picture.parent


def _search_credit(run_dir: Path, hit: Row) -> bool:
    """Check the renderer's current credit for the original, independently of the saved search answer."""
    folder = run_dir / "beat_images"
    source = Path(hit.get("cropped_from") or hit["file"])
    data = load_credits(folder)
    records = [entry for entry in data["images"] if entry.get("file") == source.name]
    if len(records) != 1:
        return False
    row = records[0]
    if selection_gap(row) or any(row.get(key) != hit.get(key) for key in (
            "title", "source_url", "license", "license_url", "author", "artist", "url", "provider")):
        return False
    if row.get("hash_error"):
        return False
    digest = photo_directions._digest(folder, source)
    stamps = (row.get("source_sha256"), row.get("sha256"), (row.get("vision_review") or {}).get("sha256"))
    return all(stamp is None or stamp == digest for stamp in stamps)


def side_search_ready(run_dir: Path, hit: Row) -> bool:
    """A pre-voice search result still has its own credit and a matching entry on disk."""
    try:
        path = Path(hit["file"])
        root = _search_root(run_dir, hit)
        return (path.parent == root and not path.is_symlink() and not selection_gap(hit)
                and _search_credit(run_dir, hit))
    except ERRORS:
        return False


def side_reserve(folder: Path, names: list[str], turned: set[str]) -> list[Path]:
    """The reserve list contains filenames alone. Current credits determine whether they are still usable."""
    if not names:
        return []
    rows = load_credits(folder)["images"]
    paths = []
    for name in names:
        if not isinstance(name, str) or name in turned or Path(name).name != name:
            continue
        records = [r for r in rows if r.get("file") == name]
        if len(records) != 1 or selection_gap(records[0]) or records[0].get("operator_drop"):
            continue
        path = folder / name
        if path.is_file() and not path.is_symlink():
            paths.append(path)
    return paths


def _screened(topic: Row, folder: Path, names: set[str]) -> set[str]:
    """Apply the render's local exclusions without asking for another look or buying a search."""
    from . import beat_images, own_lettering

    if not names:
        return set()
    files = [folder / name for name in sorted(names)]
    current = beat_images.without_burned_in_text(files, topic.get("title", ""), 0,
                                                about=own_lettering.about(topic), cached_only=True)
    return _available_in_cut(folder, current, set())


def for_take(folder: Path, run_dir: Path, media: list[Path], photos: list[Row],
             side: Row, turned: set[str], topic: Row) -> dict[str, Row]:
    """Only a saved reserve entry or a current search result can supply a picture outside the active pool."""
    base = _available_in_cut(folder, media, turned)
    reserve = {name for name in side.get("reserve") or [] if isinstance(name, str) and name not in turned}
    requested = {p["file"]: p["text"] for p in photos}
    ready = own(folder, (base | reserve).intersection(requested), reserve)
    description = {}
    for name in _screened(topic, folder, reserve & ready.keys()):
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
        try:
            root = _search_root(run_dir, hit)
            if not _search_credit(run_dir, hit):
                continue
        except ERRORS:
            continue
        if current := _measured(root, path, hit):
            available[path.name] = current
    return available


def snapshot(folder: Path, run_dir: Path, photos: list[Row], *,
             found: dict[str, Row] | None = None) -> dict[str, str]:
    """Bind the files before each check, including reserve photos and search hits not yet saved to disk."""
    if found is None:
        side = prevoice_lines.load_side(run_dir)
        found = {Path(r["file"]).name: r for r in side.get("found") or []
                 if isinstance(r, dict) and isinstance(r.get("file"), str)}
    result = {}
    for photo in photos:
        name = photo["file"]
        if name != Path(name).name:
            continue
        try:
            hit = found.get(name)
            root = _search_root(run_dir, hit) if hit else folder
            source = Path(hit["file"]) if hit else folder / name
            result[name] = photo_directions._digest(root, source)
        except ERRORS:
            result[name] = ""  # a file which appeared later is not the one reviewed
    return result
