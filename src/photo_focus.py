"""What counts in a photograph, and the 9:16 window that shows it (rc97).

The Reel's window followed the middle of a wide subject: a lying statue was shown by its chest, a painted face was cut
in two. Two things decided it. (1) Nothing knew where the head, the face or the named part of a picture is: the crop
choice offered three evenly spaced windows, and a detail crop took the busiest texture. (2) Every window was judged at
the size of the camera's working picture, but the camera shows 1 / OVERSCAN of it at rest and less at the end of a
push, so a face "completely included" on the board was cut on the screen.

KNOWLEDGE (`look`): one light vision question per photograph, never per line, kept by the photograph's own bytes
(cache/photo_focus.json): the heads and faces of its main subject, up to six parts by name, and its most telling part.
A prepared copy (a colour balance, an upscale, a text-band cut, a detail crop) costs no question: its lineage record
maps the answer of the photograph it was made from (`of`).

CHOICE (`holds`): what the window must hold, in this order: the part the line names, then the one the title names (a
part of a head stands for the whole head: a face is never cut to show its nose); the heads of the main subject,
together when one window can hold them, else the largest (of heads alike in size, the one nearest the middle, where a
photographer sets the sharp one); then the most telling part.

WINDOW (`plan`): the camera's first and last window in the picture's own pixels. Both hold the chosen part whole inside
the area the platforms and the captions leave free; as every edge moves on a straight line between them, so does every
window in between. Today's window stands where it does this already. Else, in turn: today's size on the held part, then
smaller pictures down to the one that just covers the frame, then a calmer move, then a wider free area. A window that
would cut another head of the subject is taken only when no window is free of it. A scan's paper margin stays out of
view where it can (picture_area). A head that no covering window can hold is shown on the ground, as a wide film clip is
(footage.frame_filter). Never larger than today's window: no photograph is enlarged further than before.

Everything after the look is arithmetic on its answer: the same picture, line and title give the same window.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from . import config
from .llm import task as llm_task

log = logging.getLogger(__name__)

Box = tuple[float, float, float, float]      # x0, y0, x1, y1 (fractions of a picture, or px where said)

CACHE_FILE = config.BASE_DIR / "cache" / "photo_focus.json"
VERSION = 1                 # changes with the question
LOOK_SIDE = 1024            # px of the picture's longer side as asked about
PARTS_MAX = 6
SYSTEM = ("You locate what matters in a photograph, so that a tall 9:16 crop of it can keep it. Every box is "
          "[ymin, xmin, ymax, xmax] in thousandths of the picture's height and width, tight round the thing.\n"
          "heads: the complete head of every statue, carved or painted figure, animal, person or skull that is the "
          "photograph's MAIN subject, largest first: the whole head with its hair, headdress, hat, ears and beard, "
          "down to the chin, seen from any side; a worn or damaged head too. Never a passer-by, a tourist or a guide, "
          "a figure too small to make out, or a head outside the picture. Leave the list empty when the main "
          "subject is a building, a place, an object, a map or a page, or more than six alike (an army, a crowd, a "
          "frieze).\n"
          f"parts: up to {PARTS_MAX} clearly visible parts a narrator could name, each with a one- or two-word common "
          "name (nose, inscription, door, dome, crack, signature, drawing, sign) and its box.\n"
          "telling: the one box, at most half of the picture wide, that best tells a viewer what the photograph shows.")
QUESTION = "Locate the heads of the main subject, the parts a narrator could name, and the most telling part."


# An old map (rc97): what matters on it is a drawn land, which only the documentary says. So a picture whose record
# speaks of a map is asked about with the documentary's title, and its answer is kept for that title.
MAP_SYSTEM = ("You locate what matters on an old map, chart or globe, so that a tall 9:16 camera window over it can "
              "show it. Every box is [ymin, xmin, ymax, xmax] in thousandths of the picture's height and width, tight "
              "round the thing. The user names the documentary the map is shown in.\n"
              "is_map: whether the picture itself is a map, chart or globe; false for a photograph of a place that "
              "only has a map somewhere in it.\n"
              "drawing: the map itself: inside the sheet's blank margins, the neighbouring page and the table.\n"
              "subject: the drawn island, land, city or sea the documentary's title is about, whole, where this map "
              "draws it (however wrong its shape), named with the title's own word for it; empty when the map does "
              "not show it.\n"
              "parts: up to 8 other drawn places a narrator could name (a coast, a gulf, a neighbouring land, a "
              "city), each named as it is called today, with its box.\n"
              "ornaments: every title cartouche, drawn figure or animal, ship, compass rose, scale bar and inset map, "
              "each with its box.\n"
              "telling: the one box, at most half of the map wide, that best tells a viewer what the map shows.")


class Part(BaseModel):
    name: str
    box: list[int]


class MapLook(BaseModel):
    is_map: bool
    drawing: Part
    subject: list[Part] = Field(description="none or one")
    parts: list[Part]
    ornaments: list[Part]
    telling: Part


class Look(BaseModel):
    heads: list[Part] = Field(description="main subject's heads, largest first; name = whose head")
    parts: list[Part]
    telling: Part


def _fractions(box) -> Box | None:
    """A model box (ymin, xmin, ymax, xmax in thousandths) as x0, y0, x1, y1 fractions; None when it is not one."""
    if not isinstance(box, (list, tuple)) or len(box) != 4 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in box):
        return None
    y0, x0, y1, x1 = (min(1.0, max(0.0, v / 1000)) for v in box)
    return (x0, y0, x1, y1) if x1 - x0 >= 0.005 and y1 - y0 >= 0.005 else None


def _cache() -> dict[str, Any]:
    try:
        found = json.loads(Path(CACHE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _kept(digest: str) -> dict[str, Any] | None:
    hit = _cache().get(digest)
    return hit if isinstance(hit, dict) and hit.get("v") == VERSION and isinstance(hit.get("heads"), list) else None


FAILS_MAX = 2               # looks that failed in a row after which none is asked for REST_S (an outage)
REST_S = 600.0
_outage = {"fails": 0, "until": 0.0}


def can_ask() -> bool:
    from . import free_llm
    return (bool(config.PICTURE_VISION_CHECK) and time.monotonic() >= _outage["until"]
            and (free_llm.claude_engine() or free_llm.ready()))


@llm_task("photo_focus")
def _ask(path: Path, doubted: dict[str, Any] | None = None, title: str | None = None) -> dict[str, Any] | None:
    """The one look (`title`: the map's, for a documentary of that title), as the kept record; None when the
    model could not look or its answer is no answer. The picture is turned upright first (its EXIF note), as the camera
    reads it. `doubted`: the answer the video check spoke against (doubt), told with what it said."""
    import io

    from PIL import Image, ImageOps

    from . import free_llm
    from .beat_images import PICTURE_LOOK_TIMEOUT
    from .llm import image_block, structured_call
    system, schema, question = (SYSTEM, Look, QUESTION) if title is None else (
        MAP_SYSTEM, MapLook, f"The documentary: \"{title}\". Locate its subject and the rest on this map.")
    if doubted:
        told = {k: doubted[k] for k in ("heads", "drawing", "parts", "ornaments", "telling") if k in doubted}
        question += (f"\nLook again with fresh eyes: a check of the finished video said of this picture: "
                     f"\"{doubted['doubt']}\". The answer before was (x0, y0, x1, y1 in shares of the picture): "
                     f"{json.dumps(told)}. Correct it where it is wrong.")
    try:
        with Image.open(path) as im:
            upright = ImageOps.exif_transpose(im).convert("RGB")
        upright.thumbnail((LOOK_SIDE, LOOK_SIDE))
        sent = io.BytesIO()
        upright.save(sent, "JPEG", quality=92)
        content = [{"type": "text", "text": question}, image_block(sent, LOOK_SIDE)]
        if free_llm.claude_engine():
            got = structured_call(system, content, schema, effort="low", max_tokens=1500,
                                  models=config.LIGHT_TASK_MODELS)
        else:
            got = free_llm.structured(system, content, schema, role="checker", task_class="light", thinking="low",
                                      request_timeout=PICTURE_LOOK_TIMEOUT)
    except Exception as e:  # noqa: BLE001 - no answer: the window is chosen as without one
        log.info("The key parts of %s could not be looked for (%s).", Path(path).name, e)
        return None

    def rows(parts: Iterable[Part]) -> list[dict[str, Any]]:
        out = []
        for p in parts:
            box = _fractions(p.box)
            if box is not None:
                out.append({"name": " ".join(str(p.name).split())[:40], "box": [round(v, 4) for v in box]})
        return out
    telling = rows([got.telling])
    if isinstance(got, MapLook):
        return {"v": VERSION, "map": got.is_map, "heads": [], "drawing": next(iter(rows([got.drawing])), None),
                "parts": [*({**r, "subject": True} for r in rows(got.subject[:1])), *rows(got.parts[:8])],
                "ornaments": rows(got.ornaments[:12]), "telling": telling[0] if telling else None}
    return {"v": VERSION, "heads": rows(got.heads), "parts": rows(got.parts[:PARTS_MAX]),
            "telling": telling[0] if telling else None}


RELOOKS_MAX = 2             # looks again at one photograph, after findings of the video check


def _keep(digest: str, rec: dict[str, Any], name: str) -> None:
    from .atomic_files import write_json
    from .beat_images import _fit_lock
    with _fit_lock:
        try:
            write_json(Path(CACHE_FILE), {**_cache(), digest: rec})
        except OSError as e:
            log.debug("The key parts of %s could not be kept: %s", name, e)


def doubt(path: Path, said: str, title: str = "") -> bool:
    """Marks the kept answer for a picture the video check found wrong under its line (`said`): it is asked again, once
    a finding and at most RELOOKS_MAX times, when the picture is next used. The answer stands until a new one is there.
    Never raises."""
    from .credits import sha256_file
    path = Path(path)
    for _ in range(6):
        up = _source(path)
        if up is None:
            break
        path = up[0]
    digest = sha256_file(path)
    for key in (_map_key(digest, title), digest) if digest else ():
        rec = _kept(key)
        if rec is not None and rec.get("map") is not False:
            digest = key
            break
    else:
        return False
    if rec is None or rec.get("doubt") or int(rec.get("again") or 0) >= RELOOKS_MAX:
        return False
    _keep(digest, {**rec, "doubt": " ".join(str(said).split())[:300] or "the crop misses the subject"}, path.name)
    return True


def _map_key(digest: str, title: str) -> str:
    import hashlib
    return f"{digest}|map|{hashlib.sha256(' '.join(title.lower().split()).encode()).hexdigest()[:16]}"


def says_map(path: Path) -> bool:
    """Whether the photograph's own record speaks of a map, chart or globe (own_lettering): the look then decides."""
    from .own_lettering import kinds
    from .scene_planner import _photo_entry
    entry = _photo_entry(Path(path)) or {}
    review = entry.get("vision_review")
    review = review if isinstance(review, dict) else {}
    return "map" in kinds(" ".join(str(x or "") for x in (entry.get("title"), entry.get("description"),
                                                         review.get("reason"))))


def look_map(path: Path, title: str, ask: bool = True) -> dict[str, Any] | None:
    """The kept answer about a map for a documentary of this title, else (with `ask`) one light look, kept; with "map"
    False when the picture is no map. As look() in everything else."""
    from .credits import sha256_file
    digest = sha256_file(Path(path))
    return _known(_map_key(digest, title), Path(path), ask, title) if digest else None


def look(path: Path, ask: bool = True) -> dict[str, Any] | None:
    """The kept answer for the photograph at `path` (by its bytes), else (with `ask`) one light look, kept. An answer
    the video check spoke against (doubt) is asked again first; it stands while that look cannot run."""
    from .credits import sha256_file
    digest = sha256_file(Path(path))
    return _known(digest, Path(path), ask) if digest else None


def _known(key: str, path: Path, ask: bool, title: str | None = None) -> dict[str, Any] | None:
    hit = _kept(key)
    again = hit is not None and bool(hit.get("doubt"))
    if (hit is not None and not again) or not ask or not can_ask():
        return hit
    rec = _ask(path, hit if again else None, **({} if title is None else {"title": title}))
    _outage["fails"] = 0 if rec is not None else _outage["fails"] + 1
    if _outage["fails"] >= FAILS_MAX:
        _outage.update(fails=0, until=time.monotonic() + REST_S)
    if rec is None:
        return hit
    if hit is not None:
        rec["again"] = int(hit.get("again") or 0) + 1
    _keep(key, rec, path.name)
    return rec


# ---- a prepared copy's answer, from the photograph it was made of
SAME_VIEW = ("colour_balance", "upscale", "face_blur", "reviewed_full_image_enlargement")


def _source(path: Path) -> tuple[Path, Box | None, dict[str, Any]] | None:
    """(the file `path` was made from, the part of it `path` shows (None: all), its settings), by its lineage record;
    None for an original, or for a copy whose geometry the record does not say."""
    from .lineage import sidecar
    try:
        rec = json.loads(sidecar(path).read_text(encoding="utf-8"))
        src = Path(rec["sources"][0]["path"])
        settings = rec.get("settings") or {}
        if not src.is_file():
            return None
        if rec.get("operation") in SAME_VIEW:
            return src, None, {}
        box = settings.get("box")
        if rec.get("operation") == "detail_crop" and isinstance(box, list) and len(box) == 4:
            return src, (float(box[0]), float(box[1]), float(box[2]), float(box[3])), settings
        px = settings.get("pixels")
        if isinstance(px, list) and len(px) == 4:
            from PIL import Image
            with Image.open(src) as im:
                w, h = im.size
                if (im.getexif() or {}).get(0x0112, 1) != 1:   # the cut is in stored px, the answer in seen ones
                    return None
            return src, (px[0] / w, px[1] / h, px[2] / w, px[3] / h), {}
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    return None


HELD_SHARE = 0.9        # of a thing's box a cut copy must still show for the copy to be said to show it


def _through(row: dict[str, Any], view: Box, least: float = HELD_SHARE) -> dict[str, Any] | None:
    x0, y0, x1, y1 = row["box"]
    a, b, c, d = max(x0, view[0]), max(y0, view[1]), min(x1, view[2]), min(y1, view[3])
    if c <= a or d <= b or (c - a) * (d - b) < least * (x1 - x0) * (y1 - y0):
        return None
    w, h = view[2] - view[0], view[3] - view[1]
    return {**row, "box": [(a - view[0]) / w, (b - view[1]) / h, (c - view[0]) / w, (d - view[1]) / h]}


def _steps(path: Path) -> tuple[Path, list[tuple[Box | None, dict[str, Any]]]]:
    """(the photograph `path` was made from, each copy's (view, settings) on the way there, `path`'s own first)."""
    steps: list[tuple[Box | None, dict[str, Any]]] = []
    path = Path(path)
    for _ in range(6):
        up = _source(path)
        if up is None:
            break
        path, view, settings = up
        steps.append((view, settings))
    return path, steps


def in_original(path: Path, boxes: Iterable[Sequence[float]]) -> list[Box]:
    """`boxes` (fractions of the picture at `path`) in fractions of the photograph it was made from."""
    views = [view for view, _settings in _steps(path)[1] if view is not None]
    out = []
    for box in boxes:
        x0, y0, x1, y1 = (float(v) for v in box)
        for a, b, c, d in views:
            x0, y0, x1, y1 = a + x0 * (c - a), b + y0 * (d - b), a + x1 * (c - a), b + y1 * (d - b)
        out.append((x0, y0, x1, y1))
    return out


def from_original(path: Path, boxes: Iterable[Sequence[float]]) -> list[Box]:
    """`boxes` (fractions of the photograph `path` was made from) in fractions of `path` (past 0 to 1 where it does not
    show them)."""
    views = [view for view, _settings in _steps(path)[1] if view is not None]
    out = []
    for box in boxes:
        x0, y0, x1, y1 = (float(v) for v in box)
        for a, b, c, d in reversed(views):
            x0, y0, x1, y1 = (x0 - a) / (c - a), (y0 - b) / (d - b), (x1 - a) / (c - a), (y1 - b) / (d - b)
        out.append((x0, y0, x1, y1))
    return out


def of(path: Path, ask: bool = True, title: str = "") -> dict[str, Any] | None:
    """What counts in the picture at `path`, in its own fractions: {"heads", "parts", "telling"}, from the look at the
    photograph its lineage starts from. None when nobody looked. Heads none of which touches the telling part (a face
    seen in a cloud, a passer-by at the edge) are not the picture's subject and are left out. A map is looked at for
    the documentary's `title` (look_map) and has "map" True, its "drawing" and its "ornaments" too."""
    path, steps = _steps(path)
    as_map = bool(title) and says_map(path)
    rec = look_map(path, title, ask) if as_map else None
    if rec is None or rec.get("map") is False:
        # a map nobody could look at is not asked about again at once as a photo: two failures from one picture would
        # stop every look of the run (can_ask)
        rec = look(path, ask and not (as_map and rec is None))
    if rec is None:
        return None
    extra = {k: rec.get(k) for k in ("map", "drawing", "ornaments")} if rec.get("map") else {}
    told = (rec.get("telling") or {}).get("box")
    if told and rec["heads"] and not any(_share(h["box"], told) > 0 for h in rec["heads"]):
        rec = {**rec, "heads": []}
    heads, parts, telling = list(rec["heads"]), list(rec.get("parts") or []), rec.get("telling")
    for view, settings in reversed(steps):
        if view is None:
            continue
        feature = settings.get("feature")            # the thing a located crop was cut round: it stands for the line's
        if isinstance(feature, list) and len(feature) == 4:
            parts = [{"name": str(settings.get("located") or ""), "box": feature, "located": True}, *parts]
        heads = [r for r in (_through(h, view) for h in heads) if r]
        parts = [r for r in (_through(p, view) for p in parts) if r]
        telling = _through(telling, view) if telling else None
        if extra:
            extra["ornaments"] = [r for r in (_through(o, view, 0.0) for o in extra["ornaments"] or []) if r]
            extra["drawing"] = _through(extra["drawing"], view, 0.0) if extra["drawing"] else None
    return {"heads": heads, "parts": parts, "telling": telling, **extra}


# ---- which of it the window holds
INSIDE = 0.6            # of a part's area on a head: the part is the head's, so the head is held whole
TOGETHER_MAX = 6        # heads held together at most


def _share(a: Sequence[float], b: Sequence[float]) -> float:
    """The share of box `a` that lies on box `b`."""
    ix, iy = max(0.0, min(a[2], b[2]) - max(a[0], b[0])), max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1])
    return ix * iy / area if area > 0 else 0.0


