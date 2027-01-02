"""A topic's pictures, switched on and off one at a time (rc93, step 5).

A picture is known by its bytes, never by its number: a search that adds, drops or renames pictures while the page is
open leaves every button on the picture it stands under, or on nothing. One switched off keeps its file and stands in
the set's rejection list with its place, so its numbers stay, the switch goes back, and a release before this one
leaves it out too.

What a video may use is image_review.usable_photos, unchanged. Two things are asked of the operator: a picture in
which people of today stand out, and one whose licence cannot be shown to be in order. Until it is answered the first
stays out of an automatic video too, unless the others are too few for one (image_review.video_photos); "Use these
pictures" leaves it out, and says so. The second is never used."""

import functools
from pathlib import Path
from typing import Any

from .credits import (
    SHARE_ALIKE_GAP,
    StalePhotoSelection,
    _approve_set,
    load_credits,
    pool_lock,
    review_dropped,
    save_credits,
    selection_gap,
    set_rows,
    sha256_file,
)
from . import fitting
from .image_review import (
    CONTEXT_SHOTS_MAX,
    PORTRAITS_MAX,
    people_open,
    readiness,
    required_photos,
    tier,
    usable_photos,
)

ON = ("used", "fresh")  # the states in which it is part of the set a video takes from
GONE = "That picture is not in this set any more. Nothing was changed."
OFF, PLACE, ANSWERED = "operator_off", "operator_place", "operator_answered"


def token(topic_dir: Path, row: dict[str, Any]) -> str:
    """The picture itself, short enough for a button: the first half of its bytes' digest."""
    from .telegram_images import file_digest

    path = Path(topic_dir) / row["file"]
    stat = path.stat()
    return file_digest(str(path), stat.st_size, stat.st_mtime_ns)[:16]


class Picture:
    """One picture as its page shows it. `state`: used, off, people (its question is open), licence (in doubt: a
    question), barred (a licence we do not use, whatever anyone says), fresh (in the set, looked at before a video
    uses it), spare (the check or the count leaves it out)."""

    def __init__(self, topic_dir: Path, number: int, row: dict[str, Any], state: str):
        self.number, self.row, self.state, self.folder = number, row, state, Path(topic_dir)
        self.path = self.folder / row["file"]

    @functools.cached_property
    def token(self) -> str:  # read only for a page: a list of every topic opens no picture
        return token(self.folder, self.row)

    @property
    def why(self) -> str:
        """What the picture check said of it, or why it is not used."""
        if self.state in ("licence", "barred"):
            return selection_gap(self.row)
        if self.state == "spare":
            return not_counted(self.row)
        return str((self.row.get("vision_review") or {}).get("reason") or "")


def not_counted(row: dict[str, Any]) -> str:
    """Why a picture the check or the count leaves out does not count, in a few words."""
    v = row.get("vision_review") or {}
    if why := fitting.reason(row):
        return why
    if v.get("shows_topic") == "no":
        return "it shows something else"
    if v.get("duplicate_of") is not None:
        return "nearly the same as another picture here"
    if v.get("safe") is False:
        return "it cannot be shown to everyone"
    if v.get("usable") is False:
        return "not sharp or clear enough"
    if v.get("shows_topic") == "partly":
        return f"it shows the surroundings: only {CONTEXT_SHOTS_MAX} such pictures count"
    if v.get("portrait") is True:
        return f"one more portrait: only {PORTRAITS_MAX} count"
    return "nearly the same as another picture here"


def approved(data: dict[str, Any]) -> bool:
    return data.get("reviewed") is True


def _people(row: dict[str, Any], data: dict[str, Any]) -> bool:
    return people_open(row) and not (approved(data) and data.get("reviewed_by") == "operator")  # you took it as it is


def pictures(topic_dir: Path, data: dict[str, Any] | None = None) -> list[Picture]:
    """Every picture of the set in the order of its numbers: those in it, those switched off in their place, and at the
    end those the picture check dropped."""
    data = load_credits(topic_dir) if data is None else data
    used = {row["file"] for row in usable_photos(data["images"])}
    out = []
    for n, row in enumerate(set_rows(topic_dir, data) + [r for r in review_dropped(topic_dir) if not r.get(OFF)], 1):
        inside = any(row["file"] == im.get("file") for im in data["images"])
        # A dropped picture can still be numbered and offered for restoration.
        # Show the same rights decision here as on the switch itself.
        gap = selection_gap(row)
        if SHARE_ALIKE_GAP in gap:
            state = "barred"
        elif not inside:
            state = "off"
        elif gap and tier(row) in ("topic", "kept", "context", "unchecked"):
            state = "licence"
        elif row["file"] in used:
            state = "people" if _people(row, data) else "used"
        elif tier(row) == "unchecked":
            state = "fresh"
        else:
            state = "spare"
        out.append(Picture(topic_dir, n, row, state))
    return out


def _find(topic_dir: Path, data: dict[str, Any], wanted: str) -> tuple[str, dict[str, Any]]:
    for key in ("images", "rejected_by_review"):
        for row in data.get(key) or []:
            if (
                isinstance(row, dict)
                and row.get("file")
                and (Path(topic_dir) / row["file"]).is_file()
                and token(topic_dir, row) == wanted == sha256_file(Path(topic_dir) / row["file"])[:16]
            ):
                return key, row  # its bytes read now, not from the drawing
    raise StalePhotoSelection(GONE)


