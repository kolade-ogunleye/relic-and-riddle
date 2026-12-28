"""Whether a photo may open a Reel (rc100).

The first two seconds decide whether a viewer stays. The opening went to the photo whose record names the widest view,
whatever a 9:16 frame shows of it: a run on Monte Albán (27 December 2026) opened on a landscape between black bars, its
pyramid on 7 % of the screen. The wide view still wins, but only among the photos that open well, as the camera will
show them (parallax.framed, the opening's own move):

- the picture fills the 9:16 frame: no band on the ground, no photograph shown whole;
- at its own resolution: its 9:16 crop is VIDEO_WIDTH px wide or more, never an enlarged copy;
- its subject is large: the part the look at the photograph (photo_focus) says matters most, or a part the topic's title
  names, takes SHARE_MIN of the frame, and is not cut (a subject wider than the frame may run past both its sides).

A planned photo that does all this gives way only to a wider view with its subject as large (LARGE and more is large).
A map or a scanned sheet opens only where no photograph can, and never in place of a planned one. No answer to the look
(no model, an outage) is no verdict: such a photo never replaces the planner's own choice, nor is it replaced."""
from __future__ import annotations

import json
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from . import config

log = logging.getLogger(__name__)

SHARE_MIN = 0.2         # of the frame: see docs/reviews/rc100-opening-2026-12 for what it lets through
LARGE = 0.6             # of the frame: past this a subject is large, and two such openings are equally so
WHOLE_BEATS_CUT = False   # to be tried on the model's own boxes: a subject shown whole beats one the frame cuts
WHOLE = 0.98            # of the subject in the frame: it is shown whole
HELD_MIN = 0.7          # of the subject the frame must show, unless it runs from side to side
ACROSS = 0.95           # of the frame's width: the subject runs from side to side
PHOTOS_MOST = 8         # photographs looked at for one opening, two light looks each at most; a kept answer costs none


class Verdict(NamedTuple):
    opens: bool | None   # None: nobody could look
    why: str
    share: float | None = None
    drawn: bool = False  # a map or a scanned sheet
    whole: bool = False  # the frame shows all of its subject