def _union(boxes: Iterable[Sequence[float]]) -> Box:
    rows = list(boxes)
    return (min(b[0] for b in rows), min(b[1] for b in rows), max(b[2] for b in rows), max(b[3] for b in rows))


def _area(b: Sequence[float]) -> float:
    return (b[2] - b[0]) * (b[3] - b[1])


# "Signs of erosion", "traces of paint", "a sign that": words for evidence, never a sign one could see.
_EVIDENCE = re.compile(r"\b(?:signs?|traces?|hints?|symbols?)\s+(?:of|that)\b", re.I)


def _named(parts: Iterable[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """The parts whose own noun (the last word of the name) the text says."""
    from .graphic_match import tokens
    said = tokens(_EVIDENCE.sub(" ", str(text or "")))
    out = []
    for p in parts:
        words = str(p.get("name") or "").split()
        noun = tokens(words[-1]) if words else set()
        if p.get("located") or (noun and noun <= said):
            out.append(p)
    return out


ALIKE = 0.5             # of the largest head's area: heads this large are equals, and the one nearest the middle leads


def holds(focus: dict[str, Any] | None, line: str = "", title: str = "",
          chosen: Sequence[float] | None = None) -> list[dict[str, Any]]:
    """What the window is to hold, best first: [{"kind": "named" | "head" | "telling", "box", "name"}]. The first that
    a window can hold is taken (`plan`). `chosen`: the window a look chose for the line (parallax.chosen_box); of
    several heads, one in it leads."""
    if not focus:
        return []
    heads = list(focus.get("heads") or [])
    least = ALIKE * max((_area(h["box"]) for h in heads), default=0.0)
    heads.sort(key=lambda h: (chosen is not None and not chosen[0] <= (h["box"][0] + h["box"][2]) / 2 <= chosen[2],
                              _area(h["box"]) < least, abs(h["box"][0] + h["box"][2] - 1) if _area(h["box"]) >= least
                              else -_area(h["box"])))
    out: list[dict[str, Any]] = []

    def add(kind: str, boxes: Iterable[Sequence[float]], name: str) -> None:
        box = _union(boxes)
        if all(tuple(r["box"]) != box for r in out):
            out.append({"kind": kind, "box": box, "name": name})
    for text in (line, title):
        for part in _named(focus.get("parts") or [], text):
            on = [h for h in heads if _share(part["box"], h["box"]) >= INSIDE]
            if on:
                add("head", [on[0]["box"], part["box"]], f"{part['name']} ({on[0]['name']})")
                continue
            # with a head in the picture, only together with it: where both do not fit, the head is held
            add("named", [part["box"], *(h["box"] for h in heads[:1])],
                " and ".join([part["name"], *(h["name"] for h in heads[:1])]))
    # A line-specific crop can select one subject. Trying the bounding box
    # of the whole group first can then put the gap between heads at centre.
    if chosen is not None and len(heads) > 1:
        selected = [h for h in heads if _share(h["box"], chosen) >= HELD_SHARE]
        if len(selected) == 1 and all(
                h is selected[0] or _share(h["box"], chosen) <= CUT_MIN for h in heads):
            add("head", [selected[0]["box"]], selected[0]["name"])
    if 1 < len(heads) <= TOGETHER_MAX:
        add("head", [h["box"] for h in heads], ", ".join(h["name"] for h in heads))
    for h in heads:
        add("head", [h["box"]], h["name"])
    if focus.get("telling"):
        add("telling", [focus["telling"]["box"]], focus["telling"]["name"])
    return out


def map_holds(focus: dict[str, Any], line: str = "", title: str = "") -> list[dict[str, Any]]:
    """What the window over a map shows, best first ({"kind": "named" | "head" | "telling", "box", "name"}, as holds;
    the subject counts as "head": the thing the picture is for): the places and ornaments the line names, those whose
    whole name it says before those it only shares a noun with ("California" before "Gulf of California"); then the
    land the title is about; then the most telling part."""
    from .graphic_match import tokens
    parts = [p for p in focus.get("parts") or [] if p.get("box")]
    named = [p for p in _named([*parts, *(focus.get("ornaments") or [])], line) if not _SHEET.search(str(p["name"]))]
    said = tokens(line)
    whole = [p for p in named if p.get("located") or tokens(str(p["name"])) - _SMALL <= said]
    out = [{"kind": "named", "box": tuple(p["box"]), "name": p["name"]}
           for p in whole or sorted(named, key=lambda p: not p.get("subject"))]
    subject = [p for p in parts if p.get("subject")] or _named(parts, title)
    out += [{"kind": "head", "box": tuple(p["box"]), "name": p["name"]} for p in subject[:1]]
    if focus.get("telling"):
        out.append({"kind": "telling", "box": tuple(focus["telling"]["box"]), "name": focus["telling"]["name"]})
    return out


_SHEET = re.compile(r"\b(?:maps?|charts?|globes?|sheet|page)$", re.I)     # a line says "the map" of the whole of it
_SMALL = {"the", "of", "and", "a"}


# ---- the window
EDGE = 0.03             # of the frame: the least air between a held part and the frame's edge
CUT_MIN = 0.03          # a head showing less than this, or more than 1 - this, of itself is not cut
SIZES = (1.0, 0.94, 0.88, 0.82, 0.76, 0.7, 0.64, 0.58, 0.52, 0.46, 0.4)   # of today's picture size, down to covering
CALM = (1.0, 0.5, 0.0)  # of the preset's move; a still camera only when no free area holds the part in a moving one
SPOTS = 40              # positions tried along each axis for one that cuts no other head
GROUND_FILL = 0.94      # of the frame's width a head on the ground may take


def free_areas(out: tuple[int, int]) -> list[Box]:
    """Where a held part may stand on the frame (px), best first: clear of the platforms' own marks and of the
    captions; clear of the captions; anywhere inside the frame's edge. The 16:9 frame has only the last."""
    w, h = out
    last = (EDGE * w, EDGE * w, w - EDGE * w, h - EDGE * w)
    if w >= h:
        return [last]
    from .safe_zones import caption_band_top, graphics_box
    x0, y0, x1, y1 = graphics_box(w, h)
    return [(x0, y0, x1, y1), (EDGE * w, 0.08 * h, w - EDGE * w, float(caption_band_top(w, h))), last]


def shown_cut(head: Sequence[float], window: Sequence[float]) -> bool:
    """Whether a window's edge cuts through a head (both in one unit)."""
    return CUT_MIN < _share(head, window) < 1 - CUT_MIN


RIM = (0.015, 0.04)     # of the picture's width and height: its outermost edge (a print's rim, a scan's skew), which
#                         today's window hid; shown only where the part is held better for it
BORDER_MAX = 0.06       # of a side: a scan's paper margin is looked for no deeper
BORDER_LEVEL = 8        # levels of a margin's own tone its pixels stay within, on BORDER_FLAT of its lines ...
BORDER_FLAT = 0.6
BORDER_GONE = 0.25      # ... and on less than this of the picture's first line,
BORDER_SKEW = 14        # reached within this many of 400 lines (a skewed or wavy edge); a sky fades over more


def picture_area(image) -> Box:
    """The photograph's own picture in a scan (px): without the sheet it is printed on (photo_hygiene.picture_frame),
    the frame or black surround (photo_fitness) and an even margin along a side. The whole picture for a photograph.
    Today's window hid such margins by being smaller than the picture; a window drawn back to hold a head must not
    show them."""
    import numpy as np

    from . import photo_fitness, photo_hygiene
    w, h = image.size
    area = photo_hygiene.picture_frame(image) or photo_fitness.analyse(image).content_box
    x0, y0, x1, y1 = area
    small = image.crop(area).convert("L").resize((400, 400))
    grey = np.asarray(small, np.float32)

    def margin(lines) -> float:
        """How deep an even margin lies on the first lines, of the side."""
        share = (np.abs(lines - np.median(lines[1])) < BORDER_LEVEL).mean(axis=1)[1:int(BORDER_MAX * 400) + 1]
        gone = np.flatnonzero(share < BORDER_GONE)
        if share[0] < BORDER_FLAT or not len(gone):
            return 0.0                                     # no even line at the edge, or a sky
        last = int(np.flatnonzero(share[:gone[0]] >= BORDER_FLAT)[-1])
        return (int(gone[0]) + 3) / 400 if gone[0] - last <= BORDER_SKEW else 0.0
    top, bottom = margin(grey), margin(grey[::-1])
    left, right = margin(grey.T), margin(grey.T[::-1])
    return (x0 + left * (x1 - x0), y0 + top * (y1 - y0), x1 - right * (x1 - x0), y1 - bottom * (y1 - y0)) \
        if w and h else (0.0, 0.0, float(w), float(h))


def _range(lo: float, hi: float, span: float, a: float, b: float, unit: float, first: float, last: float,
           ends: bool) -> tuple[float, float]:
    """Where a window of `span` px may start along one axis of a picture running from `first` to `last` so that lo..hi
    stands between a and b on the frame (output px, `unit` source px each); with `ends`, where the picture itself ends
    too near the part for that, the window stands at the picture's end. An empty range (first > second)
    when the part does not fit."""
    if (hi - lo) > (b - a) * unit + 1e-6:
        return 1.0, 0.0
    low, high = max(first, hi - b * unit), min(last - span, lo - a * unit)
    if ends and high < first <= lo:
        high = first
    if ends and low > last - span and hi <= last:
        low = last - span
    return low, high


def plan(src: tuple[int, int], out: tuple[int, int], rest: Sequence[float], zoom: tuple[float, float],
         pan: tuple[float, float], wanted: list[dict[str, Any]], heads: Iterable[Sequence[float]] = (),
         inside: Sequence[float] | None = None) -> dict[str, Any] | None:
    """The camera's first and last window (source px, x0 y0 x1 y1) that hold the first of `wanted` (holds) one can.
    `src`: the picture's size. `rest`: today's window at zoom 1. `zoom`: today's zoom at the start and the end. `pan`:
    the window's travel over the shot (source px). `heads`: every head of the subject (fractions), not to be cut.
    `inside`: the part of the picture to stay in where one can (picture_area). {"start", "end", "kind", "name", "cuts",
    "ground": None or the band's height in px}; None when today's window stands: it holds the first of `wanted` well
    already, there is nothing to hold, or only a telling part no window can hold."""
    W, H = src
    ow, oh = out
    rw = rest[2] - rest[0]
    centre = ((rest[0] + rest[2]) / 2, (rest[1] + rest[3]) / 2)
    px_heads = [(h[0] * W, h[1] * H, h[2] * W, h[3] * H) for h in heads]
    areas = free_areas(out)
    everything = (0.0, 0.0, float(W), float(H))
    bounds: list[Box] = []                            # the part of the picture to stay in: off its outermost edge first
    if inside is not None:
        x0, y0, x1, y1 = inside
        for dx, dy in ((0.0, 0.0), RIM):
            bound = (x0 + dx * (x1 - x0), y0 + dy * (y1 - y0), x1 - dx * (x1 - x0), y1 - dy * (y1 - y0))
            if min(bound[2] - bound[0], (bound[3] - bound[1]) * ow / oh) >= rw:
                bounds.insert(0, bound)
    if not wanted:
        return None

    def px(hold: dict[str, Any]) -> Box:
        b = hold["box"]
        return b[0] * W, b[1] * H, b[2] * W, b[3] * H

    def result(hold: dict[str, Any], cuts: int, ends: list[Box], ground: int | None = None) -> dict[str, Any]:
        return {"start": ends[0], "end": ends[1], "kind": hold["kind"], "name": hold["name"], "cuts": cuts,
                "ground": ground}

    def cuts(ends: list[Box], held: Box) -> int:
        return sum(any(shown_cut(h, e) for e in ends) for h in px_heads if _share(h, held) < 1 - CUT_MIN)

    today = []
    for end, z in enumerate(zoom):
        w = rw / z
        x, y = centre[0] + (end - 0.5) * pan[0] - w / 2, centre[1] + (end - 0.5) * pan[1] - w * oh / ow / 2
        today.append((x, y, x + w, y + w * oh / ow))
    first = px(wanted[0])
    if not cuts(today, first) and all(
            (e[0] + areas[0][0] * (e[2] - e[0]) / ow <= first[0] and first[2] <= e[0] + areas[0][2] * (e[2] - e[0]) / ow
             and e[1] + areas[0][1] * (e[3] - e[1]) / oh <= first[1]
             and first[3] <= e[1] + areas[0][3] * (e[3] - e[1]) / oh) for e in today):
        return None

    def search(hold: dict[str, Any], frame: tuple[int, int], widths: list[float], areas: list[Box], bound: Box
               ) -> tuple[tuple[int, ...], list[Box]] | None:
        """The best (rank, [first window, last window]) of one thing to hold: the fewest heads cut, a moving camera
        before a still one, then a part clear of the picture's own end, the freest area, the fullest
        move, today's size."""
        fw, fh = frame
        b = px(hold)
        others = any(_share(h, b) < 1 - CUT_MIN for h in px_heads)
        aims = [centre if hold["kind"] == "telling" else ((b[0] + b[2]) / 2, centre[1])]
        if others:                                    # another head: positions that leave it out, or hold it too
            aims += sorted(((i / SPOTS * W, centre[1]) for i in range(SPOTS + 1)), key=lambda p: abs(p[0] - aims[0][0]))
            aims += sorted(((aims[0][0], i / SPOTS * H) for i in range(SPOTS + 1)), key=lambda p: abs(p[1] - centre[1]))
        best: tuple[tuple[int, ...], list[Box]] | None = None
        order = [(int(v == 0), e, a, c) for e in (0, 1) for a in range(len(areas)) for c, v in enumerate(CALM)]
        for still, e, a, c in sorted(order):
            area, calm = areas[a], CALM[c]
            for k, width in enumerate(widths):
                ends = []
                for end, z in enumerate(zoom):
                    w = width / (1 + (z - 1) * calm)
                    h, unit = w * fh / fw, w / fw
                    ends.append((w, h, _range(b[0], b[2], w, area[0], area[2], unit, bound[0], bound[2], bool(e)),
                                 _range(b[1], b[3], h, area[1], area[3], unit, bound[1], bound[3], bool(e)),
                                 (end - 0.5) * calm, b[3] - areas[0][3] * unit, b[1] - areas[0][1] * unit))
                if any(r[2][0] > r[2][1] + 1e-6 or r[3][0] > r[3][1] + 1e-6 for r in ends):
                    continue
                for aim in aims:
                    got = []
                    for w, h, xr, yr, side, clear, head_room in ends:
                        x = min(max(aim[0] + side * pan[0] - w / 2, xr[0]), xr[1])
                        y = max(min(aim[1] + side * pan[1] - h / 2, head_room), clear)   # off the captions first
                        y = min(max(y, yr[0]), yr[1])
                        got.append((x, y, x + w, y + h))
                    rank = (cuts(got, b), still, e, a, c, k)
                    if best is None or rank < best[0]:
                        best = (rank, got)
                    if rank[0] == 0:
                        return best
        return best

    def best_of(hold: dict[str, Any], tried: list[tuple[tuple[int, int], list[float], list[Box], Box]]
                ) -> tuple[tuple[int, ...], list[Box]] | None:
        got = [search(hold, *args) for args in tried]
        return min((g for g in got if g is not None), key=lambda g: g[0][:4], default=None)

    whole = [h for h in wanted if h["kind"] != "telling"]
    found: tuple[dict[str, Any], tuple[tuple[int, ...], list[Box]]] | None = None
    for hold in whole or wanted:
        got = None
        for part in (bounds, [everything]):           # a sheet's margin is shown only where the picture is not enough
            tried = []
            for bound in part:
                cover = min(bound[2] - bound[0], (bound[3] - bound[1]) * ow / oh)     # the widest window that covers
                tried.append((out, sorted({min(cover, rw / s) for s in SIZES} | {cover}), areas, bound))
            more = best_of(hold, tried)
            if more is not None and (got is None or more[0][0] < got[0][0]):
                got = more
            if got is not None and got[0][0] == 0:
                break
        if got is not None and got[0][0] == 0:
            return result(hold, 0, got[1])
        if got is not None and (found is None or got[0][0] < found[1][0][0]):
            found = (hold, got)
    if found is not None:
        return result(found[0], found[1][0][0], found[1][1])
    if ow >= oh:
        return None
    # no covering window holds any of it: the picture on the ground, a head first
    for hold in sorted(whole, key=lambda h: h["kind"] != "head"):
        for bound in (*bounds, everything):
            bw, bh = bound[2] - bound[0], bound[3] - bound[1]
            need = min(bw, (hold["box"][2] - hold["box"][0]) * W * max(zoom) / GROUND_FILL)
            band = int(bh * ow / max(need, 1.0) // 2 * 2)
            if not 0 < band < oh:
                continue
            pad = EDGE * ow
            got = search(hold, (ow, band), [min(bw, bh * ow / band)],
                         [(pad, pad, ow - pad, band - pad), (0.0, 0.0, float(ow), float(band))], bound)
            if got is not None:
                return result(hold, got[0][0], got[1], band)
    return None


MAP_TRAVEL = 0.45       # of the window's width the camera goes along a wider land, at most: slow even in a short shot
MAP_DRIFT = 0.05        # ... and along a map it neither pushes into nor travels over: never a still picture
MAP_SPOTS = 40
MAP_FILLS = (0.56, 0.6, 0.64, 0.67)   # of the frame's width a land takes at the closest: the first clear of captions
MAP_TALL = 0.7          # ... and at most this of the height above the captions
MAP_CONTEXT = 0.3       # of the map's height a window keeps at least: enough round a small land to see what it is
MAP_EDGE = 0.015        # of the map's side: a land this near its edge is cut off by it, and is not gone closer to


def plan_map(src: tuple[int, int], out: tuple[int, int], rest: Sequence[float], zoom: tuple[float, float],
             pan: tuple[float, float], wanted: list[dict[str, Any]], ornaments: Iterable[Sequence[float]] = (),
             drawing: Sequence[float] | None = None, foot: float | None = None, closer: bool = True
             ) -> dict[str, Any] | None:
    """The camera's first and last window over a map (source px), as plan gives them: always filling the frame, as
    tall as the map itself (`drawing`, px: inside the sheet's margins), on the first of `wanted` (map_holds). A land
    that fits is whole all along; of a land wider than the window the camera goes along as much as MAP_TRAVEL allows.
    Place names may be cut at the edge, as when a camera moves over a map; of the positions that show the land equally
    well, the one that cuts the fewest `ornaments` (fractions) is taken, then the most central. Where the scan is
    sharper than the screen the camera goes closer, until the land fills over half the frame (MAP_FILLS, MAP_TALL),
    whole and clear of the captions; not to a land the map's edge cuts off or one wider than the frame, which only its
    surroundings explain. `foot`: how far down the sheet reaches; `closer` False keeps to the tall window. Else never
    closer than today's own move comes, or than one source pixel a frame pixel. None when there is nothing to show."""
    if not wanted:
        return None
    W, H = src
    ow, oh = out
    hold = wanted[0]
    b = (hold["box"][0] * W, hold["box"][1] * H, hold["box"][2] * W, hold["box"][3] * H)
    if len(wanted) > 1 and hold["kind"] == wanted[1]["kind"] == "named":
        both = _union([b, tuple(v * s for v, s in zip(wanted[1]["box"], (W, H, W, H), strict=True))])
    else:
        both = None
    least = min((rest[2] - rest[0]) / max(zoom), float(ow))             # the narrowest window ever shown
    x0, y0, x1, y1 = drawing or (0.0, 0.0, float(W), float(H))
    least = min(least, W, H * ow / oh)

    def grown(lo: float, hi: float, size: float, need: float) -> tuple[float, float]:
        """lo..hi, or `need` px round it inside the picture where that is more (a small drawing on a large sheet)."""
        if hi - lo >= need:
            return lo, hi
        start = min(max(0.0, (lo + hi - need) / 2), size - need)
        return start, start + need
    (x0, x1), (y0, y1) = grown(x0, x1, W, least), grown(y0, y1, H, least * oh / ow)
    cover = min(x1 - x0, (y1 - y0) * ow / oh)
    if both is not None and both[2] - both[0] <= cover * (1 - 2 * EDGE):      # two places the line names, together
        b, hold = both, {**hold, "name": f"{hold['name']} and {wanted[1]['name']}"}
    keep = [(max(x0, r[0] * W), max(y0, r[1] * H), min(x1, r[2] * W), min(y1, r[3] * H)) for r in ornaments]
    keep = [o for o in keep if o[2] > o[0] and o[3] > o[1] and _share(o, b) < 1 - CUT_MIN]
    middle = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2

    def window(width: float, cx: float, cy: float) -> Box:
        height = width * oh / ow
        left, top = min(max(x0, cx - width / 2), x1 - width), min(max(y0, cy - height / 2), y1 - height)
        return left, top, left + width, top + height

    def cuts(ends: list[Box]) -> int:
        mid = tuple((p + q) / 2 for p, q in zip(*ends, strict=True))
        return sum(any(shown_cut(o, e) for e in (*ends, mid)) for o in keep)

    def best(tried: Iterable[tuple[float, list[Box]]]) -> list[Box]:
        return min(tried, key=lambda t: (cuts(t[1]), t[0]))[1]
    held = [min(b[2], x1) - max(b[0], x0), min(b[3], y1) - max(b[1], y0)]
    ends = None
    above = _above_captions(out)                      # of the frame's height
    rise = 0.5 - _free_middle(out)                    # the land's middle stands this much over the frame's
    entire = (b[0] > x0 + MAP_EDGE * (x1 - x0) and b[2] < x1 - MAP_EDGE * (x1 - x0)
              and b[1] > y0 + MAP_EDGE * (y1 - y0) and b[3] < y1 - MAP_EDGE * (y1 - y0))

    def close(fill: float, low: float, clear: float) -> list[Box] | None:
        """The windows at which the land takes `fill` of the frame's width at the closest, none reaching under `low`,
        its foot at most `clear` down the frame."""
        near = max(held[0] / fill, held[1] / (MAP_TALL * above) * ow / oh, float(ow), MAP_CONTEXT * (y1 - y0) * ow / oh)
        if near >= cover / max(zoom):
            return None
        widths = [near * max(zoom) / z for z in zoom]
        slide = pan[0] / cover * near
        room = max(0.0, (near * (1 - 2 * EDGE) - held[0]) / 4 - abs(slide) / 2)
        tried = []
        for k in range(MAP_SPOTS + 1):
            off = room * (2 * k / MAP_SPOTS - 1)
            two = []
            for e, w in enumerate(widths):
                h = w * oh / ow
                left = min(max(x0, middle[0] + off + (e - 0.5) * slide - w / 2), x1 - w)
                top = min(max(y0, middle[1] + rise * h - h / 2), low - h)
                two.append((left, top, left + w, top + h))
            if all(_share(b, t) > 1 - 1e-6 and (b[3] - t[1]) / (t[3] - t[1]) <= clear for t in two):
                tried.append((abs(off), two))
        return best(tried) if tried else None
    if closer and entire and held[0] <= cover * (1 - 2 * EDGE):
        lows = dict.fromkeys((y1, max(y1, min(foot or y1, float(H)))))       # the sheet's margin only for the captions
        ends = next((got for low in lows for fill in MAP_FILLS if (got := close(fill, low, above))), None)
        # a land at the very foot of a map cannot stand clear of the captions: as near to that as there is
        ends = ends or close(MAP_FILLS[-1], max(lows), 1.0)
    if ends is None and held[0] <= cover * (1 - 2 * EDGE):
        for calm in CALM:
            widths = [max(least, min(cover, float(ow)), cover / (1 + (z - 1) * calm)) for z in zoom]
            if held[0] > min(widths) * (1 - 2 * EDGE) or (calm and held[1] > min(widths) * oh / ow * (1 - 2 * EDGE)):
                continue
            slide = pan[0] * calm
            if max(widths) - min(widths) < 0.01 * cover and abs(slide) < MAP_DRIFT * cover:
                slide = math.copysign(MAP_DRIFT * cover, pan[0] or 1.0)
            room = max(0.0, (min(widths) * (1 - 2 * EDGE) - held[0]) / 2 - abs(slide) / 2)
            tried = []
            for k in range(MAP_SPOTS + 1):
                off = room * (2 * k / MAP_SPOTS - 1)
                two = [window(w, middle[0] + off + (e - 0.5) * slide, middle[1]) for e, w in enumerate(widths)]
                if all(_share(b, t) >= _share(b, (x0, y0, x1, y1)) - 1e-6 for t in two):
                    tried.append((abs(off), two))
            if tried:
                ends = best(tried)
                break
    if ends is None:                                  # wider than the window (or no move holds it): along it
        first, last = max(x0, b[0] - EDGE * cover), min(x1, b[2] + EDGE * cover)
        free = max(0.0, last - first - cover)
        way = min(free, MAP_TRAVEL * cover)
        sign = -1 if pan[0] < 0 else 1
        tried = []
        for k in range(MAP_SPOTS + 1):
            start = first + (free - way) * k / MAP_SPOTS
            for shorter in (0.0, 0.15, 0.3):          # of the way: an end moved back before it cuts an ornament
                two = [window(cover, start + cover / 2 + way * shorter * (k % 2), middle[1]),
                       window(cover, start + cover / 2 + way * (1 - shorter * ((k + 1) % 2)), middle[1])]
                tried.append((abs(start + (cover + way) / 2 - middle[0]) + shorter * cover, two[::sign]))
        ends = best(tried)
    return {"start": ends[0], "end": ends[1], "kind": hold["kind"], "name": hold["name"], "cuts": cuts(ends),
            "ground": None}


def _above_captions(out: tuple[int, int]) -> float:
    """The share of the frame's height above the captions."""
    from .safe_zones import caption_band_top
    return caption_band_top(*out) / out[1]


def _free_middle(out: tuple[int, int]) -> float:
    """Where the middle of the free area stands, of the frame's height."""
    area = free_areas(out)[0]
    return (area[1] + area[3]) / 2 / out[1]


# ---- a crop cut from a photograph (picture_coverage.detail_crop)
CROP_FILL = 0.8         # of the free area a held part may fill in a crop made for it: air for the camera's move


def crop_windows(focus: dict[str, Any] | None, size: tuple[int, int], out: tuple[int, int], width: float,
                 line: str = "", others: bool = False) -> list[Box]:
    """The windows of the frame's shape (fractions) a crop of a `size` px photograph should show, best first: round
    each thing it is to hold (holds, less the telling part), `width` px wide or as much wider as the thing needs for
    the camera to keep it in the free area. Empty when nothing is to be held, or nothing fits the photograph.
    `others`: then round the other parts by name and the telling part too, for a photograph whose first ones are
    already on screen, where that cuts no head."""
    w, h = size
    aspect = out[0] / out[1]
    area = free_areas(out)[0]
    out_boxes: list[Box] = []
    found = map_holds(focus, line) if focus and focus.get("map") else holds(focus, line)
    wanted = [h for h in found if h["kind"] != "telling"]
    first = len(wanted)
    if others:
        rest = [*((focus or {}).get("parts") or []), (focus or {}).get("telling")]
        wanted += [{"kind": "part", "box": r["box"], "name": r["name"]} for r in rest if r]
    for n, hold in enumerate(wanted):
        x0, y0, x1, y1 = hold["box"][0] * w, hold["box"][1] * h, hold["box"][2] * w, hold["box"][3] * h
        need = max((x1 - x0) * out[0] / (area[2] - area[0]), (y1 - y0) * out[1] / (area[3] - area[1]) * aspect)
        cw = min(max(width, need / CROP_FILL), w, h * aspect)
        ch = cw / aspect
        if cw < x1 - x0 or ch < y1 - y0:
            continue
        cx = (x0 + x1) / 2 + (0.5 - (area[0] + area[2]) / 2 / out[0]) * cw     # the part in the free area's middle
        cy = (y0 + y1) / 2 + (0.5 - (area[1] + area[3]) / 2 / out[1]) * ch
        left, top = min(max(0.0, cx - cw / 2), w - cw), min(max(0.0, cy - ch / 2), h - ch)
        window = (left / w, top / h, (left + cw) / w, (top + ch) / h)
        if n < first or not cuts_head(focus, window):
            out_boxes.append(window)
    return out_boxes


def cuts_head(focus: dict[str, Any] | None, window: Sequence[float]) -> bool:
    """Whether a window (fractions) cuts through a head of the photograph's subject."""
    return any(shown_cut(h["box"], window) for h in (focus or {}).get("heads") or [])
