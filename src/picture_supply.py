"""Before a Reel's first take, allocate each unclaimed general view at most once.

This is a capacity check, never a verdict that a picture fits a line. Only the
renderer can check the exact image, the cut and the final frames.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config, photo_views, picture_sources, prevoice_lines as pl
from .image_review import distinct_photos
from .visual_engine import MissingAssetsError

Row = dict[str, Any]
UNVERIFIED = "I could not verify the picture plan before the voice. I kept the script. Check the photos and try again."


def enabled() -> bool:
    return config.VIDEO_HEIGHT > config.VIDEO_WIDTH and pl.enabled()


def selections(topic: Row, narration: str, feedback: Row) -> dict[str, Path]:
    from .operator_photos import requests
    return requests(topic["id"], narration, feedback)


def unassigned(rows: list[Row], orders: dict[str, Path]) -> list[Row]:
    """An explicit assignment is neither a gap to search for nor a request for different words."""
    return [v for v in rows if " ".join(v["sentence"].split()) not in orders]


def _available(folder: Path, claimed: set[str], available: dict[str, Row]) -> tuple[list[Row], list[Path]]:
    unique = distinct_photos(sorted(available.values(), key=lambda r: r["file"] not in claimed))
    return ([r for r in unique if r["file"] not in claimed and r.get("vision_review")],
            [folder / name for name in available if (folder / name).is_file()])


def _unmatched(options: list[list[int]]) -> list[int]:
    """Move a flexible choice to free the only possible view for a more specific line."""
    assigned: dict[int, int] = {}

    def take(line: int, visited: set[int]) -> bool:
        for photo in options[line]:
            if photo in visited:
                continue
            visited.add(photo)
            if photo not in assigned or take(assigned[photo], visited):
                assigned[photo] = line
                return True
        return False

    return [i for i in range(len(options)) if not take(i, set())]


def gaps(topic: Row, folder: Path, verdicts: list[Row], photos: list[Row], orders: dict[str, Path],
         *, ready: dict[str, Row] | None = None) -> list[Row]:
    """One possible stand-in per unpictured concrete sentence. Ignore ideas and explicit choices."""
    from . import scene_planner as sp
    from .picture_coverage import KIND_OF_THING

    subject = str(topic.get("title") or "")
    assigned = [path.name for path in orders.values()]
    claimed = set(assigned)
    needed = []
    for row in unassigned(verdicts, orders):
        if row.get("kind") == "shown":
            n = row.get("photo")
            if type(n) is not int or not 1 <= n <= len(photos):
                raise MissingAssetsError(UNVERIFIED)
            assigned.append(photos[n - 1]["file"])
            claimed.add(assigned[-1])
        elif row.get("kind") in ("generable", "unshown"):
            needed.append(row)
    if ready is not None and not claimed.issubset(ready):
        raise MissingAssetsError(UNVERIFIED)
    if not needed:
        return []
    # Give a sourced, protected sentence its first choice. A flexible one can go back to the writer.
    needed.sort(key=lambda v: not (v.get("protected") and v.get("sourced")))
    try:
        # A reserve may already illustrate a named sentence. Count it against the portrait
        # limit without offering uncited reserve pictures to any other line.
        files = {p["file"] for p in photos}
        available = picture_sources.own(folder, files, claimed & files) if ready is None else ready
        unclaimed, paths = _available(folder, claimed, available)
    except picture_sources.ERRORS as exc:
        raise MissingAssetsError(UNVERIFIED) from exc
    views = photo_views.general(unclaimed, subject)
    site = topic.get("location")
    if not isinstance(site, dict):
        site = {}
    places = " ".join(str(site.get(f) or "") for f in ("city", "region", "country"))
    options = []
    for row in needed:
        line = row["sentence"]
        kind = pl.plan_visual(row["kind"], row.get("visual")) == KIND_OF_THING
        allowed = sp.stand_in_views(line, kind, subject, places, paths)
        options.append([j for j, view in enumerate(views) if not sp.stand_in_refusal(
            view, line, kind, sp._stand_in_view(view), allowed, subject, places)])
    # Reserve the excess likenesses as a group. Matching can move these reservations so a
    # protected sentence still gets its only suitable portrait while another uses a wider view.
    used = sum(photo_views.likeness(available.get(name, {})) for name in assigned)
    portraits = [i for i, view in enumerate(views) if photo_views.likeness(view)]
    room = max(0, photo_views.portrait_limit(len(verdicts)) - used)
    held = max(0, len(portraits) - room)
    return [needed[i - held] for i in _unmatched([portraits] * held + options)]


def rewrite(missing: list[Row], topic: Row, folder: Path, verdicts: list[Row], photos: list[Row],
            orders: dict[str, Path]) -> list[Row]:
    """Add only uncovered sentences to the one existing writer pass. Never rewrite a sourced protected fact."""
    missing = unassigned(missing, orders)
    if not enabled():
        return missing
    extra = gaps(topic, folder, verdicts, photos, orders)
    return [*missing, *(v for v in extra if v not in missing and not (v.get("sourced") and v.get("protected")))]


def reserve_rewrite(run_dir: Path) -> bool:
    """Claim the single writer attempt before the call. Editing a photo cannot reset this budget."""
    try:
        with (run_dir / "picture_rewrite.json").open("x", encoding="utf-8") as stream:
            json.dump({"attempted": True}, stream)
        return True
    except OSError:
        return False


def _read(run_dir: Path, narration: str, photos: list[Row], ready: dict[str, Row]) -> list[Row] | None:
    """Only complete local evidence bound to these words, these sources and an intact checkpoint is reusable."""
    from .checkpoints import Checkpoints

    key = pl.keys(narration, photos)
    path = run_dir / pl.RECORD_FILE
    try:
        stage = Checkpoints(run_dir)
        entry = stage.read().get(pl.STAGE) or {}
        if set(entry.get("outputs") or {}) != {str(path.resolve())} or not stage.reusable(pl.STAGE, key):
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if any(data.get(k) != v for k, v in key.items()):
            return None
        rows = data["verdicts"]
        if (not isinstance(rows, list) or not rows or [row.get("sentence") for row in rows] != pl.sentences(narration)
                or any(row["kind"] not in ("shown", "unshown", "generable", "abstract")
                       or (row.get("visual") == "abstract" and row["kind"] != "abstract") for row in rows)):
            return None
        hashes = data.get("sources") or {}
        if any(name in hashes and hashes[name] != r["source_sha256"] for name, r in ready.items()):
            # Re-reading the very same caption cannot review the picture that replaced it.
            raise MissingAssetsError(UNVERIFIED)
        if ready.keys() - hashes.keys():
            return None
        return rows
    except MissingAssetsError:
        raise
    except picture_sources.ERRORS:
        return None


def _checked(topic: Row, run_dir: Path, narration: str, photos: list[Row], ready: dict[str, Row],
             attempted: bool, unchanged: Callable[[], bool]) -> list[Row]:
    from .checkpoints import Checkpoints

    rows = _read(run_dir, narration, photos, ready)
    if rows:
        return rows
    if attempted or any(p["file"] not in ready for p in photos):
        raise MissingAssetsError(UNVERIFIED)
    # A saved script without its local evidence needs one verdict. Preserve it for speed retries and restarts.
    rows = pl.judge(narration, photos, topic.get("title") or "")
    if not rows or not unchanged():
        raise MissingAssetsError(UNVERIFIED)
    key = pl.keys(narration, photos)
    record = run_dir / pl.RECORD_FILE
    sources = {name: row["source_sha256"] for name, row in ready.items()}
    record.write_text(json.dumps({**key, "verdicts": rows, "photos": photos, "sources": sources},
                                 ensure_ascii=False, indent=1), encoding="utf-8")
    Checkpoints(run_dir).complete(pl.STAGE, key, [record])
    if not _read(run_dir, narration, photos, ready):
        raise MissingAssetsError(UNVERIFIED)
    return rows


def confirm(topic: Row, folder: Path, run_dir: Path, payload: Row, media: list[Path], feedback: Row,
            *, new_take: bool, attempted: bool = False, turned: set[str] | None = None) -> None:
    """Run only at the boundary of a fresh take. Existing audio needs no permission to record."""
    if not enabled() or not new_take:
        return
    try:
        narration = payload["narration_script"]
        def inventory():
            photos = pl.pool_descriptions(folder, media)
            known = {p["file"] for p in photos}
            if not photos:
                raise MissingAssetsError(UNVERIFIED)
            side = pl.load_side(run_dir)
            photos.extend(p for p in side.get("photos") or [] if isinstance(p, dict) and p.get("file") not in known)
            ready = picture_sources.for_take(folder, run_dir, media, photos, side, turned or set(), topic)
            if not ready:
                raise MissingAssetsError(UNVERIFIED)
            return photos, ready, selections(topic, narration, feedback)

        photos, ready, orders = inventory()
        rows = _checked(topic, run_dir, narration, photos, ready, attempted,
                        lambda: inventory() == (photos, ready, orders))
        missing = gaps(topic, folder, rows, photos, orders, ready=ready)
    except MissingAssetsError:
        raise
    except picture_sources.ERRORS as exc:
        raise MissingAssetsError(UNVERIFIED) from exc
    if not missing:
        return
    line = missing[0]["sentence"]
    count = len(missing)
    need = "a different photo" if count == 1 else f"{count} different photos"
    raise MissingAssetsError(f"I need {need} before the voice. I kept the script. "
                             f"To send the first one, use /photos upload t:{topic['id']} for “{line}”")