def _settle(data: dict[str, Any], was: bool) -> None:
    """An approved set stays approved while a video can use it (as after a Drop)."""
    r = readiness([row for row in data["images"]], was)
    data["reviewed"] = bool(was and (r["ready"] or r["pending"]))


def _off(topic_dir: Path, data: dict[str, Any], row: dict[str, Any]) -> None:
    merged = set_rows(topic_dir, data, ordered=False)
    place = next((i for i, r in enumerate(merged) if r.get("file") == row["file"]), len(merged))
    data["images"] = [r for r in data["images"] if r.get("file") != row["file"]]
    data["rejected_by_review"] = [r for r in data.get("rejected_by_review") or [] if r.get("file") != row["file"]] + [
        {**row, OFF: True, PLACE: place, ANSWERED: True}
    ]


def _on(topic_dir: Path, data: dict[str, Any], key: str, row: dict[str, Any]) -> None:
    if gap := selection_gap(row):
        raise ValueError(f"It stays off: its licence cannot be shown to be in order ({gap}).")
    if fitting.extremist(row):
        raise ValueError(f"It stays off: {fitting.EXTREMIST}.")
    back = {k: v for k, v in row.items() if k not in (OFF, PLACE, "operator_drop", "undo_until")}
    back[ANSWERED] = True
    if key == "images":
        data["images"] = [back if r.get("file") == row["file"] else r for r in data["images"]]
    else:
        merged = set_rows(topic_dir, data, ordered=False)
        inside = {r.get("file") for r in data["images"]}
        at = next((i for i, r in enumerate(merged) if r.get("file") == row["file"]), len(merged))
        data["images"].insert(sum(r.get("file") in inside for r in merged[:at]), back)
        data["rejected_by_review"] = [r for r in data["rejected_by_review"] if r is not row]
    if row["file"] not in {r["file"] for r in usable_photos(data["images"])}:
        back["operator_keep"] = True  # your word counts over the check's


def switch(topic_dir: Path, wanted: str, on: bool) -> str:
    """Puts this picture in or out of the set. Returns its file name. Raises StalePhotoSelection when it is not there
    any more, PoolBusy while a search holds the set, ValueError when it may not be used."""
    with pool_lock(topic_dir):
        data = load_credits(topic_dir, include_missing=True)
        key, row = _find(topic_dir, data, wanted)
        was = approved(data)
        if on:
            _on(topic_dir, data, key, row)
        elif key == "images":
            _off(topic_dir, data, row)
        _settle(data, was)
        save_credits(topic_dir, data)
        return row["file"]


def switch_on(topic_dir: Path, numbers: list[int], digest: str) -> str:
    """/photos N keep 8 9: these numbers of the page as it was seen are used, your word over the check's."""
    from .credits import keep_images
    from .telegram_images import review_digest

    if review_digest(topic_dir) != digest:
        raise StalePhotoSelection("These pictures changed since you saw them. Open their page and look once more.")
    listed = {p.number: p for p in pictures(topic_dir)}
    numbers = sorted(set(numbers))
    if wrong := [n for n in numbers if n not in listed]:
        raise ValueError(f"There is no picture {wrong[0]} here: the numbers go from 1 to {len(listed)}.")
    # Check the whole request before keeping any current photo or restoring a dropped one.
    for n in numbers:
        if listed[n].state == "barred":
            raise ValueError(f"Picture {n} has a share-alike licence. No pictures were changed.")
    off = [n for n in numbers if listed[n].state == "off"]
    said = keep_images(topic_dir, kept, digest) if (kept := [n for n in numbers if n not in off]) else ""
    for n in off:
        switch(topic_dir, listed[n].token, True)
    if off:
        said = f"{said} {len(off)} picture{'s' if len(off) != 1 else ''} switched on.".strip()
    return said


def use(topic_dir: Path, digest: str) -> tuple[int, int]:
    """The tap on "Use these pictures": what is on now is approved, and a picture whose question is open is switched
    off. Return the selected and still unchecked counts from the same locked snapshot."""
    from .telegram_images import review_digest

    with pool_lock(topic_dir):
        if review_digest(topic_dir) != digest:
            raise StalePhotoSelection(
                "The set changed since this page was drawn. Look at it once more; nothing was approved."
            )
        listed = pictures(topic_dir)
        need = required_photos()
        if missing := max(0, need - sum(p.state in ON for p in listed)):
            raise ValueError(f"{missing} too few: a video needs {need}. Nothing was approved.")
        data = load_credits(topic_dir, include_missing=True)
        for p in listed:
            if p.state == "people":
                _off(topic_dir, data, next(r for r in data["images"] if r.get("file") == p.row["file"]))
        save_credits(topic_dir, data)
        _approve_set(topic_dir, need)
        selected = [p for p in pictures(topic_dir) if p.state in ON]
        return len(selected), sum(p.state == "fresh" for p in selected)
