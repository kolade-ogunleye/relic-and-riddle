"""Before a Reel's first take, allocate each unclaimed general view at most once.

This is a capacity check, never a verdict that a picture fits a line. Only the
renderer can check the exact image, the cut and the final frames.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import config, photo_directions, photo_views, picture_set, prevoice_lines as pl
from .credits import load_credits
from .image_review import distinct_photos
from .visual_engine import MissingAssetsError

Row = dict[str, Any]
UNVERIFIED = "I could not verify the picture plan before the voice. I kept the script. Check the photos and try again."


def enabled() -> bool:
    return config.VIDEO_HEIGHT > config.VIDEO_WIDTH and pl.enabled()


def selections(topic: Row, narration: str, feedback: Row) -> dict[str, Path]:
    try:
        return photo_directions.selected(topic["id"], pl.sentences(narration), feedback or {})
    except (ValueError, OSError, KeyError, AttributeError, TypeError) as exc:
        raise MissingAssetsError(photo_directions.STALE) from exc


def _available(folder: Path, files: set[str], claimed: set[str]) -> tuple[list[Row], list[Path]]:
    """Reopen the approved set. Renamed copies of claimed originals stay claimed."""
    data = load_credits(folder)
    if not picture_set.approved(data):
        return [], []
    usable = dict(photo_directions._usable(folder, data).values())
    by_file = {p.name: digest for p, digest in usable.items() if p.name in files}
    rows = [dict(r, source_sha256=by_file[r["file"]]) for r in data["images"] if r.get("file") in by_file]
    # Claimed rows first, so even an earlier copy in the pool cannot escape the deduplicator.
    unique = distinct_photos(sorted(rows, key=lambda r: r["file"] not in claimed))
    return [r for r in unique if r["file"] not in claimed], [folder / name for name in by_file]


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


def gaps(topic: Row, folder: Path, verdicts: list[Row], photos: list[Row], orders: dict[str, Path]) -> list[Row]:
    """One possible stand-in per unpictured concrete sentence. Ignore ideas and explicit choices."""
    from . import scene_planner as sp
    from .picture_coverage import ABSTRACT, KIND_OF_THING

    subject = str(topic.get("title") or "")
    claimed = {path.name for path in orders.values()}
    needed = []
    for row in verdicts:
        if " ".join(row["sentence"].split()) in orders:
            continue
        if row.get("kind") == "shown":
            n = row.get("photo")
            if type(n) is not int or not 1 <= n <= len(photos):
                raise MissingAssetsError(UNVERIFIED)
            claimed.add(photos[n - 1]["file"])
        elif row.get("kind") in ("generable", "unshown") and row.get("visual") != ABSTRACT:
            needed.append(row)
    if not needed:
        return []
    try:
        unclaimed, paths = _available(folder, {p["file"] for p in photos}, claimed)
    except (ValueError, OSError, KeyError, AttributeError, TypeError) as exc:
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
    return [needed[i] for i in _unmatched(options)]


def rewrite(missing: list[Row], topic: Row, folder: Path, verdicts: list[Row], photos: list[Row],
            orders: dict[str, Path]) -> list[Row]:
    """Add only uncovered sentences to the one existing writer pass. Never rewrite a sourced protected fact."""
    if not enabled():
        return missing
    extra = gaps(topic, folder, verdicts, photos, orders)
    return [*missing, *(v for v in extra if v not in missing and not (v.get("sourced") and v.get("protected")))]


def _read(run_dir: Path, narration: str, photos: list[Row]) -> list[Row] | None:
    try:
        data = json.loads((run_dir / pl.RECORD_FILE).read_text(encoding="utf-8"))
        key = pl.keys(narration, photos)
        if any(data.get(k) != value for k, value in key.items()):
            return None
        rows = data["verdicts"]
        if (not isinstance(rows, list) or not rows or [row.get("sentence") for row in rows] != pl.sentences(narration)
                or any(row["kind"] not in ("shown", "unshown", "generable", "abstract") for row in rows)):
            return None
        return rows
    except (OSError, AttributeError, TypeError, ValueError, KeyError):
        return None


def confirm(topic: Row, folder: Path, run_dir: Path, payload: Row, media: list[Path], feedback: Row,
            *, new_take: bool = False) -> None:
    """Recalculate from the actual set. A prior pass cannot authorize spending on different words or photos."""
    if not enabled():
        return
    narration = payload["narration_script"]
    photos = pl.pool_descriptions(folder, media)
    if not photos:
        if new_take and (folder / "credits.json").is_file():
            raise MissingAssetsError(UNVERIFIED)
        return
    known = {p["file"] for p in photos}
    photos.extend(p for p in pl.load_side(run_dir).get("photos") or []
                  if isinstance(p, dict) and p.get("file") not in known)
    rows = _read(run_dir, narration, photos)
    if rows is None:
        if not new_take:
            return
        # A kept script can need a new paid take without a local picture record. It may be checked,
        # never rewritten here. Do not infer coverage from a bare library stamp or a changed pool.
        rows = pl.judge(narration, photos, topic.get("title") or "")
        if rows is None:
            raise MissingAssetsError(UNVERIFIED)
    orders = selections(topic, narration, feedback)
    missing = gaps(topic, folder, rows, photos, orders)
    if not missing:
        return
    line = missing[0]["sentence"]
    count = len(missing)
    need = "a different photo" if count == 1 else f"{count} different photos"
    raise MissingAssetsError(f"I need {need} before the voice. I kept the script. "
                             f"To send the first one, use /photos upload t:{topic['id']} for “{line}”")