def _enlarged(photo: Path) -> bool:
    """Whether a copy of the photograph was enlarged on its way to `photo` (upscale.ensure_resolution)."""
    from .lineage import sidecar
    path = Path(photo)
    for _ in range(6):
        try:
            made = json.loads(sidecar(path).read_text(encoding="utf-8"))
            if made.get("operation") == "upscale":
                return True
            path = Path(made["sources"][0]["path"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return False
    return False


def _share(box, window, size: tuple[int, int]) -> float:
    """The share of `window` (px of the picture) the thing in `box` (fractions of it) takes; 0 when it cuts it."""
    return _shown(box, window, size)[0]


def _shown(box, window, size: tuple[int, int]) -> tuple[float, bool]:
    """(_share, whether all of the thing is in the window)."""
    x0, y0, x1, y1 = box[0] * size[0], box[1] * size[1], box[2] * size[0], box[3] * size[1]
    w, h = window[2] - window[0], window[3] - window[1]
    across = max(0.0, min(x1, window[2]) - max(x0, window[0]))
    down = max(0.0, min(y1, window[3]) - max(y0, window[1]))
    area = (x1 - x0) * (y1 - y0)
    if area <= 0 or (across < ACROSS * w and across * down < HELD_MIN * area):
        return 0.0, False
    return across * down / (w * h), across * down >= WHOLE * area


def is_sheet(photo: Path, focus: dict[str, Any] | None = None) -> bool:
    """Whether the picture is a map, chart or globe, a page or a sheet, by the look at it or its own record: it opens a
    Reel only where no photograph of the subject can."""
    from .own_lettering import kinds
    from .scene_planner import _photo_entry
    if (focus or {}).get("map"):
        return True
    entry = _photo_entry(photo) or {}
    seen = entry.get("vision_review")
    said = (str(entry.get("title") or ""), str((seen if isinstance(seen, dict) else {}).get("reason") or ""))
    return bool(kinds(" ".join(said)) & {"map", "page", "plan"})


def judge(photo: Path, line: str = "", title: str = "", ask: bool = True) -> Verdict:
    """Whether `photo` may open the Reel under `line`, through the window it will be shown by (parallax.framed, with
    the window a look chooses for the line). `ask` False: only what its file says; None when that is no reason against
    it."""
    from PIL import Image, ImageOps

    from . import parallax, photo_focus
    from .image_presentation import full_image
    from .upscale import vertical_crop_width
    photo = Path(photo)
    try:
        if full_image(photo):
            return Verdict(False, "it is shown whole, between bars")
        with Image.open(photo) as im:
            size = ImageOps.exif_transpose(im).size
        if _enlarged(photo) or vertical_crop_width(size) < config.VIDEO_WIDTH:
            return Verdict(False, f"its own 9:16 crop is under {config.VIDEO_WIDTH} px wide")
        if not ask:
            return Verdict(None, "it was not looked at")
        focus = photo_focus.of(photo, title=title)
        if not focus:
            return Verdict(None, "nobody could look at it")
        drawn = is_sheet(photo, focus)
        with tempfile.TemporaryDirectory(prefix="opening_") as folder:   # the look's strip; its answer is kept
            box, view = parallax.framed(photo, line, title, parallax.HOOK_PRESET, 0,
                                        lambda: parallax.chosen_box(photo, line, Path(folder) / "choices.jpg"))
        if view and view["ground"]:
            return Verdict(False, f"its {view['name']} fits the frame only between bars", None, drawn)
        if view and focus.get("map"):   # over a map the camera goes as close as the land fills the frame (plan_map)
            return Verdict(True, "the camera goes over the map", None, drawn)
        window = view["start"] if view else None
        if window is None:
            today = parallax._today(photo, parallax.HOOK_PRESET, 0, box)
            if today is None:
                return Verdict(None, "it could not be read")
            window = parallax.today_ends(today[2], today[3], today[4])[0]
        told = focus.get("telling")
        things = [*(focus.get("heads") or []), *([told] if told else []),
                  *photo_focus._named(focus.get("parts") or [], title)]
        share, whole = max((_shown(t["box"], window, size) for t in things), default=(0.0, False))
        if share < SHARE_MIN:
            return Verdict(False, f"its subject takes {share:.0%} of the frame" if share else
                           "the frame cuts its subject", share, drawn)
        return Verdict(True, f"its subject takes {share:.0%} of the frame", share, drawn, whole)
    except Exception as e:  # noqa: BLE001 - a choice between photos: the planner's own stands
        log.warning("Opening shot: %s could not be judged (%s).", photo.name, e)
        return Verdict(None, "it could not be judged")


def judge_for(line: str, title: str) -> Callable[[Path], Verdict]:
    """`judge` for one opening: each photograph once, at most PHOTOS_MOST of them looked at."""
    said: dict[str, Verdict] = {}
    looked = 0

    def verdict(photo: Path) -> Verdict:
        nonlocal looked
        key = str(photo)
        if key not in said:
            said[key] = judge(photo, line, title, ask=False)
            if said[key].opens is None and looked < PHOTOS_MOST:
                looked += 1
                said[key] = judge(photo, line, title)
        return said[key]
    return verdict


def _better(new: Verdict, old: Verdict) -> bool:
    """Whether a wider view that opens well may take the place of a planned photo that does: its subject at least as
    large, where past LARGE both are; on a tie the wider view wins."""
    if WHOLE_BEATS_CUT and new.whole != old.whole:
        return new.whole
    return old.share is None or min(new.share or 0.0, LARGE) >= min(old.share, LARGE)


def pick(planned: Path, stills: list[Path], placed: list[Path], score: dict[Path, float], strong: Any,
         verdict: Any, taken: bool = False) -> tuple[Path, str] | None:
    """(photo, why) to open on instead of `planned`, or None: it stands. `score`: how wide a view each photo's record
    names, those that name one only. `strong(photo)`: it may open at all (scene_planner.strong_shot). `placed`: the
    plan's photos. `taken`: `planned` is pinned on a later beat.
    A planned photo that opens well gives way only to a wider view that shows its subject as large (_better); one that
    nobody could look at stands. A map or a scanned sheet comes last, and never in place of a photograph."""
    planned, able = Path(planned), strong(planned) and not taken
    own = verdict(planned) if able else None
    if own and own.opens is None:
        return None
    fine = bool(own and own.opens)
    wide = [s for s in sorted(score, key=lambda s: -score[s]) if strong(s) and s != planned
            and (not fine or score[s] > score.get(planned, float("-inf")))]
    others = [] if fine else sorted((s for s in stills if strong(s) and s != planned and s not in wide),
                                    key=lambda s: s not in placed)
    sheets: list[tuple[Path, str]] = []
    for photo in [*wide, *others]:
        said = verdict(photo)
        why = ("the widest view that fills the frame with its subject large" if photo in wide else
               "it fills the frame with its subject large") + ("" if fine else "; the planned one: " + (
                   own.why if own else "pinned on a later beat" if taken else "not a Topic or Kept photo"))
        if said.opens is not True:
            log.info("Opening shot: %s passed over, %s.", photo.name, said.why)
        elif said.drawn:
            sheets.append((photo, why))
        elif fine and own and not _better(said, own):
            log.info("Opening shot: %s passed over, %s; on the planned one %s.", photo.name, said.why, own.why)
        else:
            return photo, why
    return sheets[0] if sheets and (own is None or own.drawn) and not fine else None
