"""Whether a photo may open a Reel (rc100).

The first two seconds decide whether a viewer stays. The opening went to the photo whose record names the widest view,
whatever a 9:16 frame shows of it: a run on Monte Albán (27 December 2026) opened on a landscape between black bars, its
pyramid on 7 % of the screen. The wide view still wins, but only among the photos that open well, as the camera will
show them (parallax.framed, the opening's own move):

- the picture fills the 9:16 frame: no band on the ground, no photograph shown whole;
- at its own resolution: its 9:16 crop is VIDEO_WIDTH px wide or more, never an enlarged copy;
- its subject is large: the part the look at the photograph (photo_focus) says matters most, or a part the topic's title
  names, takes SHARE_MIN of the frame, and is not cut (a subject wider than the frame may run past both its sides).

No answer to the look (no model, an outage) is no verdict: such a photo never replaces the planner's own choice."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, NamedTuple

from . import config

log = logging.getLogger(__name__)

SHARE_MIN = 0.2         # of the frame: see docs/reviews/rc100-opening-2026-12 for what it lets through
HELD_MIN = 0.7          # of the subject the frame must show, unless it runs from side to side
ACROSS = 0.95           # of the frame's width: the subject runs from side to side
LOOKS_MOST = 6          # photographs looked at for one opening; an answer kept from before costs none


class Verdict(NamedTuple):
    opens: bool | None   # None: nobody could look
    why: str
    share: float | None = None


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
    x0, y0, x1, y1 = box[0] * size[0], box[1] * size[1], box[2] * size[0], box[3] * size[1]
    w, h = window[2] - window[0], window[3] - window[1]
    across = max(0.0, min(x1, window[2]) - max(x0, window[0]))
    down = max(0.0, min(y1, window[3]) - max(y0, window[1]))
    area = (x1 - x0) * (y1 - y0)
    if area <= 0 or (across < ACROSS * w and across * down < HELD_MIN * area):
        return 0.0
    return across * down / (w * h)


def judge(photo: Path, line: str = "", title: str = "", ask: bool = True) -> Verdict:
    """Whether `photo` may open the Reel under `line`. `ask`: a photograph nobody looked at yet may be looked at."""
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
        focus = photo_focus.of(photo, ask=ask, title=title)
        if not focus:
            return Verdict(None, "nobody could look at it")
        box, view = parallax.framed(photo, line, title, parallax.HOOK_PRESET, 0, lambda: None)
        if view and view["ground"]:
            return Verdict(False, f"its {view['name']} fits the frame only between bars")
        if view and focus.get("map"):   # over a map the camera goes as close as the land fills the frame (plan_map)
            return Verdict(True, "the camera goes over the map")
        window = view["start"] if view else None
        if window is None:
            today = parallax._today(photo, parallax.HOOK_PRESET, 0, box)
            if today is None:
                return Verdict(None, "it could not be read")
            window = parallax.today_ends(today[2], today[3], today[4])[0]
        told = focus.get("telling")
        things = [*(focus.get("heads") or []), *([told] if told else []),
                  *photo_focus._named(focus.get("parts") or [], title)]
        share = max((_share(t["box"], window, size) for t in things), default=0.0)
        if share < SHARE_MIN:
            return Verdict(False, f"its subject takes {share:.0%} of the frame" if share else
                           "the frame cuts its subject", share)
        return Verdict(True, f"its subject takes {share:.0%} of the frame", share)
    except Exception as e:  # noqa: BLE001 - a choice between photos: the planner's own stands
        log.warning("Opening shot: %s could not be judged (%s).", photo.name, e)
        return Verdict(None, "it could not be judged")


def judge_for(line: str, title: str):
    """`judge` for one opening: each photograph once, at most LOOKS_MOST new looks."""
    said: dict[str, Verdict] = {}
    looks = 0

    def verdict(photo: Path) -> Verdict:
        nonlocal looks
        key = str(photo)
        if key not in said:
            said[key] = judge(photo, line, title, ask=False)
            if said[key].opens is None and looks < LOOKS_MOST:
                looks += 1
                said[key] = judge(photo, line, title)
        return said[key]
    return verdict


def pick(planned: Path, stills: list[Path], placed: list[Path], score: dict[Path, float], strong: Any,
         verdict: Any, taken: bool = False) -> tuple[Path, str] | None:
    """(photo, why) to open on instead of `planned`, or None: it stands. `score`: how wide a view each photo's record
    names, those that name one only. `strong(photo)`: it may open at all (scene_planner.strong_shot). `placed`: the
    plan's photos. `taken`: `planned` is pinned on a later beat."""
    planned, able = Path(planned), strong(planned) and not taken
    own = verdict(planned) if able else None
    wide = [s for s in sorted(score, key=lambda s: -score[s]) if strong(s)]

    def opens(photo: Path) -> bool:
        said = verdict(photo)
        if said.opens is not True:
            log.info("Opening shot: %s passed over, %s.", photo.name, said.why)
        return said.opens is True
    for s in wide:
        if own and own.opens and score[s] <= score.get(planned, float("-inf")):
            return None
        if s != planned and opens(s):
            return s, "the widest view that fills the frame with its subject large"
    if own and own.opens is not False:
        return None
    others = [s for s in stills if s != planned and s not in wide and strong(s)]
    for s in sorted(others, key=lambda s: s not in placed):
        if opens(s):
            return s, "it fills the frame with its subject large; the planned one: " + (
                own.why if own else "pinned on a later beat" if taken else "not a Topic or Kept photo")
    return None
